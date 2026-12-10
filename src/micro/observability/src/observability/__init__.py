from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timezone
import re

_SECRET = re.compile(r"(?i)(api[_-]?key|token|secret|password)\s*[:=]\s*[^\s,;]+")

def redact(text: str) -> str:
    return _SECRET.sub(lambda match: match.group(1) + "=[REDACTED]", text)

@dataclass(frozen=True)
class ObservationRecord:
    category: str
    message: str
    occurred_at: datetime
    @classmethod
    def create(cls, category: str, message: str) -> "ObservationRecord":
        return cls(category=category, message=redact(message), occurred_at=datetime.now(timezone.utc))
