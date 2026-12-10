"""Demand-driven background streaming of VM display preview frames."""
from __future__ import annotations
import queue
import threading
from .errors import DisplayError, MachineStateError
from .preview import DisplayPreview, PreviewFrame
from .sources import DisplaySource

_StreamItem = PreviewFrame | BaseException | None

class DisplayStreamSubscription:
    """Bounded latest-frame-first subscription to a display stream."""
    def __init__(self, stream: DisplayStream) -> None:
        self._stream = stream
        self._mailbox: queue.Queue[_StreamItem] = queue.Queue(maxsize=1)
        self._closed = False

    def get(self, timeout: float | None = None) -> PreviewFrame:
        if self._closed:
            raise MachineStateError("Display stream subscription is closed.")
        try:
            item = self._mailbox.get(timeout=timeout)
        except queue.Empty as error:
            raise TimeoutError("Timed out waiting for a display frame.") from error
        if item is None:
            self._closed = True
            raise MachineStateError("Display stream has stopped.")
        if isinstance(item, BaseException):
            raise DisplayError(f"Background display capture failed: {item}") from item
        return item

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._stream._unsubscribe(self)

    def __enter__(self) -> DisplayStreamSubscription:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _publish(self, item: _StreamItem) -> None:
        if self._closed:
            return
        try:
            self._mailbox.put_nowait(item)
        except queue.Full:
            try:
                self._mailbox.get_nowait()
            except queue.Empty:
                pass
            try:
                self._mailbox.put_nowait(item)
            except queue.Full:
                pass

class DisplayStream:
    """One shared capture worker, active only while consumers are subscribed."""
    def __init__(self, preview: DisplayPreview, *, idle_interval_seconds: float = 0.05) -> None:
        if not 0.01 <= idle_interval_seconds <= 5.0:
            raise ValueError("idle_interval_seconds must be between 0.01 and 5 seconds")
        self.preview = preview
        self._idle_interval = idle_interval_seconds
        self._lock = threading.RLock()
        self._subscribers: set[DisplayStreamSubscription] = set()
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._closed = False
        self._frames_captured = 0
        self._frames_published = 0

    @property
    def active(self) -> bool:
        with self._lock:
            return bool(self._subscribers) and self._worker is not None and self._worker.is_alive()

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    @property
    def stats(self) -> dict[str, int | bool]:
        with self._lock:
            return {"active": self.active, "subscribers": len(self._subscribers),
                    "frames_captured": self._frames_captured, "frames_published": self._frames_published}

    def subscribe(self) -> DisplayStreamSubscription:
        with self._lock:
            if self._closed:
                raise MachineStateError("Display stream is closed.")
            subscription = DisplayStreamSubscription(self)
            self._subscribers.add(subscription)
            if self._worker is None or not self._worker.is_alive() or self._stop_event.is_set():
                # Each worker gets its own event so a quick reconnect cannot revive
                # an older worker that is still unwinding after the previous client.
                self._stop_event = threading.Event()
                stop_event = self._stop_event
                self._worker = threading.Thread(
                    target=self._run, args=(stop_event,), name="machinebox-display-stream", daemon=True
                )
                self._worker.start()
            return subscription

    def _unsubscribe(self, subscription: DisplayStreamSubscription) -> None:
        with self._lock:
            self._subscribers.discard(subscription)
            if not self._subscribers:
                self._stop_event.set()

    def _run(self, stop_event: threading.Event) -> None:
        while not stop_event.is_set():
            with self._lock:
                if not self._subscribers or self._closed:
                    break
                subscribers = tuple(self._subscribers)
            try:
                frame = self.preview.capture()
                if frame is not None:
                    with self._lock:
                        self._frames_captured += 1
                    for subscriber in subscribers:
                        subscriber._publish(frame)
                    with self._lock:
                        self._frames_published += len(subscribers)
            except BaseException as error:
                if isinstance(error, (KeyboardInterrupt, SystemExit)):
                    raise
                # A new subscription may arrive just before the preview's previous
                # capture interval expires. Treat that expected throttle as pacing,
                # not as a broken stream delivered to the consumer.
                if isinstance(error, DisplayError) and "rate limited" in str(error):
                    stop_event.wait(max(self._idle_interval, self.preview.minimum_interval_seconds))
                    continue
                for subscriber in subscribers:
                    subscriber._publish(error)
                # Avoid hot retries if QMP temporarily fails.
                stop_event.wait(max(self._idle_interval, self.preview.minimum_interval_seconds))
                continue
            stop_event.wait(max(self._idle_interval, self.preview.minimum_interval_seconds))

    def close(self, *, timeout_seconds: float = 2.0) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._stop_event.set()
            subscribers = tuple(self._subscribers)
            self._subscribers.clear()
            worker = self._worker
        for subscriber in subscribers:
            subscriber._publish(None)
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=max(0.0, timeout_seconds))


def display_stream_from_source(
    source: DisplaySource, *, minimum_interval_seconds: float = 0.2, idle_interval_seconds: float = 0.05
) -> DisplayStream:
    """Create a demand-driven stream for any VM or container display source.

    The returned stream owns its capture worker but not the underlying source
    lifecycle. Its owner must close it when the corresponding VM/container stops.
    """
    if not callable(getattr(source, "capture", None)):
        raise TypeError("source must implement capture()")
    preview = DisplayPreview(source.capture, minimum_interval_seconds=minimum_interval_seconds)
    return DisplayStream(preview, idle_interval_seconds=idle_interval_seconds)


class DisplayStreamLifecycle:
    """Own a display source and its stream for one external runtime lifecycle.

    Container managers should call ``attach`` after the container and its
    display endpoint are ready, then ``stop`` before stop/remove completes.
    Capture remains demand-driven: merely attaching does not start a worker.
    The owner can be attached again after stop for a restarted container.
    """

    def __init__(self, *, minimum_interval_seconds: float = 0.2) -> None:
        if not 0.01 <= minimum_interval_seconds <= 10.0:
            raise ValueError("minimum_interval_seconds must be between 0.01 and 10 seconds")
        self._minimum_interval = minimum_interval_seconds
        self._lock = threading.RLock()
        self._source: DisplaySource | None = None
        self._stream: DisplayStream | None = None

    @property
    def attached(self) -> bool:
        with self._lock:
            return self._source is not None

    @property
    def active(self) -> bool:
        with self._lock:
            return self._stream.active if self._stream is not None else False

    def attach(self, source: DisplaySource) -> None:
        if not callable(getattr(source, "capture", None)):
            raise TypeError("source must implement capture()")
        with self._lock:
            if self._source is not None:
                raise MachineStateError("A display source is already attached; stop it before replacing it.")
            self._source = source

    def stream(self) -> DisplayStream:
        with self._lock:
            if self._source is None:
                raise MachineStateError("No display source is attached to this runtime.")
            if self._stream is None:
                self._stream = display_stream_from_source(
                    self._source, minimum_interval_seconds=self._minimum_interval
                )
            return self._stream

    def stop(self) -> None:
        """Close subscriptions and release the source association; safe to repeat."""
        with self._lock:
            stream = self._stream
            self._stream = None
            self._source = None
        if stream is not None:
            stream.close()

    def __enter__(self) -> DisplayStreamLifecycle:
        return self

    def __exit__(self, *_: object) -> None:
        self.stop()
