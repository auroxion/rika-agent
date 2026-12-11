#!/usr/bin/env python3
"""Live proof that every scheduled-task route answers with the same task shape.

The panel reads one object per task. Create, pause, enable and the list route
used to project that object twice, in two functions, and they had drifted: the
list carried ``created_at``/``updated_at`` and the others did not. A panel that
renders a timestamp from a create response shows nothing, and no test noticed.

So this creates a task, pauses and enables it, and compares the fields each
answer carries against the list route. It also checks that a task that is not
there is a 404, and not some other failure wearing a 404.

    python3 src/bridge/tests/live_scheduled_tasks.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bridge_process import Checks, boot, skip  # noqa: E402


def main() -> int:
    check = Checks()
    try:
        with boot(prefix="aira-live-scheduled-") as bridge:
            status, payload = bridge.post("/api/conversations", {"title": "scheduled shape"})
            chat_id = str(((payload.get("conversation") or {}) if isinstance(payload, dict) else {}).get("id") or "")
            check("a chat was created", bool(chat_id), str(payload)[:200])

            status, created = bridge.post(
                "/api/scheduled-tasks",
                {"chat_id": chat_id, "prompt": "say hi", "interval_seconds": 3600, "name": "hourly"},
            )
            created_task = ((created or {}).get("task") or {}) if isinstance(created, dict) else {}
            task_id = str(created_task.get("task_id") or "")
            check("create answered with a task", status == 200 and bool(task_id), f"{status} {created}"[:300])

            status, listing = bridge.get("/api/scheduled-tasks")
            listed = next(
                (task for task in ((listing or {}).get("tasks") or []) if task.get("task_id") == task_id), {}
            )
            check("the new task is listed", status == 200 and bool(listed), f"{status} {listing}"[:300])
            check(
                "create and list answer with the same fields",
                set(created_task) == set(listed),
                f"create={sorted(created_task)} list={sorted(listed)}",
            )
            check(
                "the listed task carries its timestamps",
                bool(listed.get("created_at")) and bool(listed.get("updated_at")),
                str(listed)[:300],
            )
            check("the state is a plain string", isinstance(created_task.get("state"), str), repr(created_task.get("state")))

            status, paused = bridge.post(f"/api/scheduled-tasks/{task_id}/pause")
            paused_task = ((paused or {}).get("task") or {}) if isinstance(paused, dict) else {}
            check("pause reports paused", status == 200 and paused_task.get("state") == "paused", f"{status} {paused}"[:300])
            check(
                "pause answers with the listed shape",
                set(paused_task) == set(listed),
                f"pause={sorted(paused_task)} list={sorted(listed)}",
            )

            status, enabled = bridge.post(f"/api/scheduled-tasks/{task_id}/enable")
            enabled_task = ((enabled or {}).get("task") or {}) if isinstance(enabled, dict) else {}
            check("enable reports enabled", status == 200 and enabled_task.get("state") == "enabled", f"{status} {enabled}"[:300])
            check(
                "enable answers with the listed shape",
                set(enabled_task) == set(listed),
                f"enable={sorted(enabled_task)} list={sorted(listed)}",
            )

            status, missing = bridge.post("/api/scheduled-tasks/task-does-not-exist/pause")
            check("pausing a task that is not there is 404", status == 404, f"{status} {missing}"[:200])
            status, missing = bridge.post("/api/scheduled-tasks/task-does-not-exist/enable")
            check("enabling a task that is not there is 404", status == 404, f"{status} {missing}"[:200])

            status, deleted = bridge.delete(f"/api/scheduled-tasks/{task_id}")
            check("delete answered 200", status == 200, f"{status} {deleted}"[:200])
            status, listing = bridge.get("/api/scheduled-tasks")
            check(
                "the deleted task is gone from the list",
                status == 200 and not [t for t in (listing.get("tasks") or []) if t.get("task_id") == task_id],
                f"{status} {listing}"[:300],
            )
    except RuntimeError as error:
        return skip(str(error))
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
