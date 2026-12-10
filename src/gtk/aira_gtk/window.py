"""Aira's primary GTK4/libadwaita desktop window."""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from . import APP_ID, BUILD_ID
from .bridge_client import BridgeTransport, create_bridge
from .demo import DEMO_SLASH_COMMANDS, demo_requested
from .lens import AgentLens
from .markdown import to_pango
from .models import (
    ActivityFrame,
    AgentStep,
    Block,
    BlockSubtype,
    ChatMessage,
    Citation,
    Conversation,
    ConversationState,
    GuardNotice,
    MessageRole,
    PlanState,
    ProviderCatalogEntry,
    TodoItem,
    WorkspaceChange,
)
from .onboarding import OnboardingView
from .panels import (
    AiraPanel,
    AiraPanelContent,
    BranchesContent,
    GoalChip,
    ScheduledTasksContent,
    WorkspaceContent,
    build_checklist_card,
    build_plan_card,
)
from .settings import SettingsWindow
from .terminal import TerminalWindow

_LOG = logging.getLogger(__name__)
_SLASH_COMMANDS: tuple[tuple[str, str], ...] = (
    ("/plan", "Use a real plan-first provider context for this chat."),
    ("/skills", "Browse and explicitly activate validated local Markdown skills."),
    ("/shell", "Open the configured chat machine's interactive terminal."),
)
_COMMANDS = frozenset(command for command, _description in _SLASH_COMMANDS)


class AiraWindow(Adw.ApplicationWindow):
    """Native split-view workbench backed only by the local Aira bridge."""

    def __init__(self, application: Adw.Application, *, bridge: BridgeTransport | None = None) -> None:
        super().__init__(application=application, title="Aira Desktop")
        self.set_default_size(1120, 760)
        self.set_resizable(True)
        self.set_decorated(True)
        self.add_css_class("aira-window")
        # Inject the transport so a future frontend/backend can replace the local
        # bridge without coupling widget construction to a concrete backend.
        self.bridge = bridge if bridge is not None else create_bridge()
        # Demo mode (``aira --demo``) adds scripted runs to the composer menu so
        # the whole frontend can be exercised without a provider or a machine.
        self._demo_mode = demo_requested()
        self._slash_commands: tuple[tuple[str, str], ...] = (
            (*_SLASH_COMMANDS, *DEMO_SLASH_COMMANDS) if self._demo_mode else _SLASH_COMMANDS
        )
        self._commands = frozenset(command for command, _description in self._slash_commands)
        self.chat_id = f"chat-{uuid4().hex}"
        self.messages: list[ChatMessage] = []
        self.agent_steps: list[AgentStep] = []
        self.blocks: list[Block] = []
        self.conversations: list[Conversation] = []
        self._streaming_message: ChatMessage | None = None
        self._terminal: TerminalWindow | None = None
        self._history_visible = True
        self._lens_visible = False
        self._onboarding: OnboardingView | None = None
        self._settings_window: SettingsWindow | None = None
        self._active_conversation_persisted = False
        self._base_image_configured = False
        self._pending_user_message: ChatMessage | None = None
        self._attachments: list[dict[str, Any]] = []
        self._artifacts: list[dict[str, Any]] = []
        self._attachment_flows: list[Gtk.FlowBox] = []
        self._composer_send_buttons: dict[Gtk.TextView, Gtk.Button] = {}
        self._file_chooser: Gtk.FileChooserNative | None = None
        self._artifact_chooser: Gtk.FileChooserNative | None = None
        self._pending_artifact_export: tuple[dict[str, Any], bytes] | None = None
        self._slash_states: dict[Gtk.TextView, dict[str, Any]] = {}
        self._last_composer: Gtk.TextView | None = None
        self._skills_popover: Gtk.Popover | None = None
        self._skill_catalog_cache: dict[str, list[dict[str, Any]]] = {}
        self._skill_catalog_loading: set[str] = set()
        self._pending_approvals: list[dict[str, Any]] = []
        self._rebuilding_history = False
        self._skill_manager: Gtk.Window | None = None
        self._shortcuts_window: Gtk.ShortcutsWindow | None = None
        self._encrypted_session_active = False
        self._runtime_settings: dict[str, Any] = {}
        self._conversation_state = ConversationState()
        self._guards: list[GuardNotice] = []
        self._citations: list[Citation] = []
        self._panels: dict[str, AiraPanel] = {}
        key_palette = Gtk.EventControllerKey()
        key_palette.connect("key-pressed", self._palette_key)
        self.add_controller(key_palette)
        self._build_shell()
        self._load_startup()

    def close_transport(self) -> None:
        self.bridge.close()

    @property
    def encryption_session_active(self) -> bool:
        return self._encrypted_session_active

    @property
    def background_work_enabled(self) -> bool:
        return bool(self._runtime_settings.get("background_work.enabled", False))

    @property
    def has_active_work(self) -> bool:
        return self._streaming_message is not None or self._pending_user_message is not None

    def lock_encrypted_store_async(self, success: Callable[[], None], failure: Callable[[str], None]) -> None:
        """Request finite encrypted-session lock before the final native window closes."""
        self.bridge.post_async("/security/lock", {}, lambda _payload: success(), failure)

    def _build_shell(self) -> None:
        self._root_stack = Gtk.Stack()
        self._toast_overlay = Adw.ToastOverlay()
        self._toast_overlay.set_child(self._root_stack)
        self.set_content(self._toast_overlay)
        self._status_page = Adw.StatusPage(
            title="Starting Aira",
            description=(
                "Demo mode — preparing the in-memory frontend…"
                if self._demo_mode
                else "Preparing the secure local bridge…"
            ),
        )
        splash_icon = self._splash_icon()
        if splash_icon is not None:
            self._status_page.set_paintable(splash_icon)
        else:
            # Installed builds ship the same artwork in the hicolor icon theme.
            self._status_page.set_icon_name(APP_ID)
        self._status_spinner = Gtk.Spinner()
        self._status_spinner.start()
        self._status_page.set_child(self._status_spinner)
        self._root_stack.add_named(self._status_page, "starting")
        self._root_stack.add_named(self._build_workbench(), "workbench")
        self._root_stack.set_visible_child_name("starting")

    def _build_workbench(self) -> Gtk.Widget:
        """Adapt Alpaca's responsive overlay workbench to real Aira projections."""
        self._history_list = Gtk.ListBox()
        self._history_list.add_css_class("navigation-sidebar")
        self._history_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._history_list.connect("row-selected", self._conversation_selected)
        self._history_search = Gtk.SearchEntry()
        self._history_search.set_hexpand(True)
        self._history_search.set_tooltip_text("Search conversations")
        self._history_search.connect("search-changed", self._filter_history)
        # GNOME Builder's IdeSearchEntry layout, extracted from
        # /org/gnome/libide-gtk/ide-search-entry.ui: a find icon, the search
        # text, then a right-aligned (xalign 1, 6 chars wide, alpha 33000,
        # tabular-nums) info label — here the number of matching chats.
        # Builder's template sets placeholder "Search"; Aira's UI contract
        # bans placeholder text outright (test_gtk_ui_contract.py).
        self._history_search_count = Gtk.Label(xalign=1, width_chars=6)
        attributes = Pango.AttrList()
        attributes.insert(Pango.attr_foreground_alpha_new(33000))
        attributes.insert(Pango.attr_font_features_new("tnum"))
        self._history_search_count.set_attributes(attributes)
        self._history_search_count.set_visible(False)
        search_entry_box = Gtk.Box(spacing=6)
        search_entry_box.add_css_class("toolbar")
        search_entry_box.append(Gtk.Image(icon_name="edit-find-symbolic"))
        search_entry_box.append(self._history_search)
        search_entry_box.append(self._history_search_count)
        self._history_search_bar = Gtk.SearchBar()
        self._history_search_bar.set_key_capture_widget(self)
        self._history_search_bar.set_child(search_entry_box)
        history_scroll = Gtk.ScrolledWindow(vexpand=True)
        history_scroll.set_child(self._history_list)
        history_header = Adw.HeaderBar()
        history_header.set_show_start_title_buttons(False)
        history_header.set_show_end_title_buttons(False)
        new_conversation = self._action_button("New chat", "chat-message-new-symbolic", suggested=True)
        new_conversation.add_css_class("sidebar-new-chat")
        new_conversation.connect("clicked", self._new_chat)
        self._history_search_toggle = self._icon_button("edit-find-symbolic", "Search conversations")
        self._history_search_toggle.connect("clicked", self._toggle_history_search)
        history_header.pack_start(self._history_search_toggle)
        history_title = Gtk.Label(label="Aira")
        history_title.add_css_class("title")
        history_header.set_title_widget(history_title)
        self._chat_menu_button = Gtk.MenuButton(icon_name="view-more-symbolic", tooltip_text="Chat actions")
        self._chat_menu_button.add_css_class("flat")
        self._chat_menu_button.add_css_class("circular")
        self._install_chat_menu_actions()
        self._chat_menu_button.set_popover(self._build_chat_action_popover())
        history_header.pack_end(self._chat_menu_button)
        history_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        history_box.add_css_class("history-sidebar")
        history_box.append(history_header)
        history_box.append(new_conversation)
        history_box.append(self._history_search_bar)
        history_box.append(history_scroll)
        # One compact, consistently aligned bottom action row. Previously the
        # workspace/task/branch icons occupied a second row below Settings.
        footer = Gtk.FlowBox()
        footer.set_selection_mode(Gtk.SelectionMode.NONE)
        footer.set_homogeneous(True)
        footer.set_max_children_per_line(6)
        footer.set_column_spacing(2)
        footer.set_row_spacing(2)
        footer.add_css_class("history-footer")
        terminal_button = self._icon_button("utilities-terminal-symbolic", "Open interactive terminal")
        terminal_button.set_visible(False)
        terminal_button.connect("clicked", self._open_terminal)
        self._terminal_button = terminal_button
        settings_button = self._icon_button("emblem-system-symbolic", "Open settings")
        settings_button.connect("clicked", self._open_settings)
        skills_button = self._icon_button("view-list-symbolic", "Open Skill Manager", fallback_icon_name="folder-symbolic")
        skills_button.connect("clicked", self._open_skill_manager)
        footer.insert(terminal_button, -1)
        footer.insert(settings_button, -1)
        footer.insert(skills_button, -1)
        for icon, tooltip, handler in (
            ("mail-attachment-symbolic", "Workspace and background work", lambda: self._open_panel("workspace")),
            ("appointment-time-symbolic", "Scheduled tasks", lambda: self._open_panel("scheduled")),
            ("media-playlist-shuffle-symbolic", "Branches", lambda: self._open_panel("branches")),
        ):
            button = self._icon_button(icon, tooltip)
            button.connect("clicked", lambda _button, target=handler: target())
            footer.insert(button, -1)
        history_box.append(footer)
        self._usage_card = Gtk.Button(tooltip_text="Open provider usage details")
        self._usage_card.add_css_class("flat")
        self._usage_card.add_css_class("usage-card")
        self._usage_label = Gtk.Label(label="Provider usage unavailable", xalign=0)
        self._usage_label.set_wrap(True)
        self._usage_card.set_child(self._usage_label)
        self._usage_card.connect("clicked", self._open_usage_details)
        history_box.append(self._usage_card)
        self._provider_status: dict[str, Any] = {}

        self._navigation = Adw.OverlaySplitView()
        self._navigation.set_min_sidebar_width(220)
        self._navigation.set_max_sidebar_width(360)
        self._navigation.set_sidebar_width_fraction(0.26)
        self._navigation.set_enable_hide_gesture(True)
        self._navigation.set_enable_show_gesture(True)
        self._navigation.set_show_sidebar(True)
        self._navigation.set_sidebar(history_box)
        self._navigation.set_content(self._build_lens_split())
        self._navigation.connect("notify::show-sidebar", self._sidebar_visibility_changed, "history")
        self._work_split.connect("notify::show-sidebar", self._sidebar_visibility_changed, "lens")
        return self._navigation

    def _build_lens_split(self) -> Gtk.Widget:
        self._chat_view = self._build_chat_view()
        self._lens = AgentLens(self._request_timeline)
        self._work_split = Adw.OverlaySplitView()
        self._work_split.set_sidebar_position(Gtk.PackType.END)
        self._work_split.set_min_sidebar_width(280)
        self._work_split.set_max_sidebar_width(560)
        self._work_split.set_sidebar_width_fraction(0.38)
        self._work_split.set_enable_hide_gesture(True)
        self._work_split.set_enable_show_gesture(True)
        self._work_split.set_show_sidebar(False)
        self._work_split.set_sidebar(self._lens.widget)
        self._work_split.set_content(self._chat_view)
        return self._work_split

    def _build_chat_view(self) -> Gtk.Widget:
        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_show_start_title_buttons(True)
        header.set_show_end_title_buttons(True)
        host_layout = os.environ.get("AIRA_HOST_BUTTON_LAYOUT", "").strip().strip("'")
        if host_layout and all(part.strip() for side in host_layout.split(":", 1) for part in side.split(",") if part.strip()):
            header.set_decoration_layout(host_layout)
        title = Gtk.Label(label="Aira")
        title.add_css_class("title")
        title_box = Gtk.Box(spacing=6)
        title_box.set_valign(Gtk.Align.CENTER)
        title_box.append(title)
        self._demo_chip = Gtk.Label(label="Demo")
        self._demo_chip.add_css_class("status-chip")
        self._demo_chip.set_tooltip_text("Demo mode: everything on screen lives in memory only")
        self._demo_chip.set_visible(self._demo_mode)
        title_box.append(self._demo_chip)
        header.set_title_widget(title_box)
        history_button = self._icon_button("sidebar-show-symbolic", "Show or hide chat history")
        history_button.connect("clicked", self._toggle_history)
        header.pack_start(history_button)
        lens_button = self._icon_button("sidebar-show-right-symbolic", "Show or hide the agent lens")
        lens_button.connect("clicked", self._toggle_lens)
        self._model_menu_button = Gtk.MenuButton(tooltip_text="Select chat model")
        self._model_menu_button.add_css_class("pill")
        self._model_menu_button.set_sensitive(False)
        self._model_label = Gtk.Label(label="No model")
        self._model_label.set_ellipsize(Pango.EllipsizeMode.END)
        self._model_menu_button.set_child(self._model_label)
        self._model_action = Gio.SimpleAction.new("select-model", GLib.VariantType.new("s"))
        self._model_action.connect("activate", self._model_selected)
        self.add_action(self._model_action)
        self._goal_chip = GoalChip(self.bridge, self._show_toast, lambda: self.chat_id)
        self._goal_chip.set_visible(False)
        # Checklist, plan review and pending approvals are answered inside the
        # transcript (cards + composer), so the header only carries the model
        # switcher, the goal chip and the lens toggle.
        chrome = (
            lens_button,
            self._model_menu_button,
            self._goal_chip,
        )
        for button in chrome:
            header.pack_end(button)
        toolbar.add_top_bar(header)

        self._chat_stack = Gtk.Stack()
        self._chat_stack.add_named(self._build_empty_chat(), "empty")
        self._chat_stack.add_named(self._build_active_chat(), "active")
        toolbar.set_content(self._chat_stack)
        return toolbar

    def _install_chat_menu_actions(self) -> None:
        """Register only real, native GTK menu actions for the chat header."""
        for name, callback in (
            ("new-window", self._request_new_window),
            ("new-chat", self._new_chat),
            ("open-settings", self._open_settings),
            ("show-shortcuts", self._show_shortcuts),
            ("rename-chat", self._rename_current_chat),
            ("duplicate-chat", self._duplicate_current_chat),
            ("export-chat", self._export_current_chat),
            ("import-chat", self._import_chat),
            ("remove-chat", self._confirm_remove_current_chat),
            ("about", self._show_about),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _action, _parameter, handler=callback: handler())
            self.add_action(action)
        self._appearance_menu_action = Gio.SimpleAction.new("set-appearance", GLib.VariantType.new("s"))
        self._appearance_menu_action.connect("activate", self._set_appearance_from_menu)
        self.add_action(self._appearance_menu_action)
        self._density_menu_action = Gio.SimpleAction.new("set-chat-density", GLib.VariantType.new("s"))
        self._density_menu_action.connect("activate", self._set_chat_density_from_menu)
        self.add_action(self._density_menu_action)

    def _toggle_history_search(self, *_args: object) -> None:
        """Toggle the window-owned history search bar only while it remains attached."""
        search_bar = self._history_search_bar
        if search_bar.get_parent() is None:
            _LOG.debug("history_search_toggle_ignored reason=detached")
            return
        search_bar.set_search_mode(not search_bar.get_search_mode())

    def _build_chat_action_popover(self) -> Gtk.Popover:
        popover = Gtk.Popover()
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        body.set_margin_top(6)
        body.set_margin_bottom(6)
        body.set_margin_start(6)
        body.set_margin_end(6)
        theme = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, halign=Gtk.Align.CENTER)
        theme.set_margin_top(6)
        theme.set_margin_bottom(8)
        self._menu_theme_buttons: dict[str, Gtk.ToggleButton] = {}
        self._syncing_menu_theme = False
        for value, tooltip in (("system", "Use system appearance"), ("light", "Use light appearance"), ("dark", "Use dark appearance")):
            button = Gtk.ToggleButton(tooltip_text=tooltip)
            button.add_css_class("appearance-swatch")
            button.add_css_class(f"appearance-swatch-{value}")
            button.set_child(Gtk.Box())
            button.connect("toggled", self._menu_theme_toggled, value)
            self._menu_theme_buttons[value] = button
            theme.append(button)
        body.append(theme)
        size = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14, halign=Gtk.Align.CENTER)
        decrease = self._icon_button("list-remove-symbolic", "Make chats smaller")
        decrease.add_css_class("circular")
        decrease.connect("clicked", lambda *_: self._dismiss_popover_then(popover, lambda: self._step_chat_density(-1)))
        self._chat_size_label = Gtk.Label(label="100%")
        self._chat_size_label.set_width_chars(5)
        self._chat_size_label.set_halign(Gtk.Align.CENTER)
        increase = self._icon_button("list-add-symbolic", "Make chats larger")
        increase.add_css_class("circular")
        increase.connect("clicked", lambda *_: self._dismiss_popover_then(popover, lambda: self._step_chat_density(1)))
        size.append(decrease)
        size.append(self._chat_size_label)
        size.append(increase)
        body.append(size)
        body.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        # Keyboard Shortcuts and About Aira live in this menu, under the chat
        # actions, instead of taking up pinned sidebar slots.
        for label, callback in (
            ("New Window", self._request_new_window),
            ("New Chat", self._new_chat),
            ("Rename Chat", self._rename_current_chat),
            ("Duplicate Chat", self._duplicate_current_chat),
            ("Export Chat", self._export_current_chat),
            ("Import Chat", self._import_chat),
            ("Remove Chat", self._confirm_remove_current_chat),
            ("Keyboard Shortcuts", self._show_shortcuts),
            ("About Aira", self._show_about),
        ):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            action = Gtk.Button(hexpand=True, halign=Gtk.Align.FILL)
            action_label = Gtk.Label(label=label, xalign=0, hexpand=True)
            action_label.set_halign(Gtk.Align.FILL)
            action_label.set_justify(Gtk.Justification.LEFT)
            action.set_child(action_label)
            action.add_css_class("flat")
            action.add_css_class("chat-menu-action")
            if label == "Remove Chat":
                action.add_css_class("destructive-action")
            action.connect("clicked", lambda _button, handler=callback: self._dismiss_popover_then(popover, handler))
            row.append(action)
            body.append(row)
        # Smart menu: clamp the popover height and let it scroll when the
        # screen cannot show every row at once.
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_propagate_natural_height(True)
        scroll.set_max_content_height(520)
        scroll.set_child(body)
        popover.set_child(scroll)
        return popover

    def _dismiss_popover_then(self, popover: Gtk.Popover, callback: callable) -> None:
        """Dismiss a custom menu before opening a dialog, chooser, or follow-on action."""
        popover.popdown()
        callback()

    def _menu_theme_toggled(self, button: Gtk.ToggleButton, value: str) -> None:
        if self._syncing_menu_theme:
            return
        if not button.get_active():
            self._syncing_menu_theme = True
            button.set_active(True)
            self._syncing_menu_theme = False
            return
        self._syncing_menu_theme = True
        for candidate, other in self._menu_theme_buttons.items():
            if candidate != value:
                other.set_active(False)
        self._syncing_menu_theme = False
        popover = self._chat_menu_button.get_popover()
        if isinstance(popover, Gtk.Popover):
            self._dismiss_popover_then(popover, lambda: self._set_menu_appearance(value))
        else:
            self._set_menu_appearance(value)

    def _sync_menu_appearance(self, value: str) -> None:
        if value not in self._menu_theme_buttons:
            value = "system"
        self._syncing_menu_theme = True
        for candidate, button in self._menu_theme_buttons.items():
            button.set_active(candidate == value)
        self._syncing_menu_theme = False

    def _show_shortcuts(self, *_args: object) -> None:
        if self._shortcuts_window is not None:
            self._shortcuts_window.present()
            return
        guide = Gtk.ShortcutsWindow(transient_for=self, modal=True)
        section = Gtk.ShortcutsSection(section_name="aira", title="Aira Desktop")
        chat_group = Gtk.ShortcutsGroup(title="Chats")
        for title, accelerator in (
            ("New chat", "<Primary>n"),
            ("New window", "<Primary><Shift>n"),
            ("Open Settings", "<Primary>comma"),
            ("Show keyboard shortcuts", "<Primary>question"),
        ):
            chat_group.add_shortcut(Gtk.ShortcutsShortcut(title=title, accelerator=accelerator))
        section.add_group(chat_group)
        composer_group = Gtk.ShortcutsGroup(title="Writing")
        composer_group.add_shortcut(Gtk.ShortcutsShortcut(title="Send message", accelerator="<Primary>Return"))
        composer_group.add_shortcut(Gtk.ShortcutsShortcut(title="Insert a new line", accelerator="<Shift>Return"))
        section.add_group(composer_group)
        guide.set_child(section)
        guide.connect("destroy", self._shortcuts_window_destroyed)
        self._shortcuts_window = guide
        guide.present()

    def _shortcuts_window_destroyed(self, _guide: Gtk.ShortcutsWindow) -> None:
        self._shortcuts_window = None

    def _set_menu_appearance(self, value: str) -> None:
        self.bridge.put_async("/settings", {"values": {"appearance.theme": value}}, lambda _payload: self._appearance_saved(value), self._show_toast)

    def _step_chat_density(self, direction: int) -> None:
        options = ("compact", "comfortable", "spacious")
        current = next((item for item in options if self._history_list.has_css_class(f"chat-density-{item}")), "comfortable")
        value = options[max(0, min(len(options) - 1, options.index(current) + direction))]
        self.bridge.put_async("/settings", {"values": {"appearance.chat_density": value}}, lambda _payload: self._chat_density_saved(value), self._show_toast)

    def _request_new_window(self) -> None:
        application = self.get_application()
        create_window = getattr(application, "open_new_window", None)
        if callable(create_window):
            create_window()

    def _set_appearance_from_menu(self, _action: Gio.SimpleAction, parameter: GLib.Variant) -> None:
        value = parameter.get_string()
        if value not in {"system", "light", "dark"}:
            return
        self.bridge.put_async(
            "/settings", {"values": {"appearance.theme": value}},
            lambda _payload: self._appearance_saved(value), self._show_toast,
        )

    def _appearance_saved(self, value: str) -> None:
        self._sync_menu_appearance(value)
        application = self.get_application()
        apply_theme = getattr(application, "apply_theme", None)
        if callable(apply_theme):
            apply_theme(value)
        self._show_toast(f"Appearance set to {value}.")

    def _set_chat_density_from_menu(self, _action: Gio.SimpleAction, parameter: GLib.Variant) -> None:
        value = parameter.get_string()
        if value not in {"compact", "comfortable", "spacious"}:
            return
        self.bridge.put_async(
            "/settings", {"values": {"appearance.chat_density": value}},
            lambda _payload: self._chat_density_saved(value), self._show_toast,
        )

    def _chat_density_saved(self, value: str) -> None:
        self._apply_chat_density(value)
        self._show_toast(f"Chats size set to {value}.")

    def _apply_chat_density(self, value: str) -> None:
        for density in ("compact", "comfortable", "spacious"):
            self._history_list.remove_css_class(f"chat-density-{density}")
        self._history_list.add_css_class(f"chat-density-{value}")
        label = getattr(self, "_chat_size_label", None)
        if label is not None:
            label.set_label({"compact": "80%", "comfortable": "100%", "spacious": "120%"}[value])

    @staticmethod
    def _splash_icon() -> Any | None:
        """The app icon shown above the splash text, loaded from the bundled artwork."""
        asset = Path(__file__).with_name("resources") / "io.github.aira_desktop.Gtk.svg"
        if not asset.is_file():
            return None
        try:
            image = Gtk.Image.new_from_file(str(asset))
        except Exception as error:  # A missing SVG loader must not block startup.
            _LOG.debug("splash icon could not be loaded: %s", error)
            return None
        return image.get_paintable()

    @staticmethod
    def _boxed_row_list(*rows: Adw.PreferencesRow) -> Gtk.ListBox:
        """Wrap preference rows in the list container libadwaita requires.

        ``Adw.PreferencesRow`` subclasses may only live inside a ``Gtk.ListBox``;
        placing one directly in a ``Gtk.Box`` is a widget-hierarchy error that GTK
        reports as a warning and renders unpredictably.
        """
        listing = Gtk.ListBox()
        listing.set_selection_mode(Gtk.SelectionMode.NONE)
        listing.add_css_class("boxed-list")
        for row in rows:
            listing.append(row)
        return listing

    @staticmethod
    def _icon_button(icon_name: str, tooltip: str, *, fallback_icon_name: str = "emblem-system-symbolic") -> Gtk.Button:
        """Create a native icon button with a theme-availability fallback."""
        display = Gdk.Display.get_default()
        if display is not None:
            icon_theme = Gtk.IconTheme.get_for_display(display)
            if not icon_theme.has_icon(icon_name):
                icon_name = fallback_icon_name
        button = Gtk.Button(icon_name=icon_name, tooltip_text=tooltip)
        button.add_css_class("flat")
        button.add_css_class("circular")
        return button

    @staticmethod
    def _action_button(label: str, icon_name: str, *, suggested: bool = False) -> Gtk.Button:
        button = Gtk.Button()
        content = Adw.ButtonContent()
        content.set_label(label)
        content.set_icon_name(icon_name)
        button.set_child(content)
        button.add_css_class("pill")
        if suggested:
            button.add_css_class("suggested-action")
        return button

    def _build_empty_chat(self) -> Gtk.Widget:
        centered = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        centered.set_halign(Gtk.Align.CENTER)
        centered.set_valign(Gtk.Align.CENTER)
        centered.add_css_class("empty-chat")
        title = Gtk.Label(label="How can Aira help?")
        title.add_css_class("title-1")
        title.set_wrap(True)
        subtitle = Gtk.Label(label="Plan, build, investigate, and work in the selected local workspace.", wrap=True)
        subtitle.add_css_class("dim-label")
        subtitle.set_justify(Gtk.Justification.CENTER)
        self._empty_composer = self._composer("Message Aira…")
        centered.append(title)
        centered.append(subtitle)
        centered.append(self._empty_composer)
        return centered

    def _build_active_chat(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.add_css_class("chat-surface")
        self._message_list = Gtk.ListBox()
        self._message_list.add_css_class("message-list")
        self._message_list.set_selection_mode(Gtk.SelectionMode.NONE)
        scroll = Gtk.ScrolledWindow()
        scroll.set_vexpand(True)
        scroll.set_child(self._message_list)
        self._active_composer = self._composer("Message Aira… Use /plan, /skills, or /shell")
        self._active_composer_input = self._find_composer_input(self._active_composer)
        box.append(scroll)
        box.append(self._active_composer)
        status = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        status.add_css_class("status-line")
        self._vm_status_label = Gtk.Label(label="VM: idle", halign=Gtk.Align.START)
        self._vm_status_label.add_css_class("caption")
        self._tool_status_label = Gtk.Label(label="Tool: —", halign=Gtk.Align.START)
        self._tool_status_label.add_css_class("caption")
        self._tokens_status_label = Gtk.Label(label="Tokens: —", halign=Gtk.Align.END, hexpand=True)
        self._tokens_status_label.add_css_class("caption")
        self._tokens_status_label.set_xalign(1)
        status.append(self._vm_status_label)
        status.append(self._tool_status_label)
        status.append(self._tokens_status_label)
        box.append(status)
        return box

    @staticmethod
    def _find_composer_input(container: Gtk.Widget) -> Gtk.TextView | None:
        """Locate the text view inside a composer container (keyboard and harness entry)."""
        child = container.get_first_child()
        while child is not None:
            if isinstance(child, Gtk.TextView):
                return child
            found = AiraWindow._find_composer_input(child)
            if found is not None:
                return found
            child = child.get_next_sibling()
        return None

    def _composer(self, hint: str) -> Gtk.Widget:
        container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        attachment_flow = Gtk.FlowBox()
        attachment_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        attachment_flow.set_row_spacing(4)
        attachment_flow.set_column_spacing(4)
        attachment_flow.set_max_children_per_line(8)
        attachment_flow.set_visible(False)
        self._attachment_flows.append(attachment_flow)
        container.append(attachment_flow)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        card.add_css_class("composer-card")
        text_view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        text_view.add_css_class("composer-input")
        text_view.set_hexpand(True)
        text_view.set_vexpand(False)
        # "/" input is the whole command surface; the tooltip names what this
        # chat accepts instead of a menu button the user has to discover.
        text_view.set_tooltip_text("Type a command: " + " ".join(command for command, _description in self._slash_commands))
        text_view.get_buffer().set_text("")
        text_view.set_name("composer-text")
        text_view.set_monospace(False)
        text_view.set_margin_top(6)
        text_view.set_margin_bottom(6)
        text_view.set_margin_start(6)
        text_view.set_margin_end(6)
        attachment_button = Gtk.MenuButton(icon_name="list-add-symbolic", tooltip_text="Attach a file, directory, or Git repository")
        attachment_button.add_css_class("flat")
        attachment_button.add_css_class("circular")
        attachment_button.add_css_class("composer-utility")
        attachment_button.set_popover(self._build_attachment_popover())
        self._last_composer = text_view
        self._build_slash_menu(text_view)
        text_view.get_buffer().connect("changed", self._composer_changed, text_view)
        send = self._action_button("Send", "mail-send-symbolic", suggested=True)
        send.set_valign(Gtk.Align.END)
        send.connect("clicked", self._send_from_composer, text_view)
        send.set_sensitive(False)
        self._composer_send_buttons[text_view] = send
        key = Gtk.EventControllerKey()
        key.connect("key-pressed", self._composer_key, text_view)
        text_view.add_controller(key)
        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        controls.add_css_class("composer-controls")
        controls.append(attachment_button)
        spacer = Gtk.Box(hexpand=True)
        controls.append(spacer)
        controls.append(send)
        card.append(text_view)
        card.append(controls)
        card.set_tooltip_text(hint)
        container.append(card)
        return container

    def _build_attachment_popover(self) -> Gtk.Popover:
        popover = Gtk.Popover()
        actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        actions.set_margin_top(6)
        actions.set_margin_bottom(6)
        actions.set_margin_start(6)
        actions.set_margin_end(6)
        for label, icon, callback in (
            ("Attach file", "document-open-symbolic", self._choose_attachment_file),
            ("Attach directory", "folder-open-symbolic", self._choose_attachment_directory),
            ("Clone Git repository", "folder-remote-symbolic", self._prompt_git_attachment),
        ):
            button = self._action_button(label, icon)
            button.connect("clicked", lambda _button, handler=callback: self._dismiss_popover_then(popover, handler))
            actions.append(button)
        popover.set_child(actions)
        return popover

    def _build_slash_menu(self, text_view: Gtk.TextView) -> None:
        """Inline slash-command completion anchored to the composer.

        Typing "/" *is* the menu: an autocomplete popover lists the commands and
        the matching skills as they are typed, so the composer needs no menu
        button. Tab completes the highlighted row, Up/Down move it, Escape
        closes it, and a click completes the row that was clicked.
        """
        popover = Gtk.Popover()
        popover.set_parent(text_view)
        popover.set_position(Gtk.PositionType.TOP)
        popover.set_autohide(True)
        rows = Gtk.ListBox()
        rows.set_selection_mode(Gtk.SelectionMode.SINGLE)
        rows.set_activate_on_single_click(True)
        rows.connect("row-activated", lambda _rows, row: self._slash_row_activated(text_view, row))
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_max_content_height(280)
        scroll.set_propagate_natural_height(True)
        scroll.set_child(rows)
        popover.set_child(scroll)
        self._slash_states[text_view] = {
            "popover": popover,
            "rows": rows,
            "matches": self._slash_commands,
        }

    def _set_slash_matches(self, text_view: Gtk.TextView, matches: tuple[tuple[str, str], ...]) -> None:
        """Point the inline slash menu at the given matches and show or hide it."""
        state = self._slash_states.get(text_view)
        if state is None:
            return
        state["matches"] = matches
        rows: Gtk.ListBox = state["rows"]
        while child := rows.get_first_child():
            rows.remove(child)
        for title, description in matches:
            row = Gtk.ListBoxRow()
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            box.set_margin_top(6)
            box.set_margin_bottom(6)
            box.set_margin_start(8)
            box.set_margin_end(8)
            label = Gtk.Label(label=title, xalign=0)
            box.append(label)
            if description:
                hint = Gtk.Label(label=description, xalign=0, wrap=True)
                hint.add_css_class("dim-label")
                box.append(hint)
            row.set_child(box)
            rows.append(row)
        first = rows.get_row_at_index(0)
        if first is not None:
            rows.select_row(first)
        popover: Gtk.Popover = state["popover"]
        # ``popup()`` needs the composer to be inside a window, but not to be
        # laid out yet: a composer GTK has not mapped still tracks its matches
        # so Tab/Up/Down keep working, and pops the list once it is shown.
        if matches and text_view.get_root() is not None:
            if not popover.get_visible():
                popover.popup()
        else:
            popover.popdown()

    def _slash_row_activated(self, text_view: Gtk.TextView, row: Gtk.ListBoxRow) -> None:
        state = self._slash_states.get(text_view)
        if state is None:
            return
        index = row.get_index()
        matches: tuple[tuple[str, str], ...] = state["matches"]
        if 0 <= index < len(matches):
            self._complete_slash_command(text_view, matches[index][0])

    @staticmethod
    def _slash_prefix(text: str) -> str | None:
        """Return an active first-token slash prefix, or no completion context."""
        if not text.startswith("/") or any(character.isspace() for character in text):
            return None
        return text.casefold()

    def _matching_slash_commands(self, prefix: str) -> tuple[tuple[str, str], ...]:
        return tuple(item for item in self._slash_commands if item[0].startswith(prefix))

    @staticmethod
    def _skills_argument_prefix(text: str) -> str | None:
        if not text.startswith("/skills "):
            return None
        value = text[len("/skills ") :]
        if any(character.isspace() for character in value):
            return None
        return value.casefold()

    def _load_skill_suggestions(self, text_view: Gtk.TextView) -> None:
        if self.chat_id in self._skill_catalog_cache or self.chat_id in self._skill_catalog_loading:
            return
        requested_chat_id = self.chat_id
        self._skill_catalog_loading.add(requested_chat_id)
        self.bridge.get_async(
            f"/skills/{requested_chat_id}",
            lambda payload: self._skill_suggestion_catalog_loaded(text_view, requested_chat_id, payload),
            lambda _message: self._skill_suggestion_catalog_failed(text_view, requested_chat_id),
        )

    def _skill_suggestion_catalog_loaded(self, text_view: Gtk.TextView, requested_chat_id: str, payload: Any) -> None:
        self._skill_catalog_loading.discard(requested_chat_id)
        if requested_chat_id != self.chat_id:
            return
        skills = payload.get("skills") if isinstance(payload, dict) else []
        self._skill_catalog_cache[requested_chat_id] = [item for item in skills if isinstance(item, dict)]
        self._refresh_skill_suggestions_from_buffer(text_view)

    def _skill_suggestion_catalog_failed(self, text_view: Gtk.TextView, requested_chat_id: str) -> None:
        self._skill_catalog_loading.discard(requested_chat_id)
        if requested_chat_id == self.chat_id:
            self._refresh_skill_suggestions_from_buffer(text_view)

    def _refresh_skill_suggestions_from_buffer(self, text_view: Gtk.TextView) -> None:
        buffer = text_view.get_buffer()
        text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)
        prefix = self._skills_argument_prefix(text)
        if prefix is not None:
            self._refresh_skill_suggestions(text_view, prefix)

    def _refresh_skill_suggestions(self, text_view: Gtk.TextView, prefix: str) -> None:
        rows: list[tuple[str, str]] = []
        for skill in self._skill_catalog_cache.get(self.chat_id, []):
            skill_id = skill.get("id")
            description = skill.get("description")
            matches = isinstance(skill_id, str) and isinstance(description, str)
            if not matches or not skill_id.casefold().startswith(prefix):
                continue
            status = "Active — " if bool(skill.get("active")) else ""
            rows.append((f"/skills {skill_id}", f"{status}{description}"))
        self._set_slash_matches(text_view, tuple(rows))

    def _refresh_slash_suggestions(self, text_view: Gtk.TextView, prefix: str) -> None:
        self._set_slash_matches(text_view, self._matching_slash_commands(prefix))

    def _composer_changed(self, buffer: Gtk.TextBuffer, text_view: Gtk.TextView) -> None:
        text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)
        send_button = self._composer_send_buttons.get(text_view)
        if send_button is not None:
            send_button.set_sensitive(bool(text.strip()) and self._streaming_message is None)
        skill_prefix = self._skills_argument_prefix(text)
        if skill_prefix is not None:
            self._load_skill_suggestions(text_view)
            self._refresh_skill_suggestions(text_view, skill_prefix)
            return
        prefix = self._slash_prefix(text)
        if prefix is None:
            self._set_slash_matches(text_view, self._slash_commands)
            return
        self._refresh_slash_suggestions(text_view, prefix)

    def _complete_slash_command(self, text_view: Gtk.TextView, command: str) -> None:
        """Fill the composer with the chosen command.

        The work is deferred to the next main-loop iteration: this runs from a
        popover row's own activation (or from the key controller), and editing
        the buffer plus rebuilding the row list inside that emission re-enters
        GTK.  The real-runtime interaction harness reproduces that re-entrance
        if the completion is done synchronously.
        """
        GLib.idle_add(self._apply_slash_completion, text_view, command)
        GLib.idle_add(self._restore_composer_focus, text_view)

    def _apply_slash_completion(self, text_view: Gtk.TextView, command: str) -> bool:
        text_view.get_buffer().set_text(f"{command} ")
        return False

    @staticmethod
    def _restore_composer_focus(text_view: Gtk.TextView) -> bool:
        text_view.grab_focus()
        return False

    def _choose_attachment_file(self, *_args: object) -> None:
        chooser = Gtk.FileChooserNative.new("Attach file", self, Gtk.FileChooserAction.OPEN, "Attach", "Cancel")
        chooser.set_transient_for(self)
        chooser.connect("response", self._attachment_file_response)
        self._file_chooser = chooser
        chooser.show()

    def _attachment_file_response(self, chooser: Gtk.FileChooserNative, response: int) -> None:
        self._file_chooser = None
        try:
            file = chooser.get_file() if response == Gtk.ResponseType.ACCEPT else None
            path = file.get_path() if file is not None else None
            if path:
                self.bridge.post_async("/attachments/file", {"chat_id": self.chat_id, "path": path}, self._attachment_staged, self._show_toast)
        finally:
            chooser.destroy()

    def _choose_attachment_directory(self, *_args: object) -> None:
        chooser = Gtk.FileChooserNative.new("Attach directory", self, Gtk.FileChooserAction.SELECT_FOLDER, "Attach", "Cancel")
        chooser.set_transient_for(self)
        chooser.connect("response", self._attachment_directory_response)
        self._file_chooser = chooser
        chooser.show()

    def _attachment_directory_response(self, chooser: Gtk.FileChooserNative, response: int) -> None:
        self._file_chooser = None
        try:
            file = chooser.get_file() if response == Gtk.ResponseType.ACCEPT else None
            path = file.get_path() if file is not None else None
            if path:
                self.bridge.post_async("/attachments/directory", {"chat_id": self.chat_id, "path": path}, self._attachment_staged, self._show_toast)
        finally:
            chooser.destroy()

    def _prompt_git_attachment(self, *_args: object) -> None:
        entry = Gtk.Entry()
        entry.set_hexpand(True)
        entry.set_tooltip_text("Enter an HTTPS or SSH repository URL without embedded credentials.")
        dialog = Adw.AlertDialog.new("Clone Git repository", "Attach an HTTPS or SSH repository URL without embedded credentials.")
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("attach", "Clone and attach")
        dialog.set_response_appearance("attach", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("attach")
        dialog.connect("response", self._git_attachment_response, entry)
        dialog.present(self)

    def _git_attachment_response(self, _dialog: Adw.AlertDialog, response: str, entry: Gtk.Entry) -> None:
        if response != "attach":
            return
        repository_url = entry.get_text().strip()
        if not repository_url:
            self._show_toast("Enter a Git repository URL to attach it.")
            return
        self.bridge.post_async(
            "/attachments/git",
            {"chat_id": self.chat_id, "repository_url": repository_url},
            self._attachment_staged,
            self._show_toast,
        )

    def _attachment_staged(self, payload: Any) -> None:
        attachment = payload.get("attachment") if isinstance(payload, dict) else None
        if not isinstance(attachment, dict) or not isinstance(attachment.get("id"), str):
            self._show_toast("The local bridge returned an invalid attachment.")
            return
        self._attachments.append(attachment)
        self._render_attachment_chips()

    def _load_attachments(self) -> None:
        self.bridge.get_async(f"/attachments/{self.chat_id}", self._attachments_loaded, self._show_toast)

    def _attachments_loaded(self, payload: Any) -> None:
        items = payload.get("attachments") if isinstance(payload, dict) else []
        self._attachments = [item for item in items if isinstance(item, dict) and isinstance(item.get("id"), str)]
        self._render_attachment_chips()

    def _load_artifacts(self) -> None:
        requested_chat_id = self.chat_id
        self.bridge.get_async(
            f"/artifacts/{requested_chat_id}",
            lambda payload: self._artifacts_loaded(requested_chat_id, payload),
            self._show_toast,
        )

    def _artifacts_loaded(self, requested_chat_id: str, payload: Any) -> None:
        if requested_chat_id != self.chat_id:
            return
        items = payload.get("artifacts") if isinstance(payload, dict) else []
        self._artifacts = [item for item in items if isinstance(item, dict) and isinstance(item.get("id"), str)]
        self._render_messages()

    def _render_attachment_chips(self) -> None:
        for flow in self._attachment_flows:
            while child := flow.get_first_child():
                flow.remove(child)
            flow.set_visible(bool(self._attachments))
            for attachment in self._attachments:
                label = str(attachment.get("label") or "Attachment")
                chip = self._action_button(label, "window-close-symbolic")
                chip.set_tooltip_text(f"Remove {label}")
                chip.connect("clicked", self._remove_attachment, str(attachment["id"]))
                flow.append(chip)

    def _remove_attachment(self, _button: Gtk.Button, attachment_id: str) -> None:
        self.bridge.delete_async(
            f"/attachments/{self.chat_id}/{attachment_id}",
            lambda _payload: self._attachment_removed(attachment_id),
            self._show_toast,
        )

    def _attachment_removed(self, attachment_id: str) -> None:
        self._attachments = [item for item in self._attachments if item.get("id") != attachment_id]
        self._render_attachment_chips()

    def _composer_key(self, _controller: Gtk.EventControllerKey, keyval: int, _keycode: int, state: Gdk.ModifierType, text_view: Gtk.TextView) -> bool:
        slash_state = self._slash_states.get(text_view)
        if slash_state and slash_state["popover"].get_visible() and slash_state["matches"]:
            rows: Gtk.ListBox = slash_state["rows"]
            selected = rows.get_selected_row() or rows.get_row_at_index(0)
            if keyval == Gdk.KEY_Tab:
                if selected is not None and 0 <= selected.get_index() < len(slash_state["matches"]):
                    self._complete_slash_command(text_view, slash_state["matches"][selected.get_index()][0])
                return True
            if keyval in {Gdk.KEY_Up, Gdk.KEY_Down}:
                current = selected.get_index() if selected is not None else 0
                step = -1 if keyval == Gdk.KEY_Up else 1
                target = max(0, min(len(slash_state["matches"]) - 1, current + step))
                row = rows.get_row_at_index(target)
                if row is not None:
                    rows.select_row(row)
                return True
            if keyval == Gdk.KEY_Escape:
                slash_state["popover"].popdown()
                return True
        if keyval in {Gdk.KEY_Return, Gdk.KEY_KP_Enter} and state & Gdk.ModifierType.CONTROL_MASK:
            self._send_from_composer(None, text_view)
            return True
        return False

    def _load_startup(self) -> None:
        _LOG.debug("bridge_health_check_started")
        self._status_page.set_title("Starting Aira")
        self._status_page.set_description("Checking the local bridge and preparing first use…")
        self.bridge.health_async(self._bridge_healthy, self._bridge_unavailable)

    def _bridge_healthy(self, _payload: Any) -> None:
        _LOG.debug("bridge_health_check_succeeded")
        self.bridge.get_async("/onboarding", self._onboarding_loaded, self._bridge_unavailable)

    def _bridge_unavailable(self, message: str) -> None:
        _LOG.warning("bridge_unavailable message_length=%d", len(message))
        self._status_spinner.stop()
        self._status_page.set_title("Aira’s local bridge is unavailable")
        self._status_page.set_description(message)
        retry = Gtk.Button(label="Retry local bridge")
        retry.add_css_class("suggested-action")
        retry.connect("clicked", lambda *_: self._load_startup())
        self._status_page.set_child(retry)

    def _onboarding_loaded(self, payload: Any) -> None:
        if not isinstance(payload, dict):
            self._bridge_unavailable("The local onboarding response was invalid.")
            return
        if payload.get("locked") is True:
            self._show_encryption_unlock()
            return
        self.bridge.get_async("/providers", lambda providers: self._providers_loaded(payload, providers), self._bridge_unavailable)

    def _show_encryption_unlock(self) -> None:
        """Gate the workbench behind a native password-or-PIN entry when local data is encrypted."""
        self._status_spinner.stop()
        self._status_page.set_title("Unlock local Aira data")
        self._status_page.set_description("This device stores Aira’s local data in encrypted form. Enter the password or PIN to unlock it for this session.")
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.set_size_request(360, -1)
        group = Adw.PreferencesGroup()
        password = Adw.PasswordEntryRow(title="Password or PIN")
        password.set_show_apply_button(True)
        group.add(password)
        action = Gtk.Button(label="Unlock Aira")
        action.add_css_class("suggested-action")
        action.connect("clicked", lambda *_: self._submit_encryption_unlock(password, action))
        password.connect("apply", lambda *_: self._submit_encryption_unlock(password, action))
        content.append(group)
        content.append(action)
        self._status_page.set_child(content)
        password.grab_focus()

    def _submit_encryption_unlock(self, password: Adw.PasswordEntryRow, action: Gtk.Button) -> None:
        value = password.get_text()
        if not value:
            self._show_toast("Enter the local encryption password or PIN.")
            return
        action.set_sensitive(False)
        self.bridge.post_async(
            "/security/unlock",
            {"password": value},
            lambda _payload: self._encryption_unlocked(password),
            lambda message: self._encryption_unlock_failed(password, action, message),
        )

    def _encryption_unlocked(self, password: Adw.PasswordEntryRow) -> None:
        password.set_text("")
        self._encrypted_session_active = True
        self._load_startup()

    def _encryption_unlock_failed(self, password: Adw.PasswordEntryRow, action: Gtk.Button, message: str) -> None:
        password.set_text("")
        action.set_sensitive(True)
        self._show_toast(message)
        password.grab_focus()

    def _providers_loaded(self, onboarding: dict[str, Any], providers: Any) -> None:
        if not isinstance(providers, dict):
            self._bridge_unavailable("The local provider catalog response was invalid.")
            return
        catalog = [ProviderCatalogEntry.from_payload(item) for item in providers.get("catalog", []) if isinstance(item, dict)]
        if not bool(onboarding.get("complete")):
            self._show_onboarding(catalog)
            return
        self._root_stack.set_visible_child_name("workbench")
        self._load_conversations()
        self._load_attachments()
        self._load_artifacts()
        self.bridge.get_async("/settings", self._runtime_settings_loaded, self._show_toast)
        self.bridge.get_async("/customization", self._customization_loaded, self._show_toast)
        self.bridge.connect(self.chat_id, self._on_frame, self._websocket_error)
        self._refresh_provider_status()

    def _show_onboarding(self, catalog: list[ProviderCatalogEntry]) -> None:
        self._onboarding = OnboardingView(self, self._complete_onboarding)
        self._onboarding.set_provider_catalog(catalog)
        self._root_stack.add_named(self._onboarding, "onboarding")
        self._root_stack.set_visible_child_name("onboarding")

    def _complete_onboarding(self, payload: dict[str, Any]) -> None:
        if self._onboarding is None:
            return
        self._onboarding.show_preparing("Saving secure local choices…")
        provider = payload.get("onboarding", {}).get("provider_profile")
        raw_key = provider.pop("raw_api_key", "") if isinstance(provider, dict) else ""
        if raw_key:
            if not isinstance(provider, dict) or not provider.get("provider_id"):
                self._onboarding.set_status("A provider profile ID is required before a key can be stored.")
                return
            self._onboarding.set_status("Writing the provider key to the operating-system keyring…", spinning=True)
            self.bridge.put_async(
                "/keyring/store",
                {"service": "aira-desktop", "key_name": str(provider["provider_id"]), "raw_key": raw_key},
                lambda result: self._onboarding_key_stored(payload, result),
                self._onboarding_failed,
            )
            return
        self._submit_onboarding(payload)

    def _onboarding_key_stored(self, payload: dict[str, Any], result: Any) -> None:
        provider = payload.get("onboarding", {}).get("provider_profile")
        reference = result.get("credential_reference") if isinstance(result, dict) else None
        if not isinstance(provider, dict) or not isinstance(reference, str) or not reference.startswith("keyring://"):
            self._onboarding_failed("The operating-system keyring did not return a credential reference.")
            return
        provider["credential_reference"] = reference
        self._submit_onboarding(payload)

    def _submit_onboarding(self, payload: dict[str, Any]) -> None:
        onboarding = payload["onboarding"]
        provider = onboarding.get("provider_profile")
        if isinstance(provider, dict):
            try:
                provider["configuration"] = json.loads(str(provider.pop("configuration_json", "{}")))
            except json.JSONDecodeError:
                self._onboarding_failed("Provider transport configuration must be valid JSON.")
                return
        self.bridge.post_async("/onboarding/complete", onboarding, lambda result: self._save_customization(payload, result), self._onboarding_failed)

    def _save_customization(self, payload: dict[str, Any], _onboarding: Any) -> None:
        if self._onboarding is not None:
            self._onboarding.set_status("Saving profile and workspace choices…", spinning=True)
        self.bridge.put_async("/customization", payload["customization"], self._onboarding_finished, self._onboarding_failed)

    def _onboarding_finished(self, _payload: Any) -> None:
        self._root_stack.set_visible_child_name("workbench")
        self._load_conversations()
        self._load_attachments()
        self._load_artifacts()
        self.bridge.get_async("/settings", self._runtime_settings_loaded, self._show_toast)
        self.bridge.get_async("/customization", self._customization_loaded, self._show_toast)
        self.bridge.connect(self.chat_id, self._on_frame, self._websocket_error)
        self._refresh_provider_status()

    def _runtime_settings_loaded(self, payload: Any) -> None:
        settings = payload.get("settings") if isinstance(payload, dict) else []
        values = {str(item.get("key")): item.get("value") for item in settings if isinstance(item, dict) and isinstance(item.get("key"), str)}
        self._runtime_settings = values
        theme = values.get("appearance.theme", "system")
        density = values.get("appearance.chat_density", "comfortable")
        application = self.get_application()
        apply_theme = getattr(application, "apply_theme", None)
        if callable(apply_theme):
            apply_theme(str(theme))
        self._sync_menu_appearance(str(theme))
        self._apply_chat_density(str(density) if density in {"compact", "comfortable", "spacious"} else "comfortable")

    def _customization_loaded(self, payload: Any) -> None:
        base_image_path = payload.get("base_image_path") if isinstance(payload, dict) else None
        self._base_image_configured = isinstance(base_image_path, str) and bool(base_image_path.strip())
        self._terminal_button.set_visible(self._base_image_configured)

    def _onboarding_failed(self, message: str) -> None:
        if self._onboarding is not None:
            self._onboarding.set_status(message, spinning=False)

    def _load_conversations(self) -> None:
        self.bridge.get_async("/conversations", self._conversations_loaded, self._show_toast)

    def _conversations_loaded(self, payload: Any) -> None:
        rows = payload.get("conversations", []) if isinstance(payload, dict) else []
        self.conversations = [Conversation.from_payload(item) for item in rows if isinstance(item, dict)]
        active = self._active_conversation()
        if active is not None:
            self._set_window_chat_title(active.title)
        self._rebuilding_history = True
        try:
            while row := self._history_list.get_first_child():
                self._history_list.remove(row)
            selected_row: Gtk.ListBoxRow | None = None
            for conversation in self.conversations:
                row = Adw.ActionRow(title=conversation.title, subtitle=conversation.pinned_model_id or "")
                row.set_name(conversation.conversation_id)
                row.set_activatable(True)
                row.set_selectable(True)
                self._history_list.append(row)
                if conversation.conversation_id == self.chat_id:
                    selected_row = row
            if selected_row is not None:
                self._history_list.select_row(selected_row)
        finally:
            self._rebuilding_history = False

    def _conversation_selected(self, _list: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if self._rebuilding_history or row is None:
            return
        conversation_id = row.get_name()
        if not conversation_id or conversation_id == self.chat_id:
            return
        self.chat_id = conversation_id
        self._set_window_chat_title(next((item.title for item in self.conversations if item.conversation_id == conversation_id), "Aira"))
        self._active_conversation_persisted = True
        self.messages.clear()
        self.agent_steps.clear()
        self._streaming_message = None
        self._pending_user_message = None
        self._attachments = []
        self._artifacts = []
        self._lens.clear()
        self._lens_visible = False
        self._work_split.set_show_sidebar(False)
        self._render_messages()
        self._render_attachment_chips()
        self.bridge.connect(self.chat_id, self._on_frame, self._websocket_error)
        self._reload_messages()
        self._load_attachments()
        self._load_artifacts()
        self._refresh_provider_status()

    def _reload_messages(self) -> None:
        """Fetch the active transcript, discarding responses for a chat the user left."""
        requested_chat_id = self.chat_id
        self.bridge.get_async(
            f"/conversations/{requested_chat_id}/messages",
            lambda payload: self._messages_loaded(requested_chat_id, payload),
            self._show_toast,
        )

    def _messages_loaded(self, requested_chat_id: str, payload: Any) -> None:
        if requested_chat_id != self.chat_id:
            return
        records = payload.get("messages", []) if isinstance(payload, dict) else []
        parsed: list[ChatMessage] = []
        for record in records:
            if not isinstance(record, dict):
                continue
            role = MessageRole.ASSISTANT if record.get("role") == "assistant" else MessageRole.USER
            failure_code = record.get("failure_code") if isinstance(record.get("failure_code"), str) else None
            message = ChatMessage(
                role=role,
                content=str(record.get("content") or ""),
                message_id=str(record.get("id")) if record.get("id") else None,
                error=role is MessageRole.USER and record.get("status") in {"failed", "cancelled"},
                retryable=role is MessageRole.USER and record.get("status") == "failed" and bool(record.get("id")),
                failure_code=failure_code,
            )
            parsed.append(message)
        self.messages = parsed
        self._render_messages()
        self._load_conversation_state()
        self._refresh_approvals_badge()

    def _new_chat(self, *_args: object) -> None:
        """Open a draft chat; it becomes durable only after the first real message."""
        self.chat_id = f"chat-{uuid4().hex}"
        self._set_window_chat_title("New chat")
        self._active_conversation_persisted = False
        self.messages.clear()
        self.agent_steps.clear()
        self._streaming_message = None
        self._pending_user_message = None
        self._attachments = []
        self._artifacts = []
        self._conversation_state = ConversationState()
        self._guards.clear()
        self._citations.clear()
        self._lens.clear()
        self._lens_visible = False
        self._work_split.set_show_sidebar(False)
        self._chat_stack.set_visible_child_name("empty")
        self._render_attachment_chips()
        self._render_state_chrome()
        self.bridge.connect(self.chat_id, self._on_frame, self._websocket_error, self._new_chat_connected)
        self._refresh_provider_status()

    def _new_chat_connected(self) -> None:
        if not self.bridge.send({"type": "new_chat", "chat_id": self.chat_id}):
            self._show_toast("The local bridge could not initialize this new chat.")

    def _send_from_composer(self, _button: Gtk.Button | None, text_view: Gtk.TextView) -> None:
        buffer = text_view.get_buffer()
        text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False).strip()
        if not text:
            return
        command = text.split(maxsplit=1)[0] if text.startswith("/") else ""
        if command and command not in self._commands:
            self._show_toast("That command is not available in this chat.")
            return
        if text == "/skills" or text.startswith("/skills "):
            buffer.set_text("")
            if not self.bridge.send({"type": "message", "text": text, "mode": "agent", "chat_id": self.chat_id}):
                self._show_toast("The local bridge WebSocket is not connected.")
            return
        # An interactive card waiting for an answer takes the composer first:
        # typing the answer is the shortest path, and the frame the bridge
        # receives is the same block_answer a card button would send. A real
        # slash command is a command, never an answer to a card.
        if not command:
            composer_answer = self._pending_composer_answer(text)
            if composer_answer is not None:
                block_id, answer = composer_answer
                buffer.set_text("")
                self._send_block_answer(block_id, answer)
                return
        message = ChatMessage(role=MessageRole.USER, content=text)
        self.messages.append(message)
        self._pending_user_message = message
        self._streaming_message = None
        self._active_conversation_persisted = True
        buffer.set_text("")
        self._chat_stack.set_visible_child_name("active")
        self._render_messages()
        if not self.bridge.send({"type": "message", "text": text, "mode": "agent", "chat_id": self.chat_id}):
            self._mark_pending_user_failed("The local bridge WebSocket is not connected.")

    def _render_messages(self) -> None:
        while row := self._message_list.get_first_child():
            self._message_list.remove(row)
        if not self.messages:
            self._chat_stack.set_visible_child_name("empty")
            return
        self._chat_stack.set_visible_child_name("active")
        for message in self.messages:
            row = Gtk.ListBoxRow()
            row.set_activatable(False)
            row.add_css_class("message-row")
            alignment = Gtk.Align.END if message.role is MessageRole.USER else Gtk.Align.FILL
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            box.set_halign(alignment)
            box.add_css_class("message-bubble")
            box.add_css_class(message.role.value)
            if message.error:
                box.add_css_class("error")
            label = Gtk.Label(wrap=True, selectable=True)
            label.set_xalign(0)
            label.set_wrap_mode(Pango.WrapMode.WORD)
            if message.role is MessageRole.ASSISTANT:
                if message.content:
                    label.set_markup(to_pango(message.content))
                else:
                    label.set_text("Aira is responding.")
            else:
                label.set_text(message.content)
            box.append(label)
            message_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            message_actions.set_halign(Gtk.Align.END)
            copy_button = self._icon_button("edit-copy-symbolic", "Copy message")
            copy_button.connect("clicked", self._copy_message, message.content)
            message_actions.append(copy_button)
            if message.role is MessageRole.ASSISTANT and message.message_id and not message.streaming:
                fork_button = self._icon_button("media-playlist-consecutive-symbolic", "Fork from this reply")
                fork_button.connect("clicked", self._confirm_fork_from_reply, message.message_id)
                message_actions.append(fork_button)
            box.append(message_actions)
            if message.role is MessageRole.USER and message.error:
                failure_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                failure_row.add_css_class("message-failure-row")
                failure_row.set_halign(Gtk.Align.END)
                failure = Gtk.Label(label=f"Error: {(message.failure_code or 'internal').upper()}", selectable=True)
                failure.add_css_class("message-failure-code")
                failure_row.append(failure)
                if message.retryable:
                    retry_button = self._icon_button("view-refresh-symbolic", "Retry message")
                    retry_button.add_css_class("mini-retry")
                    retry_button.connect("clicked", self._retry_failed_message, message)
                    failure_row.append(retry_button)
                box.append(failure_row)
            row.set_child(box)
            self._message_list.append(row)
        for artifact in self._artifacts:
            self._append_artifact_card(artifact)
        for step in self.agent_steps:
            self._append_step_card(step)
        for block in self.blocks:
            self._append_block_card(block)
        # The checklist and the plan belong to the conversation, so they render
        # inline in the transcript and are decided right here.
        if self._conversation_state.todos:
            self._message_list.append(build_checklist_card(self._conversation_state))
        plan = self._conversation_state.plan
        if plan is not None:
            self._message_list.append(build_plan_card(plan, on_decide=self._decide_plan))
        for notice in self._guards[-20:]:
            self._append_guard_card(notice)
        if self._citations:
            self._append_citations_card()

    def _append_guard_card(self, notice: GuardNotice) -> None:
        """One collapsed transcript notice for an agent-loop guard event (C11)."""
        row = Gtk.ListBoxRow()
        row.set_activatable(False)
        row.add_css_class("guard-card-row")
        card = Adw.ExpanderRow(title=notice.label, subtitle=notice.detail_text[:120] or notice.reason)
        card.add_css_class("guard-card")
        card.add_prefix(Gtk.Image.new_from_icon_name("dialog-information-symbolic"))
        body = Adw.ActionRow(title="Guard detail", subtitle=notice.detail_text or notice.reason)
        card.add_row(body)
        # Transcript cards host libadwaita rows, so they need the list container.
        row.set_child(self._boxed_row_list(card))
        self._message_list.append(row)

    def _append_citations_card(self) -> None:
        """The collected sources for this chat's web research (C28)."""
        row = Gtk.ListBoxRow()
        row.set_activatable(False)
        row.add_css_class("citations-card-row")
        card = Adw.PreferencesGroup(title=f"Sources · {len(self._citations)}")
        card.add_css_class("citations-card")
        for citation in self._citations[-20:]:
            if citation.url.startswith(("http://", "https://")):
                link = Gtk.LinkButton.new_with_label(citation.url, citation.title[:80] or citation.url)
                link.set_halign(Gtk.Align.START)
                source_row = Adw.ActionRow(
                    title=citation.title or citation.url,
                    subtitle=citation.source or citation.url,
                )
                source_row.add_suffix(link)
                card.add(source_row)
            else:
                card.add(Adw.ActionRow(title=citation.title or citation.source, subtitle=citation.source))
        container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        container.append(card)
        row.set_child(container)
        self._message_list.append(row)

    def _append_step_card(self, step: AgentStep) -> None:
        row = Gtk.ListBoxRow()
        row.set_activatable(False)
        row.add_css_class("step-card-row")
        title = f"{step.name} · step {step.step}"
        subtitle = (step.arguments or "…")[:80]
        card = Adw.ExpanderRow(title=title, subtitle=subtitle)
        icon_name = "computer-symbolic"
        card.add_prefix(Gtk.Image.new_from_icon_name(icon_name))
        if step.output is None:
            skeleton = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            spin = Gtk.Spinner(spinning=True)
            spin.set_size_request(16, 16)
            lbl = Gtk.Label(label="Running…", halign=Gtk.Align.START)
            lbl.add_css_class("dim-label")
            skeleton.append(spin)
            skeleton.append(lbl)
            body = skeleton
        else:
            scroller = Gtk.ScrolledWindow(vexpand=True)
            output = Gtk.Label(wrap=True, selectable=True)
            output.set_xalign(0)
            output.set_markup(to_pango(step.output[:4000]))
            output.add_css_class("step-output")
            scroller.set_child(output)
            body = scroller
        body.set_hexpand(True)
        card.add_row(body)
        row.set_child(self._boxed_row_list(card))
        self._message_list.append(row)

    def _append_block_card(self, block: Block) -> None:
        row = Gtk.ListBoxRow()
        row.set_activatable(False)
        row.add_css_class("block-card-row")
        row.add_css_class(f"block-{block.subtype.value}")
        title_map = {
            BlockSubtype.QUESTION: "Question",
            BlockSubtype.FORM: "Form",
            BlockSubtype.CONFIRM: "Confirmation",
            BlockSubtype.CHOICE: "Choice",
            BlockSubtype.PROGRESS: "Progress",
        }
        fallback = title_map.get(block.subtype, "Block")
        header = str(block.payload.get("title") or block.payload.get("prompt") or fallback)[:120]
        card = Adw.PreferencesGroup(title=f"{header} · {block.id}")
        card.add_css_class("block-card")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(8)
        box.set_margin_bottom(8)
        box.set_margin_start(12)
        box.set_margin_end(12)
        if block.answered:
            done = Gtk.Label(label="Answered — answer persisted as next user message.", wrap=True)
            done.add_css_class("dim-label")
            done.set_xalign(0)
            box.append(done)
        elif block.subtype == BlockSubtype.QUESTION:
            prompt = Gtk.Label(label=str(block.payload.get("prompt") or ""), wrap=True, xalign=0)
            prompt.set_xalign(0)
            box.append(prompt)
            entry = Gtk.Entry()
            entry.set_hexpand(True)
            answer_row = Adw.ActionRow(title=str(block.payload.get("label") or "Your answer"))
            answer_row.set_activatable_widget(entry)
            answer_row.add_suffix(entry)
            box.append(self._boxed_row_list(answer_row))
            send = self._action_button("Send", "mail-send-symbolic", suggested=True)
            send.connect("clicked", lambda _b, e=entry, bid=block.id: self._send_block_answer(bid, e.get_text()))
            box.append(send)
        elif block.subtype == BlockSubtype.FORM:
            label = str(block.payload.get("title") or block.payload.get("prompt") or "Fill the form")
            prompt = Gtk.Label(label=label, wrap=True)
            prompt.set_xalign(0)
            box.append(prompt)
            entries: dict[str, Gtk.Entry] = {}
            field_rows: list[Adw.PreferencesRow] = []
            for field_item in block.payload.get("fields", []):
                if not isinstance(field_item, dict):
                    continue
                fid = str(field_item.get("id") or "")
                flabel = str(field_item.get("label") or fid)
                ftype = str(field_item.get("type") or "text")
                ent = Gtk.Entry()
                ent.set_tooltip_text(flabel)
                ent.set_visibility(ftype != "password")
                ent.set_hexpand(True)
                field_row = Adw.ActionRow(title=flabel)
                field_row.add_suffix(ent)
                field_rows.append(field_row)
                entries[fid] = ent
            if field_rows:
                box.append(self._boxed_row_list(*field_rows))
            submit = self._action_button("Submit", "mail-send-symbolic", suggested=True)
            submit.connect(
                "clicked",
                lambda _b, es=entries, bid=block.id: self._send_block_answer(
                    bid, {k: v.get_text() for k, v in es.items()}
                ),
            )
            box.append(submit)
        elif block.subtype == BlockSubtype.CONFIRM:
            prompt = Gtk.Label(label=str(block.payload.get("prompt") or ""), wrap=True)
            prompt.set_xalign(0)
            prompt.add_css_class("block-confirm-prompt")
            box.append(prompt)
            actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            confirm_label = str(block.payload.get("confirm_label") or "Confirm")
            cancel_label = str(block.payload.get("cancel_label") or "Cancel")
            yes = self._action_button(confirm_label, "object-select-symbolic", suggested=True)
            no = self._action_button(cancel_label, "window-close-symbolic")
            yes.connect("clicked", lambda _b, bid=block.id: self._send_block_answer(bid, {"confirmed": True}))
            no.connect("clicked", lambda _b, bid=block.id: self._send_block_answer(bid, {"confirmed": False}))
            actions.append(yes)
            actions.append(no)
            box.append(actions)
        elif block.subtype == BlockSubtype.CHOICE:
            prompt = Gtk.Label(label=str(block.payload.get("prompt") or "Choose"), wrap=True)
            prompt.set_xalign(0)
            box.append(prompt)
            opts = block.payload.get("options") or []
            choice_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            group: Gtk.CheckButton | None = None
            checks: list[Gtk.CheckButton] = []
            for opt in opts:
                label = str(opt)
                check = Gtk.CheckButton(label=label)
                if group is not None:
                    check.set_group(group)
                else:
                    group = check
                choice_box.append(check)
                checks.append(check)
            box.append(choice_box)
            submit = self._action_button("Submit choice", "object-select-symbolic", suggested=True)
            submit.connect(
                "clicked",
                lambda _b, cs=checks, bid=block.id: self._send_block_answer(
                    bid, {"choice": next((c.get_label() for c in cs if c.get_active()), None)}
                ),
            )
            box.append(submit)
        elif block.subtype == BlockSubtype.PROGRESS:
            label = Gtk.Label(label=str(block.payload.get("label") or "Working…"), wrap=True)
            label.set_xalign(0)
            box.append(label)
            bar = Gtk.ProgressBar()
            try:
                val = float(block.payload.get("value", 0))
                bar.set_fraction(max(0.0, min(1.0, val)))
            except (TypeError, ValueError) as error:
                _LOG.debug("progress block value could not be rendered: %s", error)
                bar.pulse()
            box.append(bar)
            status = block.payload.get("status")
            if isinstance(status, str) and status.strip():
                stat = Gtk.Label(label=status, wrap=True)
                stat.add_css_class("dim-label")
                box.append(stat)
        body = Adw.PreferencesRow()
        body.set_child(box)
        card.add(body)
        card_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card_box.append(card)
        row.set_child(card_box)
        self._message_list.append(row)

    def _send_block_answer(self, block_id: str, answer: Any) -> None:
        blk = next((b for b in self.blocks if b.id == block_id), None)
        if blk is not None:
            blk.answered = True
        self.bridge.send({"type": "block_answer", "block_id": block_id, "answer": answer, "chat_id": self.chat_id})
        self._render_messages()
        self._show_toast(f"Answer sent for {block_id}")

    @staticmethod
    def _confirmation_answer(text: str) -> bool | None:
        """Read a free-text confirmation, or nothing when it is not one."""
        normalized = text.casefold().strip().strip("!.?")
        if normalized in {"y", "yes", "yeah", "yep", "confirm", "confirmed", "ok", "okay", "approve", "approved"}:
            return True
        if normalized in {"n", "no", "nope", "cancel", "cancelled", "canceled", "decline", "denied", "deny", "stop"}:
            return False
        return None

    def _pending_composer_answer(self, text: str) -> tuple[str, Any] | None:
        """The pending card this composer message answers, if any (C10/C15).

        Only cards whose answer is free text take the composer: a question, a
        confirmation answered with yes/no, or a form with exactly one field.
        Choice cards keep their own submit button, and a multi-field form needs
        more than one line, so those fall through to a normal message.
        """
        for block in self.blocks:
            if block.answered:
                continue
            if block.subtype is BlockSubtype.QUESTION:
                return block.id, text
            if block.subtype is BlockSubtype.CONFIRM:
                confirmed = self._confirmation_answer(text)
                if confirmed is not None:
                    return block.id, {"confirmed": confirmed}
            if block.subtype is BlockSubtype.FORM:
                fields = [item for item in (block.payload.get("fields") or []) if isinstance(item, dict)]
                if len(fields) == 1:
                    field_id = str(fields[0].get("id") or "")
                    if field_id:
                        return block.id, {field_id: text}
        return None

    def _decide_plan(self, decision: str) -> None:
        """Approve or dismiss this chat's plan from its transcript card (C14/Q44)."""
        if decision not in {"approved", "dismissed"}:
            return
        self.bridge.put_async(
            f"/conversations/{self.chat_id}/plan",
            {"state": decision},
            lambda payload: self._plan_decided(decision, payload),
            self._show_toast,
        )

    def _plan_decided(self, decision: str, payload: Any) -> None:
        state = payload.get("state") if isinstance(payload, dict) else None
        if isinstance(state, dict):
            self._conversation_state = ConversationState.from_payload(state)
        self._render_state_chrome()
        self._render_messages()
        self._show_toast("Plan approved." if decision == "approved" else "Plan dismissed.")

    def _palette_key(self, _ctrl: Gtk.EventControllerKey, keyval: int, _keycode: int, state: Gdk.ModifierType) -> bool:
        if (state & Gdk.ModifierType.CONTROL_MASK) and keyval == Gdk.KEY_k:
            self._show_command_palette()
            return True
        return False

    def _show_command_palette(self) -> None:
        dialog = Gtk.Dialog(title="Command palette", transient_for=self, modal=True)
        dialog.add_css_class("command-palette")
        dialog.set_default_size(520, 360)
        box = dialog.get_content_area()
        box.set_spacing(8)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)
        entry = Gtk.SearchEntry()
        entry.set_tooltip_text("Search commands, chats, skills and artifacts")
        box.append(entry)
        listbox = Gtk.ListBox()
        listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(listbox)
        box.append(scroll)
        items: list[tuple[str, callable]] = [
            ("New chat", self._new_chat),
            ("Open settings", self._open_settings),
            ("Show skills", lambda: self.bridge.send({"type": "message", "text": "/skills", "chat_id": self.chat_id})),
            ("Open terminal", self._open_terminal),
            ("Toggle lens", self._toggle_lens),
            ("Toggle history", self._toggle_history),
        ]
        for chat in self.conversations[:5]:
            items.append((f"Chat: {chat.title}", lambda c=chat: self._switch_chat(c.conversation_id)))
        for label, handler in items:
            row = Gtk.ListBoxRow()
            row.add_css_class("palette-row")
            lbl = Gtk.Label(label=label, halign=Gtk.Align.START)
            row.set_child(lbl)
            row._handler = handler  # type: ignore
            listbox.append(row)
        def _filter(row: Gtk.ListBoxRow) -> bool:
            q = entry.get_text().lower().strip()
            if not q:
                return True
            lbl = row.get_child().get_label().lower() if row.get_child() else ""  # type: ignore
            return q in lbl
        listbox.set_filter_func(_filter)
        entry.connect("changed", lambda _e: listbox.invalidate_filter())
        def _activate(_lb: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
            handler = getattr(row, "_handler", None)
            dialog.close()
            if callable(handler):
                handler()
        listbox.connect("row-activated", _activate)
        entry.connect(
            "activate",
            lambda _e: (_activate(listbox, listbox.get_selected_row()) if listbox.get_selected_row() else None),
        )
        dialog.present()
        entry.grab_focus()

    def _switch_chat(self, chat_id: str) -> None:
        self.chat_id = chat_id
        self._conversation_state = ConversationState()
        self._load_conversations()
        self._load_messages()
        self._load_conversation_state()
        self._refresh_approvals_badge()

    def _update_status_line(
        self,
        vm_state: str | None = None,
        tool: str | None = None,
        tokens: str | None = None,
    ) -> None:
        if hasattr(self, "_vm_status_label") and vm_state is not None:
            self._vm_status_label.set_label(f"VM: {vm_state}")
        if hasattr(self, "_tool_status_label") and tool is not None:
            self._tool_status_label.set_label(f"Tool: {tool}")
        if hasattr(self, "_tokens_status_label") and tokens is not None:
            self._tokens_status_label.set_label(f"Tokens: {tokens}")

    def _run_demo_task(self) -> None:
        demo_id = f"chat-demo-{uuid4().hex[:8]}"
        self.chat_id = demo_id
        self.messages.clear()
        self.agent_steps.clear()
        self.blocks.clear()
        self._artifacts.clear()
        self._render_messages()
        self.bridge.send({"type": "new_chat", "chat_id": demo_id})
        self.bridge.send(
            {
                "type": "message",
                "text": "/agent create /home/agent/hello.py that prints VM kernel via platform and run it",
                "chat_id": demo_id,
            }
        )
        self._show_toast("Demo task started in throwaway VM")
        self._update_status_line(vm_state="starting demo", tool="agent")

    @staticmethod
    def _human_file_size(size: int) -> str:
        if size < 1024 * 1024:
            return f"{max(1, round(size / 1024))} KB"
        return f"{size / (1024 * 1024):.1f} MB"

    def _append_artifact_card(self, artifact: dict[str, Any]) -> None:
        label = str(artifact.get("label") or "Artifact")
        size = artifact.get("size_bytes")
        media_type = str(artifact.get("media_type") or "application/octet-stream")
        subtitle = f"{media_type} · {self._human_file_size(size)}" if isinstance(size, int) else media_type
        row = Gtk.ListBoxRow()
        row.set_activatable(False)
        row.add_css_class("artifact-card-row")
        card = Adw.ActionRow(title=label, subtitle=subtitle)
        card.add_prefix(Gtk.Image.new_from_icon_name("document-save-symbolic"))
        save = self._action_button("Save file", "document-save-symbolic")
        save.connect("clicked", self._save_artifact_requested, dict(artifact))
        card.add_suffix(save)
        row.set_child(self._boxed_row_list(card))
        self._message_list.append(row)

    def _save_artifact_requested(self, _button: Gtk.Button, artifact: dict[str, Any]) -> None:
        artifact_id = artifact.get("id")
        if not isinstance(artifact_id, str):
            self._show_toast("The selected artifact identifier is invalid.")
            return
        requested_chat_id = self.chat_id
        self.bridge.get_async(
            f"/artifacts/{requested_chat_id}/{artifact_id}",
            lambda payload: self._artifact_ready_to_save(requested_chat_id, artifact, payload),
            self._show_toast,
        )

    def _artifact_ready_to_save(self, requested_chat_id: str, artifact: dict[str, Any], payload: Any) -> None:
        if requested_chat_id != self.chat_id or not isinstance(payload, dict):
            return
        encoded = payload.get("data_base64")
        remote = payload.get("artifact")
        if not isinstance(encoded, str) or not isinstance(remote, dict):
            self._show_toast("The artifact download response was invalid.")
            return
        try:
            content = base64.b64decode(encoded, validate=True)
        except ValueError:
            self._show_toast("The artifact download could not be decoded.")
            return
        expected_digest = artifact.get("digest")
        if not isinstance(expected_digest, str) or hashlib.sha256(content).hexdigest() != expected_digest:
            self._show_toast("The artifact checksum could not be verified.")
            return
        chooser = Gtk.FileChooserNative.new("Save artifact", self, Gtk.FileChooserAction.SAVE, "Save", "Cancel")
        chooser.set_transient_for(self)
        chooser.set_current_name(str(artifact.get("label") or "artifact"))
        chooser.set_do_overwrite_confirmation(True)
        self._artifact_chooser = chooser
        self._pending_artifact_export = (artifact, content)
        chooser.connect("response", self._artifact_save_response)
        chooser.show()

    def _artifact_save_response(self, chooser: Gtk.FileChooserNative, response: int) -> None:
        pending = self._pending_artifact_export
        self._pending_artifact_export = None
        self._artifact_chooser = None
        try:
            if response != Gtk.ResponseType.ACCEPT or pending is None:
                return
            file = chooser.get_file()
            target_text = file.get_path() if file is not None else None
            if not target_text:
                self._show_toast("Choose a local destination for the artifact.")
                return
            target = Path(target_text)
            if target.is_symlink():
                self._show_toast("Aira will not write an artifact through a symbolic link.")
                return
            artifact, content = pending
            temporary = target.with_name(f".{target.name}.aira-{uuid4().hex}.tmp")
            try:
                with temporary.open("xb") as output:
                    output.write(content)
                    output.flush()
                    os.fsync(output.fileno())
                temporary.replace(target)
                target.chmod(0o600)
            finally:
                temporary.unlink(missing_ok=True)
            self._show_toast(f"Saved {artifact.get('label') or 'artifact'}.")
        except OSError:
            self._show_toast("The artifact could not be saved to that location.")
        finally:
            chooser.destroy()

    def _notify_work_event(self, event: str) -> None:
        preference = {
            "completion": "notifications.on_completion",
            "failure": "notifications.on_failure",
            "approval": "notifications.on_approval_required",
        }.get(event)
        if preference is None or not self._runtime_settings.get("notifications.enabled", True) or not self._runtime_settings.get(preference, True):
            return
        application = self.get_application()
        send_notification = getattr(application, "send_redacted_notification", None)
        if callable(send_notification):
            send_notification(event)

    def _on_frame(self, frame: dict[str, Any]) -> None:
        frame_chat_id = frame.get("chat_id")
        frame_type = str(frame.get("type") or "")
        if _LOG.isEnabledFor(logging.DEBUG):
            safe_keys = sorted(str(key) for key in frame if key not in {"content", "data", "text", "command", "png_base64"})
            _LOG.debug("agent_frame_received type=%s keys=%s has_error=%s", frame_type, ",".join(safe_keys), isinstance(frame.get("error"), dict))
        if isinstance(frame_chat_id, str) and frame_chat_id != self.chat_id:
            _LOG.debug("agent_frame_ignored reason=other_chat type=%s", frame_type)
            return
        if frame_type == "message_started":
            if self._pending_user_message is not None:
                message_id = frame.get("user_message_id")
                if isinstance(message_id, str):
                    self._pending_user_message.message_id = message_id
            # The bridge has now durably recorded the user message, so include
            # the chat immediately even if the provider later fails or retries.
            self._load_conversations()
            self._refresh_provider_status()
            return
        if frame_type == "message_delta":
            if self._streaming_message is None:
                self._streaming_message = ChatMessage(role=MessageRole.ASSISTANT, content="", streaming=True)
                self.messages.append(self._streaming_message)
            self._streaming_message.content += str(frame.get("content") or "")
            self._render_messages()
            return
        if frame_type == "background_queued":
            if self._pending_user_message is not None and isinstance(frame.get("user_message_id"), str):
                self._pending_user_message.message_id = frame["user_message_id"]
            self._show_toast("Work is queued for local background execution.")
            return
        if frame_type == "message_complete":
            if self._streaming_message is not None:
                self._streaming_message.streaming = False
            self._streaming_message = None
            self._pending_user_message = None
            self._attachments = []
            self._render_attachment_chips()
            self._render_messages()
            self._load_conversations()
            self._load_conversation_state()
            self._notify_work_event("completion")
            return
        if frame_type == "message":
            self.messages.append(ChatMessage(role=MessageRole.ASSISTANT, content=str(frame.get("content") or "")))
            self._render_messages()
        elif frame_type == "tool_call":
            call_id = str(frame.get("call_id") or "")
            name = str(frame.get("name") or "tool")
            if not call_id:
                call_id = f"call-{uuid4().hex[:8]}"
            self.agent_steps.append(
                AgentStep(
                    call_id=call_id,
                    name=name,
                    arguments=str(frame.get("arguments") or ""),
                    step=int(frame.get("step") or 1),
                )
            )
            self._update_status_line(tool=name)
            self._render_messages()
        elif frame_type == "artifact_created":
            artifact = frame.get("artifact") if isinstance(frame.get("artifact"), dict) else frame
            if isinstance(artifact, dict) and isinstance(artifact.get("id"), str):
                self._artifacts.append(dict(artifact))
                self._render_messages()
        elif frame_type == "tool_result":
            call_id = str(frame.get("call_id") or "")
            step = next((item for item in self.agent_steps if item.call_id == call_id), None)
            if step is not None:
                step.output = str(frame.get("output") or "")
                self._update_status_line(tool=f"{step.name} done")
                self._render_messages()
        elif frame_type == "block":
            raw = frame.get("block") if isinstance(frame.get("block"), dict) else frame
            try:
                block = Block.from_payload({"block": raw} if "block" in frame else raw)
                if block.validate() is None and not any(b.id == block.id for b in self.blocks):
                    self.blocks.append(block)
                    self._render_messages()
                elif block.validate() is not None:
                    self._show_toast(f"Invalid block {block.id}: {block.validate()}")
            except Exception as exc:
                self._show_toast(f"Block parse failed: {exc}")
        elif frame_type == "block_answered":
            bid = str(frame.get("block_id") or "")
            blk = next((b for b in self.blocks if b.id == bid), None)
            if blk is not None:
                blk.answered = True
                self._render_messages()
            self._show_toast(f"Block {bid} answered")
        elif frame_type == "agent_finished":
            self._show_toast(f"Agent finished: {frame.get('reason') or ''}")
        elif frame_type == "conversation_renamed":
            conversation = frame.get("conversation")
            if isinstance(conversation, dict) and isinstance(conversation.get("id"), str) and isinstance(conversation.get("title"), str):
                if conversation["id"] == self.chat_id:
                    self._set_window_chat_title(conversation["title"])
                self._load_conversations()
        elif frame_type == "skills_catalog":
            skills = frame.get("skills")
            if isinstance(skills, list):
                self._present_skills_catalog([item for item in skills if isinstance(item, dict)])
        elif frame_type == "skill_activated":
            skill = frame.get("skill")
            if isinstance(skill, dict):
                self._show_toast(f"Activated skill: {skill.get('name', skill.get('id', 'local skill'))}")
                self.bridge.get_async(f"/skills/{self.chat_id}", self._skills_catalog_loaded, self._show_toast)
        elif frame_type == "machine_start_requested":
            self._update_status_line(vm_state="approval needed")
            if frame.get("chat_id") == self.chat_id:
                request_id = frame.get("request_id")
                approval_nonce = frame.get("approval_nonce")
                if self._terminal is None:
                    self._terminal = TerminalWindow(self, self._send_terminal_frame)
                if isinstance(request_id, str) and isinstance(approval_nonce, str):
                    self._terminal.present_vm_start_confirmation(self.chat_id, request_id, approval_nonce)
                    self._notify_work_event("approval")
                else:
                    self._terminal.show_failure("The local bridge returned an invalid VM approval request.")
        elif frame_type == "terminal_ready":
            self._update_status_line(vm_state="running")
            if frame.get("chat_id") == self.chat_id and self._terminal is not None:
                session_id = frame.get("session_id")
                if isinstance(session_id, str):
                    self._terminal.mark_ready(self.chat_id, session_id)
        elif frame_type in {"terminal_failed", "terminal_not_ready"}:
            if frame.get("chat_id") == self.chat_id:
                error = frame.get("error") if isinstance(frame.get("error"), dict) else {}
                message = str(error.get("message") or frame.get("message") or "The guest terminal is unavailable.")
                if self._terminal is not None:
                    self._terminal.show_failure(message)
                else:
                    self._show_toast(message)
        elif frame_type == "machine_start_unavailable":
            if frame.get("chat_id") == self.chat_id:
                self._show_toast(str(frame.get("message") or "Select a MachineBox base image before starting a chat VM."))
        elif frame_type == "provider_status_changed":
            status = frame.get("status")
            if isinstance(status, dict) and frame.get("chat_id") == self.chat_id:
                self._provider_status_loaded(status)
        elif frame_type == "message_failed":
            error = frame.get("error") if isinstance(frame.get("error"), dict) else {}
            code = error.get("code") if isinstance(error.get("code"), str) else "internal"
            _LOG.warning("provider_message_failed code=%s retryable=%s", code, bool(error.get("retryable")))
            message_id = frame.get("user_message_id")
            target = next((item for item in self.messages if item.message_id == message_id), self._pending_user_message)
            if target is not None:
                target.error = True
                target.retryable = bool(error.get("retryable"))
                target.failure_code = code
                self._streaming_message = None
                self._render_messages()
            self._load_conversations()
            self._show_toast(str(error.get("message") or "The provider request did not complete."))
            self._notify_work_event("failure")
        elif frame_type == "error":
            error = frame.get("error") or frame.get("message") or "The configured provider request failed."
            _LOG.warning("agent_error_frame error_is_typed=%s", isinstance(error, dict))
            message = error.get("message") if isinstance(error, dict) else str(error)
            self._mark_pending_user_failed(message or "The configured provider request failed.")
        elif frame_type == "retry_scheduled":
            retry = frame.get("retry") if isinstance(frame.get("retry"), dict) else {}
            _LOG.debug("provider_retry_scheduled has_delay=%s", isinstance(retry.get("delay_seconds"), (int, float)))
            delay = retry.get("delay_seconds")
            self._show_toast(f"Retrying the provider request in {float(delay):.1f} seconds." if isinstance(delay, (int, float)) else "Retrying the provider request.")
        elif frame_type == "chat_reset":
            self.messages.clear()
            self.agent_steps.clear()
            self.blocks.clear()
            self._conversation_state = ConversationState()
            self._guards.clear()
            self._citations.clear()
            self._lens.clear()
            self._render_state_chrome()
            self._render_messages()
        elif frame_type == "todo":
            raw_todos = frame.get("todos") if isinstance(frame.get("todos"), list) else []
            todos = tuple(TodoItem.from_payload(item) for item in raw_todos if isinstance(item, dict))
            self._conversation_state = replace(self._conversation_state, todos=todos)
            self._render_state_chrome()
            self._render_messages()
        elif frame_type in {"plan_updated", "tool_policy_updated", "conversation_state"}:
            raw_state = frame.get("state")
            if isinstance(raw_state, dict):
                self._conversation_state = ConversationState.from_payload(raw_state)
            elif frame_type == "plan_updated":
                self._conversation_state = replace(
                    self._conversation_state, plan=PlanState.from_payload(frame.get("plan"))
                )
            self._render_state_chrome()
            self._render_messages()
            if frame_type == "plan_updated":
                plan = self._conversation_state.plan
                self._show_toast(f"Plan {plan.state_label.lower()}." if plan is not None else "The plan was updated.")
        elif frame_type == "guard":
            self._guards.append(GuardNotice.from_payload(frame))
            self._render_messages()
        elif frame_type == "citations":
            raw_citations = frame.get("citations") if isinstance(frame.get("citations"), list) else []
            for item in raw_citations:
                if not isinstance(item, dict):
                    continue
                citation = Citation.from_payload(item)
                unseen = all(
                    existing.citation_id != citation.citation_id for existing in self._citations
                )
                if citation.citation_id and unseen:
                    self._citations.append(citation)
            self._render_messages()
        elif frame_type == "workspace_changes":
            raw_changes = frame.get("changes") if isinstance(frame.get("changes"), list) else []
            recorded = sum(
                1
                for item in raw_changes
                if isinstance(item, dict) and WorkspaceChange.from_payload(item).change_id
            )
            if recorded:
                self._show_toast(f"Aira wrote {recorded} workspace file(s). Review the diff in Workspace changes.")
        elif frame_type == "pending_blocks":
            self._refresh_approvals_badge()

        elif frame_type == "preview_files":
            files = frame.get("files") if isinstance(frame.get("files"), list) else []
            if any(isinstance(path, str) for path in files):
                self._lens_visible = True
                self._work_split.set_show_sidebar(True)
        elif frame_type == "file_content":
            path = str(frame.get("path") or frame.get("file") or "")
            content = str(frame.get("content") or frame.get("data") or "")
            if path:
                self._lens.show_file_content(path, content)
                self._lens_visible = True
                self._work_split.set_show_sidebar(True)
        elif frame_type == "diff_offer":
            path = str(frame.get("path") or "")
            diff = str(frame.get("diff") or frame.get("content") or "")
            if path:
                self._lens.show_diff(path, diff)
                self._lens_visible = True
                self._work_split.set_show_sidebar(True)
        elif frame_type == "vnc_endpoint":
            url = str(frame.get("url") or frame.get("endpoint") or "")
            if url:
                self._lens.set_app_url(url)
                self._lens_visible = True
                self._work_split.set_show_sidebar(True)
        elif frame_type == "timeline_projection":
            raw_events = frame.get("events") if isinstance(frame.get("events"), list) else []
            projections = [ActivityFrame.from_frame(item) for item in raw_events if isinstance(item, dict)]
            try:
                cursor_sequence = int(frame.get("cursor") or 0)
            except (TypeError, ValueError):
                cursor_sequence = 0
            is_live = bool(frame.get("is_live", True))
            if projections or not is_live:
                self._lens.hydrate(projections, cursor_sequence=cursor_sequence, is_live=is_live)
            if projections and is_live:
                self._lens_visible = True
                self._work_split.set_show_sidebar(True)

        if frame_type in {"terminal_bytes", "task_progress", "file_read", "file_written", "mcp_call", "gui_click", "gui_type", "gui_scroll", "gui_observation", "subagent_spawned", "subagent_progress", "step_done"} or frame.get("summary"):
            activity = ActivityFrame.from_frame(frame)
            self._lens.push(activity)
            self._lens_visible = True
            self._work_split.set_show_sidebar(True)
            if frame_type.startswith("gui_"):
                self.bridge.get_async(f"/machine/preview/{self.chat_id}", self._machine_preview_loaded, lambda _message: None)
            if frame_type == "terminal_bytes":
                data = str(frame.get("data") or "")
                if self._terminal is not None:
                    self._terminal.feed(data)
                try:
                    self._lens.feed_terminal(data)
                except Exception as error:  # Terminal frames are advisory evidence for the lens.
                    _LOG.debug("lens terminal feed failed: %s", error)

    def _load_conversation_state(self) -> None:
        """Fetch the durable goal, checklist, plan and tool policy for this chat (C12-C14)."""
        requested_chat_id = self.chat_id
        self.bridge.get_async(
            f"/conversations/{requested_chat_id}/state",
            lambda payload: self._conversation_state_loaded(requested_chat_id, payload),
            lambda _message: None,
        )

    def _conversation_state_loaded(self, requested_chat_id: str, payload: Any) -> None:
        if requested_chat_id != self.chat_id:
            return
        state = payload.get("state") if isinstance(payload, dict) else None
        self._conversation_state = ConversationState.from_payload(state)
        self._render_state_chrome()
        self._render_messages()

    def _render_state_chrome(self) -> None:
        """Keep the header goal chip truthful (C13).

        The checklist, the plan and the approvals queue render as transcript
        cards and are answerable from the composer, so no header button tracks
        them any more.
        """
        self._goal_chip.apply(self._conversation_state)

    def _refresh_approvals_badge(self) -> None:
        """Load this chat's pending approvals as inline, answerable blocks (C10).

        The approvals inbox is the transcript itself: every pending block the
        bridge still holds is merged into ``self.blocks`` so it renders with the
        same interactive card the live ``block`` frame produces.
        """
        requested_chat_id = self.chat_id
        self.bridge.get_async(
            f"/conversations/{requested_chat_id}/approvals",
            lambda payload: self._approvals_loaded(requested_chat_id, payload),
            lambda _message: None,
        )

    def _approvals_loaded(self, requested_chat_id: str, payload: Any) -> None:
        if requested_chat_id != self.chat_id:
            return
        approvals = payload.get("approvals") if isinstance(payload, dict) else None
        self._pending_approvals = (
            [item for item in approvals if isinstance(item, dict)] if isinstance(approvals, list) else []
        )
        added = False
        for raw in self._pending_approvals:
            block_payload = raw.get("block") if isinstance(raw.get("block"), dict) else raw
            try:
                block = Block.from_payload(block_payload)
            except Exception as error:
                _LOG.debug("pending approval could not be parsed: %s", error)
                continue
            if block.validate() is not None or any(existing.id == block.id for existing in self.blocks):
                continue
            self.blocks.append(block)
            added = True
        if added:
            self._render_messages()

    def _open_panel(self, name: str) -> None:
        panel = self._panels.get(name)
        if panel is None:
            panel = self._create_panel(name)
            if panel is None:
                self._show_toast(f"The {name} panel is unavailable.")
                return
            self._panels[name] = panel
        panel.present()

    def _create_panel(self, name: str) -> AiraPanel | None:
        """Open one management surface in its own window.

        Tool permissions, MCP servers and memories are Settings pages and the
        chat-owned surfaces render inline, so only real per-chat work surfaces
        are reachable here.
        """
        def chat_id() -> str:
            return self.chat_id

        notify = self._show_toast
        content_classes: dict[str, type[AiraPanelContent]] = {
            "workspace": WorkspaceContent,
            "scheduled": ScheduledTasksContent,
            "branches": BranchesContent,
        }
        content_class = content_classes.get(name)
        if content_class is None:
            return None
        return AiraPanel(content_class, self, self.bridge, notify, chat_id=chat_id)

    def _skills_catalog_loaded(self, payload: dict[str, Any]) -> None:
        skills = payload.get("skills") if isinstance(payload, dict) else None
        if isinstance(skills, list):
            self._present_skills_catalog([item for item in skills if isinstance(item, dict)])

    def _present_skills_catalog(self, skills: list[dict[str, Any]]) -> None:
        if self._last_composer is None:
            return
        if self._skills_popover is not None:
            self._skills_popover.unparent()
        popover = Gtk.Popover()
        popover.set_parent(self._last_composer)
        popover.set_position(Gtk.PositionType.TOP)
        popover.set_autohide(True)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        content.set_margin_top(8)
        content.set_margin_bottom(8)
        content.set_margin_start(8)
        content.set_margin_end(8)
        if not skills:
            content.append(Gtk.Label(label="No validated local skills are available.", wrap=True, xalign=0))
        # Preference rows need the list container, even inside a popover.
        skill_rows: list[Adw.PreferencesRow] = []
        for skill in skills:
            skill_id = skill.get("id")
            description = skill.get("description")
            if not isinstance(skill_id, str) or not isinstance(description, str):
                continue
            row = Adw.ActionRow(title=str(skill.get("name") or skill_id), subtitle=description)
            active = bool(skill.get("active"))
            action = self._action_button("Deactivate" if active else "Activate", "object-select-symbolic" if not active else "edit-delete-symbolic")
            action.add_css_class("mini-retry")
            action.connect("clicked", self._toggle_skill, skill_id, active, popover)
            row.add_suffix(action)
            skill_rows.append(row)
        if skill_rows:
            content.append(self._boxed_row_list(*skill_rows))
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_width(360)
        scroll.set_max_content_height(320)
        scroll.set_child(content)
        popover.set_child(scroll)
        self._skills_popover = popover
        popover.popup()

    def _toggle_skill(self, _button: Gtk.Button, skill_id: str, active: bool, popover: Gtk.Popover) -> None:
        popover.popdown()
        if active:
            self.bridge.delete_async(f"/skills/{self.chat_id}/{skill_id}", lambda _payload: self.bridge.get_async(f"/skills/{self.chat_id}", self._skills_catalog_loaded, self._show_toast), self._show_toast)
            return
        self.bridge.post_async(f"/skills/{self.chat_id}/activate", {"skill_id": skill_id}, lambda _payload: self.bridge.get_async(f"/skills/{self.chat_id}", self._skills_catalog_loaded, self._show_toast), self._show_toast)

    def _machine_preview_loaded(self, payload: Any) -> None:
        if not isinstance(payload, dict) or not isinstance(payload.get("png_base64"), str):
            return
        width = payload.get("width")
        height = payload.get("height")
        captured_at = payload.get("captured_at")
        if not isinstance(width, int) or not isinstance(height, int) or not isinstance(captured_at, (int, float)):
            return
        _LOG.debug("machine_preview_loaded width=%d height=%d", width, height)
        self._lens.set_gui_frame(payload["png_base64"], width=width, height=height, captured_at=float(captured_at))
        self._lens_visible = True
        self._work_split.set_show_sidebar(True)

    def _mark_pending_user_failed(self, message: str) -> None:
        if self._pending_user_message is not None:
            self._pending_user_message.error = True
            self._pending_user_message.retryable = True
            self._streaming_message = None
            self._render_messages()
        self._show_toast(message)

    def _retry_failed_message(self, _button: Gtk.Button, message: ChatMessage) -> None:
        if message.message_id:
            frame = {"type": "retry_message", "user_message_id": message.message_id, "chat_id": self.chat_id}
        else:
            frame = {"type": "message", "text": message.content, "mode": "agent", "chat_id": self.chat_id}
        self._pending_user_message = message
        message.error = False
        message.retryable = False
        self._render_messages()
        if not self.bridge.send(frame):
            self._mark_pending_user_failed("The local bridge WebSocket is not connected.")

    def _confirm_fork_from_reply(self, _button: Gtk.Button, message_id: str) -> None:
        dialog = Adw.AlertDialog(heading="Create a new chat from this reply?", body="The new chat will include the conversation through this reply and keep later messages separate.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("fork", "Create new chat")
        dialog.set_response_appearance("fork", Adw.ResponseAppearance.SUGGESTED)
        dialog.connect("response", lambda _dialog, response: self._fork_from_reply(message_id) if response == "fork" else None)
        dialog.present(self)

    def _fork_from_reply(self, message_id: str) -> None:
        self.bridge.post_async(f"/conversations/{self.chat_id}/fork", {"message_id": message_id}, self._fork_created, self._show_toast)

    def _fork_created(self, payload: Any) -> None:
        record = payload.get("conversation") if isinstance(payload, dict) else None
        if not isinstance(record, dict) or not isinstance(record.get("id"), str):
            self._show_toast("Aira could not open the forked chat.")
            return
        self.chat_id = str(record["id"])
        self._set_window_chat_title(str(record.get("title") or "Aira"))
        self._active_conversation_persisted = True
        self.messages.clear()
        self.agent_steps.clear()
        self._streaming_message = None
        self._pending_user_message = None
        self._attachments = []
        self._artifacts = []
        self._lens.clear()
        self._lens_visible = False
        self._work_split.set_show_sidebar(False)
        self._render_messages()
        self._render_attachment_chips()
        self._load_conversations()
        self.bridge.connect(self.chat_id, self._on_frame, self._websocket_error)
        self._reload_messages()
        self._load_attachments()
        self._load_artifacts()
        self._refresh_provider_status()
        self._show_toast("New chat created from this reply.")

    def _copy_message(self, _button: Gtk.Button, content: str) -> None:
        self.get_clipboard().set(content)
        self._show_toast("Message copied to the clipboard.")

    def _show_about(self, *_args: object) -> None:
        dialog = Adw.AboutDialog()
        dialog.set_application_name("Aira Desktop")
        dialog.set_application_icon("io.github.aira_desktop.Gtk")
        dialog.set_version(BUILD_ID)
        dialog.set_developer_name("Aira Desktop contributors")
        dialog.set_license_type(Gtk.License.GPL_3_0)
        dialog.set_comments("A local-first agentic workbench.")
        dialog.set_copyright("Aira Desktop contributors.")
        dialog.present(self)

    def _set_window_chat_title(self, title: str) -> None:
        self.set_title(title.strip() or "Aira")

    def _active_conversation(self) -> Conversation | None:
        return next((item for item in self.conversations if item.conversation_id == self.chat_id), None)

    def _require_persisted_chat(self) -> bool:
        if self._active_conversation_persisted:
            return True
        self._show_toast("Send a message before using actions for this new chat.")
        return False

    def _rename_current_chat(self, *_args: object) -> None:
        if not self._require_persisted_chat():
            return
        conversation = self._active_conversation()
        if conversation is None:
            self._show_toast("The current chat is no longer available.")
            return
        entry = Gtk.Entry()
        entry.set_text(conversation.title)
        entry.set_activates_default(True)
        dialog = Adw.AlertDialog.new("Rename chat", "Choose a concise title for this local conversation.")
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("save", "Save")
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")
        dialog.connect("response", self._rename_chat_response, entry)
        dialog.present(self)

    def _rename_chat_response(self, _dialog: Adw.AlertDialog, response: str, entry: Gtk.Entry) -> None:
        if response != "save":
            return
        title = entry.get_text().strip()
        if not title:
            self._show_toast("A chat title is required.")
            return
        self.bridge.put_async(
            f"/conversations/{self.chat_id}", {"title": title}, self._conversation_metadata_updated, self._show_toast
        )

    def _conversation_metadata_updated(self, _payload: Any) -> None:
        self._load_conversations()
        self._show_toast("Chat title saved.")

    def _duplicate_current_chat(self, *_args: object) -> None:
        if not self._require_persisted_chat():
            return
        self.bridge.post_async(
            f"/conversations/{self.chat_id}/duplicate", {}, self._conversation_duplicated, self._show_toast
        )

    def _conversation_duplicated(self, payload: Any) -> None:
        record = payload.get("conversation") if isinstance(payload, dict) else None
        if not isinstance(record, dict) or not isinstance(record.get("id"), str):
            self._show_toast("The duplicate response was invalid.")
            return
        self._load_conversations()
        self.chat_id = str(record["id"])
        self._active_conversation_persisted = True
        self.bridge.connect(self.chat_id, self._on_frame, self._websocket_error)
        self._reload_messages()
        self._show_toast("Chat duplicated.")

    def _export_current_chat(self, *_args: object) -> None:
        if not self._require_persisted_chat():
            return
        dialog = Gtk.FileDialog()
        dialog.set_title("Export conversation")
        dialog.set_initial_name("aira-conversation.json")
        dialog.save(self, None, self._export_destination_selected)

    def _export_destination_selected(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            destination = dialog.save_finish(result)
        except Exception as error:  # User cancellation is not an application error.
            _LOG.debug("Conversation export selection ended: %s", error)
            return
        path = destination.get_path()
        if not path:
            self._show_toast("Choose a local file location for conversation export.")
            return
        self.bridge.get_async(f"/conversations/{self.chat_id}/export", lambda payload: self._write_export(Path(path), payload), self._show_toast)

    def _write_export(self, path: Path, payload: Any) -> None:
        if not isinstance(payload, dict):
            self._show_toast("The exported conversation was invalid.")
            return
        try:
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError as error:
            self._show_toast(f"Conversation export failed: {error}")
            return
        self._show_toast("Conversation exported.")

    def _import_chat(self, *_args: object) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Import conversation")
        dialog.open(self, None, self._import_source_selected)

    def _import_source_selected(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            source = dialog.open_finish(result)
        except Exception as error:  # User cancellation is not an application error.
            _LOG.debug("Conversation import selection ended: %s", error)
            return
        path = source.get_path()
        if not path:
            self._show_toast("Choose a local conversation export to import.")
            return
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            self._show_toast(f"Conversation import failed: {error}")
            return
        if not isinstance(payload, dict):
            self._show_toast("Conversation import must contain an Aira JSON document.")
            return
        self.bridge.post_async("/conversations/import", payload, self._conversation_imported, self._show_toast)

    def _conversation_imported(self, payload: Any) -> None:
        record = payload.get("conversation") if isinstance(payload, dict) else None
        if not isinstance(record, dict) or not isinstance(record.get("id"), str):
            self._show_toast("The imported conversation response was invalid.")
            return
        self.chat_id = str(record["id"])
        self._active_conversation_persisted = True
        self.bridge.connect(self.chat_id, self._on_frame, self._websocket_error)
        self._reload_messages()
        self._load_conversations()
        self._show_toast("Conversation imported.")

    def _confirm_remove_current_chat(self, *_args: object) -> None:
        if not self._require_persisted_chat():
            return
        dialog = Adw.AlertDialog.new(
            "Remove this chat?",
            "Its messages and local run history will be permanently deleted. This cannot be undone.",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("remove", "Remove chat")
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.connect("response", self._remove_chat_response)
        dialog.present(self)

    def _remove_chat_response(self, _dialog: Adw.AlertDialog, response: str) -> None:
        if response != "remove" or not self._active_conversation_persisted:
            return
        self.bridge.delete_async(f"/conversations/{self.chat_id}", self._current_chat_removed, self._show_toast)

    def _current_chat_removed(self, _payload: Any) -> None:
        self._show_toast("Chat deleted.")
        self._new_chat()
        self._load_conversations()

    def _filter_history(self, *_args: object) -> None:
        query = self._history_search.get_text().casefold().strip()
        matches = 0
        child = self._history_list.get_first_child()
        while child is not None:
            title = child.get_title().casefold() if isinstance(child, Adw.ActionRow) else ""
            visible = not query or query in title
            child.set_visible(visible)
            if visible and query:
                matches += 1
            child = child.get_next_sibling()
        # Builder's IdeSearchEntry info label: the live count of matches.
        self._history_search_count.set_label(str(matches) if query else "")
        self._history_search_count.set_visible(bool(query))

    def _sidebar_visibility_changed(self, split: Adw.OverlaySplitView, _property: object, side: str) -> None:
        """Keep compact overlay sidebars mutually exclusive without changing wide-layout intent."""
        if not split.get_show_sidebar() or not split.get_collapsed():
            return
        other = self._work_split if side == "history" else self._navigation
        if other.get_collapsed() and other.get_show_sidebar():
            other.set_show_sidebar(False)

    def _toggle_history(self, *_args: object) -> None:
        self._history_visible = not self._navigation.get_show_sidebar()
        if self._history_visible and self._navigation.get_collapsed():
            self._work_split.set_show_sidebar(False)
        self._navigation.set_show_sidebar(self._history_visible)

    def _toggle_lens(self, *_args: object) -> None:
        self._lens_visible = not self._work_split.get_show_sidebar()
        if self._lens_visible and self._work_split.get_collapsed():
            self._navigation.set_show_sidebar(False)
        self._work_split.set_show_sidebar(self._lens_visible)

    def _open_terminal(self, *_args: object) -> None:
        if self._terminal is None:
            self._terminal = TerminalWindow(self, self._send_terminal_frame)
        requested_chat_id = self.chat_id
        self.bridge.get_async(
            f"/machine/status/{requested_chat_id}",
            lambda payload: self._terminal_status_loaded(requested_chat_id, payload),
            lambda _message: self._terminal_status_loaded(requested_chat_id, {"base_image_configured": False}),
        )

    def _terminal_status_loaded(self, requested_chat_id: str, payload: Any) -> None:
        if requested_chat_id != self.chat_id or self._terminal is None:
            return
        running = bool(payload.get("machine_running")) if isinstance(payload, dict) else False
        base_image_configured = bool(payload.get("base_image_configured")) if isinstance(payload, dict) else False
        if not base_image_configured:
            self._terminal.show_base_image_required()
            return
        # Status is informational only.  The bridge issues a new one-use approval
        # token even when a VM is already present, and the terminal remains hidden
        # until it sends a truthful terminal_ready event.
        del running
        self._terminal.request_machine(requested_chat_id)

    def _send_terminal_frame(self, frame: dict[str, str]) -> bool:
        # Preserve the terminal window's explicit chat binding; only direct ad-hoc
        # frames inherit the currently selected chat.
        frame.setdefault("chat_id", self.chat_id)
        return self.bridge.send(frame)

    def _request_timeline(self, cursor: int) -> None:
        self.bridge.send({"type": "timeline_projection", "cursor": cursor, "chat_id": self.chat_id})

    def _refresh_provider_status(self) -> None:
        requested_chat_id = self.chat_id
        self.bridge.get_async(
            f"/conversations/{requested_chat_id}/provider-status",
            lambda payload: self._provider_status_loaded(payload) if requested_chat_id == self.chat_id else None,
            lambda _message: self._provider_status_loaded({"usage": {"state": "unavailable"}, "models": [], "selected": None}),
        )

    def _provider_status_loaded(self, payload: Any) -> None:
        if not isinstance(payload, dict):
            return
        self._provider_status = payload
        selected = payload.get("selected") if isinstance(payload.get("selected"), dict) else None
        models = payload.get("models") if isinstance(payload.get("models"), list) else []
        if selected is None:
            self._model_label.set_label("No model")
            self._model_menu_button.set_sensitive(False)
            self._model_menu_button.set_tooltip_text("Add an AI provider in Settings to select a model")
        else:
            self._model_label.set_label(str(selected.get("model_id") or "Model"))
            self._model_menu_button.set_sensitive(bool(models))
            self._model_menu_button.set_tooltip_text(f"{selected.get('provider_name', 'Provider')} · {selected.get('model_id', 'model')}")
        menu = Gio.Menu()
        for option in models:
            if not isinstance(option, dict) or not isinstance(option.get("provider_id"), str) or not isinstance(option.get("model_id"), str):
                continue
            label = f"{option.get('provider_name', option['provider_id'])} — {option['model_id']}"
            target = GLib.Variant("s", f"{option['provider_id']}\u001f{option['model_id']}")
            item = Gio.MenuItem.new(label, "win.select-model")
            item.set_attribute_value("target", target)
            menu.append_item(item)
        self._model_menu_button.set_menu_model(menu)
        # Recommended provider full list in main switcher: fetch remote models for selected provider
        if selected and isinstance(selected.get("provider_id"), str):
            pid = selected["provider_id"]
            existing_ids = {str(o.get("model_id")) for o in models if isinstance(o, dict)}
            def _augment(payload: Any) -> None:
                if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
                    return
                for mid in payload["models"]:
                    if not isinstance(mid, str) or mid in existing_ids:
                        continue
                    # only augment for recommended kinds to avoid clutter
                    label = f"{selected.get('provider_name', pid)} — {mid} (remote)"
                    target = GLib.Variant("s", f"{pid}\u001f{mid}")
                    item = Gio.MenuItem.new(label, "win.select-model")
                    item.set_attribute_value("target", target)
                    menu.append_item(item)
                self._model_menu_button.set_menu_model(menu)
            try:
                self.bridge.get_async(f"/providers/{pid}/remote-models", _augment, lambda _e: None)
            except Exception as error:  # Remote model discovery is optional augmentation.
                _LOG.debug("remote model discovery failed: %s", error)
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {"state": "unavailable"}
        state = str(usage.get("state") or "unavailable")
        if selected is None:
            self._usage_label.set_label("Add a provider to view usage")
            self._update_status_line(tokens="—")
        elif state == "locally_metered":
            self._usage_label.set_label(f"{selected.get('model_id')} · request usage {usage.get('input_tokens', 0)} in / {usage.get('output_tokens', 0)} out")
            self._update_status_line(tokens=f"{usage.get('input_tokens', 0)}/{usage.get('output_tokens', 0)}")
        elif state == "confirmed_exhausted":
            self._usage_label.set_label(f"{selected.get('model_id')} · quota exhausted")
            self._update_status_line(tokens="exhausted")
        elif state == "rate_limited":
            self._usage_label.set_label(f"{selected.get('model_id')} · rate limited")
            self._update_status_line(tokens="rate-limited")
        else:
            self._usage_label.set_label(f"{selected.get('model_id')} · usage unavailable")
            self._update_status_line(tokens="—")

    def _model_selected(self, _action: Gio.SimpleAction, parameter: GLib.Variant) -> None:
        try:
            provider_id, model_id = parameter.get_string().split("\u001f", 1)
        except (AttributeError, ValueError):
            return
        self.bridge.put_async(
            f"/conversations/{self.chat_id}/selected-model",
            {"provider_id": provider_id, "model_id": model_id},
            self._provider_status_loaded,
            self._show_toast,
        )

    def _open_usage_details(self, *_args: object) -> None:
        status = self._provider_status
        selected = status.get("selected") if isinstance(status.get("selected"), dict) else None
        usage = status.get("usage") if isinstance(status.get("usage"), dict) else {"state": "unavailable"}
        title = "Provider usage"
        description = "No configured provider exposes usage for this chat."
        if selected is not None:
            title = f"{selected.get('provider_name', 'Provider')} · {selected.get('model_id', 'model')}"
            if usage.get("state") == "locally_metered":
                description = f"Adapter-reported request usage: {usage.get('input_tokens', 0)} input tokens and {usage.get('output_tokens', 0)} output tokens. Account quota is not available from this provider."
            elif usage.get("state") == "confirmed_exhausted":
                description = "The provider reported confirmed quota exhaustion. Aira will follow its configured safe failover policy."
            elif usage.get("state") == "rate_limited":
                description = "The provider reported a rate limit. Account quota data is not available."
            else:
                description = "This provider does not expose account quota data through Aira's configured adapter."
        dialog = Adw.AlertDialog(heading=title, body=description)
        dialog.add_response("close", "Close")
        dialog.present(self)

    def _open_skill_manager(self, *_args: object) -> None:
        if self._skill_manager is None:
            manager = Adw.PreferencesWindow(transient_for=self, modal=False, title="Skill Manager")
            manager.set_default_size(620, 520)
            page = Adw.PreferencesPage(title="Skills", icon_name="extension-puzzle-symbolic")
            group = Adw.PreferencesGroup(
                title="Validated local skills",
                description="Skills are activated explicitly for this chat. Their Markdown context is digest-checked before use.",
            )
            search = Gtk.SearchEntry()
            search.set_tooltip_text("Search validated local skills")
            search_row = Adw.ActionRow(title="Find a skill")
            search_row.add_suffix(search)
            group.add(search_row)
            refresh = self._action_button("Refresh", "view-refresh-symbolic")
            refresh.connect("clicked", lambda *_: self._load_skill_manager_catalog())
            refresh_row = Adw.ActionRow(title="Catalog")
            refresh_row.add_suffix(refresh)
            group.add(refresh_row)
            creator = self._action_button("Draft template", "document-new-symbolic")
            creator.connect("clicked", self._open_skill_creator)
            creator_row = Adw.ActionRow(
                title="Skill template",
                subtitle="Draft a deterministic Markdown workflow from your goal, then review and save it explicitly.",
            )
            creator_row.add_suffix(creator)
            group.add(creator_row)
            page.add(group)
            manager.add(page)
            manager.connect("close-request", lambda *_: (manager.hide(), True)[1])
            manager.connect("destroy", lambda *_: setattr(self, "_skill_manager", None))
            search.connect("search-changed", lambda *_: self._render_skill_manager_rows())
            self._skill_manager = manager
            self._skill_manager_group = group
            self._skill_manager_search = search
            self._skill_manager_rows: list[Adw.ActionRow] = []
            self._skill_manager_chat_id = ""
        self._skill_manager_chat_id = self.chat_id
        self._skill_manager.present()
        self._load_skill_manager_catalog()

    def _open_skill_creator(self, *_args: object) -> None:
        chat_id = getattr(self, "_skill_manager_chat_id", self.chat_id)
        creator = Adw.Window(transient_for=self._skill_manager or self, modal=True, title="Draft skill template")
        creator.set_default_size(680, 620)
        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        toolbar.add_top_bar(header)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        body.set_margin_top(18)
        body.set_margin_bottom(18)
        body.set_margin_start(18)
        body.set_margin_end(18)
        heading = Gtk.Label(label="Draft a reviewed local skill template", xalign=0)
        heading.add_css_class("title-3")
        description = Gtk.Label(
            label="Describe the workflow. Aira deterministically drafts a declarative Markdown template; review or edit it before saving. It never runs code automatically and does not call an AI provider.",
            xalign=0,
            wrap=True,
        )
        description.add_css_class("dim-label")
        goal = Gtk.Entry()
        goal.set_tooltip_text("Describe the workflow that this skill should guide")
        goal.set_hexpand(True)
        generate = self._action_button("Draft template", "document-edit-symbolic")
        goal_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        goal_row.append(goal)
        goal_row.append(generate)
        editor = Gtk.TextView(monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        editor.set_editable(False)
        editor.set_vexpand(True)
        editor.set_tooltip_text("Review and edit the deterministic SKILL.md template before saving")
        editor_scroll = Gtk.ScrolledWindow(vexpand=True)
        editor_scroll.set_child(editor)
        save = self._action_button("Save reviewed skill", "document-save-symbolic", suggested=True)
        save.set_sensitive(False)
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        footer.append(save)
        body.append(heading)
        body.append(description)
        body.append(goal_row)
        body.append(editor_scroll)
        body.append(footer)
        toolbar.set_content(body)
        creator.set_content(toolbar)
        state: dict[str, Any] = {"chat_id": chat_id, "skill_id": None}

        def draft_loaded(payload: Any) -> None:
            if not isinstance(payload, dict) or not isinstance(payload.get("skill_id"), str) or not isinstance(payload.get("markdown"), str):
                self._show_toast("The Skill Creator returned an invalid draft.")
                return
            state["skill_id"] = payload["skill_id"]
            editor.get_buffer().set_text(payload["markdown"])
            editor.set_editable(True)
            save.set_sensitive(True)

        def generate_draft(*_ignored: object) -> None:
            request_goal = goal.get_text().strip()
            if not request_goal:
                self._show_toast("Describe the workflow before drafting a skill template.")
                return
            generate.set_sensitive(False)
            self.bridge.post_async(
                f"/skills/{state['chat_id']}/draft",
                {"goal": request_goal},
                lambda payload: (generate.set_sensitive(True), draft_loaded(payload)),
                lambda message: (generate.set_sensitive(True), self._show_toast(message)),
            )

        def save_reviewed(*_ignored: object) -> None:
            skill_id = state.get("skill_id")
            start, end = editor.get_buffer().get_bounds()
            markdown = editor.get_buffer().get_text(start, end, True)
            if not isinstance(skill_id, str) or not markdown.strip():
                self._show_toast("Draft and review a skill template before saving it.")
                return
            save.set_sensitive(False)
            self.bridge.post_async(
                f"/skills/{state['chat_id']}/save",
                {"skill_id": skill_id, "markdown": markdown},
                lambda _payload: (creator.close(), self._load_skill_manager_catalog(), self._show_toast("Reviewed skill saved. Activate it when you are ready.")),
                lambda message: (save.set_sensitive(True), self._show_toast(message)),
            )

        generate.connect("clicked", generate_draft)
        goal.connect("activate", generate_draft)
        save.connect("clicked", save_reviewed)
        creator.present()

    def _load_skill_manager_catalog(self) -> None:
        if self._skill_manager is None:
            return
        requested_chat_id = self._skill_manager_chat_id
        self.bridge.get_async(
            f"/skills/{requested_chat_id}",
            lambda payload: self._skill_manager_catalog_loaded(requested_chat_id, payload),
            self._show_toast,
        )

    def _skill_manager_catalog_loaded(self, requested_chat_id: str, payload: Any) -> None:
        if self._skill_manager is None or requested_chat_id != self._skill_manager_chat_id:
            return
        skills = payload.get("skills") if isinstance(payload, dict) else []
        self._skill_manager_catalog = [item for item in skills if isinstance(item, dict)]
        self._render_skill_manager_rows()

    def _render_skill_manager_rows(self) -> None:
        if self._skill_manager is None:
            return
        for row in self._skill_manager_rows:
            self._skill_manager_group.remove(row)
        self._skill_manager_rows.clear()
        prefix = self._skill_manager_search.get_text().casefold().strip()
        matched = [
            item for item in getattr(self, "_skill_manager_catalog", [])
            if not prefix or prefix in str(item.get("id", "")).casefold() or prefix in str(item.get("name", "")).casefold()
        ]
        if not matched:
            row = Adw.ActionRow(title="No validated skills found", subtitle="Install a valid local SKILL.md to make it available here.")
            self._skill_manager_group.add(row)
            self._skill_manager_rows.append(row)
            return
        for skill in matched:
            skill_id = skill.get("id")
            description = skill.get("description")
            if not isinstance(skill_id, str) or not isinstance(description, str):
                continue
            active = bool(skill.get("active"))
            row = Adw.ActionRow(title=str(skill.get("name") or skill_id), subtitle=description)
            action = self._action_button("Deactivate" if active else "Activate", "edit-delete-symbolic" if active else "object-select-symbolic")
            action.connect("clicked", self._skill_manager_toggle, skill_id, active)
            row.add_suffix(action)
            self._skill_manager_group.add(row)
            self._skill_manager_rows.append(row)

    def _skill_manager_toggle(self, _button: Gtk.Button, skill_id: str, active: bool) -> None:
        chat_id = self._skill_manager_chat_id
        if active:
            self.bridge.delete_async(f"/skills/{chat_id}/{skill_id}", lambda _payload: self._load_skill_manager_catalog(), self._show_toast)
        else:
            self.bridge.post_async(f"/skills/{chat_id}/activate", {"skill_id": skill_id}, lambda _payload: self._load_skill_manager_catalog(), self._show_toast)

    def _open_settings(self, *_args: object) -> None:
        if self._settings_window is None:
            self._settings_window = SettingsWindow(
                self,
                self.bridge,
                self._show_toast,
                chat_id=lambda: self.chat_id,
            )
        self._settings_window.present()

    def _websocket_error(self, message: str) -> None:
        self._show_toast(message)

    def _show_toast(self, message: str) -> None:
        # Toast text can contain a user-selected file label; log only its presence.
        _LOG.info("ui_toast_presented message_length=%d", len(message))
        self._toast_overlay.add_toast(Adw.Toast.new(message))
