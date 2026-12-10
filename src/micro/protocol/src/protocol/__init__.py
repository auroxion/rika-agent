from __future__ import annotations
from datetime import datetime, timezone
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "0.1"

class EventEnvelope(BaseModel):
    """Versioned, strict transport envelope shared by Python and desktop clients."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal["0.1"] = SCHEMA_VERSION
    event_id: str = Field(min_length=1, max_length=128)
    event_type: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,127}$")
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    correlation_id: str | None = Field(default=None, max_length=128)
    payload: dict[str, Any] = Field(default_factory=dict)
