"""First-use carousel for Aira's native GTK frontend."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gtk, Pango

from .models import ProviderCatalogEntry
from .profile_preview import ProfilePreview

CompleteCallback = Callable[[dict[str, Any]], None]


class OnboardingView(Gtk.Box):
    """A responsive, native first-use flow backed by durable bridge APIs."""

    def __init__(self, parent: Gtk.Window, on_complete: CompleteCallback) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add_css_class("onboarding-shell")
        self.set_hexpand(True)
        self.set_vexpand(True)
        self._parent = parent
        self._on_complete = on_complete
        self._catalog: list[ProviderCatalogEntry] = []
        self._interests: list[str] = []
        self._avatar_path: str | None = None
        self._base_image_path: str | None = None
        self._page_index = 0

        self._carousel = Adw.Carousel()
        self._carousel.set_interactive(False)
        self._carousel.set_allow_long_swipes(False)
        self._carousel.set_allow_mouse_drag(False)
        self._carousel.set_spacing(0)
        self._carousel.set_hexpand(True)
        self._carousel.set_vexpand(True)
        self.append(self._carousel)

        self._pages = [
            self._build_profile_page(),
            self._build_provider_page(),
            self._build_machine_page(),
            self._build_resilience_page(),
            self._build_preparing_page(),
        ]
        for page in self._pages:
            self._carousel.append(page)
        self._carousel.connect("page-changed", self._on_page_changed)
        self.append(self._build_navigation())
        self._update_navigation()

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

    @staticmethod
    def _page(title: str, description: str) -> tuple[Gtk.Box, Adw.PreferencesGroup]:
        """Create one full-width carousel page; no neighbouring-card layout."""
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        outer.set_hexpand(True)
        outer.set_vexpand(True)
        outer.set_halign(Gtk.Align.FILL)
        outer.set_valign(Gtk.Align.FILL)
        outer.add_css_class("onboarding-page")

        status = Adw.StatusPage(title=title, description=description)
        status.set_hexpand(True)
        status.set_vexpand(True)
        status.add_css_class("onboarding-status")
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.set_hexpand(True)
        content.set_halign(Gtk.Align.CENTER)
        content.set_size_request(-1, 0)
        content.set_margin_start(24)
        content.set_margin_end(24)
        content.set_margin_bottom(18)
        group = Adw.PreferencesGroup()
        group.set_hexpand(True)
        content.append(group)
        status.set_child(content)
        outer.append(status)
        return outer, group

    @staticmethod
    def _action(title: str, subtitle: str | None = None) -> Adw.ActionRow:
        row = Adw.ActionRow(title=title)
        if subtitle:
            row.set_subtitle(subtitle)
        return row

    def _build_profile_page(self) -> Gtk.Widget:
        page, group = self._page(
            "Welcome to Aira Desktop",
            "Set only the local context you want Aira to use. Every choice remains editable in Settings.",
        )
        self.profile_preview = ProfilePreview(compact=True)
        preview_row = Adw.ActionRow()
        preview_row.set_activatable(False)
        preview_row.add_suffix(self.profile_preview)
        group.add(preview_row)
        self.name_entry = Adw.EntryRow(title="Display name")
        self.name_entry.set_input_purpose(Gtk.InputPurpose.NAME)
        self.name_entry.connect("changed", self._profile_name_changed)
        group.add(self.name_entry)

        self.avatar_row = self._action("Profile picture", "No profile picture is configured.")
        choose_avatar = self._button("Choose picture", "avatar-default-symbolic")
        choose_avatar.connect("clicked", self._choose_avatar)
        self.avatar_row.add_suffix(choose_avatar)
        group.add(self.avatar_row)

        interest_row = self._action("Interests", "Add concise topics that help Aira tailor durable chat context.")
        self.interest_entry = Gtk.Entry()
        self.interest_entry.set_input_purpose(Gtk.InputPurpose.FREE_FORM)
        self.interest_entry.set_hexpand(True)
        self.interest_entry.connect("activate", self._add_interest)
        add_interest = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="Add interest")
        add_interest.add_css_class("flat")
        add_interest.connect("clicked", self._add_interest)
        interest_box = Gtk.Box(spacing=6)
        interest_box.set_hexpand(True)
        interest_box.append(self.interest_entry)
        interest_box.append(add_interest)
        interest_row.add_suffix(interest_box)
        interest_row.set_activatable_widget(self.interest_entry)
        group.add(interest_row)

        self.interest_flow = Gtk.FlowBox()
        self.interest_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        self.interest_flow.set_row_spacing(6)
        self.interest_flow.set_column_spacing(6)
        self.interest_flow.set_max_children_per_line(8)
        self.interest_flow.set_hexpand(True)
        interest_chips = self._action("Interests", "Interests are stored locally and can be removed here or in Settings.")
        interest_chips.add_suffix(self.interest_flow)
        group.add(interest_chips)
        return page

    def _build_provider_page(self) -> Gtk.Widget:
        """Build the only long setup page as one constrained scrollable region."""
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.set_hexpand(True)
        page.set_vexpand(True)
        page.add_css_class("onboarding-page")
        status = Adw.StatusPage(
            title="Connect an AI provider",
            description="Provider setup is optional. If you add a key, it is sent directly to the operating-system keyring; Aira saves only its reference.",
        )
        status.set_hexpand(True)
        status.set_vexpand(True)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.set_hexpand(True)
        content.set_halign(Gtk.Align.CENTER)
        content.set_margin_start(24)
        content.set_margin_end(24)
        content.set_margin_bottom(18)
        self.enable_provider = Adw.SwitchRow(title="Configure a provider now", subtitle="You can also add providers later in Settings.")
        self.enable_provider.connect("notify::active", self._provider_toggle)
        content.append(self.enable_provider)

        self.provider_group = Adw.PreferencesGroup()
        self.provider_group.set_sensitive(False)
        self.provider_kind = Gtk.DropDown.new_from_strings([])
        self.provider_kind.connect("notify::selected", self._provider_selected)
        provider_row = self._action("Provider")
        provider_row.add_suffix(self.provider_kind)
        self.provider_group.add(provider_row)
        self.provider_id = Adw.EntryRow(title="Profile ID")
        self.provider_name = Adw.EntryRow(title="Profile name")
        self.provider_model = Adw.EntryRow(title="Model ID")
        self.provider_reference = Adw.EntryRow(title="Credential reference")
        self.provider_key = Adw.PasswordEntryRow(title="API key")
        self.provider_key.set_show_apply_button(True)
        self.provider_configuration = Adw.EntryRow(title="Public transport configuration")
        for row in (self.provider_id, self.provider_name, self.provider_model, self.provider_reference, self.provider_key, self.provider_configuration):
            self.provider_group.add(row)
        content.append(self.provider_group)
        self.provider_message = Gtk.Label(wrap=True)
        self.provider_message.set_xalign(0)
        self.provider_message.set_wrap_mode(Pango.WrapMode.WORD)
        self.provider_message.add_css_class("caption")
        self.provider_message.add_css_class("dim-label")
        self.provider_message.set_margin_bottom(12)
        self.provider_message.set_label("Select a provider, then enter a real model identifier before continuing.")
        content.append(self.provider_message)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_propagate_natural_height(True)
        scroll.set_child(content)
        status.set_child(scroll)
        page.append(status)
        return page

    def _build_machine_page(self) -> Gtk.Widget:
        page, group = self._page(
            "Choose a local work surface",
            "Aira-Computer is Linux-only and is allocated only when a request actually needs it.",
        )
        self.base_image_row = self._action("Aira-Computer base image", "A base image is not configured.")
        choose_image = self._button("Choose image", "drive-harddisk-symbolic")
        choose_image.connect("clicked", self._choose_base_image)
        self.base_image_row.add_suffix(choose_image)
        group.add(self.base_image_row)
        return page

    def _build_resilience_page(self) -> Gtk.Widget:
        page, group = self._page(
            "Set resilience behavior",
            "Only retryable failures before assistant output are retried with the bounded limits selected below.",
        )
        self.offline_retry_ceiling = Adw.SpinRow.new_with_range(1, 60, 1)
        self.offline_retry_ceiling.set_title("Wait between connection retries")
        self.offline_retry_ceiling.set_subtitle("Aira waits up to one minute before trying a connection again.")
        self.offline_retry_ceiling.set_value(60)
        self.max_preoutput_retries = Adw.SpinRow.new_with_range(0, 8, 1)
        self.max_preoutput_retries.set_title("Automatic retry attempts")
        self.max_preoutput_retries.set_subtitle("Only failures before assistant output are automatically retried.")
        self.max_preoutput_retries.set_value(3)
        self.rate_limit_wait = Adw.SpinRow.new_with_range(60, 86400, 60)
        self.rate_limit_wait.set_title("Wait for a rate limit")
        self.rate_limit_wait.set_subtitle("Aira waits up to 15 minutes before reporting that a provider is still rate limited.")
        self.rate_limit_wait.set_value(900)
        for row in (self.offline_retry_ceiling, self.max_preoutput_retries, self.rate_limit_wait):
            group.add(row)
        return page

    def _build_preparing_page(self) -> Gtk.Widget:
        page, group = self._page("Preparing Aira", "Aira is saving the selected local configuration and waiting for its local bridge.")
        self.preparing_spinner = Gtk.Spinner()
        self.preparing_spinner.set_size_request(32, 32)
        self.preparing_spinner.set_halign(Gtk.Align.CENTER)
        self.preparing_status = Gtk.Label(wrap=True)
        self.preparing_status.set_halign(Gtk.Align.CENTER)
        self.preparing_status.set_justify(Gtk.Justification.CENTER)
        self.preparing_status.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.preparing_status.add_css_class("dim-label")
        status_row = self._action("Local setup progress")
        status_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        status_box.set_halign(Gtk.Align.CENTER)
        status_box.append(self.preparing_spinner)
        status_box.append(self.preparing_status)
        status_row.add_suffix(status_box)
        group.add(status_row)
        demo_row = self._action("Try a demo task", "Run a safe agent task in a throwaway VM to see Aira work.")
        demo_btn = self._button("Run demo", "media-playback-start-symbolic", suggested=True)
        demo_btn.connect("clicked", self._run_demo)
        demo_row.add_suffix(demo_btn)
        group.add(demo_row)
        return page

    def _build_navigation(self) -> Gtk.Widget:
        navigation = Gtk.Box(spacing=12)
        navigation.set_halign(Gtk.Align.FILL)
        navigation.set_margin_start(24)
        navigation.set_margin_end(24)
        navigation.set_margin_top(8)
        navigation.set_margin_bottom(12)
        self.back_button = self._button("Back", "go-previous-symbolic")
        self.back_button.connect("clicked", self._back)
        self.next_button = self._button("Continue", "go-next-symbolic", suggested=True)
        self._next_button_content = self.next_button.get_child()
        self.next_button.connect("clicked", self._next)
        self.indicator = Adw.CarouselIndicatorDots()
        self.indicator.set_carousel(self._carousel)
        navigation.append(self.back_button)
        self.indicator.set_hexpand(True)
        self.indicator.set_halign(Gtk.Align.CENTER)
        navigation.append(self.indicator)
        navigation.append(self.next_button)
        return navigation

    def set_provider_catalog(self, catalog: list[ProviderCatalogEntry]) -> None:
        self._catalog = catalog
        self.provider_kind.set_model(Gtk.StringList.new([item.display_name for item in catalog]))
        self.provider_kind.set_selected(0)
        self.enable_provider.set_sensitive(bool(catalog))
        if catalog:
            self._provider_selected()
        else:
            self.provider_message.set_label("The local provider catalog is unavailable. Continue without a provider and add one later when the bridge can provide a catalog.")

    def set_status(self, message: str, spinning: bool = False) -> None:
        self.preparing_status.set_label(message)
        if spinning:
            self.preparing_spinner.start()
        else:
            self.preparing_spinner.stop()

    def show_preparing(self, message: str) -> None:
        self._page_index = len(self._pages) - 1
        self.set_status(message, spinning=True)
        self._carousel.scroll_to(self._pages[self._page_index], True)
        self._update_navigation()

    def _on_page_changed(self, *_args: object) -> None:
        self._update_navigation()

    def _update_navigation(self) -> None:
        final_page = len(self._pages) - 1
        self.back_button.set_sensitive(0 < self._page_index < final_page)
        self.next_button.set_visible(self._page_index < final_page)
        content = self._next_button_content
        if self._page_index == final_page - 1:
            self.next_button.set_label("Finish setup")
            if isinstance(content, Adw.ButtonContent):
                content.set_icon_name("emblem-ok-symbolic")
        else:
            self.next_button.set_label("Continue")
            if isinstance(content, Adw.ButtonContent):
                content.set_icon_name("go-next-symbolic")

    def _back(self, *_args: object) -> None:
        if self._page_index <= 0:
            return
        self._page_index -= 1
        self._carousel.scroll_to(self._pages[self._page_index], True)
        self._update_navigation()

    def _next(self, *_args: object) -> None:
        if self._page_index == len(self._pages) - 2:
            if not self._validate_provider():
                return
            self._on_complete(self.collect_payload())
            return
        self._page_index += 1
        self._carousel.scroll_to(self._pages[self._page_index], True)
        self._update_navigation()

    def _provider_toggle(self, *_args: object) -> None:
        self.provider_group.set_sensitive(self.enable_provider.get_active() and bool(self._catalog))

    def _provider_selected(self, *_args: object) -> None:
        if not self._catalog:
            return
        selected = self._catalog[min(self.provider_kind.get_selected(), len(self._catalog) - 1)]
        self.provider_id.set_text(f"{selected.kind}-default")
        self.provider_name.set_text(selected.display_name)
        self.provider_reference.set_text("")
        self.provider_model.set_text("")
        self.provider_configuration.set_text("")
        self.provider_message.set_label(f"{selected.display_name} is selected. Enter the model identifier available to your account.")

    def _validate_provider(self) -> bool:
        if not self.enable_provider.get_active():
            return True
        if not self._catalog:
            self.provider_message.set_label("A provider cannot be configured because the local catalog is unavailable. Disable provider setup to continue.")
            return False
        if not self.provider_id.get_text().strip() or not self.provider_model.get_text().strip():
            self.provider_message.set_label("Provider profile ID and model ID are required when provider setup is enabled.")
            return False
        reference = self.provider_reference.get_text().strip()
        if not reference and not self.provider_key.get_text():
            self.provider_message.set_label("Provide an operating-system credential reference or an API key for keyring storage.")
            return False
        return True

    def _add_interest(self, *_args: object) -> None:
        value = self.interest_entry.get_text().strip()
        if not value or value.casefold() in {item.casefold() for item in self._interests}:
            return
        self._interests.append(value[:80])
        self.interest_entry.set_text("")
        self._render_interests()

    def _render_interests(self) -> None:
        while child := self.interest_flow.get_first_child():
            self.interest_flow.remove(child)
        for interest in self._interests:
            chip = self._button(interest, "window-close-symbolic")
            chip.add_css_class("pill")
            chip.set_tooltip_text(f"Remove {interest}")
            chip.connect("clicked", self._remove_interest, interest)
            self.interest_flow.append(chip)

    def _remove_interest(self, _button: Gtk.Button, interest: str) -> None:
        self._interests = [item for item in self._interests if item != interest]
        self._render_interests()

    def _profile_name_changed(self, *_args: object) -> None:
        self._refresh_profile_preview()

    def _refresh_profile_preview(self) -> None:
        warning = self.profile_preview.update(self.name_entry.get_text(), self._avatar_path)
        if warning:
            self.avatar_row.set_subtitle(warning)

    def _choose_avatar(self, *_args: object) -> None:
        chooser = Gtk.FileChooserNative.new("Choose profile picture", self._parent, Gtk.FileChooserAction.OPEN, "Choose", "Cancel")
        chooser.set_transient_for(self._parent)
        chooser.connect("response", self._avatar_response)
        self._avatar_chooser = chooser
        chooser.show()

    def _avatar_response(self, chooser: Gtk.FileChooserNative, response: int) -> None:
        self._avatar_chooser = None
        if response == Gtk.ResponseType.ACCEPT and (file := chooser.get_file()):
            self._avatar_path = file.get_path()
            self.avatar_row.set_subtitle(file.get_basename() or "Profile picture selected")
            self._refresh_profile_preview()
        chooser.destroy()

    def _choose_base_image(self, *_args: object) -> None:
        chooser = Gtk.FileChooserNative.new("Choose Aira-Computer base image", self._parent, Gtk.FileChooserAction.OPEN, "Choose", "Cancel")
        chooser.set_transient_for(self._parent)
        chooser.connect("response", self._base_image_response)
        self._base_image_chooser = chooser
        chooser.show()

    def _base_image_response(self, chooser: Gtk.FileChooserNative, response: int) -> None:
        self._base_image_chooser = None
        if response == Gtk.ResponseType.ACCEPT and (file := chooser.get_file()):
            self._base_image_path = file.get_path()
            self.base_image_row.set_subtitle(file.get_basename() or "Base image selected")
        chooser.destroy()

    def _run_demo(self, *_args: object) -> None:
        self.set_status("Starting demo task in throwaway VM…", spinning=True)
        try:
            parent = self._parent
            run_demo = getattr(parent, "_run_demo_task", None)
            if callable(run_demo):
                run_demo()
            else:
                self.set_status("Demo requires the main window.", spinning=False)
        except Exception as exc:
            self.set_status(f"Demo failed: {exc}", spinning=False)

    def collect_payload(self) -> dict[str, Any]:
        provider_profile: dict[str, Any] | None = None
        raw_api_key = self.provider_key.get_text()
        if self.enable_provider.get_active() and self._catalog:
            catalog = self._catalog[min(self.provider_kind.get_selected(), len(self._catalog) - 1)]
            provider_profile = {
                "provider_id": self.provider_id.get_text().strip(),
                "display_name": self.provider_name.get_text().strip() or catalog.display_name,
                "kind": catalog.kind,
                "credential_reference": self.provider_reference.get_text().strip(),
                "models": [{"model_id": self.provider_model.get_text().strip(), "capabilities": ["chat", "tools"], "context_window": 128000}],
                "priority": 100,
                "enabled": True,
                "configuration_json": self.provider_configuration.get_text().strip() or "{}",
                "raw_api_key": raw_api_key,
            }
        self.provider_key.set_text("")
        return {
            "onboarding": {
                "values": {
                    "resilience.offline_retry_ceiling_seconds": int(self.offline_retry_ceiling.get_value()),
                    "resilience.max_preoutput_retries": int(self.max_preoutput_retries.get_value()),
                    "resilience.rate_limit_max_wait_seconds": int(self.rate_limit_wait.get_value()),
                },
                "provider_profile": provider_profile,
            },
            "customization": {
                "display_name": self.name_entry.get_text().strip(),
                "avatar_path": self._avatar_path,
                "interests": list(self._interests),
                "base_image_path": self._base_image_path,
            },
        }
