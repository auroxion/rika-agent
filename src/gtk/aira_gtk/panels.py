"""Native libadwaita panels for Aira's trust, work and memory surfaces.

Every panel renders only what the local bridge returned: the goal chip (C13),
inline transcript cards for the checklist, plan review and pending approvals
(C10/C12/C14), per-category tool permissions (C09), MCP server management (C25),
the unified workspace changes and background jobs panel (B02/C22), scheduled
tasks (C23), reply branches (C24) and the durable memory browser (C26). Nothing
here persists state by itself; each mutation is one bridge call followed by a
reload.

Surfaces split in two: things the user answers *while chatting* render as
cards inside the transcript (``build_checklist_card``, ``build_plan_card`` and
the block cards the window already owns), and the remaining management surfaces
are ``AiraPanelContent`` objects that either open in their own window
(``AiraPanel``) or live as pages inside Settings. A panel never owns a window
of its own accord, so an ``AiraPanelContent`` subclass works in both places.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, Gtk, Pango

from .bridge_client import BridgeClient
from .markdown import to_pango
from .models import (
    ConversationState,
    McpServer,
    MemoryNode,
    PlanState,
    ScheduledTask,
    SettingsDefinition,
    TodoStatus,
    WorkspaceChange,
)

_LOG = logging.getLogger(__name__)

#: Per-category tool permission presets, in the order the panel presents them (C09).
_POLICY_CHOICES: tuple[tuple[str, str], ...] = (("allow", "Allow"), ("ask", "Ask first"), ("deny", "Never"))
_POLICY_VALUES = tuple(value for value, _label in _POLICY_CHOICES)
#: Scheduled-task interval presets in seconds (C23).
_INTERVAL_CHOICES: tuple[tuple[str, int], ...] = (
    ("Every 15 minutes", 900),
    ("Every hour", 3600),
    ("Every 6 hours", 21_600),
    ("Every day", 86_400),
    ("Every week", 604_800),
)
_SCOPE_CHOICES: tuple[str, ...] = ("profile", "workspaces", "chats", "skills", "connections", "tasks")


def _memory_scope_root(scope: str, chat_id: str) -> str:
    """The one virtual root the bridge accepts for a scope (C26).

    Captures outside their scope root are refused, so the browser shows the
    root as the path hint instead of letting a first capture fail.
    """
    if scope == "profile":
        return "/profile"
    return f"/{scope}/{chat_id}"


def _diff_rgba(red: float, green: float, blue: float, alpha: float) -> Any:
    colour = Gdk.RGBA()
    colour.red = red
    colour.green = green
    colour.blue = blue
    colour.alpha = alpha
    return colour


def _tag_diff_lines(buffer: Any) -> None:
    """Colour unified-diff additions and removals in a read-only viewer (B02)."""
    buffer.create_tag("diff-add").set_property("paragraph-background-rgba", _diff_rgba(0.18, 0.62, 0.34, 0.16))
    buffer.create_tag("diff-remove").set_property("paragraph-background-rgba", _diff_rgba(0.85, 0.25, 0.25, 0.16))
    cursor = buffer.get_start_iter()
    while True:
        line_start = cursor.copy()
        if not cursor.forward_line():
            break
        line = buffer.get_text(line_start, cursor, True)
        if line.startswith("+") and not line.startswith("+++"):
            buffer.apply_tag_by_name("diff-add", line_start, cursor)
        elif line.startswith("-") and not line.startswith("---"):
            buffer.apply_tag_by_name("diff-remove", line_start, cursor)


def action_button(label: str, icon_name: str, *, suggested: bool = False) -> Gtk.Button:
    """A native libadwaita pill button with an icon and a label."""
    button = Gtk.Button()
    content = Adw.ButtonContent()
    content.set_label(label)
    content.set_icon_name(icon_name)
    button.set_child(content)
    button.add_css_class("pill")
    if suggested:
        button.add_css_class("suggested-action")
    return button


def flat_icon_button(icon_name: str, tooltip: str) -> Gtk.Button:
    button = Gtk.Button(icon_name=icon_name, tooltip_text=tooltip)
    button.add_css_class("flat")
    button.add_css_class("circular")
    return button


def status_chip(text: str, *css_classes: str) -> Gtk.Label:
    label = Gtk.Label(label=text)
    label.add_css_class("status-chip")
    for css_class in css_classes:
        label.add_css_class(css_class)
    return label


class AiraPanelContent:
    """Shared shell for one management surface: one page, one reload path.

    The object owns an ``Adw.PreferencesPage`` and knows nothing about windows,
    so the same content can be presented by ``AiraPanel`` or embedded in the
    Settings navigation split view.
    """

    heading = "Aira panel"
    icon_name = "emblem-system-symbolic"

    def __init__(
        self,
        parent: Gtk.Window,
        bridge: BridgeClient,
        notify: Callable[[str], None],
        *,
        chat_id: Callable[[], str] | None = None,
    ) -> None:
        self._parent = parent
        self._bridge = bridge
        self._notify = notify
        self._chat_id_provider = chat_id or (lambda: "")
        self.page = Adw.PreferencesPage(title=self.heading, icon_name=self.icon_name)
        self.group = Adw.PreferencesGroup(title=self.heading)
        self.page.add(self.group)
        self._rows: list[Adw.PreferencesRow] = []
        self._build()

    # -- lifecycle ---------------------------------------------------------
    def _build(self) -> None:
        """Subclasses add their static structure (they may add more groups)."""

    def reload(self) -> None:
        """Subclasses fetch their data and rebuild rows."""

    # -- helpers -----------------------------------------------------------
    def chat_id(self) -> str:
        return self._chat_id_provider()

    def _clear(self) -> None:
        for row in self._rows:
            try:
                self.group.remove(row)
            except (TypeError, ValueError) as error:  # The row may already be gone after a rebuild.
                _LOG.debug("panel row could not be removed: %s", error)
        self._rows.clear()

    def _add(self, row: Adw.PreferencesRow) -> Adw.PreferencesRow:
        self.group.add(row)
        self._rows.append(row)
        return row

    def _empty(self, message: str) -> None:
        row = Adw.ActionRow(title=message)
        row.add_css_class("dim-label")
        self._add(row)

    def _get(self, path: str, handler: Callable[[Any], None]) -> None:
        self._bridge.get_async(path, handler, self._failed)

    def _failed(self, message: str) -> None:
        self._notify(message)


class AiraPanel(Adw.PreferencesWindow):
    """A standalone window presenting exactly one ``AiraPanelContent``.

    Surfaces that belong to the chat itself (checklist, plan review, approvals)
    are not panels any more: they render inline in the transcript. Everything
    left here is a management surface the window opens on demand, and each one
    takes its content class as a construction argument instead of subclassing
    the window.
    """

    def __init__(
        self,
        content_class: type[AiraPanelContent],
        parent: Gtk.Window,
        bridge: BridgeClient,
        notify: Callable[[str], None],
        *,
        chat_id: Callable[[], str] | None = None,
    ) -> None:
        self.content = content_class(parent, bridge, notify, chat_id=chat_id)
        super().__init__(transient_for=parent, modal=False, title=self.content.heading)
        self.set_default_size(780, 680)
        self.set_resizable(True)
        self.set_decorated(True)
        self._parent = parent
        self.add(self.content.page)
        self.connect("close-request", self._close_requested)

    def _close_requested(self, *_args: object) -> bool:
        self.set_visible(False)
        self._parent.grab_focus()
        return True

    def present(self) -> None:
        super().present()
        self.reload()

    def reload(self) -> None:
        self.content.reload()

    @property
    def chat_id(self) -> str:
        return self.content.chat_id()


def build_checklist_card(state: ConversationState, *, on_open: Callable[[], None] | None = None) -> Gtk.ListBoxRow:
    """One transcript card showing the pinned checklist with a header counter (C12/Q33)."""
    row = Gtk.ListBoxRow()
    row.set_activatable(False)
    row.add_css_class("checklist-card-row")
    header = state.checklist_label
    card = Adw.PreferencesGroup(title=f"Checklist · {header}")
    card.add_css_class("checklist-card")
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    box.set_margin_top(8)
    box.set_margin_bottom(8)
    box.set_margin_start(12)
    box.set_margin_end(12)
    for item in state.todos:
        line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        line.append(Gtk.Image.new_from_icon_name("object-select-symbolic" if item.complete else "radio-symbolic"))
        label = Gtk.Label(label=item.title or item.item_id, xalign=0, wrap=True)
        if item.complete:
            label.add_css_class("dim-label")
        if item.status is TodoStatus.IN_PROGRESS:
            label.add_css_class("todo-in-progress")
        line.append(label)
        box.append(line)
        if item.status is TodoStatus.IN_PROGRESS:
            bar = Gtk.ProgressBar(margin_start=24)
            bar.pulse()
            box.append(bar)
    if on_open is not None:
        manage = action_button("Manage checklist", "view-list-symbolic")
        manage.set_halign(Gtk.Align.START)
        manage.connect("clicked", lambda _button: on_open())
        box.append(manage)
    body = Adw.PreferencesRow()
    body.set_child(box)
    card.add(body)
    wrapper = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    wrapper.append(card)
    row.set_child(wrapper)
    return row


def build_plan_card(plan: PlanState, *, on_decide: Callable[[str], None]) -> Gtk.ListBoxRow:
    """One transcript card with the plan document and its review decision (C14/Q33).

    Plan review belongs to the chat rather than to a window of its own: the
    document renders inline and the approve/dismiss pair sits right under it, so
    the decision happens where the plan was asked for. Only a plan still
    awaiting review shows the buttons; approved and dismissed plans stay as a
    readable record of what was agreed.
    """
    row = Gtk.ListBoxRow()
    row.set_activatable(False)
    row.add_css_class("plan-card-row")
    card = Adw.PreferencesGroup(title=f"Plan · {plan.state_label}")
    card.add_css_class("plan-card")
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    box.set_margin_top(8)
    box.set_margin_bottom(8)
    box.set_margin_start(12)
    box.set_margin_end(12)
    if plan.goal:
        goal = Gtk.Label(label=plan.goal, xalign=0, wrap=True)
        goal.add_css_class("dim-label")
        box.append(goal)
    document = Gtk.Label(xalign=0, wrap=True, selectable=True)
    document.set_markup(to_pango(plan.markdown[:20_000]))
    box.append(document)
    if plan.awaiting_review:
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        approve = action_button("Approve plan", "object-select-symbolic", suggested=True)
        approve.connect("clicked", lambda _button: on_decide("approved"))
        dismiss = action_button("Dismiss", "window-close-symbolic")
        dismiss.connect("clicked", lambda _button: on_decide("dismissed"))
        actions.append(approve)
        actions.append(dismiss)
        box.append(actions)
    body = Adw.PreferencesRow()
    body.set_child(box)
    card.add(body)
    wrapper = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    wrapper.append(card)
    row.set_child(wrapper)
    return row


class GoalChip(Gtk.MenuButton):
    """The durable goal chip with pause/resume, edit and clear actions (C13/Q45)."""

    def __init__(
        self,
        bridge: BridgeClient,
        notify: Callable[[str], None],
        chat_id: Callable[[], str],
    ) -> None:
        super().__init__()
        self._bridge = bridge
        self._notify = notify
        self._chat_id = chat_id
        self._state = ConversationState()
        self.add_css_class("goal-chip")
        self.set_tooltip_text("Durable goal for this chat")
        self._label = Gtk.Label(label="Set a goal")
        self._label.set_ellipsize(Pango.EllipsizeMode.END)
        self._label.set_max_width_chars(28)
        self.set_child(self._label)
        self._popover = Gtk.Popover()
        self._popover_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._popover_box.set_margin_top(8)
        self._popover_box.set_margin_bottom(8)
        self._popover_box.set_margin_start(8)
        self._popover_box.set_margin_end(8)
        self._entry = Adw.EntryRow(title="Conversation goal")
        entry_list = Gtk.ListBox()
        entry_list.set_selection_mode(Gtk.SelectionMode.NONE)
        entry_list.add_css_class("boxed-list")
        entry_list.append(self._entry)
        self._popover_box.append(entry_list)
        save = action_button("Save goal", "object-select-symbolic", suggested=True)
        save.connect("clicked", self._save)
        self._popover_box.append(save)
        self._toggle = action_button("Pause", "media-playback-pause-symbolic")
        self._toggle.connect("clicked", self._toggle_status)
        self._popover_box.append(self._toggle)
        clear = action_button("Clear goal", "edit-delete-symbolic")
        clear.connect("clicked", self._clear)
        self._popover_box.append(clear)
        self._popover.set_child(self._popover_box)
        self.set_popover(self._popover)
        self._refresh_visibility()

    def apply(self, state: ConversationState) -> None:
        self._state = state
        self._label.set_text(state.goal_label or "Set a goal")
        self._toggle.set_label("Resume" if state.goal_status != "active" else "Pause")
        self._entry.set_text(state.goal or "")
        self._refresh_visibility()

    def _refresh_visibility(self) -> None:
        self.set_visible(bool(self._state.goal))

    def _save(self, *_args: object) -> None:
        goal = self._entry.get_text().strip()
        if not goal:
            self._notify("Enter a goal before saving it.")
            return
        self._popover.popdown()
        self._bridge.put_async(
            f"/conversations/{self._chat_id()}/goal",
            {"goal": goal, "status": "active"},
            lambda payload: self._updated(payload, "Goal saved."),
            self._notify,
        )

    def _toggle_status(self, *_args: object) -> None:
        if not self._state.goal:
            self._notify("Set a goal first.")
            return
        self._popover.popdown()
        status = "active" if self._state.goal_status != "active" else "paused"
        self._bridge.put_async(
            f"/conversations/{self._chat_id()}/goal",
            {"status": status},
            lambda payload: self._updated(payload, "Goal resumed." if status == "active" else "Goal paused."),
            self._notify,
        )

    def _clear(self, *_args: object) -> None:
        self._popover.popdown()
        self._bridge.delete_async(
            f"/conversations/{self._chat_id()}/goal",
            lambda payload: self._updated(payload, "Goal cleared."),
            self._notify,
        )

    def _updated(self, payload: Any, message: str) -> None:
        state = ConversationState.from_payload(payload.get("state") if isinstance(payload, dict) else None)
        self.apply(state)
        self._notify(message)


class ToolPolicyContent(AiraPanelContent):
    """Per-category tool permissions for one chat, plus the registry listing (C09/Q47)."""

    heading = "Tool permissions"
    icon_name = "changes-prevent-symbolic"

    def _build(self) -> None:
        self._policy_group = Adw.PreferencesGroup(
            title="Permissions for this chat",
            description=(
                "Ask first queues one approval card per category. "
                "Never refuses the category until you change it back."
            ),
        )
        self.page.add(self._policy_group)
        self._registry_group = Adw.PreferencesGroup(
            title="Registered tools",
            description="Every tool Aira may call, with its timeout and whether it changes state.",
        )
        self.page.add(self._registry_group)

    def reload(self) -> None:
        self._get("/agent-tools", self._tools_loaded)
        self._get(f"/conversations/{self.chat_id()}/state", self._state_loaded)

    def _tools_loaded(self, payload: Any) -> None:
        for row in getattr(self, "_registry_rows", []):
            self._registry_group.remove(row)
        self._registry_rows: list[Adw.PreferencesRow] = []
        tools = payload.get("tools") if isinstance(payload, dict) else []
        categories: set[str] = set()
        for raw in tools if isinstance(tools, list) else []:
            if not isinstance(raw, dict):
                continue
            name = str(raw.get("name") or "")
            category = str(raw.get("category") or "session")
            categories.add(category)
            subtitle = (
                f"{category} · {raw.get('timeout_seconds', 0)}s · "
                f"{'writes' if raw.get('mutates') else 'read-only'} · {raw.get('approval', 'auto')}"
            )
            row = Adw.ActionRow(title=name, subtitle=subtitle)
            if raw.get("mutates"):
                row.add_css_class("tool-mutates")
            self._registry_group.add(row)
            self._registry_rows.append(row)
        self._known_categories = tuple(sorted(categories))
        self._render_policy()

    def _state_loaded(self, payload: Any) -> None:
        self._policy_state = ConversationState.from_payload(payload.get("state") if isinstance(payload, dict) else None)
        self._local_policy = dict(self._policy_state.tool_policy)
        self._render_policy()

    def _render_policy(self) -> None:
        state = getattr(self, "_policy_state", None)
        categories = getattr(self, "_known_categories", None)
        if state is None and categories is None:
            return
        state = state if state is not None else ConversationState()
        categories = sorted(set(categories or ()) | set(state.tool_policy))
        for row in getattr(self, "_policy_rows", []):
            self._policy_group.remove(row)
        self._policy_rows: list[Adw.PreferencesRow] = []
        if not categories:
            fallback = Adw.ActionRow(title="No tool categories are registered yet")
            fallback.add_css_class("dim-label")
            self._policy_group.add(fallback)
            self._policy_rows.append(fallback)
            return
        labels = [label for _value, label in _POLICY_CHOICES]
        local = dict(getattr(self, "_local_policy", None) or {})
        for category in categories:
            local.setdefault(category, state.tool_policy.get(category, "allow"))
        self._local_policy = local
        for category in categories:
            row = Adw.ComboRow(title=category, model=Gtk.StringList.new(labels))
            current = local.get(category, "allow")
            row.set_selected(_POLICY_VALUES.index(current) if current in _POLICY_VALUES else 0)
            row.connect("notify::selected", self._policy_changed, category)
            self._policy_group.add(row)
            self._policy_rows.append(row)

    def _policy_changed(self, row: Adw.ComboRow, _pspec: object, category: str) -> None:
        selected = int(row.get_selected())
        if not 0 <= selected < len(_POLICY_VALUES):
            return
        decision = _POLICY_VALUES[selected]
        # The bridge endpoint replaces the whole per-chat policy, so send every
        # visible category or one change would silently reset the others.
        policy = dict(getattr(self, "_local_policy", None) or {})
        policy[category] = decision
        self._local_policy = policy
        self._bridge.put_async(
            f"/conversations/{self.chat_id()}/tool-policy",
            {"policy": policy},
            lambda _payload: self._notify(f"{category} tools now: {dict(_POLICY_CHOICES)[decision]}."),
            self._notify,
        )


class McpContent(AiraPanelContent):
    """MCP server management with per-tool enablement and destructive gating (C25/Q76)."""

    heading = "MCP servers"
    icon_name = "network-workgroup-symbolic"

    def _build(self) -> None:
        form = Adw.PreferencesGroup(
            title="Connect a stdio server",
            description=(
                "Provide the exact command vector as a JSON array. "
                "Credentials belong in the server's own configuration, never here."
            ),
        )
        self._server_id = Adw.EntryRow(title="Server id")
        self._display_name = Adw.EntryRow(title="Display name")
        self._argv = Adw.EntryRow(title="Command vector (JSON array)")
        form.add(self._server_id)
        form.add(self._display_name)
        form.add(self._argv)
        connect = action_button("Connect server", "list-add-symbolic", suggested=True)
        connect.connect("clicked", self._connect)
        connect_row = Adw.ActionRow(title="Register and start")
        connect_row.add_suffix(connect)
        form.add(connect_row)
        self.page.add(form)
        self._server_group = Adw.PreferencesGroup(title="Registered servers")
        self.page.add(self._server_group)

    def reload(self) -> None:
        self._get("/mcp/servers", self._loaded)

    def _loaded(self, payload: Any) -> None:
        for row in getattr(self, "_server_rows", []):
            self._server_group.remove(row)
        self._server_rows: list[Adw.PreferencesRow] = []
        servers = payload.get("servers") if isinstance(payload, dict) else []
        rows = (
            [McpServer.from_payload(raw) for raw in servers if isinstance(raw, dict)]
            if isinstance(servers, list)
            else []
        )
        if not rows:
            empty = Adw.ActionRow(title="No MCP servers are registered")
            empty.add_css_class("dim-label")
            self._server_group.add(empty)
            self._server_rows.append(empty)
            return
        for server in rows:
            expander = Adw.ExpanderRow(
                title=server.display_name or server.server_id,
                subtitle=f"{server.transport} · {server.state} · {len(server.tools)} tools",
            )
            for tool in server.tools:
                tool_row = Adw.ActionRow(
                    title=tool.name,
                    subtitle=tool.description[:120] or ("destructive" if tool.destructive else "read-only"),
                )
                toggle = Gtk.Switch()
                toggle.set_active(tool.enabled)
                toggle.set_valign(Gtk.Align.CENTER)
                toggle.connect("state-set", self._tool_toggled, server, tool.name)
                tool_row.add_suffix(toggle)
                if tool.destructive:
                    tool_row.add_css_class("tool-destructive")
                expander.add_row(tool_row)
            remove = flat_icon_button(
                "user-trash-symbolic" if server.managed else "window-close-symbolic",
                "Remove this MCP server",
            )
            remove.connect("clicked", self._remove, server.server_id)
            expander.add_suffix(remove)
            self._server_group.add(expander)
            self._server_rows.append(expander)

    def _connect(self, *_args: object) -> None:
        server_id = self._server_id.get_text().strip()
        try:
            argv = json.loads(self._argv.get_text().strip() or "[]")
        except json.JSONDecodeError:
            self._notify("The command vector must be a JSON array, for example [\"npx\", \"-y\", \"server-name\"].")
            return
        if not server_id or not isinstance(argv, list) or not argv:
            self._notify("Provide a server id and a non-empty JSON command array.")
            return
        self._bridge.post_async(
            "/mcp/servers",
            {"server_id": server_id, "display_name": self._display_name.get_text().strip() or server_id, "argv": argv},
            lambda _payload: (self._notify("MCP server connected."), self._clear_form(), self.reload()),
            self._notify,
        )

    def _clear_form(self) -> None:
        self._server_id.set_text("")
        self._display_name.set_text("")
        self._argv.set_text("")

    def _tool_toggled(self, _switch: Gtk.Switch, active: bool, server: McpServer, tool_name: str) -> bool:
        disabled = [name for name in server.disabled_tools if name != tool_name]
        if not active:
            disabled.append(tool_name)
        self._bridge.put_async(
            f"/mcp/servers/{server.server_id}",
            {"disabled_tools": sorted(set(disabled))},
            lambda _payload: self._notify(f"{tool_name} {'enabled' if active else 'disabled'}."),
            self._notify,
        )
        return False

    def _remove(self, _button: Gtk.Button, server_id: str) -> None:
        self._bridge.delete_async(
            f"/mcp/servers/{server_id}",
            lambda _payload: (self._notify("MCP server removed."), self.reload()),
            self._notify,
        )


class WorkspaceContent(AiraPanelContent):
    """The unified workspace surface: applied file changes with their diffs and
    the background work that produced them (B02/C22/Q38/Q71).

    Workspace changes and background jobs used to be two separate windows even
    though they describe the same thing — what Aira did to the workspace, and
    what is still being done to it. They now share one panel with two groups.
    """

    heading = "Workspace"
    icon_name = "mail-attachment-symbolic"

    def _build(self) -> None:
        self._job_group = Adw.PreferencesGroup(
            title="Background jobs",
            description="Work that keeps running while you chat: cancel or retry it here.",
        )
        self.page.add(self._job_group)
        self._status = Adw.ActionRow(title="Background work", subtitle="Checking…")
        self._status.add_prefix(Gtk.Image.new_from_icon_name("emblem-documents-symbolic"))
        self._job_group.add(self._status)
        self._job_rows: list[Adw.PreferencesRow] = [self._status]
        self._detail_group = Adw.PreferencesGroup(title="Selected change")
        self.page.add(self._detail_group)

    def reload(self) -> None:
        self._get(f"/conversations/{self.chat_id()}/workspace-changes", self._changes_loaded)
        self._get("/jobs", self._jobs_loaded)

    def _changes_loaded(self, payload: Any) -> None:
        self._clear()
        changes = payload.get("changes") if isinstance(payload, dict) else []
        rows = (
            [WorkspaceChange.from_payload(raw) for raw in changes if isinstance(raw, dict)]
            if isinstance(changes, list)
            else []
        )
        if not rows:
            self._empty("Aira has not written any workspace file in this chat yet.")
            return
        for change in rows:
            row = Adw.ActionRow(title=change.path, subtitle=f"{change.summary} · {change.after_bytes} bytes")
            row.add_prefix(Gtk.Image.new_from_icon_name("document-edit-symbolic"))
            view = action_button("View diff", "view-list-symbolic")
            view.connect("clicked", lambda _button, item=change: self._show_change(item))
            row.add_suffix(view)
            if change.reverable:
                revert = action_button("Revert", "edit-undo-symbolic")
                revert.connect("clicked", lambda _button, item=change: self._confirm_revert(item))
                row.add_suffix(revert)
            self._add(row)

    def _jobs_loaded(self, payload: Any) -> None:
        enabled = bool(payload.get("background_work_enabled")) if isinstance(payload, dict) else False
        self._status.set_subtitle(
            "Background work is enabled."
            if enabled
            else "Background work is disabled in preferences; queued work waits for the foreground."
        )
        if hasattr(self._status, "set_subtitle_lines"):
            self._status.set_subtitle_lines(2)
        for row in self._job_rows[1:]:
            self._job_group.remove(row)
        del self._job_rows[1:]
        jobs = payload.get("jobs") if isinstance(payload, dict) else []
        if not isinstance(jobs, list) or not jobs:
            empty = Adw.ActionRow(title="No background jobs have been queued.")
            empty.add_css_class("dim-label")
            self._job_group.add(empty)
            self._job_rows.append(empty)
            return
        for raw in jobs:
            if not isinstance(raw, dict):
                continue
            operation_id = str(raw.get("operation_id") or "")
            row = Adw.ActionRow(
                title=str(raw.get("state_label") or raw.get("state") or "Job"),
                subtitle=(
                    f"{raw.get('operation_type', '')} · attempt {raw.get('attempt_count', 0)} · "
                    f"chat {raw.get('chat_id', '—') or '—'}"
                ),
            )
            row.add_prefix(Gtk.Image.new_from_icon_name("emblem-documents-symbolic"))
            if raw.get("cancellable"):
                cancel = action_button("Cancel", "process-stop-symbolic")
                cancel.connect(
                    "clicked",
                    lambda _button, target=operation_id: self._mutate(f"/jobs/{target}/cancel", "Job cancelled."),
                )
                row.add_suffix(cancel)
            if raw.get("retryable"):
                retry = action_button("Retry", "view-refresh-symbolic", suggested=True)
                retry.connect(
                    "clicked",
                    lambda _button, target=operation_id: self._mutate(f"/jobs/{target}/retry", "Job re-queued."),
                )
                row.add_suffix(retry)
            self._job_group.add(row)
            self._job_rows.append(row)

    def _mutate(self, path: str, message: str) -> None:
        self._bridge.post_async(path, {}, lambda _payload: (self._notify(message), self.reload()), self._notify)

    def _show_change(self, change: WorkspaceChange) -> None:
        for row in getattr(self, "_detail_rows", []):
            self._detail_group.remove(row)
        self._detail_rows: list[Adw.PreferencesRow] = []
        view = Gtk.TextView()
        view.set_editable(False)
        view.set_monospace(True)
        view.set_wrap_mode(Gtk.WrapMode.NONE)
        buffer = view.get_buffer()
        buffer.set_text(change.diff or "(no textual diff)")
        _tag_diff_lines(buffer)
        scroller = Gtk.ScrolledWindow()
        scroller.set_min_content_height(320)
        scroller.set_child(view)
        body = Adw.ActionRow(title=change.path)
        body.add_suffix(scroller)
        self._detail_group.add(body)
        self._detail_rows.append(body)
        if change.diff_truncated:
            note = Adw.ActionRow(
                title="Diff truncated",
                subtitle="The stored diff is bounded; revert still restores the exact pre-change bytes.",
            )
            note.add_css_class("dim-label")
            self._detail_group.add(note)
            self._detail_rows.append(note)

    def _confirm_revert(self, change: WorkspaceChange) -> None:
        """Destructive revert always goes through a confirmation dialog (Q38)."""
        heading = f"Delete {change.path}?" if change.is_creation else f"Restore {change.path}?"
        body = (
            "Aira created this file, so reverting removes it from the chat VM."
            if change.is_creation
            else "Aira restores the exact bytes this file held before the change."
        )
        dialog = Adw.AlertDialog(heading=heading, body=f"{body} The chat's VM must be running.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("revert", "Revert")
        dialog.set_response_appearance("revert", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.connect("response", lambda _dialog, response: self._revert(change, response))
        dialog.present(self._parent)

    def _revert(self, change: WorkspaceChange, response: str) -> None:
        if response != "revert":
            return
        self._bridge.post_async(
            f"/conversations/{self.chat_id()}/workspace-changes/{change.change_id}/revert",
            {},
            lambda _payload: (self._notify(f"Reverted {change.path}."), self.reload()),
            self._notify,
        )


class ScheduledTasksContent(AiraPanelContent):
    """Scheduled chat prompts: create, pause, resume and delete (C23/Q72)."""

    heading = "Scheduled tasks"
    icon_name = "alarm-symbolic"

    def _build(self) -> None:
        form = Adw.PreferencesGroup(title="Schedule work in this chat")
        self._name = Adw.EntryRow(title="Task name")
        self._prompt = Adw.EntryRow(title="Prompt to send")
        self._interval = Adw.ComboRow(
            title="Repeat",
            model=Gtk.StringList.new([label for label, _seconds in _INTERVAL_CHOICES]),
        )
        self._interval.set_selected(1)
        form.add(self._name)
        form.add(self._prompt)
        form.add(self._interval)
        create = action_button("Schedule task", "list-add-symbolic", suggested=True)
        create.connect("clicked", self._create)
        create_row = Adw.ActionRow(title="Create")
        create_row.add_suffix(create)
        form.add(create_row)
        self.page.add(form)
        self._task_group = Adw.PreferencesGroup(title="All scheduled tasks")
        self.page.add(self._task_group)

    def reload(self) -> None:
        self._get("/scheduled-tasks", self._loaded)

    def _loaded(self, payload: Any) -> None:
        for row in getattr(self, "_task_rows", []):
            self._task_group.remove(row)
        self._task_rows: list[Adw.PreferencesRow] = []
        tasks = payload.get("tasks") if isinstance(payload, dict) else []
        rows = (
            [ScheduledTask.from_payload(raw) for raw in tasks if isinstance(raw, dict)]
            if isinstance(tasks, list)
            else []
        )
        if not rows:
            empty = Adw.ActionRow(title="Nothing is scheduled yet")
            empty.add_css_class("dim-label")
            self._task_group.add(empty)
            self._task_rows.append(empty)
            return
        for task in rows:
            row = Adw.ActionRow(
                title=task.name or task.task_id,
                subtitle=f"{task.interval_label} · {task.state} · next {task.next_run_at[:16] or '—'}",
            )
            row.add_prefix(Gtk.Image.new_from_icon_name("alarm-symbolic"))
            toggle = action_button(
                "Pause" if task.enabled else "Enable",
                "media-playback-pause-symbolic" if task.enabled else "media-playback-start-symbolic",
            )
            action = "pause" if task.enabled else "enable"
            toggle.connect(
                "clicked",
                lambda _button, target=task.task_id, verb=action: self._mutate(
                    f"/scheduled-tasks/{target}/{verb}", "Scheduled task updated."
                ),
            )
            row.add_suffix(toggle)
            remove = flat_icon_button("user-trash-symbolic", "Delete this scheduled task")
            remove.connect("clicked", lambda _button, target=task.task_id: self._delete(target))
            row.add_suffix(remove)
            self._task_group.add(row)
            self._task_rows.append(row)

    def _create(self, *_args: object) -> None:
        prompt = self._prompt.get_text().strip()
        if not prompt:
            self._notify("Enter the prompt this scheduled task should send.")
            return
        selected = int(self._interval.get_selected())
        interval = _INTERVAL_CHOICES[selected][1] if 0 <= selected < len(_INTERVAL_CHOICES) else 3600
        self._bridge.post_async(
            "/scheduled-tasks",
            {
                "chat_id": self.chat_id(),
                "prompt": prompt,
                "name": self._name.get_text().strip() or "Scheduled chat run",
                "interval_seconds": interval,
            },
            lambda _payload: (
                self._notify("Scheduled task created."),
                self._name.set_text(""),
                self._prompt.set_text(""),
                self.reload(),
            ),
            self._notify,
        )

    def _mutate(self, path: str, message: str) -> None:
        self._bridge.post_async(path, {}, lambda _payload: (self._notify(message), self.reload()), self._notify)

    def _delete(self, task_id: str) -> None:
        self._bridge.delete_async(
            f"/scheduled-tasks/{task_id}",
            lambda _payload: (self._notify("Scheduled task deleted."), self.reload()),
            self._notify,
        )


class BranchesContent(AiraPanelContent):
    """Reply branches: switch the active one, archive or restore subtrees (C24/Q74)."""

    heading = "Conversation branches"
    icon_name = "media-playlist-consecutive-symbolic"

    def reload(self) -> None:
        self._get(f"/conversations/{self.chat_id()}/branches", self._loaded)

    def _loaded(self, payload: Any) -> None:
        self._clear()
        branches = payload.get("branches") if isinstance(payload, dict) else []
        active = payload.get("active_parent_message_id") if isinstance(payload, dict) else None
        rows = [raw for raw in branches if isinstance(raw, dict)] if isinstance(branches, list) else []
        if not rows:
            self._empty("This chat has no alternative replies yet.")
            return
        for branch in rows:
            message_id = str(branch.get("message_id") or "")
            archived = bool(branch.get("archived"))
            is_active = isinstance(active, str) and active == message_id
            state = "active branch" if is_active else ("archived" if archived else "available")
            row = Adw.ActionRow(
                title=f"{branch.get('role', 'reply')} · #{branch.get('sequence', 0)}",
                subtitle=f"{state} · {str(branch.get('created_at') or '')[:16]}",
            )
            row.add_prefix(Gtk.Image.new_from_icon_name("media-playlist-consecutive-symbolic"))
            if not is_active and not archived:
                choose = action_button("Switch", "go-next-symbolic", suggested=True)
                choose.connect("clicked", lambda _button, target=message_id: self._switch(target))
                row.add_suffix(choose)
                archive = action_button("Archive", "view-hidden-symbolic")
                archive.connect("clicked", lambda _button, target=message_id: self._archive(target))
                row.add_suffix(archive)
            elif archived:
                restore = action_button("Restore", "edit-undo-symbolic")
                restore.connect("clicked", lambda _button, target=message_id: self._restore(target))
                row.add_suffix(restore)
            self._add(row)

    def _switch(self, message_id: str) -> None:
        self._bridge.post_async(
            f"/conversations/{self.chat_id()}/branches/select",
            {"message_id": message_id},
            lambda _payload: (self._notify("Active branch switched."), self._reload_messages()),
            self._notify,
        )

    def _archive(self, message_id: str) -> None:
        self._bridge.post_async(
            f"/conversations/{self.chat_id()}/branches/archive",
            {"message_id": message_id},
            lambda _payload: (self._notify("Branch archived."), self.reload()),
            self._notify,
        )

    def _restore(self, message_id: str) -> None:
        self._bridge.post_async(
            f"/conversations/{self.chat_id()}/branches/restore",
            {"message_id": message_id},
            lambda _payload: (self._notify("Branch restored."), self.reload()),
            self._notify,
        )

    def _reload_messages(self) -> None:
        opener = getattr(self._parent, "_reload_messages", None)
        if callable(opener):
            opener()
        self.reload()


class MemoryContent(AiraPanelContent):
    """Durable memory: browse, search, capture, approve, archive and restore (C26/Q63)."""

    heading = "Memories"
    icon_name = "user-bookmarks-symbolic"

    def _build(self) -> None:
        self._search_row = Adw.EntryRow(title="Search approved memory")
        self._search_row.connect("entry-activated", lambda _row: self._search())
        search_button = action_button("Search", "edit-find-symbolic")
        search_button.connect("clicked", lambda _button: self._search())
        self._search_row.add_suffix(search_button)
        self._add(self._search_row)
        self._archived = Adw.SwitchRow(
            title="Show archived nodes",
            subtitle="Archived memory stays hidden until it is restored while writes are on.",
        )
        self._archived.connect("notify::active", lambda *_args: self.reload())
        self._add(self._archived)
        self._write_group = Adw.PreferencesGroup(
            title="Write a memory node",
            description="Memory writes are opt-in. Enable them in Settings before capturing new notes.",
        )
        self._path = Adw.EntryRow(title="Virtual path")
        self._kind = Adw.ComboRow(
            title="Kind",
            model=Gtk.StringList.new(["note", "fact", "summary", "artifact", "skill", "connection", "task"]),
        )
        self._scope = Adw.ComboRow(title="Scope", model=Gtk.StringList.new(list(_SCOPE_CHOICES)))
        self._scope.connect("notify::selected", self._scope_selected)
        self._content = Gtk.TextView()
        self._content.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self._content.set_monospace(False)
        content_scroller = Gtk.ScrolledWindow()
        content_scroller.set_min_content_height(90)
        content_scroller.set_child(self._content)
        content_row = Adw.ActionRow(title="Content")
        content_row.add_suffix(content_scroller)
        for row in (self._path, self._kind, self._scope, content_row):
            self._write_group.add(row)
        capture = action_button("Save memory", "document-save-symbolic", suggested=True)
        capture.connect("clicked", self._capture)
        capture_row = Adw.ActionRow(title="Capture")
        capture_row.add_suffix(capture)
        self._write_group.add(capture_row)
        self._scope_selected()
        self.page.add(self._write_group)
        self._results_group = Adw.PreferencesGroup(title="Memory")
        self.page.add(self._results_group)

    def reload(self) -> None:
        params: dict[str, str] = {}
        query = self._search_row.get_text().strip()
        if query:
            params["q"] = query
        if self._archived.get_active():
            params["archived"] = "true"
        path = "/memory" if not params else f"/memory?{urlencode(params)}"
        self._get(path, self._loaded)

    def _search(self) -> None:
        self.reload()

    def _loaded(self, payload: Any) -> None:
        for row in getattr(self, "_result_rows", []):
            self._results_group.remove(row)
        self._result_rows: list[Adw.PreferencesRow] = []
        write_enabled = bool(payload.get("write_enabled")) if isinstance(payload, dict) else False
        self._write_enabled = write_enabled
        excerpt_enabled = bool(payload.get("excerpt_enabled")) if isinstance(payload, dict) else False
        self._write_group.set_description(
            "Memory writes are enabled. Prompt excerpt: " + ("on" if excerpt_enabled else "off") + "."
            if write_enabled
            else "Memory writes are opt-in. Enable them in Settings before capturing new notes."
        )
        nodes: list[MemoryNode] = []
        if isinstance(payload, dict) and payload.get("results"):
            nodes = [MemoryNode.from_payload(raw) for raw in payload["results"] if isinstance(raw, dict)]
        elif isinstance(payload, dict):
            nodes = list(MemoryNode.flatten(payload.get("tree")))
        if not nodes:
            empty = Adw.ActionRow(title="No durable memory matches")
            empty.add_css_class("dim-label")
            self._results_group.add(empty)
            self._result_rows.append(empty)
            return
        for node in nodes:
            subtitle = node.content[:160] if node.content else (
                f"{node.kind} · revision {node.revision} · {node.consent_state}"
            )
            if node.deleted:
                subtitle = f"Archived · {subtitle}"
            row = Adw.ActionRow(title=node.path or node.name or node.node_id, subtitle=subtitle)
            row.add_prefix(Gtk.Image.new_from_icon_name("user-bookmarks-symbolic"))
            if node.consent_state == "proposed" and not node.deleted:
                approve = action_button("Approve", "object-select-symbolic", suggested=True)
                approve.connect("clicked", lambda _button, target=node.node_id: self._approve(target))
                row.add_suffix(approve)
            history = flat_icon_button("document-open-recent-symbolic", "Revision history")
            history.connect("clicked", lambda _button, target=node.node_id: self._history(target))
            row.add_suffix(history)
            if node.deleted:
                restore = flat_icon_button("edit-undo-symbolic", "Restore this memory node")
                restore.set_sensitive(write_enabled)
                restore.connect("clicked", lambda _button, target=node.node_id: self._restore(target))
                row.add_suffix(restore)
            else:
                archive = flat_icon_button("user-trash-symbolic", "Archive this memory node")
                archive.connect("clicked", lambda _button, target=node.node_id: self._archive(target))
                row.add_suffix(archive)
            self._results_group.add(row)
            self._result_rows.append(row)

    def _memory_root(self) -> str:
        """The virtual root the selected memory scope allows (C26)."""
        index = int(self._scope.get_selected())
        scope = _SCOPE_CHOICES[index] if 0 <= index < len(_SCOPE_CHOICES) else "profile"
        return _memory_scope_root(scope, self.chat_id())

    def _scope_selected(self, *_args: object) -> None:
        """Name the allowed root and start the path inside it (C26)."""
        root = self._memory_root()
        self._path.set_title(f"Virtual path (inside {root}/)")
        current = self._path.get_text().strip()
        if not current.startswith(f"{root}/"):
            self._path.set_text(f"{root}/")

    def _capture(self, *_args: object) -> None:
        buffer = self._content.get_buffer()
        start, end = buffer.get_bounds()
        content = buffer.get_text(start, end, True).strip()
        path = self._path.get_text().strip()
        root = self._memory_root()
        if not path or path.rstrip("/") == root:
            self._notify(f"Choose a name inside {root}/ before saving memory.")
            return
        if not content:
            self._notify("Write the memory content before saving.")
            return
        kind_index = int(self._kind.get_selected())
        kinds = ["note", "fact", "summary", "artifact", "skill", "connection", "task"]
        scope_index = int(self._scope.get_selected())
        scope = _SCOPE_CHOICES[scope_index] if 0 <= scope_index < len(_SCOPE_CHOICES) else "profile"
        if scope != "profile":
            scope = f"{scope.removesuffix('s')}:{self.chat_id()}"
        self._bridge.post_async(
            "/memory",
            {
                "path": path,
                "scope": scope,
                "kind": kinds[kind_index] if 0 <= kind_index < len(kinds) else "note",
                "content": content,
            },
            lambda _payload: (self._notify("Memory node saved."), buffer.set_text(""), self.reload()),
            self._notify,
        )

    def _approve(self, node_id: str) -> None:
        self._bridge.post_async(
            f"/memory/{node_id}/approve",
            {},
            lambda _payload: (self._notify("Memory node approved."), self.reload()),
            self._notify,
        )

    def _archive(self, node_id: str) -> None:
        self._bridge.delete_async(
            f"/memory/{node_id}",
            lambda _payload: (self._notify("Memory node archived."), self.reload()),
            self._notify,
        )

    def _restore(self, node_id: str) -> None:
        self._bridge.post_async(
            f"/memory/{node_id}/restore",
            {},
            lambda _payload: (self._notify("Memory node restored."), self.reload()),
            self._notify,
        )

    def _history(self, node_id: str) -> None:
        self._bridge.get_async(
            f"/memory/{node_id}/history",
            lambda payload: self._show_history(node_id, payload),
            self._notify,
        )

    def _show_history(self, node_id: str, payload: Any) -> None:
        revisions = payload.get("revisions") if isinstance(payload, dict) else []
        dialog = Adw.AlertDialog(
            heading=f"Revision history · {node_id}",
            body=f"{len(revisions) if isinstance(revisions, list) else 0} stored revisions.",
        )
        dialog.add_response("close", "Close")
        dialog.present(self._parent)


def build_settings_page(
    definition: SettingsDefinition,
    current: Any,
    on_change: Callable[[str, Any], None],
) -> Adw.PreferencesRow | None:
    """Render a declared setting as a native row; unknown kinds are omitted."""
    title = definition.label or definition.key
    subtitle = definition.description[:160]
    if definition.boolean:
        row = Adw.SwitchRow(title=title, subtitle=subtitle)
        row.set_active(bool(current))
        row.connect("notify::active", lambda widget, _pspec: on_change(definition.key, widget.get_active()))
        return row
    if definition.choices:
        labels = [str(label) for _value, label in definition.choices]
        value_to_index = {value: index for index, (value, _label) in enumerate(definition.choices)}
        current_value = current if current is not None else definition.default
        row = Adw.ComboRow(title=title, subtitle=subtitle, model=Gtk.StringList.new(labels))
        if current_value in value_to_index:
            row.set_selected(value_to_index[current_value])
        elif definition.default in value_to_index:
            row.set_selected(value_to_index[definition.default])

        def _choice_changed(widget: Adw.ComboRow, _pspec: object) -> None:
            selected = int(widget.get_selected())
            if 0 <= selected < len(definition.choices):
                on_change(definition.key, definition.choices[selected][0])

        row.connect("notify::selected", _choice_changed)
        return row
    if definition.kind in {"int", "integer", "number", "float"}:
        minimum = definition.minimum if definition.minimum is not None else 0
        maximum = definition.maximum if definition.maximum is not None else 1_000_000
        row = Adw.SpinRow.new_with_range(minimum, maximum, 1 if definition.kind in {"int", "integer"} else 0.1)
        row.set_title(title)
        row.set_subtitle(subtitle)
        row.set_value(
            float(current)
            if isinstance(current, (int, float)) and not isinstance(current, bool)
            else float(definition.default or 0)
        )
        row.connect(
            "notify::value",
            lambda widget, _pspec: on_change(
                definition.key,
                int(widget.get_value()) if definition.kind in {"int", "integer"} else widget.get_value(),
            ),
        )
        return row
    if definition.kind in {"string", "str", "text", "url"}:
        row = Adw.EntryRow(title=title)
        row.set_text(str(current if current is not None else definition.default or ""))
        if hasattr(row, "set_show_apply_button"):
            row.set_show_apply_button(True)
            row.connect(
                "apply",
                lambda widget: on_change(
                    definition.key,
                    (widget.get_text() or None) if definition.nullable else widget.get_text(),
                ),
            )
        else:
            row.connect(
                "entry-activated",
                lambda widget: on_change(
                    definition.key,
                    (widget.get_text() or None) if definition.nullable else widget.get_text(),
                ),
            )
        return row
    if definition.kind in {"multiline_text", "long_text"}:
        effective_value = current if isinstance(current, str) else ("" if current is None else str(current))
        row = Adw.ExpanderRow(title=title, subtitle=subtitle)
        text_view = Gtk.TextView()
        text_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        text_view.set_monospace(True)
        buffer = text_view.get_buffer()
        buffer.set_text(effective_value)
        scroller = Gtk.ScrolledWindow()
        scroller.set_min_content_height(120)
        scroller.set_child(text_view)
        editor_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        editor_box.append(scroller)
        apply_button = action_button("Apply", "document-save-symbolic", suggested=True)

        def _apply_text(_button: Gtk.Button) -> None:
            start, end = buffer.get_bounds()
            value = buffer.get_text(start, end, True)
            on_change(definition.key, (value or None) if definition.nullable else value)

        apply_button.connect("clicked", _apply_text)
        editor_box.append(apply_button)
        editor_row = Adw.ActionRow()
        editor_row.set_child(editor_box)
        row.add_row(editor_row)
        return row
    return None


__all__ = [
    "AiraPanel",
    "AiraPanelContent",
    "BranchesContent",
    "GoalChip",
    "McpContent",
    "MemoryContent",
    "ScheduledTasksContent",
    "ToolPolicyContent",
    "WorkspaceContent",
    "action_button",
    "build_checklist_card",
    "build_plan_card",
    "build_settings_page",
    "flat_icon_button",
    "status_chip",
]
