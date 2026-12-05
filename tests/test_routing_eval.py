"""Routing eval: 100 labelled messages. The classifier's LLM tier is stubbed to
answer SIMPLE, so this measures the rules alone (the worst case for 'worker'
recall, since the LLM only ever adds COMPLEX calls on ambiguous messages)."""
import json
from pathlib import Path

from src.config import Config
from src.front.router import route_message
from src.core.complexity import classify_complexity


class _StubPool:
    async def request_with_key(self, *a, **k):
        return {"output": "SIMPLE"}


async def _is_complex(text):
    return await classify_complexity(text, Config.get(), _StubPool(), 1)


async def test_routing_accuracy():
    rows = json.loads((Path(__file__).parent / "data" / "routing_eval.json").read_text())
    assert len(rows) == 100
    wrong = []
    for r in rows:
        route = await route_message(r["text"], _is_complex)
        kind = "worker" if route.kind == "worker" else "direct"
        if kind != r["label"]:
            wrong.append((r["label"], r["text"]))
    acc = 1 - len(wrong) / len(rows)
    print("\nroutine misses:", *wrong, sep="\n  ")
    assert acc >= 0.90, f"routing accuracy {acc:.0%}"
