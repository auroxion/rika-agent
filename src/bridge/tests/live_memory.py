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

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bridge_process import Checks, boot, skip  # noqa: E402

PATH = "/profile/preferences/tea.md"
SCOPE = "profile"
PROPOSED_PATH = "/profile/preferences/brew.md"
TOOL_CALL = {
    "name": "memory_save",
    "arguments": {
        "path": PROPOSED_PATH,
        "scope": SCOPE,
        "kind": "note",
        "content": "Brews loose leaf tea at 80 degrees.",
    },
}


def agent_run(bridge, chat_id: str, text: str, on_block=None) -> list[dict]:
    """One agentic run over the socket, answering a confirm block as it arrives.

    The person's side of a memory consent card is a `block_answer` frame, so the
    suite answers exactly the way a window does instead of approving over REST.
    """
    import websockets

    async def run() -> list[dict]:
        frames: list[dict] = []
        async with websockets.connect(f"ws://127.0.0.1:{bridge.port}/ws", open_timeout=20) as client:
            await client.send(json.dumps({"type": "authenticate", "token": bridge.token}))
            await client.send(json.dumps({"type": "message", "text": text, "chat_id": chat_id}))
            deadline = time.time() + 120
            while time.time() < deadline:
                try:
                    frame = json.loads(await asyncio.wait_for(client.recv(), timeout=5))
                except asyncio.TimeoutError:
                    continue
                frames.append(frame)
                if frame.get("type") == "block" and on_block is not None:
                    answer = on_block(frame)
                    if answer is not None:
                        block_id = str((frame.get("block") or {}).get("id") or "")
                        await client.send(
                            json.dumps({"type": "block_answer", "block_id": block_id, "answer": answer})
                        )
                if frame.get("type") == "message" and frame.get("final"):
                    break
                # An agent run ends at agent_finished; an error ends it too. Without
                # these the loop would wait out its whole deadline on a failed run.
                if frame.get("type") in {"agent_finished", "message_failed", "error"}:
                    if frame.get("type") == "agent_finished":
                        continue
                    break
            return frames

    return asyncio.run(run())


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
        with boot(prefix="aira-live-memory-", tool_call=TOOL_CALL) as bridge:
            # --- the model this suite runs on: a memory save is a tool call, so
            # the registered model has to declare tools, and the profile has to
            # exist at all. A run with no provider configured fails with a
            # capability message that reads like a product bug.
            status, payload = bridge.register_provider()
            check("a provider is registered before any agentic run", status == 200, f"{status} {payload}"[:300])
            status, payload = bridge.get("/api/providers")
            profiles = payload.get("profiles") if isinstance(payload, dict) else None
            models = profiles[0].get("models") if profiles else None
            declared = sorted((models or [{}])[0].get("capabilities") or [])
            check(
                "the registered model declares chat and tools",
                declared == ["chat", "tools"],
                f"{status} {declared}",
            )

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

            # --- the model proposes, the person approves. This is the path the
            # panel's approve button exists for, and the only one where a node
            # starts unapproved.
            status, payload = bridge.post("/api/conversations", {"title": "New chat"})
            chat_id = str(((payload.get("conversation") or {}) if isinstance(payload, dict) else {}).get("id") or "")
            check("a conversation exists for the agent run", bool(chat_id), f"{status} {payload}"[:200])

            seen: dict[str, object] = {}

            def on_block(frame: dict) -> dict | None:
                block = frame.get("block") or {}
                block_id = str(block.get("id") or "")
                if not block_id.startswith("memory-consent-"):
                    return None
                status, payload = bridge.get(f"/api/memory?q={PROPOSED_PATH.rsplit('/', 1)[-1].split('.')[0]}")
                results = payload.get("results", []) if isinstance(payload, dict) else []
                node = next(
                    (item for item in results if str(item.get("path") or "") == PROPOSED_PATH),
                    {},
                )
                seen["proposed_state"] = str(node.get("consent_state") or "")
                seen["proposed_id"] = str(node.get("node_id") or "")
                seen["block_id"] = block_id
                seen["prompt"] = str(((block.get("payload") or {}) if isinstance(block.get("payload"), dict) else {}).get("prompt") or "")
                return {"decision": "approved"}

            frames = agent_run(bridge, chat_id, "/agent remember how I brew tea", on_block=on_block)
            kinds = [str(frame.get("type")) for frame in frames]
            # The reason a run failed is in the error frame, not in its type.
            errors = [
                frame for frame in frames if str(frame.get("type") or "") in {"error", "guard"}
            ]
            if errors:
                print("RUN DIAGNOSTICS:", json.dumps(errors)[:1200])
            tool_calls = [frame for frame in frames if frame.get("type") == "tool_call"]
            check(
                "the agent loop ran the memory tool the model asked for",
                any(str(call.get("name")) == "memory_save" for call in tool_calls),
                str(tool_calls)[:300],
            )
            check(
                "the person was asked before the memory was saved",
                str(seen.get("block_id") or "").startswith("memory-consent-")
                and PROPOSED_PATH in str(seen.get("prompt") or ""),
                f"{seen.get('block_id')} {str(seen.get('prompt'))[:200]}",
            )
            # The card is the gate: nothing is written until the person answers,
            # so at the moment the card is on screen the path must not exist yet.
            # A node that is already there has been saved behind their back.
            check(
                "nothing is saved at that path before the person answers",
                not str(seen.get("proposed_state") or ""),
                str(seen.get("proposed_state")),
            )
            status, payload = bridge.get(f"/api/memory?q=brew")
            results = payload.get("results", []) if isinstance(payload, dict) else []
            approved_node = next(
                (item for item in results if str(item.get("path") or "") == PROPOSED_PATH),
                {},
            )
            check(
                "answering the card approves the node it proposed",
                str(approved_node.get("consent_state") or "") == "approved",
                f"{str(approved_node)[:300]} frames={kinds[-6:]}",
            )
            check(
                "the tool result came back to the run",
                any(frame.get("type") == "tool_result" for frame in frames),
                str(kinds[-8:]),
            )

            # --- and the gate closes again
            bridge.put("/api/settings", {"values": {"memory.write_enabled": False}})
            status, payload = bridge.delete(f"/api/memory/{node_id}")
            check("archiving is refused once writes are off again", status == 403, f"{status} {payload}"[:200])
    except RuntimeError as error:
        return skip(str(error))
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
