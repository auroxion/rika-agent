"""Native libadwaita settings and provider configuration surface."""
from __future__ import annotations

import json
from typing import Any

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gtk, Pango

from .bridge_client import BridgeClient
from .models import ProfileCustomization, ProviderCatalogEntry, ProviderProfile, SettingsDefinition
from .panels import (
    AiraPanelContent,
    McpContent,
    MemoryContent,
    ToolPolicyContent,
    build_settings_page,
)
from .profile_preview import ProfilePreview


_CUSTOM_CHOICE = object()
_LEGACY_CURATED_KEYS = frozenset({
    "computer.vm_cpu_cores",
    "resilience.rate_limit_max_wait_seconds",
    "security.unlocked_background_consent_minutes",
})
_CPU_CORES_VALUES = (1, 2, 4, 8)
_CPU_CORES_LABELS = ("1 core", "2 cores", "4 cores", "8 cores")
_RATE_LIMIT_VALUES = (60, 300, 900, 3600, _CUSTOM_CHOICE)
_RATE_LIMIT_LABELS = ("1 minute", "5 minutes", "15 minutes", "1 hour", "Custom…")
_BACKGROUND_CONSENT_VALUES = (0, 15, 60, _CUSTOM_CHOICE)
_BACKGROUND_CONSENT_LABELS = ("Only while open", "15 minutes", "1 hour", "Custom…")
_LEGACY_CHOICE_VALUES = {
    "computer.vm_cpu_cores": _CPU_CORES_VALUES,
    "resilience.rate_limit_max_wait_seconds": _RATE_LIMIT_VALUES,
    "security.unlocked_background_consent_minutes": _BACKGROUND_CONSENT_VALUES,
}
_RECOMMENDED_KINDS = ["groq", "nvidia", "google", "openai", "anthropic", "ollama"]
_HUMAN_PROVIDER_NAMES = {
    "openai_chat": "OpenAI",
    "openai_responses": "OpenAI",
    "openai": "OpenAI",
    "openai-compatible": "OpenAI Compatible",
    "openai_compatible": "OpenAI Compatible",
    "anthropic_messages": "Anthropic",
    "anthropic": "Anthropic",
    "google_gemini": "Google Gemini",
    "google-gemini": "Google Gemini",
}


class SettingsWindow:
    """Composes final libadwaita preferences widgets without client-side persistence."""

    def __init__(
        self,
        parent: Gtk.Window,
        bridge: BridgeClient,
        notify: callable,
        *,
        chat_id: callable | None = None,
    ) -> None:
        # GNOME Builder's settings layout, extracted from GNOME Builder 50's
        # /org/gnome/libide-tweaks/ide-tweaks-window.ui: an AdwNavigationSplitView
        # whose sidebar lists panels and whose content pushes the selected panel,
        # instead of an Adw.PreferencesWindow tab strip.
        self.window = Adw.Window(transient_for=parent, modal=False, title="Aira Settings")
        self.window.set_default_size(1080, 720)
        self.window.set_size_request(360, 200)
        self.window.set_resizable(True)
        self.window.set_decorated(True)
        self.window.connect("close-request", self._close_requested)
        self._split_view: Adw.NavigationSplitView | None = None
        self._sidebar_nav: Adw.NavigationView | None = None
        self._content_nav: Adw.NavigationView | None = None
        self._panel_list_box: Gtk.ListBox | None = None
        self._panel_search_bin: Adw.Bin | None = None
        self._panel_search_entry: Gtk.SearchEntry | None = None
        self._panel_search_button: Gtk.ToggleButton | None = None
        self._nav_pages: dict[str, Adw.NavigationPage] = {}
        self._panel_rows: list[Gtk.ListBoxRow] = []
        self._parent = parent
        self._bridge = bridge
        self._notify = notify
        # Per-chat pages (tool permissions) ask the window which chat is open.
        self._chat_id = chat_id or (lambda: "")
        self._content_pages: dict[str, AiraPanelContent] = {}
        self._definitions: list[dict[str, Any]] = []
        self._settings: dict[str, Any] = {}
        self._catalog: list[ProviderCatalogEntry] = []
        self._profiles: list[ProviderProfile] = []
        self._customization = ProfileCustomization()
        self._file_chooser: Gtk.FileChooserNative | None = None
        self._general_rows: list[Adw.PreferencesRow] = []
        self._computer_rows: list[Adw.PreferencesRow] = []
        self._notification_rows: list[Adw.PreferencesRow] = []
        self._general_controls: list[Adw.PreferencesRow] = []
        self._choice_values: dict[str, list[Any]] = {}
        self._custom_choice_rows: dict[str, Adw.SpinRow] = {}
        self._notification_master: Adw.SwitchRow | None = None
        self._notification_details: list[Adw.SwitchRow] = []
        self._provider_rows: list[Adw.PreferencesRow] = []
        # Populated when the provider catalog arrives; the picker reads it on
        # every selection change, including ones that happen before that load.
        self._dropdown_to_catalog: dict[int, ProviderCatalogEntry] = {}
        self._selected_provider_entry: ProviderCatalogEntry | None = None
        self._interest_flow = Gtk.FlowBox()
        self._interest_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        self._interest_flow.set_row_spacing(8)
        self._interest_flow.set_column_spacing(8)
        self._interest_flow.add_css_class("interest-wrap")
        self._build_shell()
        self._build_pages()

    @staticmethod
    def _button(label: str, icon_name: str, *, suggested: bool = False) -> Gtk.Button:
        button = Gtk.Button()
        content = Adw.ButtonContent()
        content.set_label(label)
        content.set_icon_name(icon_name)
        button.set_child(content)
        button.add_css_class("pill")
        if suggested:
            button.add_css_class("suggested-action")
        return button

    def _build_pages(self) -> None:
        self.profile_page = Adw.PreferencesPage(title="You", icon_name="avatar-default-symbolic")
        profile_group = Adw.PreferencesGroup(title="Your profile", description="Aira uses this information only in your durable local chat context.")
        self.profile_preview = ProfilePreview(centered=True)
        profile_preview_row = Adw.ActionRow()
        profile_preview_row.set_activatable(False)
        profile_preview_row.set_child(self.profile_preview)
        profile_group.add(profile_preview_row)
        self.name_row = Adw.EntryRow(title="Display name")
        self.name_row.connect("changed", self._profile_name_changed)
        profile_group.add(self.name_row)
        avatar_row = Adw.ActionRow(title="Profile picture", subtitle="No local profile picture is configured.")
        self.avatar_row = avatar_row
        avatar_button = self._button("Choose picture", "avatar-default-symbolic")
        avatar_button.connect("clicked", self._choose_avatar)
        avatar_row.add_suffix(avatar_button)
        profile_group.add(avatar_row)
        self.profile_page.add(profile_group)

        interest_group = Adw.PreferencesGroup(title="Interests", description="Add topics that help Aira tailor its chat context.")
        interest_input = Gtk.Box(spacing=8)
        self.interest_entry = Gtk.Entry()
        self.interest_entry.connect("activate", self._add_interest)
        add_interest = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="Add interest")
        add_interest.add_css_class("flat")
        add_interest.add_css_class("circular")
        add_interest.connect("clicked", self._add_interest)
        interest_input.append(self.interest_entry)
        interest_input.append(add_interest)
        interest_row = Adw.ActionRow(title="Add an interest")
        interest_row.set_activatable_widget(self.interest_entry)
        interest_row.add_suffix(interest_input)
        interest_group.add(interest_row)
        interest_chip_row = Adw.ActionRow(title="Interests")
        interest_chip_row.add_suffix(self._interest_flow)
        interest_group.add(interest_chip_row)
        self.profile_page.add(interest_group)

        machine_group = Adw.PreferencesGroup(title="Local work surface")
        self.base_image_row = Adw.ActionRow(title="Aira-Computer base image", subtitle="A base image is not configured.")
        image_button = self._button("Choose image", "drive-harddisk-symbolic")
        image_button.connect("clicked", self._choose_base_image)
        self.base_image_row.add_suffix(image_button)
        machine_group.add(self.base_image_row)
        self.profile_page.add(machine_group)
        self._add_page(self.profile_page)

        self.general_page = Adw.PreferencesPage(title="Work & alerts", icon_name="preferences-system-symbolic")
        self.general_group = Adw.PreferencesGroup(title="Work preferences")
        self.general_page.add(self.general_group)
        self.notification_group = Adw.PreferencesGroup(title="Notifications", description="Choose when Aira should let you know about work that needs your attention.")
        self.general_page.add(self.notification_group)
        self.security_group = Adw.PreferencesGroup(title="Local data encryption", description="Optional encrypted-at-rest storage. Your password or PIN is never saved by Aira.")
        self.encryption_status_row = Adw.ActionRow(title="Encrypted local storage", subtitle="Not enabled")
        self.encryption_password = Adw.PasswordEntryRow(title="New password or PIN")
        self.enable_encryption_button = self._button("Enable encryption", "changes-prevent-symbolic", suggested=True)
        self.enable_encryption_button.connect("clicked", self._enable_encryption)
        enable_row = Adw.ActionRow(title="Protect local Aira data")
        enable_row.add_suffix(self.enable_encryption_button)
        self.security_group.add(self.encryption_status_row)
        self.security_group.add(self.encryption_password)
        self.security_group.add(enable_row)
        self.general_page.add(self.security_group)
        self._add_page(self.general_page)

        self.computer_page = Adw.PreferencesPage(title="Computer", icon_name="computer-symbolic")
        self.computer_group = Adw.PreferencesGroup(title="Aira-Computer", description="Choose how much of your computer Aira can use when a chat starts an isolated work surface.")
        self.computer_page.add(self.computer_group)
        self._add_page(self.computer_page)

        self.provider_page = Adw.PreferencesPage(title="Providers", icon_name="network-server-symbolic")
        self.provider_group = Adw.PreferencesGroup(title="Connected providers", description="Your API key is saved directly to your operating-system keyring; Aira never stores it in chat history or settings.")
        self.provider_page.add(self.provider_group)
        self.provider_form_group = Adw.PreferencesGroup(
            title="Connect an AI provider",
            description=(
                "Choose your provider and paste an API key. "
                "Model selection is in the Home switcher (real provider fetch, dropdown)."
            ),
        )
        self.provider_kind_button = self._button("Select provider", "network-server-symbolic")
        self.provider_kind_button.connect("clicked", self._show_provider_picker)
        self.provider_kind_label = Gtk.Label(label="No provider selected", halign=Gtk.Align.START)
        self.provider_kind_label.add_css_class("dim-label")
        self.provider_id = Adw.EntryRow(title="Profile ID")
        self.provider_name = Adw.EntryRow(title="Display name")
        self.provider_reference = Adw.EntryRow(title="Credential reference")
        self.provider_key = Adw.PasswordEntryRow(title="API key")
        self.provider_config = Adw.EntryRow(title="Public configuration JSON")
        self.ollama_endpoint = Adw.EntryRow(title="Ollama base URL")
        self.ollama_endpoint.set_text("http://localhost:11434/v1")
        self.ollama_endpoint.set_visible(False)
        kind_row = Adw.ActionRow(title="API Provider")
        kind_row.add_suffix(self.provider_kind_label)
        kind_row.add_suffix(self.provider_kind_button)
        self.provider_form_group.add(kind_row)
        self.provider_form_group.add(self.ollama_endpoint)
        for row in (self.provider_name, self.provider_key):
            self.provider_form_group.add(row)
        # Keep DropDown for compatibility but hidden (used internally for mapping)
        self.provider_kind = Gtk.DropDown.new_from_strings([])
        self.provider_kind.set_visible(False)
        self.provider_kind.connect("notify::selected", self._provider_kind_changed)
        advanced = Adw.ExpanderRow(title="Advanced connection details", subtitle="Only change these when your provider documentation requires it.")
        advanced.add_row(self.provider_id)
        advanced.add_row(self.provider_reference)
        advanced.add_row(self.provider_config)
        self.provider_form_group.add(advanced)
        # Autosave: no Save button — changes are persisted immediately
        self.provider_page.add(self.provider_form_group)
        self._add_page(self.provider_page)

        self.data_page = Adw.PreferencesPage(title="Privacy & data", icon_name="security-high-symbolic")
        data_group = Adw.PreferencesGroup(title="Move your Aira data", description="Full archives include managed artifacts and stopped VM data. Provider keys stay in the operating-system keyring.")
        export_full = self._button("Export all data", "document-save-symbolic")
        export_full.connect("clicked", self._choose_full_export)
        export_row = Adw.ActionRow(title="Export all Aira data", subtitle="Save chats, declared artifacts, and stopped managed VM data to a local archive.")
        export_row.add_suffix(export_full)
        data_group.add(export_row)
        import_full = self._button("Import all data", "document-open-symbolic")
        import_full.connect("clicked", self._choose_full_import)
        import_row = Adw.ActionRow(title="Import all Aira data", subtitle="Replace local Aira data from a verified archive after confirmation.")
        import_row.add_suffix(import_full)
        data_group.add(import_row)
        self.data_page.add(data_group)
        self._add_page(self.data_page)

        # Trust, connection and memory surfaces are Settings pages, not windows
        # of their own: the content classes are shared with the standalone
        # panel host, so there is one implementation per surface either way.
        for content_class in (ToolPolicyContent, McpContent, MemoryContent):
            content = content_class(self.window, self._bridge, self._notify, chat_id=self._chat_id)
            self._content_pages[content.heading] = content
            self._add_page(content.page)

        # C30/Q77: an "Advanced" page is generated from the settings-console
        # taxonomy rather than hand-built, so a newly declared runtime setting
        # appears here without touching this file.
        self.advanced_page = Adw.PreferencesPage(title="Advanced", icon_name="preferences-other-symbolic")
        self.advanced_intro = Adw.PreferencesGroup(
            title="Every runtime setting Aira reads",
            description=(
                "Rendered from the local settings taxonomy. Curated pages above are the friendly view; "
                "this page is the complete one."
            ),
        )
        self.advanced_page.add(self.advanced_intro)
        self._advanced_groups: dict[str, Adw.PreferencesGroup] = {}
        self._advanced_rows: list[Adw.PreferencesRow] = []
        self._add_page(self.advanced_page)
        # Show the first panel by default so the content side is never empty,
        # exactly like Builder's tweaks window opening on its first panel.
        if self._panel_rows:
            first = self._panel_rows[0]
            if self._panel_list_box is not None:
                self._panel_list_box.select_row(first)
            self._show_panel_page(first)

    def _build_shell(self) -> None:
        """Build the sidebar/content shell copied from GNOME Builder 50.

        Structure mirrors ``ide-tweaks-window.ui`` (AdwWindow >
        AdwNavigationSplitView with a breakpoint at ``max-width: 560sp`` that
        collapses the split), ``ide-tweaks-panel-list.ui`` (the sidebar
        AdwNavigationPage: AdwToolbarView with a HeaderBar, a hidden ``toolbar``
        AdwBin holding a GtkSearchEntry, then a scrolled GtkListBox with the
        ``navigation-sidebar`` style) and ``ide-tweaks-panel.ui`` (each content
        page: AdwNavigationPage > AdwToolbarView > HeaderBar + the
        AdwPreferencesPage itself).
        """
        split = Adw.NavigationSplitView()
        self._split_view = split
        breakpoint = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 560sp"))
        breakpoint.add_setter(split, "collapsed", True)
        self.window.add_breakpoint(breakpoint)

        self._sidebar_nav = Adw.NavigationView()
        sidebar_page = Adw.NavigationPage(title="Settings")
        sidebar_page.set_child(self._sidebar_nav)
        split.set_sidebar(sidebar_page)

        self._content_nav = Adw.NavigationView()
        content_page = Adw.NavigationPage(title="Settings")
        content_page.set_child(self._content_nav)
        split.set_content(content_page)

        # ide-tweaks-panel-list.ui: ToolbarView > HeaderBar + hidden search bin +
        # scrolled navigation-sidebar ListBox.
        panel_list = Adw.NavigationPage(title="Settings")
        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        search_button = Gtk.ToggleButton(icon_name="edit-find-symbolic", tooltip_text="Search settings")
        search_button.add_css_class("flat")
        search_button.connect("toggled", self._toggle_panel_search)
        header.pack_end(search_button)
        toolbar.add_top_bar(header)
        search_bin = Adw.Bin()
        search_bin.set_visible(False)
        search_bin.add_css_class("toolbar")
        search_entry = Gtk.SearchEntry()
        search_entry.connect("search-changed", self._filter_panel_list)
        search_entry.connect("stop-search", self._stop_panel_search)
        search_bin.set_child(search_entry)
        toolbar.add_top_bar(search_bin)
        list_box = Gtk.ListBox()
        list_box.add_css_class("navigation-sidebar")
        list_box.set_selection_mode(Gtk.SelectionMode.NONE)
        list_box.set_filter_func(self._filter_panel_rows)
        list_box.connect("row-activated", self._panel_row_activated)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_child(list_box)
        toolbar.set_content(scroll)
        panel_list.set_child(toolbar)
        self._sidebar_nav.push(panel_list)

        self._panel_list_box = list_box
        self._panel_search_bin = search_bin
        self._panel_search_entry = search_entry
        self._panel_search_button = search_button

        self.window.set_content(split)

    def _add_page(self, page: Adw.PreferencesPage) -> None:
        """Add one panel: content page per ``ide-tweaks-panel.ui`` plus its
        sidebar row per ``ide-tweaks-panel-list-row.ui`` (icon + ellipsized
        label + baseline alignment, spacing 12, margins 6/6/12/12)."""
        title = page.get_title() or "Settings"
        panel_toolbar = Adw.ToolbarView()
        panel_toolbar.add_top_bar(Adw.HeaderBar())
        panel_toolbar.set_content(page)
        nav_page = Adw.NavigationPage(title=title)
        nav_page.set_child(panel_toolbar)
        self._nav_pages[title] = nav_page

        row = Gtk.ListBoxRow()
        row._panel_title = title  # type: ignore[attr-defined]
        box = Gtk.Box(spacing=12)
        box.set_margin_start(6)
        box.set_margin_end(6)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        icon_name = page.get_icon_name()
        image = Gtk.Image(valign=Gtk.Align.BASELINE)
        if icon_name:
            image.set_from_icon_name(icon_name)
        else:
            image.set_visible(False)
        label = Gtk.Label(
            label=title,
            valign=Gtk.Align.BASELINE,
            xalign=0,
            hexpand=True,
            ellipsize=Pango.EllipsizeMode.END,
        )
        box.append(image)
        box.append(label)
        row.set_child(box)
        self._panel_rows.append(row)
        if self._panel_list_box is not None:
            self._panel_list_box.append(row)

    def _panel_row_activated(self, _list_box: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        self._show_panel_page(row)

    def _show_panel_page(self, row: Gtk.ListBoxRow) -> None:
        title = str(getattr(row, "_panel_title", ""))
        page = self._nav_pages.get(title)
        if page is None or self._content_nav is None or self._split_view is None:
            return
        visible = self._content_nav.get_visible_page()
        if visible is page:
            return
        if visible is None:
            self._content_nav.push(page)
        else:
            self._content_nav.replace([page])
        if self._split_view.get_collapsed():
            self._split_view.set_show_content(True)
        # A shared content page fetches on show, exactly like its standalone
        # window does on present().
        content = self._content_pages.get(title)
        if content is not None:
            content.reload()

    def _toggle_panel_search(self, button: Gtk.ToggleButton) -> None:
        if self._panel_search_bin is None or self._panel_search_entry is None:
            return
        active = button.get_active()
        self._panel_search_bin.set_visible(active)
        if active:
            self._panel_search_entry.grab_focus()
        else:
            self._panel_search_entry.set_text("")

    def _stop_panel_search(self, *_args: object) -> None:
        if self._panel_search_button is not None:
            self._panel_search_button.set_active(False)

    def _filter_panel_rows(self, row: Gtk.ListBoxRow) -> bool:
        if self._panel_search_entry is None:
            return True
        query = self._panel_search_entry.get_text().casefold().strip()
        if not query:
            return True
        return query in str(getattr(row, "_panel_title", "")).casefold()

    def _filter_panel_list(self, *_args: object) -> None:
        if self._panel_list_box is not None:
            self._panel_list_box.invalidate_filter()

    def _close_requested(self, *_args: object) -> bool:
        self.provider_key.set_text("")
        if self._file_chooser is not None:
            self._file_chooser.destroy()
            self._file_chooser = None
        self.window.hide()
        self._parent.grab_focus()
        return True

    def present(self) -> None:
        self.window.present()
        self._load()

    def _load(self) -> None:
        self._bridge.get_async("/settings", self._settings_loaded, self._notify)
        self._bridge.get_async("/security/status", self._encryption_status_loaded, self._notify)
        self._bridge.get_async("/providers", self._providers_loaded, self._notify)
        self._bridge.get_async("/customization", self._customization_loaded, self._notify)

    def _settings_loaded(self, payload: Any) -> None:
        if not isinstance(payload, dict):
            return
        self._definitions = [item for item in payload.get("definitions", []) if isinstance(item, dict)]
        self._settings = {str(item.get("key")): item.get("value") for item in payload.get("settings", []) if isinstance(item, dict)}
        self._apply_theme(str(self._settings.get("appearance.theme", "system")))
        for row in self._general_rows:
            self.general_group.remove(row)
        for row in self._computer_rows:
            self.computer_group.remove(row)
        for row in self._notification_rows:
            self.notification_group.remove(row)
        self._general_rows.clear()
        self._computer_rows.clear()
        self._notification_rows.clear()
        self._general_controls.clear()
        self._choice_values.clear()
        self._custom_choice_rows.clear()
        self._notification_master = None
        self._notification_details.clear()
        # Semantically driven rows, including legacy curated combo boxes that
        # the contract already describes. Custom numeric spinners stay inline.
        for definition in (SettingsDefinition.from_payload(raw) for raw in self._definitions):
            key = definition.key
            if key in {"security.local_encryption_enabled", "appearance.theme", "appearance.chat_density", "general.setup_complete"}:
                continue
            value = self._settings.get(key, definition.default)
            row = self._settings_row(definition, value)
            if row is None:
                continue
            if key.startswith("computer."):
                self.computer_group.add(row)
                self._computer_rows.append(row)
            elif key.startswith("notifications."):
                self.notification_group.add(row)
                self._notification_rows.append(row)
                if key == "notifications.enabled" and isinstance(row, Adw.SwitchRow):
                    self._notification_master = row
                    row.connect("notify::active", self._notification_master_changed)
                elif isinstance(row, Adw.SwitchRow):
                    self._notification_details.append(row)
            else:
                self.general_group.add(row)
                self._general_rows.append(row)
            self._general_controls.append(row)
            custom_row = self._custom_choice_rows.get(key)
            if custom_row is not None:
                self.general_group.add(custom_row)
                self._general_rows.append(custom_row)
        self._update_notification_sensitivity()
        self._render_advanced_page()

    def _render_advanced_page(self) -> None:
        """Render every remaining declared setting from the taxonomy (C30/Q77)."""
        for group in self._advanced_groups.values():
            for row in list(group):
                group.remove(row)
            self.advanced_page.remove(group)
        self._advanced_groups.clear()
        curated_keys = {
            "security.local_encryption_enabled",
            "appearance.theme",
            "appearance.chat_density",
            "general.setup_complete",
        }
        curated_prefixes = ("computer.", "notifications.")
        for definition in (SettingsDefinition.from_payload(raw) for raw in self._definitions):
            key = definition.key
            if not key or key in curated_keys or key.startswith(curated_prefixes):
                continue
            section = definition.section or "general"
            group = self._advanced_groups.get(section)
            if group is None:
                group = Adw.PreferencesGroup(title=section.replace("_", " ").title())
                self.advanced_page.add(group)
                self._advanced_groups[section] = group
            row = build_settings_page(
                definition,
                self._settings.get(key, definition.default),
                self._save_generated_setting,
            )
            if row is not None:
                group.add(row)

    def _save_generated_setting(self, key: str, value: Any) -> None:
        """Persist one generated-page change immediately, the same way curated rows do."""
        self._settings[key] = value
        self._bridge.put_async(
            "/settings",
            {"values": {key: value}},
            lambda _payload: self._notify("Preference saved."),
            self._notify,
        )

    def _choice_selected(self, row: Adw.ComboRow, *_args: object) -> None:
        key = str(row.get_name() or "")
        values = self._choice_values.get(key, [])
        selected = int(row.get_selected())
        if selected < len(values) and values[selected] is _CUSTOM_CHOICE:
            if custom := self._custom_choice_rows.get(key):
                custom.set_visible(True)
            return
        if custom := self._custom_choice_rows.get(key):
            custom.set_visible(False)
        self._save_preferences(key, values[selected] if 0 <= selected < len(values) else None)

    def _notification_master_changed(self, *_args: object) -> None:
        self._update_notification_sensitivity()

    def _update_notification_sensitivity(self) -> None:
        active = self._notification_master.get_active() if self._notification_master is not None else False
        for row in self._notification_details:
            row.set_sensitive(active)

    def _encryption_status_loaded(self, payload: Any) -> None:
        encrypted = bool(payload.get("encrypted")) if isinstance(payload, dict) else False
        locked = bool(payload.get("locked")) if isinstance(payload, dict) else False
        if encrypted:
            self.encryption_status_row.set_subtitle("Encrypted and locked" if locked else "Encrypted for this session")
            self.encryption_password.set_visible(False)
            self.enable_encryption_button.set_visible(False)
        else:
            self.encryption_status_row.set_subtitle("Not enabled")
            self.encryption_password.set_visible(True)
            self.enable_encryption_button.set_visible(True)

    def _enable_encryption(self, *_args: object) -> None:
        password = self.encryption_password.get_text()
        if not password:
            self._notify("Enter a new local encryption password or PIN.")
            return
        self.enable_encryption_button.set_sensitive(False)
        self._bridge.post_async(
            "/security/enable",
            {"password": password},
            self._encryption_enabled,
            self._encryption_enable_failed,
        )

    def _encryption_enabled(self, _payload: Any) -> None:
        self.encryption_password.set_text("")
        self.encryption_status_row.set_subtitle("Encrypted for this session")
        self.encryption_password.set_visible(False)
        self.enable_encryption_button.set_visible(False)
        if hasattr(self._parent, "_encrypted_session_active"):
            self._parent._encrypted_session_active = True
        self._notify("Local Aira data is now encrypted. Keep the password or PIN safe; it cannot be recovered by Aira.")

    def _encryption_enable_failed(self, message: str) -> None:
        self.encryption_password.set_text("")
        self.enable_encryption_button.set_sensitive(True)
        self._notify(message)

    def _providers_loaded(self, payload: Any) -> None:
        if not isinstance(payload, dict):
            return
        raw_catalog = [
            ProviderCatalogEntry.from_payload(item)
            for item in payload.get("catalog", [])
            if isinstance(item, dict)
        ]
        recommended = [e for e in raw_catalog if e.kind in _RECOMMENDED_KINDS]
        others = [e for e in raw_catalog if e.kind not in _RECOMMENDED_KINDS]
        # Recommended first, then Others
        self._catalog = recommended + others
        self._ordered_catalog = self._catalog
        strings = [entry.display_name for entry in self._catalog]
        if recommended and others:
            strings.insert(len(recommended), "— Others —")
        if not strings:
            strings = ["No providers available"]
        self.provider_kind.set_model(Gtk.StringList.new(strings))
        self.provider_kind.set_selected(0)
        # keep mapping of dropdown index to catalog entry (skip separator)
        self._dropdown_to_catalog: dict[int, ProviderCatalogEntry] = {}
        idx = 0
        for e in recommended:
            self._dropdown_to_catalog[idx] = e
            idx += 1
        if recommended and others:
            idx += 1  # separator
        for e in others:
            self._dropdown_to_catalog[idx] = e
            idx += 1
        if self._catalog:
            selected = self._dropdown_to_catalog.get(0, self._catalog[0])
            self.provider_id.set_text(f"{selected.kind}-default")
            self.provider_name.set_text(selected.display_name)
            self._selected_provider_entry = selected
            self.provider_kind_label.set_label(selected.display_name)
        else:
            self._selected_provider_entry = None
            self.provider_kind_label.set_label("No provider")
        self._provider_kind_changed()
        for row in self._provider_rows:
            self.provider_group.remove(row)
        self._provider_rows.clear()
        for profile in self._profiles:
            provider_name = self._provider_label(profile)
            for index, model_id in enumerate(profile.model_ids):
                model_row = Adw.ActionRow(title=model_id, subtitle=f"{provider_name} · {'Connected' if profile.enabled else 'Disabled'}")
                remove = Gtk.Button(
                    icon_name="window-close-symbolic",
                    tooltip_text=f"Remove {model_id}",
                )
                remove.add_css_class("flat")
                remove.add_css_class("circular")
                remove.connect("clicked", self._remove_provider_model, profile.provider_id, model_id, provider_name)
                up = Gtk.Button(icon_name="go-up-symbolic", tooltip_text="Move model up")
                up.add_css_class("flat")
                up.add_css_class("circular")
                up.set_sensitive(index > 0)
                up.connect("clicked", self._move_provider_model, profile.provider_id, model_id, "up")
                down = Gtk.Button(icon_name="go-down-symbolic", tooltip_text="Move model down")
                down.add_css_class("flat")
                down.add_css_class("circular")
                down.set_sensitive(index < len(profile.model_ids) - 1)
                down.connect("clicked", self._move_provider_model, profile.provider_id, model_id, "down")
                model_row.add_suffix(up)
                model_row.add_suffix(down)
                model_row.add_suffix(remove)
                self.provider_group.add(model_row)
                self._provider_rows.append(model_row)

    def _provider_label(self, profile: ProviderProfile) -> str:
        catalog_name = next((entry.display_name for entry in self._catalog if entry.kind == profile.kind), None)
        if catalog_name:
            return catalog_name
        raw_name = (profile.display_name or profile.kind).split(" — ", maxsplit=1)[0].strip()
        normalized = raw_name.casefold().replace(" ", "_")
        if normalized in _HUMAN_PROVIDER_NAMES:
            return _HUMAN_PROVIDER_NAMES[normalized]
        return raw_name.replace("_", " ").replace("-", " ").title() or "API Provider"

    def _selected_catalog_entry(self) -> ProviderCatalogEntry | None:
        if self._selected_provider_entry is not None:
            return self._selected_provider_entry
        idx = int(self.provider_kind.get_selected())
        if idx not in self._dropdown_to_catalog:
            for nxt in range(idx + 1, 20):
                if nxt in self._dropdown_to_catalog:
                    self.provider_kind.set_selected(nxt)
                    return self._dropdown_to_catalog[nxt]
            return None
        return self._dropdown_to_catalog[idx]

    def _show_provider_picker(self, *_args: object) -> None:
        if not getattr(self, "_catalog", None):
            self._notify("Provider catalog not loaded.")
            return
        dialog = Adw.Window(transient_for=self.window, modal=True, title="Choose provider")
        dialog.set_default_size(520, 460)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)
        search = Gtk.SearchEntry()
        search.set_tooltip_text("Search providers")
        box.append(search)
        scroll = Gtk.ScrolledWindow(vexpand=True)
        listbox = Gtk.ListBox()
        listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        scroll.set_child(listbox)
        box.append(scroll)
        # Build sections: Recommended and Others
        recommended = [e for e in self._catalog if e.kind in _RECOMMENDED_KINDS]
        others = [e for e in self._catalog if e.kind not in _RECOMMENDED_KINDS]
        def _add_header(title: str) -> None:
            row = Gtk.ListBoxRow()
            row.set_selectable(False)
            row.set_activatable(False)
            lbl = Gtk.Label(label=title, halign=Gtk.Align.START)
            lbl.add_css_class("caption")
            lbl.add_css_class("dim-label")
            row.set_child(lbl)
            listbox.append(row)
        def _add_entry(entry: ProviderCatalogEntry) -> None:
            row = Gtk.ListBoxRow()
            row._entry = entry  # type: ignore
            lbl = Gtk.Label(label=entry.display_name, halign=Gtk.Align.START)
            sub = Gtk.Label(label=entry.kind, halign=Gtk.Align.START)
            sub.add_css_class("caption")
            sub.add_css_class("dim-label")
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            col.append(lbl)
            col.append(sub)
            row.set_child(col)
            listbox.append(row)
        if recommended:
            _add_header("Recommended")
            for e in recommended:
                _add_entry(e)
        if others:
            _add_header("Others")
            for e in others:
                _add_entry(e)
        def _filter(row: Gtk.ListBoxRow) -> bool:
            q = search.get_text().lower().strip()
            if not q:
                return True
            entry = getattr(row, "_entry", None)
            if entry is None:
                return True  # header
            return q in entry.display_name.lower() or q in entry.kind.lower()
        listbox.set_filter_func(_filter)
        search.connect("changed", lambda _e: listbox.invalidate_filter())
        def _activate(_lb: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
            entry = getattr(row, "_entry", None)
            if entry is None:
                return
            self._selected_provider_entry = entry
            self.provider_kind_label.set_label(entry.display_name)
            # also sync hidden dropdown for compatibility
            for idx, ent in self._dropdown_to_catalog.items():
                if ent.kind == entry.kind:
                    self.provider_kind.set_selected(idx)
                    break
            self._provider_kind_changed()
            dialog.close()
        listbox.connect("row-activated", _activate)
        dialog.set_content(box)
        dialog.present()

    def _provider_kind_changed(self, *_args: object) -> None:
        entry = self._selected_catalog_entry()
        if entry is None:
            return
        is_ollama = entry.kind == "ollama"
        self.ollama_endpoint.set_visible(is_ollama)
        if not self.provider_id.get_text().strip():
            self.provider_id.set_text(f"{entry.kind}-default")

    def _remove_provider_model(
        self,
        button: Gtk.Button,
        provider_id: str,
        model_id: str,
        provider_name: str,
    ) -> None:
        dialog = Adw.AlertDialog(
            heading=f"Remove {model_id}?",
            body=(
                "This removes the model from Aira. If it is this provider’s final model, "
                "Aira removes the provider profile and leaves its operating-system keyring entry untouched."
            ),
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("remove", "Remove model")
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        def respond(_dialog: Adw.AlertDialog, response: str) -> None:
            if response != "remove":
                return
            button.set_sensitive(False)
            self._bridge.post_async(
                f"/providers/{provider_id}/model-operations",
                {"action": "remove", "model_id": model_id},
                lambda payload: self._provider_model_removed(provider_name, payload),
                lambda message: self._provider_model_removal_failed(provider_name, message),
            )

        dialog.connect("response", respond)
        dialog.present(self.window)

    def _provider_model_removed(self, provider_name: str, payload: Any) -> None:
        removed_provider = isinstance(payload, dict) and bool(payload.get("removed_provider"))
        self._notify(f"{provider_name} was removed." if removed_provider else f"Model removed from {provider_name}.")
        self._load()

    def _provider_model_removal_failed(self, provider_name: str, message: str) -> None:
        self._notify(f"Couldn’t remove this model from {provider_name}: {message}")
        self._load()

    def _move_provider_model(self, _button: Gtk.Button, provider_id: str, model_id: str, direction: str) -> None:
        self._bridge.post_async(f"/providers/{provider_id}/model-operations", {"action": "move", "model_id": model_id, "direction": direction}, lambda _payload: self._load(), self._notify)

    def _customization_loaded(self, payload: Any) -> None:
        if not isinstance(payload, dict):
            return
        self._customization = ProfileCustomization.from_payload(payload)
        self.name_row.set_text(self._customization.display_name)
        self.avatar_row.set_subtitle(self._customization.avatar_path or "No local profile picture is configured.")
        self.base_image_row.set_subtitle(self._customization.base_image_path or "A base image is not configured.")
        self._refresh_profile_preview()
        self._render_interests()

    def _profile_name_changed(self, *_args: object) -> None:
        self._refresh_profile_preview()
        self._save_customization()

    def _refresh_profile_preview(self) -> None:
        warning = self.profile_preview.update(self.name_row.get_text(), self._customization.avatar_path)
        if warning:
            self._notify(warning)

    def _save_preferences(self, key: str, value: Any) -> None:
        """Persist exactly the setting changed by a control."""
        self._save_generated_setting(key, value)

    def _custom_choice_changed(self, row: Adw.SpinRow, _pspec: object) -> None:
        key = str(row.get_name() or "")
        if not key:
            return
        value = int(row.get_value())
        if key == "resilience.rate_limit_max_wait_seconds":
            value *= 60
        self._save_preferences(key, value)

    def _preferences_saved(self, _result: Any) -> None:
        self._notify("Preferences saved.")

    def _theme_toggled(self, button: Gtk.CheckButton, value: str) -> None:
        if not button.get_active():
            return
        for current, item in self._theme_buttons.items():
            if current != value:
                item.set_active(False)
        self._bridge.put_async("/settings", {"values": {"appearance.theme": value}}, lambda _payload: self._apply_theme(value), self._notify)

    def _apply_theme(self, theme: str) -> None:
        for value, button in getattr(self, "_theme_buttons", {}).items():
            button.set_active(value == theme)
        application = self._parent.get_application()
        apply_theme = getattr(application, "apply_theme", None)
        if callable(apply_theme):
            apply_theme(theme)

    def _save_customization(self, *_args: object) -> None:
        self._customization.display_name = self.name_row.get_text().strip()
        self._bridge.put_async("/customization", self._customization.as_payload(), lambda _result: self._notify("Profile saved."), self._notify)

    def _save_provider(self, *_args: object) -> None:
        if not self._catalog:
            self._notify("No provider catalog is available.")
            return
        try:
            configuration = json.loads(self.provider_config.get_text().strip() or "{}")
        except json.JSONDecodeError:
            self._notify("Public provider configuration must be valid JSON.")
            return
        selected = self._selected_catalog_entry()
        if selected is None:
            self._notify("Select a provider.")
            return
        # Ollama custom endpoint
        if selected.kind == "ollama":
            endpoint = self.ollama_endpoint.get_text().strip() or "http://localhost:11434/v1"
            configuration["base_url"] = endpoint
        profile_id = self.provider_id.get_text().strip() or f"{selected.kind}-default"
        # Models are selected only after the provider-specific catalog fetch;
        # do not persist a fabricated model identifier as a placeholder.
        payload = {
            "provider_id": profile_id,
            "display_name": self.provider_name.get_text().strip() or profile_id,
            "kind": selected.kind,
            "credential_reference": self.provider_reference.get_text().strip(),
            "models": [],
            "priority": 100,
            "enabled": True,
            "configuration": configuration,
        }
        raw_key = self.provider_key.get_text()
        self.provider_key.set_text("")
        if raw_key:
            self._bridge.put_async(
                "/keyring/store",
                {"service": "aira-desktop", "key_name": profile_id, "raw_key": raw_key},
                lambda result: self._provider_key_stored(payload, result),
                self._notify,
            )
            return
        self._persist_provider(payload)

    def _provider_key_stored(self, payload: dict[str, Any], result: Any) -> None:
        reference = result.get("credential_reference") if isinstance(result, dict) else None
        if not isinstance(reference, str) or not reference.startswith("keyring://"):
            self._notify("The operating-system keyring did not return a credential reference.")
            return
        payload["credential_reference"] = reference
        self._persist_provider(payload)

    def _persist_provider(self, payload: dict[str, Any]) -> None:
        profile_id = str(payload["provider_id"])
        self._bridge.put_async(
            f"/providers/{profile_id}",
            payload,
            lambda _result: (self._notify("Provider profile saved."), self._load()),
            self._notify,
        )

    def _add_interest(self, *_args: object) -> None:
        value = self.interest_entry.get_text().strip()
        if value and value.casefold() not in {item.casefold() for item in self._customization.interests}:
            self._customization.interests = (*self._customization.interests, value[:80])
            self.interest_entry.set_text("")
            self._render_interests()
            self._save_customization()

    def _render_interests(self) -> None:
        while child := self._interest_flow.get_first_child():
            self._interest_flow.remove(child)
        for interest in self._customization.interests:
            chip = self._button(interest, "window-close-symbolic")
            chip.connect("clicked", self._remove_interest, interest)
            self._interest_flow.append(chip)

    def _remove_interest(self, _button: Gtk.Button, interest: str) -> None:
        self._customization.interests = tuple(item for item in self._customization.interests if item != interest)
        self._render_interests()
        self._save_customization()

    def _choose_full_export(self, *_args: object) -> None:
        chooser = Gtk.FileChooserNative.new("Export all Aira data", self.window, Gtk.FileChooserAction.SAVE, "Export", "Cancel")
        chooser.set_current_name("aira-desktop-full-data.tar")
        chooser.connect("response", self._full_export_response)
        self._file_chooser = chooser
        chooser.show()

    def _full_export_response(self, chooser: Gtk.FileChooserNative, response: int) -> None:
        self._file_chooser = None
        if response == Gtk.ResponseType.ACCEPT and (file := chooser.get_file()) and file.get_path():
            self._bridge.post_async("/recovery/export-full", {"destination": file.get_path()}, lambda _payload: self._notify("Full Aira data export completed."), self._notify)
        chooser.destroy()

    def _choose_full_import(self, *_args: object) -> None:
        chooser = Gtk.FileChooserNative.new("Import all Aira data", self.window, Gtk.FileChooserAction.OPEN, "Import", "Cancel")
        chooser.connect("response", self._full_import_response)
        self._file_chooser = chooser
        chooser.show()

    def _full_import_response(self, chooser: Gtk.FileChooserNative, response: int) -> None:
        self._file_chooser = None
        if response == Gtk.ResponseType.ACCEPT and (file := chooser.get_file()) and file.get_path():
            dialog = Adw.AlertDialog(heading="Replace all local Aira data?", body="The selected archive will replace current chats, artifacts, and managed VM data. A safety backup is created when enabled.")
            dialog.add_response("cancel", "Cancel")
            dialog.add_response("import", "Import data")
            dialog.set_response_appearance("import", Adw.ResponseAppearance.DESTRUCTIVE)
            dialog.connect("response", lambda _dialog, choice: self._bridge.post_async("/recovery/import-full", {"source": file.get_path(), "confirmation": "IMPORT_AIRA_DESKTOP_DATA"}, lambda _payload: self._notify("Full Aira data import completed. Restart Aira to reload the restored state."), self._notify) if choice == "import" else None)
            dialog.present(self.window)
        chooser.destroy()

    def _choose_avatar(self, *_args: object) -> None:
        chooser = Gtk.FileChooserNative.new("Choose profile picture", self.window, Gtk.FileChooserAction.OPEN, "Choose", "Cancel")
        chooser.set_transient_for(self.window)
        chooser.connect("response", self._avatar_response)
        self._file_chooser = chooser
        chooser.show()

    def _avatar_response(self, chooser: Gtk.FileChooserNative, response: int) -> None:
        self._file_chooser = None
        if response == Gtk.ResponseType.ACCEPT and (file := chooser.get_file()):
            self._customization.avatar_path = file.get_path()
            self.avatar_row.set_subtitle(file.get_basename() or "Avatar selected")
            self._refresh_profile_preview()
            self._save_customization()
        chooser.destroy()

    def _choose_base_image(self, *_args: object) -> None:
        chooser = Gtk.FileChooserNative.new("Choose base image", self.window, Gtk.FileChooserAction.OPEN, "Choose", "Cancel")
        chooser.set_transient_for(self.window)
        chooser.connect("response", self._base_image_response)
        self._file_chooser = chooser
        chooser.show()

    def _base_image_response(self, chooser: Gtk.FileChooserNative, response: int) -> None:
        self._file_chooser = None
        if response == Gtk.ResponseType.ACCEPT and (file := chooser.get_file()):
            self._customization.base_image_path = file.get_path()
            self.base_image_row.set_subtitle(file.get_basename() or "Base image selected")
            self._save_customization()
        chooser.destroy()

    def _settings_row(self, definition: SettingsDefinition, current: Any) -> Adw.PreferencesRow:
        """Render one declared or legacy-curated setting from its contract shape.

        Legacy curated combo rows ("computer.vm_cpu_cores",
        "resilience.rate_limit_max_wait_seconds", "security.unlocked_background_consent_minutes")
        are built specially below; every other declared setting is built by the
        generated-page helper so labels/descriptions/choices come from the contract.
        """
        if definition.key in _LEGACY_CURATED_KEYS:
            return self._build_legacy_curated_row(definition, current)
        return build_settings_page(definition, current, self._save_preferences)

    def _build_legacy_curated_row(self, definition: SettingsDefinition, current: Any) -> Adw.PreferencesRow:
        """Legacy curated rows still keep their legacy choice sets on the side
        the existing app already expects. The contract shape still drives titles,
        subtitles, defaults and the generated-page path for every other setting.
        """
        if definition.key == "computer.vm_cpu_cores":
            return self._cpu_cores_row(definition, current)
        if definition.key == "resilience.rate_limit_max_wait_seconds":
            return self._rate_limit_row(definition, current)
        if definition.key == "security.unlocked_background_consent_minutes":
            return self._background_consent_row(definition, current)
        return build_settings_page(definition, current, self._save_preferences)

    def _cpu_cores_row(self, definition: SettingsDefinition, current: Any) -> Adw.ComboRow:
        labels, values = _CPU_CORES_LABELS, _CPU_CORES_VALUES
        row = Adw.ComboRow(title=definition.label or definition.key, model=Gtk.StringList.new(labels))
        row.set_name(definition.key)
        row.set_selected(values.index(current) if current in values else values.index(definition.default))
        row.connect("notify::selected", self._legacy_choice_selected)
        return row

    def _rate_limit_row(self, definition: SettingsDefinition, current: Any) -> Adw.ComboRow:
        row = Adw.ComboRow(title=definition.label or definition.key, model=Gtk.StringList.new(_RATE_LIMIT_LABELS))
        row.set_name(definition.key)
        custom_value = current not in _RATE_LIMIT_VALUES[:-1]
        selected_value = _CUSTOM_CHOICE if custom_value else current
        row.set_selected(_RATE_LIMIT_VALUES.index(selected_value) if selected_value in _RATE_LIMIT_VALUES else 2)
        row.connect("notify::selected", self._legacy_choice_selected)
        custom = Adw.SpinRow.new_with_range(1, 1440, 1)
        custom.set_name(definition.key)
        custom.set_title("Wait up to this many minutes")
        custom.set_subtitle("Aira saves this value immediately.")
        custom.set_value(max(1.0, float(current) / 60.0) if custom_value and isinstance(current, (int, float)) else 15.0)
        custom.set_visible(custom_value)
        custom.connect("notify::value", self._custom_choice_changed)
        self._custom_choice_rows[definition.key] = custom
        return row

    def _background_consent_row(self, definition: SettingsDefinition, current: Any) -> Adw.ComboRow:
        row = Adw.ComboRow(title=definition.label or definition.key, model=Gtk.StringList.new(_BACKGROUND_CONSENT_LABELS))
        row.set_name(definition.key)
        custom_value = current not in _BACKGROUND_CONSENT_VALUES[:-1]
        selected_value = _CUSTOM_CHOICE if custom_value else current
        row.set_selected(_BACKGROUND_CONSENT_VALUES.index(selected_value) if selected_value in _BACKGROUND_CONSENT_VALUES else 0)
        row.connect("notify::selected", self._legacy_choice_selected)
        custom = Adw.SpinRow.new_with_range(1, 1440, 1)
        custom.set_name(definition.key)
        custom.set_title("Custom background consent (minutes)")
        custom.set_subtitle("Aira saves this value immediately.")
        custom.set_value(float(current) if custom_value and isinstance(current, (int, float)) else 15.0)
        custom.set_visible(custom_value)
        custom.connect("notify::value", self._custom_choice_changed)
        self._custom_choice_rows[definition.key] = custom
        return row

    def _legacy_choice_selected(self, row: Adw.ComboRow, *_args: object) -> None:
        key = str(row.get_name() or "")
        values = _LEGACY_CHOICE_VALUES.get(key)
        if values is None:
            return
        selected = int(row.get_selected())
        if not 0 <= selected < len(values):
            return
        value = values[selected]
        if value is _CUSTOM_CHOICE:
            custom = self._custom_choice_rows.get(key)
            if custom is not None:
                custom.set_visible(True)
            return
        if custom := self._custom_choice_rows.get(key):
            custom.set_visible(False)
        self._save_preferences(key, value)

