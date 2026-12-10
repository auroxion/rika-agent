from __future__ import annotations
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

@dataclass(frozen=True)
class FileSnapshot:
    relative_path: str
    digest: str
    size: int

class Workspace:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()
    def resolve(self, relative_path: str) -> Path:
        candidate = (self.root / relative_path).resolve()
        if candidate != self.root and self.root not in candidate.parents:
            raise ValueError("workspace path escapes root")
        return candidate
    def snapshot(self, relative_path: str) -> FileSnapshot:
        path = self.resolve(relative_path)
        data = path.read_bytes()
        return FileSnapshot(relative_path=str(path.relative_to(self.root)), digest=sha256(data).hexdigest(), size=len(data))
