"""Policy-gated Linux MachineBox session adapter."""

from __future__ import annotations

import base64
import platform
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from resilience_kit import AiraError, ErrorCode, redact

from .models import ActionDecision, ComputerAction, ComputerActionKind, ComputerCheckpoint, ComputerObservation


class MachineBackend(Protocol):
    def execute(self, argv: tuple[str, ...]) -> Mapping[str, Any]: ...
    def pause(self) -> None: ...
    def resume(self) -> None: ...
    def shutdown(self) -> None: ...
    def snapshot(self, name: str) -> None: ...
    def restore(self, name: str) -> None: ...
    def capture_display(self) -> bytes: ...


ComputerPolicy = Callable[[ComputerAction], ActionDecision]
ObservationSink = Callable[[ComputerObservation], None]


def approval_policy(action: ComputerAction) -> ActionDecision:
    return ActionDecision.REQUIRE_APPROVAL


class ComputerSession:
    """One Linux MachineBox-backed session with explicit action approval."""

    def __init__(
        self,
        session_id: str,
        backend: MachineBackend,
        policy: ComputerPolicy = approval_policy,
        observation_sink: ObservationSink | None = None,
    ) -> None:
        if platform.system() != "Linux":
            raise AiraError(ErrorCode.POLICY_DENIED, "Aira Computer is supported only on Linux.", "computer", False)
        self.session_id = session_id
        self._backend = backend
        self._policy = policy
        self._observation_sink = observation_sink

    def request(self, action: ComputerAction, *, approved: bool = False) -> ComputerObservation | ComputerCheckpoint:
        decision = self._policy(action)
        if decision is ActionDecision.DENY or (decision is ActionDecision.REQUIRE_APPROVAL and not approved):
            raise AiraError(ErrorCode.POLICY_DENIED, "Computer action requires approval or is denied by policy.", "computer", False)
        try:
            if action.kind is ComputerActionKind.OBSERVE_DISPLAY:
                png_bytes = self._backend.capture_display()
                if not isinstance(png_bytes, bytes) or not png_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise AiraError(ErrorCode.INTERNAL, "Computer backend returned an invalid display frame.", "computer", False)
                observation = ComputerObservation(
                    self.session_id,
                    "display_frame",
                    {"action_id": action.action_id, "png_base64": base64.b64encode(png_bytes).decode("ascii")},
                )
                self._emit(observation)
                return observation
            if action.kind is ComputerActionKind.EXECUTE:
                argv = action.arguments.get("argv")
                if not isinstance(argv, (list, tuple)) or not argv or not all(isinstance(item, str) and item for item in argv):
                    raise AiraError(ErrorCode.VALIDATION, "Computer execute action requires a non-empty argv array.", "computer", False)
                result = redact(dict(self._backend.execute(tuple(argv))))
                observation = ComputerObservation(self.session_id, "command_result", {"action_id": action.action_id, "result": result})
                self._emit(observation)
                return observation
            if action.kind is ComputerActionKind.PAUSE:
                self._backend.pause()
            elif action.kind is ComputerActionKind.RESUME:
                self._backend.resume()
            elif action.kind is ComputerActionKind.SHUTDOWN:
                self._backend.shutdown()
            elif action.kind is ComputerActionKind.SNAPSHOT:
                name = self._checkpoint_name(action)
                self._backend.snapshot(name)
                checkpoint = ComputerCheckpoint(self.session_id, name, True)
                self._emit(ComputerObservation(self.session_id, "checkpoint", {"name": name, "created": True}))
                return checkpoint
            elif action.kind is ComputerActionKind.RESTORE:
                name = self._checkpoint_name(action)
                self._backend.restore(name)
                checkpoint = ComputerCheckpoint(self.session_id, name, False)
                self._emit(ComputerObservation(self.session_id, "checkpoint", {"name": name, "created": False}))
                return checkpoint
            else:
                raise AiraError(ErrorCode.VALIDATION, "Unsupported computer action.", "computer", False)
        except AiraError:
            raise
        except Exception as exc:
            raise AiraError(ErrorCode.INTERNAL, "Computer backend action failed.", "computer", False) from exc
        observation = ComputerObservation(self.session_id, "control", {"action_id": action.action_id, "kind": action.kind.value})
        self._emit(observation)
        return observation

    def _emit(self, observation: ComputerObservation) -> None:
        if self._observation_sink is not None:
            self._observation_sink(observation)

    @staticmethod
    def _checkpoint_name(action: ComputerAction) -> str:
        name = action.arguments.get("name")
        if not isinstance(name, str) or not name or len(name) > 64:
            raise AiraError(ErrorCode.VALIDATION, "Computer checkpoint requires a safe non-empty name.", "computer", False)
        return name
