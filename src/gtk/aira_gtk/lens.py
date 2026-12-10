"""Dynamic native work-surface projection with an OSD timeline scrubber — single unified view."""
from __future__ import annotations

import base64
import logging
from collections.abc import Callable

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, GdkPixbuf, Gio, GLib, Gtk

from .models import ActivityFrame, SurfaceKind

_LOG = logging.getLogger(__name__)


def merge_timeline_events(local: list[ActivityFrame], incoming: list[ActivityFrame]) -> list[ActivityFrame]:
    """Sequence-keyed union of the live timeline and a durable bridge projection.

    Local frames win on a duplicate sequence because they already carry any
    live payload; frames without a sequence are kept in arrival order.
    """
    by_sequence = {event.sequence: event for event in local if event.sequence}
    for event in incoming:
        if event.sequence:
            by_sequence.setdefault(event.sequence, event)
    merged = [by_sequence[sequence] for sequence in sorted(by_sequence)]
    merged.extend(event for event in local if not event.sequence)
    return merged


class AgentLens:
    """Single unified agent eye view — shows whatever the agent is currently doing."""

    def __init__(self, on_timeline_change: Callable[[int], None]) -> None:
        self.widget = Adw.ToolbarView()
        self.widget.add_css_class("agent-lens")
        self._events: list[ActivityFrame] = []
        self._cursor = 0
        self._on_timeline_change = on_timeline_change
        self._title = Gtk.Label(label="Agent lens")
        self._title.add_css_class("heading")
        self._summary = Gtk.Label(label="The lens appears when Aira starts work.", wrap=True)
        self._summary.add_css_class("dim-label")
        self._summary.set_xalign(0)

        header = Adw.HeaderBar()
        header.set_title_widget(self._title)
        self.widget.add_top_bar(header)

        self._content_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._content_box.set_margin_top(18)
        self._content_box.set_margin_bottom(18)
        self._content_box.set_margin_start(18)
        self._content_box.set_margin_end(18)
        self._content_box.append(self._summary)

        self._scroller = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        self._text_view = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self._text_view.set_vexpand(True)
        self._text_view.add_css_class("lens-surface")
        self._scroller.set_child(self._text_view)
        self._content_box.append(self._scroller)

        self._picture = Gtk.Picture()
        self._picture.set_can_shrink(True)
        self._picture.set_keep_aspect_ratio(True)
        self._picture.set_hexpand(True)
        self._picture.set_vexpand(True)
        self._picture_scroller = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        self._picture_scroller.set_child(self._picture)

        self._terminal_buffer = Gtk.TextBuffer()
        self._terminal_view = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self._terminal_view.set_buffer(self._terminal_buffer)
        self._terminal_view.set_vexpand(True)
        self._terminal_view.add_css_class("lens-surface")
        self._terminal_scroller = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        self._terminal_scroller.set_child(self._terminal_view)

        self._file_view = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self._file_view.set_vexpand(True)
        self._file_scroller = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        self._file_scroller.set_child(self._file_view)

        self._stack = Gtk.Stack()
        self._stack.add_named(self._content_box, "summary")   # text + summary
        self._stack.add_named(self._picture_scroller, "gui")  # GUI screenshot
        self._stack.add_named(self._terminal_scroller, "terminal")
        self._stack.add_named(self._file_scroller, "file")
        self._stack.set_visible_child_name("summary")

        self.widget.set_content(self._stack)

        osd_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        osd_bar.add_css_class("toolbar")
        osd_bar.add_css_class("osd")
        osd_bar.add_css_class("timeline-toolbar")
        self._live = Gtk.Label(label="Live")
        self._live.add_css_class("caption")
        self._timeline = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 1)
        self._timeline.set_draw_value(False)
        self._timeline.set_sensitive(False)
        self._timeline.set_hexpand(True)
        self._timeline.connect("value-changed", self._timeline_changed)
        osd_bar.append(self._live)
        osd_bar.append(self._timeline)
        self.widget.add_bottom_bar(osd_bar)
        self._stack.set_visible_child_name("summary")

    def set_visible(self, visible: bool) -> None:
        self.widget.set_visible(visible)

    def clear(self) -> None:
        self._events.clear()
        self._cursor = 0
        self._timeline.set_range(0, 1)
        self._timeline.set_value(0)
        self._timeline.set_sensitive(False)
        self._stack.set_visible_child_name("summary")
        self._live.set_label("Live")
        try:
            self._terminal_buffer.set_text("")
        except Exception as error:
            _LOG.debug("terminal buffer reset skipped: %s", error)

    def hydrate(
        self, events: list[ActivityFrame], *, cursor_sequence: int = 0, is_live: bool = True
    ) -> None:
        """Merge a durable bridge projection into the local timeline.

        On connect the bridge answers a cursor of 0 with the whole journal, so a
        restarted app restores its history; a scrubbed projection must never
        shrink the scrubber, it only re-selects the matching frame.
        """
        if not is_live:
            if cursor_sequence:
                match = next(
                    (position for position, event in enumerate(self._events) if event.sequence == cursor_sequence),
                    None,
                )
                if match is not None:
                    self.show_event(match)
            return
        merged = merge_timeline_events(self._events, events)
        if not merged:
            self.clear()
            return
        self._events = merged
        self._timeline.set_range(0, max(1, len(self._events) - 1))
        self._timeline.set_sensitive(len(self._events) > 1)
        self.show_event(len(self._events) - 1)

    def push(self, frame: ActivityFrame) -> None:
        if frame.sequence and any(event.sequence == frame.sequence for event in self._events):
            return
        self._events.append(frame)
        self._timeline.set_range(0, max(1, len(self._events) - 1))
        self._timeline.set_sensitive(len(self._events) > 1)
        self.show_event(len(self._events) - 1)
        if frame.surface_kind is SurfaceKind.TERMINAL and frame.payload.get("data"):
            try:
                end = self._terminal_buffer.get_end_iter()
                self._terminal_buffer.insert(end, str(frame.payload.get("data") or ""))
            except Exception as error:
                _LOG.debug("terminal frame render skipped: %s", error)
        elif frame.surface_kind is SurfaceKind.GUI:
            # automatically switch to GUI view when new GUI frame arrives
            self._stack.set_visible_child_name("gui")

    def show_event(self, index: int) -> None:
        if not self._events:
            self.clear()
            return
        self._cursor = max(0, min(index, len(self._events) - 1))
        self._timeline.set_value(self._cursor)
        frame = self._events[self._cursor]
        self._title.set_label(self._title_for(frame.surface_kind))
        self._summary.set_label(frame.summary)
        self._text_view.get_buffer().set_text(self._content_for(frame))
        self._stack.set_visible_child_name("summary")
        self._live.set_label("Live" if self._cursor == len(self._events) - 1 else f"{self._cursor + 1}/{len(self._events)}")

    def set_gui_frame(self, png_base64: str, *, width: int, height: int, captured_at: float) -> None:
        try:
            png_bytes = base64.b64decode(png_base64, validate=True)
            stream = Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(png_bytes))
            pixbuf = GdkPixbuf.Pixbuf.new_from_stream(stream, None)
        except Exception:
            return
        self._picture.set_pixbuf(pixbuf)
        self._title.set_label("Computer activity")
        self._summary.set_label(f"MachineBox display preview · {width} × {height}")
        self._stack.set_visible_child_name("gui")

    def show_file_content(self, path: str, content: str) -> None:
        self._file_view.get_buffer().set_text(content[:200000])
        self._title.set_label(path.split("/")[-1] or path)
        self._summary.set_label(path)
        self._stack.set_visible_child_name("file")

    def show_diff(self, path: str, diff: str) -> None:
        self._file_view.get_buffer().set_text(diff[:200000])
        self._title.set_label(f"Diff — {path.split('/')[-1]}")
        self._summary.set_label(f"Changes to {path}")
        self._stack.set_visible_child_name("file")

    def set_app_url(self, url: str) -> None:
        """Surface an interactive machine display endpoint the user can copy."""
        self._summary.set_label("Interactive machine display")
        self._text_view.get_buffer().set_text(url)
        self._stack.set_visible_child_name("summary")

    def feed_terminal(self, data: str) -> None:
        try:
            end = self._terminal_buffer.get_end_iter()
            self._terminal_buffer.insert(end, data)
        except Exception as error:
            _LOG.debug("terminal feed skipped: %s", error)
        self._stack.set_visible_child_name("terminal")

    def _timeline_changed(self, scale: Gtk.Scale) -> None:
        index = round(scale.get_value())
        if not self._events or index == self._cursor:
            return
        self.show_event(index)
        # The bridge cursor is a journal sequence; local positions only match
        # when the timeline is complete, so never send the scale index.
        selected = self._events[index]
        self._on_timeline_change(selected.sequence or index + 1)

    @staticmethod
    def _title_for(kind: SurfaceKind) -> str:
        return {
            SurfaceKind.TERMINAL: "Terminal preview",
            SurfaceKind.CODE: "File work",
            SurfaceKind.DIFF: "Changed file",
            SurfaceKind.GUI: "Computer activity",
            SurfaceKind.TOOL: "Agent activity",
            SurfaceKind.ERROR: "Run issue",
        }.get(kind, "Agent lens")

    @staticmethod
    def _content_for(frame: ActivityFrame) -> str:
        if frame.surface_kind is SurfaceKind.TERMINAL:
            return str(frame.payload.get("data") or "")
        for key in ("diff", "content", "path", "detail", "data"):
            value = frame.payload.get(key)
            if value:
                return str(value)
        return frame.summary
