"""Interactive VTE window bound only to an approved MachineBox guest terminal."""
from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Vte", "3.91")
from gi.repository import Adw, Gdk, Gtk, Vte


class TerminalWindow(Adw.Window):
    """A terminal that never displays or writes a host-shell fallback."""

    def __init__(self, parent: Gtk.Window, send_frame: Callable[[dict[str, str]], bool]) -> None:
        super().__init__(transient_for=parent, modal=False, title="Aira Terminal")
        self.set_default_size(980, 650)
        self.add_css_class("terminal-window")
        self._send_frame = send_frame
        self._chat_id: str | None = None
        self._request_id: str | None = None
        self._approval_nonce: str | None = None
        self._ready_session_id: str | None = None
        self._origin_parent = parent
        self._detached = False

        self.terminal = Vte.Terminal()
        self.terminal.set_scrollback_lines(10_000)
        self.terminal.set_allow_hyperlink(True)
        self.terminal.set_hexpand(True)
        self.terminal.set_vexpand(True)
        self.terminal.connect("commit", self._commit)
        self.terminal.connect("notify::column-count", self._grid_changed)
        self.terminal.connect("notify::row-count", self._grid_changed)
        key_controller = Gtk.EventControllerKey()
        key_controller.connect("key-pressed", self._key_pressed)
        self.terminal.add_controller(key_controller)

        self._stack = Gtk.Stack(vexpand=True, hexpand=True)
        self._status_page = Adw.StatusPage()
        self._status_page.set_icon_name("computer-symbolic")
        self._status_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.CENTER)
        self._start_vm = Gtk.Button(label="Start this chat’s VM")
        self._start_vm.add_css_class("suggested-action")
        self._start_vm.connect("clicked", self._start_requested)
        self._status_actions.append(self._start_vm)
        self._status_page.set_child(self._status_actions)
        self._stack.add_named(self._status_page, "status")
        self._stack.add_named(self.terminal, "terminal")
        self._stack.set_visible_child_name("status")

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self._detach_button = Gtk.Button(icon_name="window-new-symbolic", tooltip_text="Detach terminal window")
        self._detach_button.add_css_class("flat")
        self._detach_button.add_css_class("circular")
        self._detach_button.connect("clicked", self._toggle_detached)
        header.pack_end(self._detach_button)
        toolbar.add_top_bar(header)
        toolbar.set_content(self._stack)
        self.set_content(toolbar)

    def _toggle_detached(self, *_args: object) -> None:
        self._detached = not self._detached
        self.set_transient_for(None if self._detached else self._origin_parent)
        self._detach_button.set_icon_name("window-restore-symbolic" if self._detached else "window-new-symbolic")
        self._detach_button.set_tooltip_text("Reattach terminal window" if self._detached else "Detach terminal window")

    def request_machine(self, chat_id: str) -> bool:
        """Ask the bridge for a pending VM request; this creates no guest."""
        self._chat_id = chat_id
        self._request_id = None
        self._approval_nonce = None
        self._ready_session_id = None
        self._status_page.set_title("Preparing VM confirmation")
        self._status_page.set_description("Aira is requesting an isolated guest for this chat. No VM has started yet.")
        self._start_vm.set_visible(False)
        self._stack.set_visible_child_name("status")
        self.present()
        accepted = self._send_input_frame({"type": "machine_request", "chat_id": chat_id})
        if not accepted:
            self.show_failure("The local bridge did not accept the VM request. Reconnect and try again.")
        return accepted

    def present_vm_start_confirmation(self, chat_id: str, request_id: str, approval_nonce: str) -> None:
        """Show a one-use server-issued approval boundary for this specific chat."""
        self._chat_id = chat_id
        self._request_id = request_id
        self._approval_nonce = approval_nonce
        self._ready_session_id = None
        self._status_page.set_title("No VM is running for this chat")
        self._status_page.set_description(
            "Start an isolated MachineBox guest for this chat before opening its interactive terminal."
        )
        self._start_vm.set_label("Start this chat’s VM")
        self._start_vm.set_visible(True)
        self._start_vm.set_sensitive(True)
        self._stack.set_visible_child_name("status")
        self.present()

    def show_base_image_required(self) -> None:
        self._chat_id = None
        self._request_id = None
        self._approval_nonce = None
        self._ready_session_id = None
        self._status_page.set_title("A base image is required")
        self._status_page.set_description(
            "Choose an accessible MachineBox base image in Settings before starting a chat VM."
        )
        self._start_vm.set_visible(False)
        self._stack.set_visible_child_name("status")
        self.present()

    def show_starting(self, chat_id: str) -> None:
        if chat_id != self._chat_id:
            return
        self._status_page.set_title("Starting this chat’s VM")
        self._status_page.set_description("Aira is creating the approved isolated guest and opening its guest terminal service.")
        self._start_vm.set_visible(False)
        self._stack.set_visible_child_name("status")
        self.present()

    def mark_ready(self, chat_id: str, session_id: str) -> None:
        if chat_id != self._chat_id:
            return
        self._ready_session_id = session_id
        self._stack.set_visible_child_name("terminal")
        self.present()
        self.terminal.grab_focus()

    def show_failure(self, message: str) -> None:
        self._ready_session_id = None
        self._status_page.set_title("Guest terminal is unavailable")
        self._status_page.set_description(message)
        self._start_vm.set_visible(bool(self._request_id and self._approval_nonce))
        self._start_vm.set_sensitive(True)
        self._stack.set_visible_child_name("status")
        self.present()

    def feed(self, data: str) -> None:
        if self._stack.get_visible_child_name() == "terminal":
            self.terminal.feed(data.encode("utf-8", errors="replace"))

    def _start_requested(self, *_args: object) -> None:
        if self._chat_id is None or self._request_id is None or self._approval_nonce is None:
            return
        self._start_vm.set_sensitive(False)
        self.show_starting(self._chat_id)
        if not self._send_input_frame(
            {
                "type": "machine_approve",
                "chat_id": self._chat_id,
                "request_id": self._request_id,
                "approval_nonce": self._approval_nonce,
            }
        ):
            self.show_failure("The local bridge did not accept this VM approval. Reconnect and request a new confirmation.")

    def _grid_changed(self, *_args: object) -> None:
        if self._chat_id is None or self._ready_session_id is None:
            return
        columns = max(1, min(512, int(self.terminal.get_column_count())))
        rows = max(1, min(512, int(self.terminal.get_row_count())))
        self._send_input_frame({
            "type": "terminal_resize",
            "chat_id": self._chat_id,
            "columns": str(columns),
            "rows": str(rows),
        })

    def _commit(self, _terminal: Vte.Terminal, text: str, _size: int) -> None:
        self._send_input(text)

    def _key_pressed(self, _controller: Gtk.EventControllerKey, keyval: int, _keycode: int, state: Gdk.ModifierType) -> bool:
        if self._stack.get_visible_child_name() != "terminal" or self._ready_session_id is None:
            return False
        if state & Gdk.ModifierType.CONTROL_MASK and Gdk.KEY_a <= keyval <= Gdk.KEY_z:
            return self._send_input(chr(keyval - Gdk.KEY_a + 1))
        sequences = {
            Gdk.KEY_Return: "\r", Gdk.KEY_KP_Enter: "\r", Gdk.KEY_BackSpace: "\x7f", Gdk.KEY_Tab: "\t",
            Gdk.KEY_Escape: "\x1b", Gdk.KEY_Up: "\x1b[A", Gdk.KEY_Down: "\x1b[B",
            Gdk.KEY_Right: "\x1b[C", Gdk.KEY_Left: "\x1b[D", Gdk.KEY_Home: "\x1b[H",
            Gdk.KEY_End: "\x1b[F", Gdk.KEY_Page_Up: "\x1b[5~", Gdk.KEY_Page_Down: "\x1b[6~",
            Gdk.KEY_Delete: "\x1b[3~",
        }
        return self._send_input(sequences[keyval]) if keyval in sequences else False

    def _send_input(self, text: str) -> bool:
        return self._send_input_frame({"type": "terminal_bytes", "data": text})

    def _send_input_frame(self, frame: dict[str, str]) -> bool:
        # Keystrokes keep flowing to this window's chat even when the user has
        # since selected another conversation in the main window.
        if self._chat_id:
            frame.setdefault("chat_id", self._chat_id)
        return bool(self._send_frame(frame))
