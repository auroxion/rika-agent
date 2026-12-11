#!/usr/bin/env python3
"""Live proof that durable memory's consent lifecycle really changes the store.

The memory browser's five actions, capture, approve, archive, restore and
history, are the ones a person uses to decide what Aira is allowed to remember.
Every one of them is a store change, so a unit test with a fake store proves
nothing about whether the change survives a restart of the panel. This suite
boots the real bridge, drives the routes a window drives, and reads the result
back through the same API.

    python3 src/bridge/tests/live_memory.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bridge_process import Checks, boot, skip  # noqa: E402

PATH = "/profile/preferences/tea.md"
SCOPE = "profile"


def flatten(entries: object) -> list[dict]:
    """Every node in a memory tree, depth first: the tree is directories."""
    nodes: list[dict] = []
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        nodes.append(entry)
        nodes.extend(flatten(entry.get("children")))
    return nodes


def main() -> int:
    check = Checks()
    try:
        with boot(prefix="aira-live-memory-") as bridge:
            # --- the preference gate: writes are opt-in, so the panel cannot
            # capture memory behind a person's back on a fresh install.
            status, payload = bridge.post(
                "/api/memory", {"path": PATH, "scope": SCOPE, "kind": "note", "content": "Prefers loose leaf tea."}
            )
            check("memory writes are refused until the preference is on", status == 403, f"{status} {payload}"[:300])

            status, payload = bridge.put("/api/settings", {"values": {"memory.write_enabled": True}})
            settings = {}
            if isinstance(payload, dict):
                settings = {item.get("key"): item.get("value") for item in payload.get("settings", []) if isinstance(item, dict)}
            check("the memory write preference can be turned on", status == 200 and settings.get("memory.write_enabled") is True, f"{status} {payload}"[:300])

            # --- capture
            status, payload = bridge.post(
                "/api/memory", {"path": PATH, "scope": SCOPE, "kind": "note", "content": "Prefers loose leaf tea."}
            )
            node = payload.get("node", {}) if isinstance(payload, dict) else {}
            node_id = str(node.get("node_id") or "")
            check("a memory node can be captured", status == 200 and bool(node_id), f"{status} {payload}"[:400])
            # A note the user typed is its own consent, so it lands approved;
            # only a capture the model proposes waits for this button.
            check(
                "a note the user typed is approved on capture",
                str(node.get("consent_state") or "") == "approved",
                str(node.get("consent_state")),
            )

            status, payload = bridge.get("/api/memory")
            tree = flatten(payload.get("tree") if isinstance(payload, dict) else [])
            ids = [str(entry.get("node_id") or "") for entry in tree]
            check("the node appears in the memory tree", node_id in ids, f"{status} {ids}"[:300])
            check(
                "the tree reports that writes are now allowed",
                isinstance(payload, dict) and payload.get("write_enabled") is True,
                str(payload)[:200],
            )

            # --- approve
            status, payload = bridge.post(f"/api/memory/{node_id}/approve")
            approved = payload.get("node", {}) if isinstance(payload, dict) else {}
            check(
                "approving a node records consent",
                status == 200 and str(approved.get("consent_state") or "") == "approved",
                f"{status} {payload}"[:300],
            )

            # --- history
            status, payload = bridge.get(f"/api/memory/{node_id}/history")
            revisions = payload.get("revisions", []) if isinstance(payload, dict) else []
            check("the node has a revision history", status == 200 and len(revisions) >= 1, f"{status} {payload}"[:400])
            check(
                "each revision records who changed it",
                bool(revisions) and all("author" in revision for revision in revisions),
                str(revisions)[:300],
            )

            # --- archive, and the path stays taken while it is archived
            status, payload = bridge.delete(f"/api/memory/{node_id}")
            archived = payload.get("node", {}) if isinstance(payload, dict) else {}
            check(
                "archiving says the node is archived",
                status == 200 and archived.get("archived") is True,
                f"{status} {payload}"[:300],
            )
            check(
                "archiving keeps the consent record rather than revoking it",
                str(archived.get("consent_state") or "") == "approved",
                str(archived.get("consent_state")),
            )

            status, payload = bridge.get("/api/memory")
            live_ids = [str(entry.get("node_id") or "") for entry in flatten(payload.get("tree") if isinstance(payload, dict) else [])]
            check("an archived node leaves the default tree", node_id not in live_ids, f"{status} {live_ids}"[:300])

            status, payload = bridge.get("/api/memory?archived=true")
            all_ids = [str(entry.get("node_id") or "") for entry in flatten(payload.get("tree") if isinstance(payload, dict) else [])]
            check("the archived tree still shows it", node_id in all_ids, f"{status} {all_ids}"[:300])

            status, payload = bridge.get("/api/memory?q=loose%20leaf%20tea")
            recalled = [str(item.get("node_id") or "") for item in (payload.get("results", []) if isinstance(payload, dict) else [])]
            check(
                "archived memory does not come back in a recall",
                status == 200 and node_id not in recalled,
                f"{status} {recalled}"[:300],
            )

            status, payload = bridge.post(
                "/api/memory", {"path": PATH, "scope": SCOPE, "kind": "note", "content": "Prefers loose leaf tea."}
            )
            check("capturing at an archived path is refused", status == 400, f"{status} {payload}"[:300])

            # --- restore, which frees the path again
            status, payload = bridge.post(f"/api/memory/{node_id}/restore")
            restored = payload.get("node", {}) if isinstance(payload, dict) else {}
            check(
                "restoring a node brings it back",
                status == 200 and str(restored.get("consent_state") or "") == "approved" and restored.get("archived") is False,
                f"{status} {payload}"[:300],
            )
            status, payload = bridge.post(
                "/api/memory", {"path": PATH, "scope": SCOPE, "kind": "note", "content": "Prefers loose leaf tea, no sugar."}
            )
            revised = payload.get("node", {}) if isinstance(payload, dict) else {}
            check("the path can be captured again after a restore", status == 200 and bool(revised.get("node_id")), f"{status} {payload}"[:300])

            status, payload = bridge.get("/api/memory")
            restored_ids = [str(entry.get("node_id") or "") for entry in flatten(payload.get("tree") if isinstance(payload, dict) else [])]
            check("a restored node is back in the default tree", node_id in restored_ids, f"{status} {restored_ids}"[:300])

            status, payload = bridge.get("/api/memory?q=loose%20leaf%20tea")
            recalled = [str(item.get("node_id") or "") for item in (payload.get("results", []) if isinstance(payload, dict) else [])]
            check("restored memory is searchable again", status == 200 and node_id in recalled, f"{status} {recalled}"[:300])

            status, payload = bridge.get(f"/api/memory/{node_id}/history")
            revisions = payload.get("revisions", []) if isinstance(payload, dict) else []
            check(
                "a second capture at the same path is a new revision",
                len(revisions) >= 2 and any("no sugar" in str(revision.get("content") or "") for revision in revisions),
                str(revisions)[:400],
            )

            # --- unknown nodes answer, they do not 500
            status, payload = bridge.post("/api/memory/node-that-does-not-exist/approve")
            check("approving an unknown node is a 404", status == 404, f"{status} {payload}"[:200])
            status, payload = bridge.get("/api/memory/node-that-does-not-exist/history")
            check("the history of an unknown node is a 404", status == 404, f"{status} {payload}"[:200])

            # --- and the gate closes again
            bridge.put("/api/settings", {"values": {"memory.write_enabled": False}})
            status, payload = bridge.delete(f"/api/memory/{node_id}")
            check("archiving is refused once writes are off again", status == 403, f"{status} {payload}"[:200])
    except RuntimeError as error:
        return skip(str(error))
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
