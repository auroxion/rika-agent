#!/usr/bin/env python3
"""Live proof that disabling a skill actually keeps it away from the model.

"Enabled" is a promise made in the skills panel. A skill the person turned off
must not be listed in the model's catalog, must not come back from skill_list,
and must not be readable through skill_read. A toggle that only greys out a row
is worse than no toggle: the person believes a skill is off while the model can
still read it and follow it.

    python3 src/bridge/tests/live_skills_setting.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bridge_process  # noqa: E402
from bridge_process import Checks, boot, skip  # noqa: E402

TRIGGER = "aaa-tea-brew"  # sorts first, so the catalog cap cannot hide it
BODY_MARKER = "eighty degrees"


def _conversation(bridge, title: str) -> str:
    status, payload = bridge.post("/api/conversations", {"title": title})
    return str(((payload.get("conversation") or {}) if isinstance(payload, dict) else {}).get("id") or "")


def _turn(bridge, chat_id: str, text: str, decision: str = "approved") -> list[dict]:
    async def run() -> list[dict]:
        import websockets

        frames: list[dict] = []
        async with websockets.connect(f"ws://127.0.0.1:{bridge.port}/ws", open_timeout=20) as client:
            await client.send(json.dumps({"type": "authenticate", "token": bridge.token}))
            await client.send(json.dumps({"type": "message", "text": text, "chat_id": chat_id}))
            deadline = time.time() + 45
            while time.time() < deadline:
                try:
                    frame = json.loads(await asyncio.wait_for(client.recv(), timeout=5))
                except asyncio.TimeoutError:
                    continue
                frames.append(frame)
                if frame.get("type") == "block":
                    block = frame.get("block") or {}
                    await client.send(json.dumps({
                        "type": "block_answer",
                        "block_id": str(block.get("id") or ""),
                        "answer": {"decision": decision},
                    }))
                if frame.get("type") in {"message_complete", "message_failed"}:
                    break
        return frames

    return asyncio.run(run())


def _system_prompt(bridge) -> str:
    """The system message the provider was actually sent on the last request."""
    for body in reversed(bridge_process._ProviderHandler.requests):
        messages = body.get("messages") if isinstance(body, dict) else None
        for message in messages or []:
            if isinstance(message, dict) and message.get("role") == "system":
                content = message.get("content")
                return content if isinstance(content, str) else json.dumps(content)
    return ""


def _tool_output(bridge, chat_id: str, name: str, arguments: dict, decision: str = "approved") -> str:
    bridge_process._ProviderHandler.requests.clear()
    bridge_process._ProviderHandler.tool_call = {"name": name, "arguments": arguments}
    try:
        frames = _turn(bridge, chat_id, "/agent use your skill tools", decision=decision)
    finally:
        bridge_process._ProviderHandler.tool_call = None
    return " ".join(str(frame.get("output") or "") for frame in frames if frame.get("type") == "tool_result")


def main() -> int:
    check = Checks()
    try:
        with boot(prefix="aira-live-skills-") as bridge:
            status, payload = bridge.register_provider()
            check("a provider is registered for the turns", status == 200, f"{status} {payload}"[:200])

            status, payload = bridge.post(
                "/api/skills",
                {
                    "trigger": TRIGGER,
                    "name": "Tea Brew",
                    "description": "Green tea timing",
                    "prompt": f"Brew green tea at {BODY_MARKER} and never with boiling water.",
                },
            )
            created = (payload or {}).get("skill") if isinstance(payload, dict) else None
            check("the skill is created", status == 200 and bool(created), f"{status} {str(payload)[:200]}")
            chat_id = _conversation(bridge, "Skills")

            # Enabled: the catalog, skill_list and skill_read all offer it.
            bridge_process._ProviderHandler.requests.clear()
            _turn(bridge, chat_id, "hello")
            prompt = _system_prompt(bridge)
            check("the catalog lists an enabled skill in the system prompt", TRIGGER in prompt, prompt[-600:])
            listed = _tool_output(bridge, chat_id, "skill_list", {})
            check("skill_list lists an enabled skill", TRIGGER in listed, listed[:300])
            read = _tool_output(bridge, chat_id, "skill_read", {"skill_id": TRIGGER})
            check("skill_read returns the body of an enabled skill", BODY_MARKER in read, read[:300])

            # Disabled: none of the three may offer it any more.
            status, payload = bridge.put(f"/api/skills/{TRIGGER}", {"enabled": False})
            check("the skill can be disabled", status == 200, f"{status} {str(payload)[:200]}")
            bridge_process._ProviderHandler.requests.clear()
            _turn(bridge, chat_id, "hello again")
            prompt = _system_prompt(bridge)
            check("a disabled skill leaves the system prompt catalog", TRIGGER not in prompt, prompt[-600:])
            listed = _tool_output(bridge, chat_id, "skill_list", {})
            check("skill_list stops listing a disabled skill", TRIGGER not in listed, listed[:300])
            read = _tool_output(bridge, chat_id, "skill_read", {"skill_id": TRIGGER})
            check(
                "skill_read refuses the body of a disabled skill",
                BODY_MARKER not in read,
                read[:300],
            )
            check(
                "the refusal says the skill is disabled rather than missing",
                "disabled" in read.lower(),
                read[:300],
            )

            # Re-enabled: it comes back, so the toggle is a switch and not a delete.
            status, payload = bridge.put(f"/api/skills/{TRIGGER}", {"enabled": True})
            check("the skill can be re-enabled", status == 200, f"{status} {str(payload)[:200]}")
            bridge_process._ProviderHandler.requests.clear()
            _turn(bridge, chat_id, "one more")
            prompt = _system_prompt(bridge)
            check("a re-enabled skill is back in the catalog", TRIGGER in prompt, prompt[-600:])
            read = _tool_output(bridge, chat_id, "skill_read", {"skill_id": TRIGGER})
            check("a re-enabled skill is readable again", BODY_MARKER in read, read[:300])

            # An activated skill is inlined into the request rather than listed.
            # Disabling it has to withhold that too, or "disabled" would only
            # hide it from the catalog while its instructions still reach the model.
            status, _payload = bridge.post(f"/api/skills/{chat_id}/activate", {"skill_id": TRIGGER})
            check("the skill can be activated for the chat", status == 200, str(status))
            bridge_process._ProviderHandler.requests.clear()
            _turn(bridge, chat_id, "with the skill active")
            inlined = json.dumps(bridge_process._ProviderHandler.requests)
            check("an activated skill is inlined in the request", BODY_MARKER in inlined, inlined[-400:])
            bridge.put(f"/api/skills/{TRIGGER}", {"enabled": False})
            bridge_process._ProviderHandler.requests.clear()
            _turn(bridge, chat_id, "with the skill disabled")
            withheld = json.dumps(bridge_process._ProviderHandler.requests)
            check("a disabled skill is not inlined even when activated", BODY_MARKER not in withheld, withheld[-400:])
            bridge.put(f"/api/skills/{TRIGGER}", {"enabled": True})
            bridge_process._ProviderHandler.requests.clear()
            _turn(bridge, chat_id, "enabled again")
            restored = json.dumps(bridge_process._ProviderHandler.requests)
            check("re-enabling brings the inlined skill back", BODY_MARKER in restored, restored[-400:])

            # The switch is the wider promise. Off means no skill of any kind reaches
            # the model: no catalog section, no skill tools, and no inlined body, not
            # a row this app greys out while the runtime keeps handing skills over.
            status, payload = bridge.put("/api/settings", {"values": {"skills.enabled": False}})
            check("the skills switch can be turned off", status == 200, f"{status} {str(payload)[:200]}")
            bridge_process._ProviderHandler.requests.clear()
            _turn(bridge, chat_id, "with skills switched off")
            off_prompt = _system_prompt(bridge)
            check(
                "switching skills off removes the catalog section from the prompt",
                "Local skills you can read on demand" not in off_prompt,
                off_prompt[-600:],
            )
            off_request = json.dumps(bridge_process._ProviderHandler.requests)
            check(
                "switching skills off withholds an activated skill's body",
                BODY_MARKER not in off_request,
                off_request[-400:],
            )
            listed = _tool_output(bridge, chat_id, "skill_list", {})
            check("skill_list cannot offer a skill while skills are switched off", TRIGGER not in listed, listed[:300])
            _tool_output(
                bridge,
                chat_id,
                "skill_save",
                {
                    "trigger": "aaa-off-save",
                    "name": "Off Save",
                    "description": "Must not be written while the switch is off.",
                    "prompt": "This must never be saved while the switch is off.",
                },
            )
            status, payload = bridge.get("/api/skills")
            library = {item.get("id") for item in (payload or {}).get("skills", [])} if isinstance(payload, dict) else set()
            check(
                "skill_save cannot write a skill while skills are switched off",
                "aaa-off-save" not in library,
                str(sorted(item for item in library if isinstance(item, str)))[:300],
            )
            status, payload = bridge.put("/api/settings", {"values": {"skills.enabled": True}})
            check("the skills switch can be turned back on", status == 200, f"{status} {str(payload)[:200]}")
            bridge_process._ProviderHandler.requests.clear()
            _turn(bridge, chat_id, "skills back on")
            on_prompt = _system_prompt(bridge)
            check("the catalog comes back when skills are switched on", TRIGGER in on_prompt, on_prompt[-600:])

            # A skill proposed from the conversation is saved only when the user agrees,
            # in one card with two buttons and nothing for them to fill in.
            proposal = {
                "trigger": "aaa-chat-save",
                "name": "Chat Save",
                "description": "Keeps the workflow the conversation worked through.",
                "prompt": "Follow the steps the conversation settled on, in order, and say what changed.",
            }
            agreed = _tool_output(bridge, chat_id, "skill_save", proposal)
            status, payload = bridge.get("/api/skills")
            library = {item.get("id") for item in (payload or {}).get("skills", [])} if isinstance(payload, dict) else set()
            check("an agreed proposal is saved", "aaa-chat-save" in library, agreed[:300])
            check(
                "the save reports the user's agreement rather than assuming it",
                "agreement" in agreed.lower(),
                agreed[:300],
            )
            status, payload = bridge.get(f"/api/skills/{chat_id}")
            rows = {item.get("id"): item.get("active") for item in (payload or {}).get("skills", [])} if isinstance(payload, dict) else {}
            check(
                "a saved skill is not activated behind the user's back",
                rows.get("aaa-chat-save") is False,
                str(rows.get("aaa-chat-save")),
            )
            declined = _tool_output(
                bridge,
                chat_id,
                "skill_save",
                {
                    "trigger": "aaa-chat-declined",
                    "name": "Chat Declined",
                    "description": "Must not be written when the user says no.",
                    "prompt": "This must never be saved, because the user declined it.",
                },
                decision="dismissed",
            )
            status, payload = bridge.get("/api/skills")
            library = {item.get("id") for item in (payload or {}).get("skills", [])} if isinstance(payload, dict) else set()
            check("a declined proposal writes nothing", "aaa-chat-declined" not in library, declined[:300])
            check(
                "declining is reported plainly, not as a failure",
                "did not save" in declined.lower() and "denied" not in declined.lower() and "error" not in declined.lower(),
                declined[:300],
            )
            bridge.delete("/api/skills/aaa-chat-save")

            # Deleting it removes it everywhere too, and leaves the real config
            # directory as it was found: this suite writes into the user's own
            # skills folder, so it must clean up after itself.
            status, _payload = bridge.delete(f"/api/skills/{TRIGGER}")
            check("the skill can be deleted", status == 200, str(status))
            read = _tool_output(bridge, chat_id, "skill_read", {"skill_id": TRIGGER})
            check("a deleted skill is no longer readable", BODY_MARKER not in read, read[:300])
    except RuntimeError as error:
        return skip(str(error))
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
