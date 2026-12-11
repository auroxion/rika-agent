#!/usr/bin/env python3
"""A chat you just created has to be readable by its id.

The desktop page opened a chat by listing conversations and looking for the id in
the answer. That list is a sidebar view and leaves drafts out on purpose, so the
chat created a second earlier was not in it, the page decided the chat had been
deleted, and the first message of every new chat was never sent. The chat was on
disk the whole time.

So this creates a conversation through the route the page uses, then asks for that
one conversation, and checks both halves of the contract: the draft is readable by
id, and the sidebar list still does not show it until something is written in it.

    python3 src/bridge/tests/live_draft_conversation.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bridge_process import Checks, boot  # noqa: E402


def main() -> int:
    check = Checks()
    try:
        with boot(prefix="aira-live-draft-") as bridge:
            status, created = bridge.post("/api/conversations", {"title": "New chat"})
            check("the page can create a conversation", status == 200, f"{status} {created}"[:300])
            chat_id = ""
            if isinstance(created, dict) and isinstance(created.get("conversation"), dict):
                chat_id = str(created["conversation"].get("id") or "")
            check("the created conversation has an id", bool(chat_id), str(created)[:300])
            if not chat_id:
                return check.finish()

            status, one = bridge.get(f"/api/conversations/{chat_id}")
            check(
                "the new conversation can be read by its id before anything is written in it",
                status == 200 and isinstance(one, dict) and one.get("conversation", {}).get("id") == chat_id,
                f"{status} {one}"[:300],
            )

            status, listing = bridge.get("/api/conversations")
            listed = [item.get("id") for item in listing.get("conversations", [])] if isinstance(listing, dict) else []
            check(
                "the sidebar list still leaves the empty draft out",
                status == 200 and chat_id not in listed,
                f"{status} {listed}"[:300],
            )

            status, missing = bridge.get("/api/conversations/chat-00000000000000000000000000000000")
            check("an id that is not a conversation is a 404", status == 404, f"{status} {missing}"[:300])

            status, malformed = bridge.get("/api/conversations/not%20a%20key")
            check("an id that is not an id is a 400", status == 400, f"{status} {malformed}"[:300])
    except RuntimeError as error:
        return 77 if "skip" in str(error).lower() else 1
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
