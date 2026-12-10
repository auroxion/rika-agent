"""Reusable native identity preview for onboarding and Settings."""
from __future__ import annotations

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk


class ProfilePreview(Gtk.Box):
    """Show selected local avatar or libadwaita initials for an identity."""

    def __init__(self, *, compact: bool = False, centered: bool = False) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL if centered else Gtk.Orientation.HORIZONTAL, spacing=8 if centered else 12)
        self.add_css_class("profile-preview")
        if centered:
            self.add_css_class("profile-header")
        self.set_halign(Gtk.Align.CENTER if centered else Gtk.Align.START)
        size = 96 if centered else (48 if compact else 72)
        self._avatar = Adw.Avatar.new(size, "A", True)
        self._avatar.set_show_initials(True)
        self._avatar.set_valign(Gtk.Align.CENTER)
        labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        labels.set_valign(Gtk.Align.CENTER)
        labels.set_halign(Gtk.Align.CENTER if centered else Gtk.Align.START)
        self._name = Gtk.Label(xalign=0.5 if centered else 0)
        self._name.add_css_class("heading")
        self._source = Gtk.Label(xalign=0.5 if centered else 0)
        self._source.add_css_class("caption")
        self._source.add_css_class("dim-label")
        labels.append(self._name)
        labels.append(self._source)
        self._avatar.set_halign(Gtk.Align.CENTER if centered else Gtk.Align.START)
        self.append(self._avatar)
        self.append(labels)
        self.update("", None)

    def update(self, display_name: str, avatar_path: str | None) -> str | None:
        """Refresh from persistent metadata and return a safe local decode warning."""
        name = display_name.strip() or "Aira user"
        self._name.set_label(name)
        self._avatar.set_text(name)
        self._avatar.set_custom_image(None)
        if not avatar_path:
            self._source.set_label("Using initials because no profile picture is configured.")
            return None
        try:
            texture = Gdk.Texture.new_from_file(Gio.File.new_for_path(avatar_path))
        except GLib.Error:
            self._source.set_label("The selected profile picture is unavailable; initials are shown instead.")
            return "The selected profile picture could not be opened. Aira is showing initials instead."
        self._avatar.set_custom_image(texture)
        self._source.set_label("Using the selected local profile picture.")
        return None
