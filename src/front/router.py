"""Routing policy: does a message get a direct reply or a worker?

Control phrases ("stop", "status") are handled by the front agent itself so
they work even while a worker is busy. Everything else uses the existing
complexity classifier.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Awaitable, Callable

DIRECT, WORKER, STATUS, STOP = "direct", "worker", "status", "stop"

_STATUS_RE = re.compile(
    r"^(status|how('?s| is) it going|what('?s| is) (running|happening)|any (news|update)s?|progress)[\s?!.]*$", re.I)
_STOP_RE = re.compile(r"^(stop|cancel|abort|never ?mind|stop it)[\s!.]*$", re.I)


@dataclass
class Route:
    kind: str
    reason: str


Classifier = Callable[[str], Awaitable[bool]]


async def route_message(text: str, is_complex: Classifier) -> Route:
    t = text.strip()
    if _STOP_RE.match(t):
        return Route(STOP, "control phrase")
    if _STATUS_RE.match(t):
        return Route(STATUS, "control phrase")
    if await is_complex(t):
        return Route(WORKER, "needs tools or multi-step work")
    return Route(DIRECT, "plain chat")
