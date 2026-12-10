from __future__ import annotations
from typing import Any
from protocol import EventEnvelope

class ContractViolation(AssertionError):
    pass

def assert_event_conforms(value: Any) -> EventEnvelope:
    try:
        return EventEnvelope.model_validate(value)
    except Exception as exc:
        raise ContractViolation(str(exc)) from exc

def assert_version(event: EventEnvelope, expected: str = "0.1") -> None:
    if event.schema_version != expected:
        raise ContractViolation(f"expected schema {expected}, received {event.schema_version}")
