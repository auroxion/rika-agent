"""Frontend-only demo backend for the native GTK app (``aira --demo``).

Demo mode never starts the FastAPI bridge. This module is a drop-in replacement
for :class:`aira_gtk.bridge_client.BridgeClient` whose entire state — chats,
messages, settings, customization, providers, panels, memory, machine previews —
lives in Python dictionaries. Nothing is written to disk, no provider or VM is
contacted, and sending a message plays a scripted agent run (thinking, computer
use, command execution, citations, blocks) so every surface of the interface can
be exercised without credentials.

``DemoBridge`` also records the frames and requests it receives, which makes it
the test double the real-runtime harness drives for interaction assertions.
"""
from __future__ import annotations

import os
import re
import urllib.parse
import uuid
from collections.abc import Callable, Iterable
from typing import Any

import gi

gi.require_version("GLib", "2.0")
from gi.repository import GLib

Json = dict[str, Any]
Success = Callable[[Any], None]
Failure = Callable[[str], None]
FrameHandler = Callable[[Json], None]

ENV_VAR = "AIRA_DEMO"
_STEP_MS = 220

# A 1x1 transparent PNG so machine-preview frames render without an encoder.
_TINY_PNG_BASE64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

# Demo entry points, exposed exactly like the built-in slash commands.
DEMO_SLASH_COMMANDS: tuple[tuple[str, str], ...] = (
    ("/demo", "Play the full scripted agent run (thinking, tools, citations)."),
    ("/demo computer", "Play a computer-use run: machine approval, screen actions, terminal."),
    ("/demo command", "Play a command-run scenario with real terminal output."),
    ("/demo blocks", "Ask the block-protocol widgets (question, form, confirm, choice); answer them from the composer."),
    ("/demo plan", "Publish a plan, checklist, approval request and workspace diff."),
    ("/demo fail", "Fail once with a retryable provider error, then answer."),
)


def demo_requested() -> bool:
    """True when the launcher or the caller asked for frontend-only demo mode."""
    return os.environ.get(ENV_VAR, "").strip().casefold() in {"1", "true", "yes", "on"}


def _now(offset_minutes: int = 0) -> str:
    import datetime

    stamp = datetime.datetime.now(datetime.UTC) - datetime.timedelta(minutes=offset_minutes)
    return stamp.replace(microsecond=0).isoformat()


def _definition(key: str, default: Any, description: str, section: str, kind: str | None = None) -> Json:
    return {
        "key": key,
        "type": kind or ("bool" if isinstance(default, bool) else "int" if isinstance(default, int) else "string"),
        "default": default,
        "description": description,
        "section": section,
    }


class DemoBridge:
    """In-memory stand-in for the local bridge; the whole app state is here."""

    def __init__(self) -> None:
        self.chat_id = ""
        self.frames: list[Json] = []
        self.requests: list[tuple[str, str, Json | None]] = []
        self.closed = False
        self._frame_handler: FrameHandler | None = None
        self._error_handler: Failure | None = None
        self._connected_handler: Callable[[], None] | None = None
        self._pending: list[tuple[int, Json]] = []
        self._timeline_cursor = 0
        self._script_sequence = 0
        # Blocks the scripted run is still waiting on, and every answer already
        # given. Both live in RAM, exactly like the rest of demo state.
        self.open_block_ids: list[str] = []
        self.block_answers: list[Json] = []
        self.answered_block_ids: set[str] = set()
        self._settings_store: dict[str, Any] = {
            "appearance.theme": "system",
            "appearance.chat_density": "comfortable",
            "general.setup_complete": True,
            "computer.vm_memory_mb": 2048,
            "computer.vm_cpu_cores": 2,
            "computer.vm_kvm_mode": "auto",
            "notifications.enabled": True,
            "notifications.completion": True,
            "notifications.failure": True,
            "notifications.approval": True,
            "resilience.max_preoutput_retries": 3,
            "resilience.rate_limit_max_wait_seconds": 900,
            "resilience.offline_retry_ceiling_seconds": 60,
            "security.unlocked_background_consent_minutes": 15,
            "artifacts.max_file_bytes": 25 * 1024 * 1024,
            "general.suggest_slash_commands": True,
            "workspace.stage_writes": True,
            "provider.default_temperature": 0.2,
        }
        self._customization: Json = {
            "display_name": "Demo User",
            "avatar_path": None,
            "interests": ["local-first software", "GTK", "agentic work"],
            "base_image_path": None,
        }
        demo_chat = "chat-demo-0001"
        self._conversations: list[Json] = [
            {"id": demo_chat, "title": "Demo: agent run", "updated_at": _now(0), "pinned_model_id": "openai/gpt-oss-120b"},
            {"id": "chat-demo-0002", "title": "Refactor the CSV importer", "updated_at": _now(35), "pinned_model_id": None},
            {"id": "chat-demo-0003", "title": "Why is the release gate flaky?", "updated_at": _now(180), "pinned_model_id": None},
            {"id": "chat-demo-0004", "title": "Draft the migration checklist", "updated_at": _now(1500), "pinned_model_id": None},
            {"id": "chat-demo-0005", "title": "Screenshot tour of the panels", "updated_at": _now(2900), "pinned_model_id": None},
        ]
        self._messages: dict[str, list[Json]] = {
            demo_chat: [
                {
                    "id": "message-demo-seed-1",
                    "role": "user",
                    "content": "Show me what Aira can do in demo mode.",
                    "created_at": _now(4),
                },
                {
                    "id": "message-demo-seed-2",
                    "role": "assistant",
                    "content": "Demo mode runs the whole interface on in-memory state. Ask anything, or try /demo computer.",
                    "created_at": _now(3),
                },
            ]
        }
        self._state: dict[str, Json] = {
            demo_chat: {
                "chat_id": demo_chat,
                "goal": "Exercise every native surface without touching disk",
                "goal_status": "active",
                "todos": [
                    {"id": "todo-1", "title": "Seed in-memory demo state", "status": "completed"},
                    {"id": "todo-2", "title": "Stream a scripted agent run", "status": "in_progress"},
                    {"id": "todo-3", "title": "Publish plan, diff and citations", "status": "pending"},
                ],
                "plan": {
                    "markdown": (
                        "## Demo plan\n\n1. Seed conversations and settings in memory.\n"
                        "2. Stream thinking, tool and terminal evidence.\n3. Show the block protocol."
                    ),
                    "state": "awaiting_review",
                    "goal": "Exercise every native surface without touching disk",
                },
                "tool_policy": {"shell": "ask", "filesystem": "allow", "computer": "ask", "network": "deny"},
            }
        }
        self._memory_tree: Json = {
            "id": "memory-root",
            "name": "Aira memory",
            "path": "memory/",
            "children": [
                {
                    "id": "memory-node-1",
                    "name": "Demo preferences",
                    "path": "memory/preferences/demo.md",
                    "kind": "note",
                    "approved": True,
                    "excerpt": "Demo mode keeps state in RAM.",
                    "updated_at": _now(120),
                },
                {
                    "id": "memory-node-2",
                    "name": "Pending capture",
                    "path": "memory/inbox/pending.md",
                    "kind": "note",
                    "approved": False,
                    "excerpt": "Awaiting approval before it becomes durable context.",
                    "updated_at": _now(30),
                },
            ],
        }
        self._focused_panels: dict[str, Json] = {}

    # -- transport ---------------------------------------------------------
    def connect(
        self,
        chat_id: str,
        frame_handler: FrameHandler,
        error_handler: Failure,
        connected_handler: Callable[[], None] | None = None,
    ) -> None:
        """Adopt the window's chat and replay the seeded projection for it."""
        self.chat_id = chat_id
        self._seed_chat(chat_id)
        self._frame_handler = frame_handler
        self._error_handler = error_handler
        self._connected_handler = connected_handler
        if connected_handler is not None:
            GLib.idle_add(connected_handler)
        GLib.idle_add(self._emit_seeded_projection)

    def send(self, frame: Json) -> bool:
        """Record a frame from the UI and answer the ones that expect a reply."""
        self.frames.append(dict(frame))
        frame_type = str(frame.get("type") or "")
        if frame_type == "new_chat":
            self._seed_chat(self.chat_id)
            GLib.idle_add(self._emit_seeded_projection)
        elif frame_type == "message":
            text = str(frame.get("text") or "")
            self._record_user_message(text)
            self._schedule(self._scenario_for(text))
        elif frame_type == "timeline_projection":
            GLib.idle_add(self._emit_seeded_projection)
        elif frame_type == "block_answer":
            self._record_block_answer(frame)
        elif frame_type == "retry_message":
            GLib.idle_add(self._emit, {"type": "message_started", "chat_id": self.chat_id, "user_message_id": f"message-{uuid.uuid4().hex[:8]}"})
            self._schedule(self._scenario_default("retry"))
        elif frame_type == "machine_request":
            GLib.idle_add(
                self._emit,
                {
                    "type": "machine_start_requested",
                    "chat_id": self.chat_id,
                    "request_id": "demo-request-1",
                    "approval_nonce": "demo-nonce-1",
                },
            )
        elif frame_type == "machine_approve":
            self._schedule(self._scenario_terminal())
        elif frame_type == "terminal_bytes":
            GLib.idle_add(self._emit, {"type": "terminal_bytes", "data": f"$ {frame.get('data', '')}\n", "chat_id": self.chat_id})
        return True

    def close(self) -> None:
        self.closed = True
        self._frame_handler = None

    # -- request surface (mirrors BridgeClient) -----------------------------
    def call_async(self, method: str, path: str, payload: Json | None, success: Success, failure: Failure) -> None:
        self.requests.append((method.upper(), path, payload))
        GLib.idle_add(deliver, success, self._resolve(method.upper(), path, payload))

    def health_async(self, success: Success, failure: Failure) -> None:
        self.call_async("GET", "/health", None, success, failure)

    def get_async(self, path: str, success: Success, failure: Failure) -> None:
        self.call_async("GET", path, None, success, failure)

    def post_async(self, path: str, payload: Json, success: Success, failure: Failure) -> None:
        self.call_async("POST", path, payload, success, failure)

    def put_async(self, path: str, payload: Json, success: Success, failure: Failure) -> None:
        self.call_async("PUT", path, payload, success, failure)

    def delete_async(self, path: str, success: Success, failure: Failure) -> None:
        self.call_async("DELETE", path, None, success, failure)

    # -- harness helpers ----------------------------------------------------
    def play_pending(self) -> int:
        """Emit every queued frame immediately; the real-runtime harness uses this."""
        played = 0
        while self._pending:
            _delay, frame = self._pending.pop(0)
            self._emit(frame)
            played += 1
        return played

    def frames_of_type(self, frame_type: str) -> list[Json]:
        return [frame for frame in self.frames if frame.get("type") == frame_type]

    def scripted_frames(self) -> list[Json]:
        return [frame for _delay, frame in self._pending]

    # -- routing ------------------------------------------------------------
    def _resolve(self, method: str, path: str, payload: Json | None) -> Any:
        route, _, query = path.partition("?")
        params = {key: values[0] for key, values in urllib.parse.parse_qs(query).items()}
        segments = [segment for segment in route.split("/") if segment]

        if route == "/health":
            return {"status": "ok", "demo": True, "version": "demo"}
        if route == "/onboarding":
            return {
                "complete": True,
                "locked": False,
                "provider_profile_count": len(self._profiles()),
                "settings": self._settings_items(),
            }
        if route == "/settings":
            if method == "PUT" and isinstance(payload, dict):
                values = payload.get("values")
                if isinstance(values, dict):
                    self._settings_store.update(values)
            return {"definitions": self._settings_definitions(), "settings": self._settings_items()}
        if route == "/customization":
            if method == "PUT" and isinstance(payload, dict):
                self._customization.update({key: payload.get(key) for key in ("display_name", "avatar_path", "interests", "base_image_path")})
            return dict(self._customization)
        if route == "/security/status":
            return {"encrypted": False, "locked": False}
        if route.startswith("/security/"):
            return {"ok": True}
        if route == "/keyring/store":
            return {"stored": True, "reference": str((payload or {}).get("reference") or "env://DEMO")}
        if route == "/providers":
            if method == "POST" and isinstance(payload, dict):
                return {"provider_id": str(payload.get("provider_id") or "demo-provider")}
            return {"catalog": self._catalog(), "profiles": self._profiles()}
        if re.match(r"^/providers/[^/]+/remote-models$", route):
            return {"models": ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "llama-3.3-70b-versatile"]}
        if re.match(r"^/providers/[^/]+/model-operations$", route):
            return {"ok": True}
        if re.match(r"^/providers/[^/]+$", route):
            return {"ok": True}
        if route == "/conversations":
            if method == "POST":
                created = {
                    "id": f"chat-demo-{uuid.uuid4().hex[:6]}",
                    "title": "New demo chat",
                    "updated_at": _now(0),
                    "pinned_model_id": None,
                }
                self._conversations.insert(0, created)
                return {"conversation": created}
            return {"conversations": [dict(item) for item in self._conversations]}
        if route == "/conversations/import":
            return {"conversation": dict(self._conversations[0])}
        conversation = re.match(r"^/conversations/(?P<chat>[^/]+)(?P<rest>/.*)?$", route)
        if conversation:
            chat = conversation.group("chat")
            rest = conversation.group("rest") or ""
            return self._conversation_route(method, chat, rest, params, payload)
        if route == "/skills" or re.match(r"^/skills/[^/]+$", route):
            chat = segments[1] if len(segments) > 1 else self.chat_id
            return {"skills": self._skills(chat)}
        if re.match(r"^/skills/[^/]+/activate$", route):
            if isinstance(payload, dict):
                self._activate_skill(str(payload.get("skill_id") or ""))
            return {"ok": True}
        if re.match(r"^/skills/[^/]+/[^/]+$", route):
            return {"ok": True}
        if route == "/machine/status" or re.match(r"^/machine/status/[^/]+$", route):
            return {"state": "stopped", "vm": None}
        if re.match(r"^/machine/preview/[^/]+$", route):
            return {"png_base64": _TINY_PNG_BASE64, "width": 1, "height": 1, "captured_at": _now(0)}
        if route == "/attachments" or re.match(r"^/attachments/[^/]+$", route):
            return {"attachments": self._attachments()}
        if re.match(r"^/artifacts/[^/]+$", route):
            return {"artifacts": self._artifacts()}
        if re.match(r"^/artifacts/[^/]+/[^/]+$", route):
            return {"data": "", "media_type": "text/markdown"}
        if route == "/agent-tools":
            return {"tools": self._tools()}
        if route == "/mcp/servers":
            if method == "POST" and isinstance(payload, dict):
                return {"server_id": str(payload.get("server_id") or "demo-server")}
            return {"servers": self._servers()}
        if re.match(r"^/mcp/servers/[^/]+$", route):
            return {"ok": True}
        if route == "/jobs":
            return {"background_work_enabled": True, "jobs": self._jobs()}
        if route == "/scheduled-tasks":
            if method == "POST" and isinstance(payload, dict):
                self._focused_panels["scheduled"] = payload
                return {"task_id": f"task-demo-{uuid.uuid4().hex[:6]}"}
            return {"tasks": self._tasks()}
        if re.match(r"^/scheduled-tasks/[^/]+$", route):
            return {"ok": True}
        if route == "/memory":
            if method == "POST" and isinstance(payload, dict):
                node = {
                    "id": f"memory-node-{uuid.uuid4().hex[:6]}",
                    "name": str(payload.get("path") or "demo note").rsplit("/", 1)[-1],
                    "path": str(payload.get("path") or "memory/demo.md"),
                    "kind": str(payload.get("kind") or "note"),
                    "approved": False,
                    "excerpt": str(payload.get("content") or "")[:160],
                    "updated_at": _now(0),
                }
                self._memory_tree["children"].append(node)
                return {"node": node}
            return {
                "tree": self._memory_tree,
                "results": None,
                "write_enabled": True,
                "excerpt_enabled": True,
                "query": params.get("q", ""),
            }
        if re.match(r"^/memory/[^/]+/(approve|restore|history)$", route):
            if route.endswith("/history"):
                return {"revisions": [{"revision": 1, "updated_at": _now(10), "summary": "Captured in demo mode"}]}
            return {"ok": True}
        if re.match(r"^/memory/[^/]+$", route):
            return {"ok": True}
        if re.match(r"^/recovery/", route):
            return {"ok": True, "demo": True}
        if route == "/usage":
            return {"providers": [], "demo": True}
        # Unknown routes stay harmless instead of failing a demo surface: every
        # container key the UI reads is present and empty.
        return {
            "ok": True,
            "demo": True,
            "state": None,
            "items": [],
            "attachments": [],
            "artifacts": [],
            "messages": [],
            "conversations": [],
            "skills": [],
            "servers": [],
            "tasks": [],
            "jobs": [],
            "approvals": [],
            "changes": [],
            "branches": [],
            "results": [],
            "events": [],
            "tools": [],
            "tree": [],
            "background_work_enabled": False,
            "write_enabled": True,
            "excerpt_enabled": True,
        }

    def _conversation_route(self, method: str, chat: str, rest: str, params: Json, payload: Json | None) -> Any:
        # Requests can arrive before the window connects, so seeding is lazy.
        self._seed_chat(chat)
        if rest in {"", "/"}:
            if method == "DELETE":
                self._conversations = [item for item in self._conversations if item["id"] != chat]
                return {"removed": chat}
            return {"conversation": next((dict(item) for item in self._conversations if item["id"] == chat), None)}
        if rest == "/messages":
            if method == "POST":
                return {"message_id": f"message-{uuid.uuid4().hex[:8]}"}
            return {"messages": [dict(item) for item in self._messages.get(chat, [])]}
        if rest == "/state":
            return self._state_for(chat)
        if rest == "/fork":
            return {"conversation": {"id": f"{chat}-fork", "title": "Forked demo chat", "updated_at": _now(0)}}
        if rest == "/duplicate":
            return {"conversation": {"id": f"{chat}-copy", "title": "Copy of demo chat", "updated_at": _now(0)}}
        if rest == "/export":
            return {"archive": {"chats": 1, "messages": len(self._messages.get(chat, []))}}
        if rest == "/approvals":
            return {"approvals": self._approvals()}
        if rest == "/provider-status":
            return {"status": "ready", "provider_id": "demo-groq", "model_id": "openai/gpt-oss-120b"}
        if rest == "/selected-model":
            return {"ok": True}
        if rest == "/workspace-changes":
            return {"changes": self._changes()}
        if rest.startswith("/workspace-changes/"):
            return {"ok": True}
        if rest == "/branches":
            return {"active_parent_message_id": "message-demo-seed-2", "branches": self._branches()}
        if rest.startswith("/branches/"):
            return {"ok": True}
        if rest == "/goal":
            state = self._state_for(chat)
            if method in {"POST", "PUT"} and isinstance(payload, dict):
                action = str(payload.get("action") or "")
                if action == "clear":
                    state["goal"] = None
                elif action == "pause":
                    state["goal_status"] = "paused"
                elif action == "resume":
                    state["goal_status"] = "active"
                else:
                    state["goal"] = str(payload.get("goal") or state.get("goal") or "")
                    state["goal_status"] = "active"
            return {"state": state}
        if rest == "/plan":
            state = self._state_for(chat)
            if method in {"POST", "PUT"} and isinstance(payload, dict):
                action = str(payload.get("action") or "")
                if action == "clear":
                    state["plan"] = None
                elif isinstance(payload.get("markdown"), str):
                    plan = dict(state.get("plan") or {})
                    plan.update({"markdown": payload["markdown"], "state": str(payload.get("state") or "draft")})
                    state["plan"] = plan
                elif action:
                    plan = dict(state.get("plan") or {})
                    plan["state"] = "approved" if action == "approve" else "draft"
                    state["plan"] = plan
                elif payload.get("state") in {"approved", "dismissed"} and isinstance(state.get("plan"), dict):
                    # The transcript plan card decides with the real bridge's
                    # PUT contract: {"state": "approved"|"dismissed"}.
                    plan = dict(state.get("plan") or {})
                    plan["state"] = str(payload["state"])
                    state["plan"] = plan
            return {"state": state}
        if rest == "/tool-policy":
            state = self._state_for(chat)
            if method in {"POST", "PUT"} and isinstance(payload, dict):
                policy = payload.get("tool_policy")
                if isinstance(policy, dict):
                    state["tool_policy"] = {str(key): str(value) for key, value in policy.items()}
            return {"state": state}
        return {"ok": True, "demo": True}

    # -- seeded demo data ---------------------------------------------------
    def _settings_items(self) -> list[Json]:
        return [{"key": key, "value": value} for key, value in sorted(self._settings_store.items())]

    def _settings_definitions(self) -> list[Json]:
        return [
            _definition("appearance.theme", "system", "Native appearance preference.", "appearance"),
            _definition("appearance.chat_density", "comfortable", "Chat transcript density.", "appearance"),
            _definition("general.setup_complete", True, "First-run setup finished.", "general"),
            _definition("general.suggest_slash_commands", True, "Offer slash commands while typing.", "general"),
            _definition("computer.vm_memory_mb", 2048, "Memory for the local work machine.", "computer"),
            _definition("computer.vm_cpu_cores", 2, "CPU cores for the local work machine.", "computer"),
            _definition("computer.vm_kvm_mode", "auto", "Hardware acceleration for the work machine.", "computer"),
            _definition("notifications.enabled", True, "Send native notifications for finished work.", "notifications"),
            _definition("notifications.completion", True, "Notify when work completes.", "notifications"),
            _definition("notifications.failure", True, "Notify when work needs attention.", "notifications"),
            _definition("notifications.approval", True, "Notify when an approval is waiting.", "notifications"),
            _definition("resilience.max_preoutput_retries", 3, "Automatic retries before assistant output.", "resilience"),
            _definition("resilience.rate_limit_max_wait_seconds", 900, "Longest wait for a rate limit.", "resilience"),
            _definition("resilience.offline_retry_ceiling_seconds", 60, "Wait ceiling between connection retries.", "resilience"),
            _definition("security.unlocked_background_consent_minutes", 15, "Background consent while unlocked.", "security"),
            _definition("artifacts.max_file_bytes", 25 * 1024 * 1024, "Largest declared artifact.", "artifacts"),
            _definition("workspace.stage_writes", True, "Stage workspace writes for review.", "workspace"),
            _definition(
                "provider.default_temperature",
                0.2,
                "Temperature used when a provider has no pinned value.",
                "provider",
                kind="number",
            ),
        ]

    def _catalog(self) -> list[Json]:
        return [
            {"kind": "groq", "display_name": "Groq", "protocol": "openai-compatible", "default_base_url": "https://api.groq.com/openai/v1"},
            {"kind": "google-gemini", "display_name": "Google Gemini", "protocol": "google-gemini", "default_base_url": None},
            {"kind": "ollama", "display_name": "Ollama (local)", "protocol": "openai-compatible", "default_base_url": "http://localhost:11434/v1"},
        ]

    def _profiles(self) -> list[Json]:
        return [
            {
                "provider_id": "demo-groq",
                "display_name": "Groq (demo)",
                "kind": "groq",
                "credential_reference": "env://DEMO_GROQ_KEY",
                "models": [{"model_id": "openai/gpt-oss-120b"}, {"model_id": "llama-3.3-70b-versatile"}],
                "enabled": True,
            },
            {
                "provider_id": "demo-gemini",
                "display_name": "Gemini (demo)",
                "kind": "google-gemini",
                "credential_reference": "env://DEMO_GEMINI_KEY",
                "models": [{"model_id": "gemini-2.5-flash"}],
                "enabled": True,
            },
        ]

    def _skills(self, chat: str) -> list[Json]:
        return [
            {
                "id": "research-docs",
                "name": "Research (documents)",
                "description": "Read local documents and workspace files before answering.",
                "active": True,
                "source": "builtin",
            },
            {
                "id": "research-web",
                "name": "Research (web)",
                "description": "Fetch pages with citations when a question needs the public web.",
                "active": True,
                "source": "builtin",
            },
            {
                "id": "demo-notes",
                "name": "Demo notes",
                "description": "Reads only in-memory demo state; safe to toggle.",
                "active": False,
                "source": "workspace",
            },
        ]

    def _activate_skill(self, skill_id: str) -> None:
        self._focused_panels["skill"] = {"skill_id": skill_id}

    def _tools(self) -> list[Json]:
        return [
            {"id": "shell.run", "name": "Run shell command", "category": "shell", "description": "Run argv vectors inside the work machine."},
            {"id": "filesystem.write", "name": "Write workspace file", "category": "filesystem", "description": "Stage a file write for review."},
            {"id": "computer.screenshot", "name": "Capture screen", "category": "computer", "description": "Observe the work machine display."},
            {"id": "web.fetch", "name": "Fetch page", "category": "network", "description": "Fetch a public page with citations."},
        ]

    def _servers(self) -> list[Json]:
        return [
            {
                "server_id": "demo-filesystem",
                "display_name": "Demo filesystem",
                "command": ["demo-mcp", "--root", "/workspace"],
                "state": "running",
                "tools": [{"name": "list_dir", "enabled": True}, {"name": "read_file", "enabled": True}],
            }
        ]

    def _jobs(self) -> list[Json]:
        return [
            {
                "job_id": "job-demo-1",
                "chat_id": self.chat_id,
                "status": "running",
                "summary": "Streaming the demo agent run",
                "started_at": _now(1),
            },
            {
                "job_id": "job-demo-2",
                "chat_id": self.chat_id,
                "status": "succeeded",
                "summary": "Seeded in-memory demo state",
                "started_at": _now(2),
            },
        ]

    def _tasks(self) -> list[Json]:
        return [
            {
                "task_id": "task-demo-1",
                "name": "Morning demo digest",
                "prompt": "Summarise what changed in the demo workspace overnight.",
                "interval_seconds": 86400,
                "next_run_at": _now(-60),
                "enabled": True,
            }
        ]

    def _approval_records(self) -> list[Json]:
        """Pending approvals carry the same block shape a live frame does.

        The approvals list is no longer its own window: each pending record is
        merged into the transcript as an interactive card, so the demo backend
        has to hand over a real block payload for every one of them.
        """
        return [
            {
                "approval_id": "approval-demo-1",
                "kind": "computer",
                "summary": "Start the demo work machine to inspect a screenshot",
                "chat_id": self.chat_id,
                "created_at": _now(2),
                "block": {
                    "id": "approval-demo-1",
                    "type": "confirm",
                    "payload": {
                        "prompt": "Start the demo work machine to inspect a screenshot?",
                        "confirm_label": "Start the machine",
                        "cancel_label": "Not now",
                    },
                },
            },
            {
                "approval_id": "approval-demo-2",
                "kind": "question",
                "summary": "Which workspace should the demo run in?",
                "chat_id": self.chat_id,
                "created_at": _now(1),
                "block": {
                    "id": "approval-demo-2",
                    "type": "question",
                    "payload": {
                        "prompt": "Which workspace should the demo run in?",
                        "label": "Workspace",
                    },
                },
            },
        ]

    def _approvals(self) -> list[Json]:
        """Every approval still waiting for an answer, oldest first (C10)."""
        return [
            record
            for record in self._approval_records()
            if str((record.get("block") or {}).get("id") or record.get("approval_id")) not in self.answered_block_ids
        ]

    def _record_block_answer(self, frame: Json) -> None:
        """Keep one answer in RAM and echo it back, like the real bridge (C15)."""
        block_id = str(frame.get("block_id") or "")
        self.block_answers.append({"block_id": block_id, "answer": frame.get("answer")})
        self.answered_block_ids.add(block_id)
        self.open_block_ids = [item for item in self.open_block_ids if item != block_id]
        GLib.idle_add(self._emit, {"type": "block_answered", "block_id": block_id, "chat_id": self.chat_id})
        if self.open_block_ids or not self.block_answers:
            return
        # Every scripted card has an answer, so the run can finish. The reply is
        # produced by the same frame path a provider answer uses.
        summary = ", ".join(str(item["block_id"]) for item in self.block_answers)
        self._schedule(
            [
                *(
                    {"type": "message_delta", "chat_id": self.chat_id, "content": chunk}
                    for chunk in _answer_text(f"answered {summary}")
                ),
                {"type": "message_complete", "chat_id": self.chat_id},
            ]
        )

    def _changes(self) -> list[Json]:
        return [
            {
                "change_id": "change-demo-1",
                "path": "workspace/demo/report.md",
                "summary": "Wrote the demo report",
                "after_bytes": len(self._demo_report().encode("utf-8")),
                "before_bytes": 0,
                "content": self._demo_report(),
                "diff": "--- /dev/null\n+++ b/workspace/demo/report.md\n+ (demo report)\n",
            }
        ]

    def _branches(self) -> list[Json]:
        return [
            {
                "branch_id": "branch-demo-1",
                "parent_message_id": "message-demo-seed-2",
                "title": "Main line",
                "active": True,
                "created_at": _now(3),
            },
            {
                "branch_id": "branch-demo-2",
                "parent_message_id": "message-demo-seed-2",
                "title": "Alternative approach",
                "active": False,
                "created_at": _now(2),
            },
        ]

    def _demo_report(self) -> str:
        return (
            "# Demo report\n\n"
            "Every value in this document was produced by the in-memory demo backend:\n"
            "no provider call, no machine, no disk write.\n"
        )

    def _state_for(self, chat: str) -> Json:
        state = self._state.get(chat)
        if state is None:
            state = {"chat_id": chat, "goal": None, "goal_status": "active", "todos": [], "plan": None, "tool_policy": {}}
            self._state[chat] = state
        return state

    def _seed_chat(self, chat: str) -> None:
        """Give a freshly connected chat the demo history, goal, checklist and plan."""
        if chat in self._messages:
            return
        seed_chat = "chat-demo-0001"
        self._messages[chat] = [dict(item) for item in self._messages.get(seed_chat, [])]
        self._state[chat] = {
            key: value for key, value in self._state[seed_chat].items() if key != "chat_id"
        } | {"chat_id": chat}
        if not any(item["id"] == chat for item in self._conversations):
            self._conversations.insert(
                0,
                {"id": chat, "title": "Demo: agent run", "updated_at": _now(0), "pinned_model_id": "openai/gpt-oss-120b"},
            )

    def _attachments(self) -> list[Json]:
        return []

    def _artifacts(self) -> list[Json]:
        return [
            {
                "id": "artifact-demo-1",
                "label": "demo-report.md",
                "media_type": "text/markdown",
                "size_bytes": len(self._demo_report().encode("utf-8")),
            }
        ]

    def _record_user_message(self, text: str) -> None:
        if not text.strip():
            return
        self._messages.setdefault(self.chat_id, []).append(
            {"id": f"message-{uuid.uuid4().hex[:8]}", "role": "user", "content": text, "created_at": _now(0)}
        )

    # -- frame emission -----------------------------------------------------
    def _emit(self, frame: Json) -> bool:
        self._deliver(dict(frame))
        return False

    def _schedule(self, frames: Iterable[Json]) -> None:
        for index, frame in enumerate(frames):
            self._pending.append((index * _STEP_MS, dict(frame)))
        GLib.timeout_add(_STEP_MS, self._drain)

    def _drain(self) -> bool:
        if not self._pending:
            return False
        _delay, frame = self._pending.pop(0)
        self._deliver(frame)
        return bool(self._pending)

    def _deliver(self, frame: Json) -> None:
        handler = self._frame_handler
        if handler is not None:
            handler(frame)

    def _emit_seeded_projection(self) -> bool:
        events = [
            {
                "type": "task_progress",
                "status": "done",
                "work_trace": {"kind": "task_progress", "sequence": 1, "summary": "Seeded the in-memory demo state"},
            },
            {
                "type": "task_progress",
                "status": "done",
                "work_trace": {"kind": "task_progress", "sequence": 2, "summary": "Answered the opening question"},
            },
        ]
        self._timeline_cursor = 2
        self._deliver({"type": "timeline_projection", "chat_id": self.chat_id, "cursor": 0, "is_live": True, "events": events})
        # The seeded goal, checklist and plan are part of the demo chrome.
        self._deliver({"type": "conversation_state", "chat_id": self.chat_id, "state": self._state_for(self.chat_id)})
        self._deliver({"type": "skills_catalog", "chat_id": self.chat_id, "skills": self._skills(self.chat_id)})
        return False

    # -- scripted scenarios -------------------------------------------------
    def _scenario_for(self, text: str) -> list[Json]:
        command = text.strip().split(" ", 1)
        if command and command[0] in {name for name, _description in DEMO_SLASH_COMMANDS}:
            argument = command[1].strip().casefold() if len(command) > 1 else ""
            if not argument:
                return self._scenario_default(text)
            if argument.startswith("computer"):
                return self._scenario_computer()
            if argument.startswith("command"):
                return self._scenario_command()
            if argument.startswith("block"):
                return self._scenario_blocks()
            if argument.startswith("plan"):
                return self._scenario_plan()
            if argument.startswith("fail"):
                return self._scenario_failure()
            return self._scenario_default(text)
        return self._scenario_default(text)

    def _next_sequence(self) -> int:
        self._script_sequence += 1
        return self._script_sequence

    def _activity(self, frame_type: str, kind: str, summary: str, status: str = "running", **extra: Any) -> Json:
        frame = {
            "type": frame_type,
            "chat_id": self.chat_id,
            "status": status,
            "work_trace": {"kind": kind, "sequence": self._next_sequence(), "summary": summary},
        }
        frame.update(extra)
        return frame

    def _opening(self, run: str) -> list[Json]:
        return [
            {"type": "message_started", "chat_id": self.chat_id, "user_message_id": f"message-{uuid.uuid4().hex[:8]}"},
            self._activity("task_progress", "task_progress", f"Thinking — planning the {run}", status="running"),
        ]

    def _scenario_default(self, text: str) -> list[Json]:
        frames = [*self._opening("demo run")]
        frames += [
            {
                "type": "tool_call",
                "chat_id": self.chat_id,
                "call_id": "call-demo-think",
                "name": "think",
                "arguments": '{"note": "Decide the shortest path to a useful answer"}',
                "step": 1,
            },
            {
                "type": "tool_result",
                "chat_id": self.chat_id,
                "call_id": "call-demo-think",
                "output": "Plan: inspect the workspace, run one check, then write the report.",
            },
            self._activity("task_progress", "task_progress", "Thinking — weighing two approaches", status="done"),
            {
                "type": "tool_call",
                "chat_id": self.chat_id,
                "call_id": "call-demo-memory",
                "name": "memory.search",
                "arguments": '{"query": "demo"}',
                "step": 2,
            },
            {
                "type": "tool_result",
                "chat_id": self.chat_id,
                "call_id": "call-demo-memory",
                "output": "2 in-memory notes matched.",
            },
            {
                "type": "tool_call",
                "chat_id": self.chat_id,
                "call_id": "call-demo-cmd",
                "name": "run_command",
                "arguments": '{"argv": ["pytest", "-q", "tests"]}',
                "step": 3,
            },
            {"type": "terminal_bytes", "chat_id": self.chat_id, "terminal": True, "data": "$ pytest -q tests\n...... 6 passed in 0.42s\n"},
            {
                "type": "tool_result",
                "chat_id": self.chat_id,
                "call_id": "call-demo-cmd",
                "output": "6 passed",
            },
            {
                "type": "tool_call",
                "chat_id": self.chat_id,
                "call_id": "call-demo-write",
                "name": "filesystem.write",
                "arguments": '{"path": "workspace/demo/report.md"}',
                "step": 4,
            },
            self._activity("file_written", "file_written", "Wrote workspace/demo/report.md", status="done", path="workspace/demo/report.md"),
            {"type": "workspace_changes", "chat_id": self.chat_id, "changes": self._changes()},
            {"type": "citations", "chat_id": self.chat_id, "citations": [
                {"id": "citation-demo-1", "title": "Aira demo mode", "source": "docs/demo.md", "url": None},
            ]},
            {"type": "guard", "chat_id": self.chat_id, "label": "Computer use needs approval", "reason": "network_denied",
             "detail": "The demo policy keeps network access denied, so the agent asked instead of guessing."},
            {"type": "todo", "chat_id": self.chat_id, "todos": [
                {"id": "todo-1", "title": "Seed in-memory demo state", "status": "completed"},
                {"id": "todo-2", "title": "Stream a scripted agent run", "status": "completed"},
                {"id": "todo-3", "title": "Publish plan, diff and citations", "status": "in_progress"},
            ]},
            {"type": "timeline_projection", "chat_id": self.chat_id, "cursor": 0, "is_live": True, "events": [
                self._activity("task_progress", "task_progress", "Answered in demo mode", status="done"),
            ]},
        ]
        frames += [{"type": "message_delta", "chat_id": self.chat_id, "content": chunk} for chunk in _answer_text(text)]
        frames.append({"type": "message_complete", "chat_id": self.chat_id})
        return frames

    def _scenario_computer(self) -> list[Json]:
        frames = [*self._opening("computer-use run")]
        frames += [
            {
                "type": "machine_start_requested",
                "chat_id": self.chat_id,
                "request_id": "demo-request-1",
                "approval_nonce": "demo-nonce-1",
            },
        ]
        return frames

    def _scenario_terminal(self) -> list[Json]:
        return [
            self._activity("task_progress", "task_progress", "Started the demo work machine", status="done"),
            {
                "type": "tool_call",
                "chat_id": self.chat_id,
                "call_id": "call-demo-gui",
                "name": "computer_use",
                "arguments": '{"action": "screenshot"}',
                "step": 1,
            },
            self._activity("gui_observation", "gui_observation", "Observed the work machine desktop", status="running"),
            self._activity("gui_click", "gui_click", "Clicked “Activities” in the menu bar", status="running", x=24, y=12),
            self._activity("gui_type", "gui_type", "Typed “demo report” into the search field", status="running"),
            self._activity("gui_scroll", "gui_scroll", "Scrolled the results list", status="running"),
            {"type": "terminal_bytes", "chat_id": self.chat_id, "terminal": True, "data": "$ uname -sr\nLinux 6.12.0-demo\n"},
            {
                "type": "tool_result",
                "chat_id": self.chat_id,
                "call_id": "call-demo-gui",
                "output": "Screenshot captured; two windows open.",
            },
            {"type": "vnc_endpoint", "chat_id": self.chat_id, "url": "http://127.0.0.1:6080/vnc.html?demo=1"},
        ] + [
            {"type": "message_delta", "chat_id": self.chat_id, "content": chunk}
            for chunk in _answer_text("computer use")
        ] + [{"type": "message_complete", "chat_id": self.chat_id}]

    def _scenario_command(self) -> list[Json]:
        return [
            *self._opening("command run"),
            {
                "type": "tool_call",
                "chat_id": self.chat_id,
                "call_id": "call-demo-run",
                "name": "run_command",
                "arguments": '{"argv": ["git", "status", "--short"]}',
                "step": 1,
            },
            {"type": "terminal_bytes", "chat_id": self.chat_id, "terminal": True, "data": "$ git status --short\n M workspace/demo/report.md\n?? workspace/demo/notes.md\n"},
            {
                "type": "tool_result",
                "chat_id": self.chat_id,
                "call_id": "call-demo-run",
                "output": " M workspace/demo/report.md\n?? workspace/demo/notes.md",
            },
            {"type": "workspace_changes", "chat_id": self.chat_id, "changes": self._changes()},
        ] + [
            {"type": "message_delta", "chat_id": self.chat_id, "content": chunk}
            for chunk in _answer_text("command run")
        ] + [{"type": "message_complete", "chat_id": self.chat_id}]

    def _scenario_blocks(self) -> list[Json]:
        blocks: list[Json] = [
            {"id": "block-demo-question", "type": "question",
             "payload": {"prompt": "Which target should the demo report describe?", "label": "Target"}},
            {"id": "block-demo-form", "type": "form",
             "payload": {"title": "Demo report details", "fields": [
                 {"id": "audience", "label": "Audience", "type": "text"},
                 {"id": "token", "label": "Access token", "type": "password"},
             ]}},
            {"id": "block-demo-confirm", "type": "confirm",
             "payload": {
                 "prompt": "Write the demo report to the workspace?",
                 "confirm_label": "Write it",
                 "cancel_label": "Not now",
             }},
            {"id": "block-demo-choice", "type": "choice",
             "payload": {"prompt": "Pick a tone", "options": ["Concise", "Detailed", "Narrative"]}},
            {"id": "block-demo-progress", "type": "progress",
             "payload": {"label": "Rendering the report", "value": 0.66, "status": "Streaming demo evidence"}},
        ]
        # Question, single-field form and confirm are answerable straight from
        # the composer; the answers close the scripted run.
        self.open_block_ids = [
            str(item["id"])
            for item in blocks
            if str(item.get("type")) in {"question", "form", "confirm"}
        ]
        self.block_answers = []
        return [
            *self._opening("block protocol"),
            *({"type": "block", "chat_id": self.chat_id, "block": item} for item in blocks),
        ] + [
            {"type": "message_delta", "chat_id": self.chat_id, "content": chunk}
            for chunk in _answer_text("blocks")
        ] + [{"type": "message_complete", "chat_id": self.chat_id}]

    def _scenario_plan(self) -> list[Json]:
        state = self._state_for(self.chat_id)
        state["todos"] = [
            {"id": "todo-1", "title": "Seed in-memory demo state", "status": "completed"},
            {"id": "todo-2", "title": "Stream a scripted agent run", "status": "completed"},
            {"id": "todo-3", "title": "Publish plan, diff and citations", "status": "completed"},
        ]
        return [
            *self._opening("plan review"),
            {"type": "plan_updated", "chat_id": self.chat_id, "state": state},
            {"type": "pending_blocks", "chat_id": self.chat_id, "blocks": ["approval-demo-1"]},
            {"type": "workspace_changes", "chat_id": self.chat_id, "changes": self._changes()},
        ] + [
            {"type": "message_delta", "chat_id": self.chat_id, "content": chunk}
            for chunk in _answer_text("plan")
        ] + [{"type": "message_complete", "chat_id": self.chat_id}]

    def _scenario_failure(self) -> list[Json]:
        return [
            {"type": "message_started", "chat_id": self.chat_id, "user_message_id": f"message-{uuid.uuid4().hex[:8]}"},
            {"type": "retry_scheduled", "chat_id": self.chat_id, "attempt": 1, "delay_seconds": 2, "reason": "provider_unreachable"},
            {"type": "message_failed", "chat_id": self.chat_id, "user_message_id": f"message-{uuid.uuid4().hex[:8]}",
             "failure_code": "provider_unreachable", "retryable": True,
             "message": "The demo provider refused the first attempt so the retry affordance can be exercised."},
        ]


def deliver(callback: Success, payload: Any) -> bool:
    """Run one demo response on the main loop, exactly like the real client does."""
    callback(payload)
    return False


def _answer_text(prompt: str) -> list[str]:
    """Chunked demo answer text so streaming renders like a real reply."""
    body = (
        f"**Demo run complete.** I answered “{prompt.strip()[:80]}” entirely from in-memory state.\n\n"
        "- Thinking, tool calls and terminal output streamed over the demo transport.\n"
        "- The workspace diff, citations and checklist above were produced by the same code paths "
        "the real bridge drives.\n"
        "- Nothing was persisted: settings, chats and memory live in RAM for this session only."
    )
    return [body[index : index + 12] for index in range(0, len(body), 12)]


def create_demo_bridge() -> DemoBridge:
    """Build the in-RAM demo bridge used when demo mode is requested."""
    return DemoBridge()
