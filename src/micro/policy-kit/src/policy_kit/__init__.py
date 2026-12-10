from __future__ import annotations
from dataclasses import dataclass
from enum import StrEnum

class CapabilityDecision(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    ESCALATE = "escalate"

@dataclass(frozen=True)
class CapabilityRequest:
    capability: str
    module_id: str
    user_approved: bool = False

@dataclass(frozen=True)
class PolicyResult:
    decision: CapabilityDecision
    reason: str

def evaluate(request: CapabilityRequest, *, granted: set[str] | frozenset[str] = frozenset(), denied: set[str] | frozenset[str] = frozenset()) -> PolicyResult:
    if request.capability in denied:
        return PolicyResult(CapabilityDecision.DENY, "capability is explicitly denied")
    if request.user_approved or request.capability in granted:
        return PolicyResult(CapabilityDecision.ALLOW, "capability is granted")
    return PolicyResult(CapabilityDecision.ESCALATE, "user approval is required")
