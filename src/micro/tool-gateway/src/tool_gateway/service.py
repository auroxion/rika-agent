"""Host tool backend behind explicit consent and a static allowlist.

The gateway is the only sanctioned path for agent tools to touch the *host*
(direct-host access mode). Every request is evaluated in three stages:
static policy (paths/exe allowlist/denied names), consent (session-level and
per-action), and only then execution with argv vectors (never a shell) and
bounded output. Denials are typed and auditable; nothing silent happens here.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .models import GatewayDecision, HostToolPolicy, ToolRequest

_ACTIONS = frozenset({"read_file", "write_file", "list_dir", "run_command"})


class HostGatewayError(RuntimeError):
    """Raised when a host tool request cannot be executed as requested."""


class HostToolGateway:
    """Evaluate and execute host tool requests under a fixed policy."""

    def __init__(self, policy: HostToolPolicy | None = None) -> None:
        self.policy = policy or HostToolPolicy()

    # -- decision path -------------------------------------------------------

    def evaluate(self, request: ToolRequest) -> GatewayDecision:
        """Return the decision for one request without executing it."""
        if request.action not in _ACTIONS:
            return GatewayDecision.DENY
        policy = self.policy
        if request.action == "run_command" and not policy.allowed_commands:
            return GatewayDecision.DENY
        if request.action in {"read_file", "write_file", "list_dir"} and not policy.allowed_paths:
            return GatewayDecision.DENY
        error = self._static_violation(request)
        if error is not None:
            return GatewayDecision.DENY
        if policy.require_session_consent and not request.session_consent:
            return GatewayDecision.REQUIRE_CONSENT
        if policy.require_per_action_consent and not request.action_consent:
            return GatewayDecision.REQUIRE_CONSENT
        return GatewayDecision.ALLOW

    def explain_denial(self, request: ToolRequest) -> str:
        """Return a bounded, user-facing reason for a deny decision."""
        if request.action not in _ACTIONS:
            return f"unknown host action {request.action!r}"
        violation = self._static_violation(request)
        if violation is not None:
            return violation
        if self.policy.require_session_consent and not request.session_consent:
            return "host access is not enabled for this chat session"
        if self.policy.require_per_action_consent and not request.action_consent:
            return "this specific host action was not approved"
        return "request denied by host policy"

    # -- execution path ------------------------------------------------------

    def execute(self, request: ToolRequest) -> dict[str, Any]:
        """Execute an allowed request and return a bounded JSON-safe result."""
        decision = self.evaluate(request)
        if decision is GatewayDecision.DENY:
            raise HostGatewayError(self.explain_denial(request))
        if decision is GatewayDecision.REQUIRE_CONSENT:
            raise HostGatewayError(self.explain_denial(request))
        if request.action == "read_file":
            return self._read_file(request.arguments)
        if request.action == "write_file":
            return self._write_file(request.arguments)
        if request.action == "list_dir":
            return self._list_dir(request.arguments)
        if request.action == "run_command":
            return self._run_command(request.arguments)
        raise HostGatewayError("unknown host action")  # pragma: no cover - evaluate() gates this

    # -- static policy -------------------------------------------------------

    def _static_violation(self, request: ToolRequest) -> str | None:
        policy = self.policy
        args = request.arguments
        if request.action in {"read_file", "write_file", "list_dir"}:
            path = args.get("path")
            if not isinstance(path, str) or not path:
                return "a non-empty path is required"
            try:
                resolved = Path(path).expanduser().resolve(strict=False)
            except OSError:
                return "path could not be resolved"
            if not self._path_allowed(resolved):
                return f"path is outside the host allowlist: {path}"
            return None
        if request.action == "run_command":
            if not policy.allow_shell:
                return "host shell commands are disabled by policy"
            argv = args.get("argv")
            if not isinstance(argv, list) or not argv or not all(isinstance(item, str) and item for item in argv):
                return "argv must be a non-empty list of strings"
            exe = argv[0]
            if not self._command_allowed(exe):
                return f"executable is not on the host allowlist: {exe}"
            denied = set(policy.denied_command_names)
            for part in argv:
                if Path(part).name in denied and Path(part).name == part:
                    return f"command uses a denied program: {part}"
            cwd_error = self._cwd_violation(args)
            if cwd_error is not None:
                return cwd_error
            return None
        return None

    def _cwd_violation(self, args: Mapping[str, Any]) -> str | None:
        """Confine a command's working directory to the same allowlist as paths.

        Relative argv entries resolve against ``cwd``, so an unconfined ``cwd``
        would let an allowlisted executable read or write anywhere reachable by
        the user. Absent ``cwd`` keeps the gateway's own directory, which is
        already outside the model's control.
        """
        cwd = args.get("cwd")
        if cwd is None:
            return None
        if not isinstance(cwd, str) or not cwd:
            return "cwd must be a non-empty string when provided"
        try:
            resolved = Path(cwd).expanduser().resolve(strict=False)
        except OSError:
            return "cwd could not be resolved"
        if not self._path_allowed(resolved):
            return f"cwd is outside the host allowlist: {cwd}"
        return None

    def _path_allowed(self, resolved: Path) -> bool:
        for root_text in self.policy.allowed_paths:
            root = Path(root_text).expanduser().resolve(strict=False)
            if resolved == root or root in resolved.parents:
                return True
        return False

    def _command_allowed(self, exe: str) -> bool:
        """Allow an executable only through a match that cannot be borrowed.

        A bare allowlist entry (``git``) permits the bare argument, or a
        path-qualified argument that points at the very executable ``PATH``
        resolves that name to. An absolute allowlist entry permits only that
        exact executable. Matching on basename alone would let a caller plant a
        look-alike binary and run it under an allowlist it never satisfied.
        """
        if not exe:
            return False
        qualified = _is_path_qualified(exe)
        for allowed in self.policy.allowed_commands:
            if not allowed:
                continue
            if _is_path_qualified(allowed):
                if qualified and _same_executable(exe, allowed):
                    return True
                continue
            if not qualified:
                if exe == allowed:
                    return True
                continue
            resolved = shutil.which(allowed)
            if resolved is not None and _same_executable(exe, resolved):
                return True
        return False

    # -- bounded executors ---------------------------------------------------

    def _read_file(self, args: Mapping[str, Any]) -> dict[str, Any]:
        path = Path(str(args["path"])).expanduser().resolve(strict=False)
        limit = max(0, int(self.policy.max_output_bytes))
        try:
            # Read one byte past the budget so truncation is detected without
            # ever holding more than the budget plus one byte in memory.
            with path.open("rb") as handle:
                data = handle.read(limit + 1)
        except OSError as error:
            raise HostGatewayError(f"host read failed: {error.strerror or error}") from error
        truncated = len(data) > limit
        if truncated:
            data = data[:limit]
        return {
            "path": str(path),
            "bytes_read": len(data),
            "truncated": truncated,
            "content": data.decode("utf-8", errors="replace"),
        }

    def _write_file(self, args: Mapping[str, Any]) -> dict[str, Any]:
        content = args.get("content")
        if not isinstance(content, str):
            raise HostGatewayError("write_file content must be text")
        encoded = content.encode("utf-8")
        if len(encoded) > self.policy.max_write_bytes:
            raise HostGatewayError("host write exceeds the policy byte limit")
        path = Path(str(args["path"])).expanduser().resolve(strict=False)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            # A fresh 0600 file per write (mkstemp creates with O_EXCL) keeps
            # two concurrent writers from clobbering each other, and refuses to
            # follow a staged name planted as a symlink to somewhere outside
            # the allowlist.
            descriptor, staged = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".aira-tmp", dir=str(path.parent))
        except OSError as error:
            raise HostGatewayError(f"host write failed: {error.strerror or error}") from error
        temporary = Path(staged)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        except OSError as error:
            raise HostGatewayError(f"host write failed: {error.strerror or error}") from error
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:  # pragma: no cover - best-effort cleanup only
                pass
        return {"path": str(path), "bytes_written": len(encoded)}

    def _list_dir(self, args: Mapping[str, Any]) -> dict[str, Any]:
        path = Path(str(args["path"])).expanduser().resolve(strict=False)
        if not path.is_dir():
            raise HostGatewayError("host list_dir requires a directory")
        entries: list[dict[str, Any]] = []
        budget = self.policy.max_output_bytes
        used = 0
        for child in sorted(path.iterdir()):
            name = child.name
            used += len(name) + 24
            if used > budget:
                break
            try:
                is_directory = child.is_dir()
                size_bytes = child.stat().st_size if child.is_file() else 0
            except OSError:
                # A dangling symlink or an entry removed mid-listing still
                # deserves a row rather than failing the whole listing.
                is_directory, size_bytes = False, 0
            entries.append({"name": name, "is_directory": is_directory, "size_bytes": size_bytes})
        return {"path": str(path), "entries": entries, "count": len(entries)}

    def _run_command(self, args: Mapping[str, Any]) -> dict[str, Any]:
        argv = [str(item) for item in args.get("argv", [])]
        policy = self.policy
        try:
            completed = subprocess.run(  # argv vector, allowlisted exe, no shell
                argv,
                capture_output=True,
                timeout=policy.timeout_seconds,
                check=False,
                shell=False,
                cwd=str(args.get("cwd")) if isinstance(args.get("cwd"), str) else None,
            )
        except subprocess.TimeoutExpired:
            return {
                "exit_code": None,
                "timed_out": True,
                "stdout": "",
                "stderr": f"exceeded {policy.timeout_seconds:g}s",
            }
        except OSError as error:
            raise HostGatewayError(f"host command failed to start: {error.strerror or error}") from error
        # Bound bytes, not characters: the policy field is ``max_output_bytes``
        # and a full decode of unbounded output would already defeat it.
        stdout = completed.stdout[: policy.max_output_bytes].decode("utf-8", errors="replace")
        stderr = completed.stderr[: policy.max_output_bytes].decode("utf-8", errors="replace")
        return {
            "exit_code": completed.returncode,
            "timed_out": False,
            "stdout": stdout,
            "stderr": stderr,
            "argv_preview": shlex.join(argv)[:200],
        }


def _is_path_qualified(executable: str) -> bool:
    """Return whether an executable argument names a location, not a PATH lookup."""
    if os.sep and os.sep in executable:
        return True
    altsep = os.altsep
    return bool(altsep) and altsep in executable


def _same_executable(candidate: str, reference: str) -> bool:
    """Return whether two executable paths resolve to the same file.

    Symlinked installs (``/usr/bin/git`` pointing into ``git-core``) must keep
    working, so both sides are resolved before comparing. A path that cannot be
    resolved never counts as a match — this fails closed.
    """
    try:
        return Path(candidate).expanduser().resolve(strict=False) == Path(reference).expanduser().resolve(strict=False)
    except (OSError, RuntimeError):
        return False
