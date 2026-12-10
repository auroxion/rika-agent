"""libadwaita application lifecycle for Aira Desktop."""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import APP_ID, BUILD_ID
from .window import AiraWindow


_LOG = logging.getLogger("aira.application")
_DEBUG_AUDIT_INSTALLED = False


def _debug_requested(argv: list[str]) -> bool:
    return any(argument in {"--debug", "-d"} for argument in argv)


def _install_debug_audit_hook() -> None:
    """Log module names only; audit payloads may contain sensitive application data."""
    global _DEBUG_AUDIT_INSTALLED
    if _DEBUG_AUDIT_INSTALLED:
        return

    def _audit(event: str, arguments: tuple[object, ...]) -> None:
        if event == "import" and arguments and isinstance(arguments[0], str):
            logging.getLogger("aira.modules").debug("module_import name=%s", arguments[0])

    sys.addaudithook(_audit)
    _DEBUG_AUDIT_INSTALLED = True


class AiraApplication(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self._window: AiraWindow | None = None
        self._windows: list[AiraWindow] = []
        self._final_lock_pending = False
        self._final_lock_completed = False
        self._active_work_close_confirmed = False
        self._startup_failure_window: Adw.Window | None = None
        self.add_main_option("debug", ord("d"), GLib.OptionFlags.NONE, GLib.OptionArg.NONE, "Print redacted native GTK diagnostics", None)
        self.add_main_option("demo", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, "Run the frontend only, on in-memory demo state", None)
        _LOG.debug("application_constructed app_id=%s build_id=%s", APP_ID, BUILD_ID)

    def do_startup(self) -> None:
        _LOG.debug("application_startup build_id=%s gtk=%s.%s.%s adw=%s.%s.%s", BUILD_ID, Gtk.get_major_version(), Gtk.get_minor_version(), Gtk.get_micro_version(), Adw.get_major_version(), Adw.get_minor_version(), Adw.get_micro_version())
        Adw.Application.do_startup(self)
        self.set_resource_base_path("/")
        Gtk.Window.set_default_icon_name(APP_ID)
        self._apply_host_color_preference()
        self._install_css()
        for action, accelerators in (
            ("win.new-chat", ("<Primary>n",)),
            ("win.new-window", ("<Primary><Shift>n",)),
            ("win.open-settings", ("<Primary>comma",)),
            ("win.show-shortcuts", ("<Primary>question",)),
        ):
            self.set_accels_for_action(action, accelerators)

    def _create_window(self) -> AiraWindow:
        _LOG.debug("window_create existing_windows=%d", len(self._windows))
        window = AiraWindow(self)
        window.connect("close-request", self._window_close_requested, window)
        self._windows.append(window)
        if self._window is None:
            self._window = window
        return window

    def _window_close_requested(self, _window: AiraWindow, closing: AiraWindow) -> bool:
        _LOG.debug("window_close_requested window_count=%d active_work=%s background_enabled=%s encrypted=%s", len(self._windows), closing.has_active_work, closing.background_work_enabled, closing.encryption_session_active)
        if len(self._windows) == 1 and closing.has_active_work and not closing.background_work_enabled and not self._active_work_close_confirmed:
            self._present_active_work_close_confirmation(closing)
            return True
        if len(self._windows) == 1 and closing.encryption_session_active and not self._final_lock_completed:
            if not self._final_lock_pending:
                self._final_lock_pending = True
                closing.lock_encrypted_store_async(
                    lambda: self._complete_final_lock(closing),
                    lambda message: self._final_lock_failed(closing, message),
                )
            return True
        closing.close_transport()
        if closing in self._windows:
            self._windows.remove(closing)
        if self._window is closing:
            self._window = self._windows[0] if self._windows else None
        return False

    def _present_active_work_close_confirmation(self, closing: AiraWindow) -> None:
        dialog = Adw.AlertDialog(
            heading="Agent work is still running",
            body="Background work is disabled. Closing this final window will stop receiving the active work stream.",
        )
        dialog.add_response("keep", "Keep Aira open")
        dialog.add_response("close", "Close anyway")
        dialog.set_response_appearance("close", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("keep")
        dialog.set_close_response("keep")
        dialog.connect("response", lambda _dialog, response: self._active_work_close_response(closing, response))
        dialog.present(closing)

    def _active_work_close_response(self, closing: AiraWindow, response: str) -> None:
        if response != "close":
            return
        self._active_work_close_confirmed = True
        closing.close()

    def _complete_final_lock(self, closing: AiraWindow) -> None:
        self._final_lock_pending = False
        self._final_lock_completed = True
        closing._encrypted_session_active = False
        closing.close()

    def _final_lock_failed(self, closing: AiraWindow, message: str) -> None:
        self._final_lock_pending = False
        closing._show_toast(message)

    def open_new_window(self) -> None:
        self._create_window().present()

    def do_activate(self) -> None:
        _LOG.debug("application_activate has_primary_window=%s", self._window is not None)
        try:
            if self._window is None:
                self._create_window()
            self._window.present()
        except Exception:
            # A construction failure must never leave this process owning the
            # application id with no window: every later launch is forwarded here
            # and would hang waiting for a reply that never comes.
            _LOG.exception("application_activate_failed")
            self._present_startup_failure()

    def _present_startup_failure(self) -> None:
        """Show a recoverable failure window so a broken launch cannot wedge the app id."""
        try:
            window = Adw.Window(application=self, title="Aira Desktop")
            window.set_default_size(520, 380)
            page = Adw.StatusPage(
                icon_name="dialog-error-symbolic",
                title="Aira could not open its window",
                description=(
                    "The native window failed to build. Details are in the local log; "
                    "quit and start Aira again."
                ),
            )
            quit_button = Gtk.Button(label="Quit Aira")
            quit_button.add_css_class("pill")
            quit_button.add_css_class("suggested-action")
            quit_button.connect("clicked", lambda *_args: self.quit())
            page.set_child(quit_button)
            window.set_content(page)
            window.present()
            self._startup_failure_window = window
        except Exception:
            _LOG.exception("startup_failure_window_failed")
            self.quit()

    def do_command_line(self, command_line: Gio.ApplicationCommandLine) -> int:
        arguments = command_line.get_arguments()
        # ``--demo`` is resolved before the first window exists, because the
        # window picks its transport (real bridge or in-RAM demo backend) as it
        # is constructed.
        if b"--demo" in arguments:
            os.environ["AIRA_DEMO"] = "1"
            _LOG.debug("demo_mode_enabled source=command_line")
        debug_enabled = b"--debug" in arguments or b"-d" in arguments
        if debug_enabled:
            os.environ["AIRA_DEBUG"] = "1"
            logging.getLogger().setLevel(logging.DEBUG)
            _LOG.debug("debug_command_line_enabled build_id=%s argument_count=%d", BUILD_ID, len(arguments))
            self._log_appearance_context()
        _LOG.debug("application_command_line debug=%s argument_count=%d", debug_enabled, len(arguments))
        self.activate()
        return 0

    @staticmethod
    def _host_color_scheme() -> Adw.ColorScheme:
        """Resolve the launcher-provided semantic preference without importing host CSS."""
        preference = os.environ.get("AIRA_HOST_GTK_COLOR_SCHEME", "").casefold()
        if "prefer-dark" in preference:
            return Adw.ColorScheme.PREFER_DARK
        if "prefer-light" in preference:
            return Adw.ColorScheme.PREFER_LIGHT
        return Adw.ColorScheme.DEFAULT

    def _apply_host_color_preference(self) -> None:
        """Honor only the host's semantic color preference, not host GTK CSS."""
        Adw.StyleManager.get_default().set_color_scheme(self._host_color_scheme())

    def send_redacted_notification(self, event: str) -> None:
        """Emit one native notification whose text contains no conversation or provider content."""
        body_by_event = {
            "completion": "Work completed in an Aira chat.",
            "failure": "Work needs attention in an Aira chat.",
            "approval": "Aira needs approval before starting local computer work.",
        }
        body = body_by_event.get(event)
        if body is None:
            return
        notification = Gio.Notification.new("Aira Desktop")
        notification.set_body(body)
        self.send_notification(f"aira-{event}", notification)

    def apply_theme(self, theme: str) -> None:
        """Apply persisted appearance while keeping System bound to host semantics."""
        schemes = {
            "light": Adw.ColorScheme.FORCE_LIGHT,
            "dark": Adw.ColorScheme.FORCE_DARK,
        }
        Adw.StyleManager.get_default().set_color_scheme(schemes.get(theme.casefold().strip(), self._host_color_scheme()))

    def do_shutdown(self) -> None:
        _LOG.debug("application_shutdown window_count=%d", len(self._windows))
        for window in tuple(self._windows):
            window.close_transport()
        self._windows.clear()
        self._window = None
        Adw.Application.do_shutdown(self)

    @staticmethod
    def _log_appearance_context() -> None:
        """Log only non-sensitive effective GTK appearance information."""
        settings = Gtk.Settings.get_default()
        if settings is None:
            _LOG.debug("gtk_appearance_context=unavailable")
            return
        try:
            style_manager = Adw.StyleManager.get_default()
            color_scheme = style_manager.get_color_scheme().value_nick
        except Exception:
            color_scheme = "unavailable"
        _LOG.debug(
            "gtk_appearance theme=%s icon_theme=%s prefer_dark=%s color_scheme=%s",
            settings.get_property("gtk-theme-name"),
            settings.get_property("gtk-icon-theme-name"),
            settings.get_property("gtk-application-prefer-dark-theme"),
            color_scheme,
        )

    def _install_css(self) -> None:
        stylesheet = Path(__file__).with_name("resources") / "style.css"
        if not stylesheet.exists():
            _LOG.debug("gtk_css_unavailable path=%s", stylesheet.name)
            return
        provider = Gtk.CssProvider()
        provider.load_from_path(str(stylesheet))
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
            _LOG.debug("gtk_css_installed filename=%s", stylesheet.name)
        else:
            _LOG.debug("gtk_css_not_installed reason=no_display")


def _demo_requested(argv: list[str]) -> bool:
    return "--demo" in argv


def run(argv: list[str] | None = None) -> int:
    arguments = argv if argv is not None else sys.argv
    debug_enabled = _debug_requested(arguments)
    if debug_enabled:
        os.environ["AIRA_DEBUG"] = "1"
    if _demo_requested(arguments):
        os.environ["AIRA_DEMO"] = "1"
    logging.basicConfig(
        level=logging.DEBUG if debug_enabled else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    if debug_enabled:
        _install_debug_audit_hook()
        _LOG.debug("debug_bootstrap enabled=true argv_count=%d; diagnostics redact credentials and message content", len(arguments))
    application = AiraApplication()
    return application.run(arguments)
