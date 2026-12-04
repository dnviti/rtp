"""Small native widget constructors shared across pages."""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk, Pango


def label(text: str = "", *classes: str, align: float = 0) -> Gtk.Label:
    widget = Gtk.Label(label=text, xalign=align, css_classes=list(classes))
    widget.set_ellipsize(Pango.EllipsizeMode.END)
    return widget


def column(spacing: int = 0) -> Gtk.Box:
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)


def margins(widget: Gtk.Widget, size: int) -> None:
    widget.set_margin_start(size)
    widget.set_margin_end(size)
    widget.set_margin_top(size)
    widget.set_margin_bottom(size)


def icon_button(icon: str, title: str) -> Gtk.Button:
    widget = Gtk.Button(icon_name=icon, tooltip_text=title)
    widget.update_property([Gtk.AccessibleProperty.LABEL], [title])
    return widget


def scroll(widget: Gtk.Widget) -> Gtk.ScrolledWindow:
    return Gtk.ScrolledWindow(child=widget, hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
