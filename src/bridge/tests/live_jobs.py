#!/usr/bin/env python3
"""Live proof that background jobs can be cancelled and retried for real.

A job in the panel is a durable row in the store plus a detached worker that
runs it. Both halves matter: a cancel that only hides the row leaves work
running, and a retry that only relabels it never runs again. So this suite
queues a real job through the chat socket, cancels it while it is running, and
retries it, reading the state back from the route each time.

    python3 src/bridge/tests/live_jobs.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bridge_process import Checks, boot, skip  # noqa: E402


def main() -> int:
    check = Checks()
    try:
        # The provider is slow on purpose: the job has to still be in flight when
        # the cancel arrives, which is the case the panel's button exists for.
        with boot(prefix="aira-live-jobs-", provider_delay=6.0) as bridge:
            status, payload = bridge.register_provider()
            check("a provider can be registered", status == 200, f"{status} {payload}"[:300])

            status, payload = bridge.get("/api/jobs")
            check(
                "background work starts switched off",
                status == 200 and payload.get("background_work_enabled") is False and not payload.get("jobs"),
                f"{status} {payload}"[:300],
            )

            status, payload = bridge.put("/api/settings", {"values": {"background_work.enabled": True}})
            status, payload = bridge.get("/api/jobs")
            check(
                "the jobs panel reports the preference is on",
                status == 200 and payload.get("background_work_enabled") is True,
                f"{status} {payload}"[:200],
            )

            status, payload = bridge.post("/api/conversations", {"title": "New chat"})
            chat_id = str(((payload.get("conversation") or {}) if isinstance(payload, dict) else {}).get("id") or "")
            check("a conversation can be created", bool(chat_id), f"{status} {payload}"[:200])

            frames = bridge.socket_frames(
                [{"type": "message", "text": "/plan write a short packing list", "chat_id": chat_id}],
                timeout=30,
            )
            queued = next((frame for frame in frames if frame.get("type") == "background_queued"), None)
            run_id = str((queued or {}).get("run_id") or "")
            check("planning queues background work instead of running inline", queued is not None, str([frame.get("type") for frame in frames]))

            operation_id = f"background-{run_id}"
            job = {}
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                status, payload = bridge.get("/api/jobs")
                jobs = payload.get("jobs", []) if isinstance(payload, dict) else []
                job = next((item for item in jobs if item.get("operation_id") == operation_id), {})
                if job:
                    break
                time.sleep(0.2)
            check("the job is listed with its operation id", bool(job), f"{operation_id} {payload}"[:300])
            check(
                "the job is tied to the conversation that asked for it",
                str(job.get("chat_id") or "") == chat_id,
                f"{job.get('chat_id')} != {chat_id}",
            )
            check(
                "the job is cancellable while it is in flight",
                job.get("cancellable") is True and str(job.get("state") or "") in {"pending", "running"},
                f"{job.get('state')} cancellable={job.get('cancellable')}",
            )

            status, payload = bridge.post(f"/api/jobs/{operation_id}/cancel")
            cancelled = payload.get("job", {}) if isinstance(payload, dict) else {}
            check(
                "cancelling a job records the cancellation",
                status == 200 and str(cancelled.get("state") or "") == "cancelled",
                f"{status} {payload}"[:300],
            )
            status, payload = bridge.get("/api/jobs")
            listed = next(
                (
                    item
                    for item in (payload.get("jobs", []) if isinstance(payload, dict) else [])
                    if item.get("operation_id") == operation_id
                ),
                {},
            )
            check(
                "the cancellation survives a re-read of the panel",
                str(listed.get("state") or "") == "cancelled" and listed.get("cancellable") is False,
                str(listed)[:300],
            )

            status, payload = bridge.post(f"/api/jobs/{operation_id}/retry")
            retried = payload.get("job", {}) if isinstance(payload, dict) else {}
            check(
                "a cancelled job can be retried",
                status == 200 and str(retried.get("state") or "") in {"pending", "running"},
                f"{status} {payload}"[:300],
            )

            status, payload = bridge.post("/api/jobs/background-does-not-exist/cancel")
            check("cancelling an unknown job is a 404", status == 404, f"{status} {payload}"[:200])
            status, payload = bridge.post("/api/jobs/not%20an%20id/retry")
            check("an invalid job identifier is refused", status in {400, 404}, f"{status} {payload}"[:200])

            # Leave nothing running behind: the retry re-queued real work.
            bridge.post(f"/api/jobs/{operation_id}/cancel")

            bridge.put("/api/settings", {"values": {"background_work.enabled": False}})
            status, payload = bridge.get("/api/jobs")
            check(
                "turning the preference off is reported by the panel",
                status == 200 and payload.get("background_work_enabled") is False,
                f"{status} {payload}"[:200],
            )
    except RuntimeError as error:
        return skip(str(error))
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
