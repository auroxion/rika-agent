from __future__ import annotations
from enum import StrEnum
from pydantic import BaseModel, ConfigDict, Field, field_validator

class TrustTier(StrEnum):
    CORE = "core"
    VERIFIED = "verified"
    COMMUNITY = "community"

class ModuleManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    module_id: str = Field(pattern=r"^[a-z][a-z0-9-]{1,63}$")
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    trust_tier: TrustTier
    capabilities: tuple[str, ...] = ()
    entrypoint: str = Field(min_length=1, max_length=256)
    @field_validator("capabilities")
    @classmethod
    def capabilities_are_unique(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(value) != len(set(value)):
            raise ValueError("capabilities must be unique")
        if any(not item or item.strip() != item for item in value):
            raise ValueError("capabilities must be non-empty normalized values")
        return value
