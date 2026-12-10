from __future__ import annotations
from dataclasses import dataclass
import sys

@dataclass(frozen=True)
class MachineHandle:
    machine_id: str
    platform: str = "linux"

class LinuxMachineAdapter:
    def available(self) -> bool:
        return sys.platform.startswith("linux")
    def attach(self, machine_id: str) -> MachineHandle:
        if not self.available():
            raise RuntimeError("Aira-Computer is available only on Linux")
        if not machine_id:
            raise ValueError("machine identifier is required")
        return MachineHandle(machine_id=machine_id)
