"""Steam session list and the searchable manual process picker."""

from collections.abc import Callable, Sequence
from time import time

from rtp.core.api import ProcessInfo, Session
from .model import duration
from .widgets import Adw, Gtk, column, label, margins, scroll


class Sessions(Gtk.ScrolledWindow):
    def __init__(self, choose: Callable, attach: Callable, activate: Callable, follow: bool, toggle: Callable):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        self.handlers = []
        body = column(20)
        margins(body, 24)
        body.set_margin_top(32)
        self.set_child(Adw.Clamp(child=body, maximum_size=820, tightening_threshold=650))
        body.append(label("Sessions", "title-1"))
        actions = Gtk.Box(spacing=8)
        for title, icon, cb in (("Choose Executable…", "document-open-symbolic", choose),
                                ("Attach to Process…", "list-add-symbolic", attach)):
            button = Gtk.Button(child=Adw.ButtonContent(icon_name=icon, label=title))
            self.handlers.append((button, button.connect("clicked", cb)))
            actions.append(button)
        body.append(actions)
        body.append(label("Running on Steam", "title-3"))
        self.stack = Gtk.Stack(vhomogeneous=False)
        body.append(self.stack)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        self.handlers.append((self.list, self.list.connect("row-activated", lambda _, row: activate(row.session))))
        self.stack.add_named(self.list, "list")
        self.empty = Adw.StatusPage(icon_name="applications-games-symbolic", title="No running Steam sessions",
                                    description="Start a game from Steam, choose an executable, or attach to a running process")
        self.empty.add_css_class("card")
        self.stack.add_named(self.empty, "empty")
        self.rows: dict[str, Adw.ActionRow] = {}
        self.order: dict[str, int] = {}
        self.list.set_sort_func(lambda a, b: self.order[a.session.key] - self.order[b.session.key])
        prefs = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        switch = Adw.SwitchRow(title="Follow new Steam sessions", subtitle="Open a profile when a new game starts",
                               active=follow)
        self.handlers.append((switch, switch.connect("notify::active", lambda w, _p: toggle(w.get_active()))))
        prefs.append(switch)
        body.append(prefs)

    def teardown(self) -> None:
        self.list.set_sort_func(None)
        for widget, handler in self.handlers:
            widget.disconnect(handler)
        self.handlers.clear()

    def update(self, sessions: Sequence[Session]) -> None:
        self.order = {s.key: i for i, s in enumerate(sessions)}
        for key in self.rows.keys() - self.order.keys():
            self.list.remove(self.rows.pop(key))
        for s in sessions:
            row = self.rows.get(s.key)
            if row is None:
                row = self.rows[s.key] = Adw.ActionRow(activatable=True, use_markup=False, title_lines=1, subtitle_lines=1)
                row.add_prefix(Gtk.Image(icon_name="applications-games-symbolic", pixel_size=28))
                row.age = label("", "caption", "dim-label", "numeric")
                row.add_suffix(row.age)
                row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
                row.session = s
                self.list.append(row)
            row.session = s
            row.set_title(s.title)
            sub = f"App {s.app_id if s.app_id is not None else '—'}   ·   {s.executable or '—'}"
            row.set_subtitle(sub)
            row.set_tooltip_text(sub)
            row.age.set_label(duration(time() - s.started if s.started else None))
        self.list.invalidate_sort()
        self.stack.set_visible_child_name("list" if sessions else "empty")


class ProcessPicker(Adw.Dialog):
    def __init__(self, processes: Sequence[ProcessInfo], pick: Callable[[int, int], None]):
        super().__init__(title="Attach to Process", content_width=600, content_height=530)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        self.set_child(toolbar)
        body = column(10)
        margins(body, 12)
        toolbar.set_content(body)
        entry = Gtk.SearchEntry(placeholder_text="Search by name, PID or command line")
        body.append(entry)
        rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        rows.set_placeholder(Adw.StatusPage(title="No matching processes", icon_name="system-search-symbolic"))
        body.append(scroll(rows))
        for p in processes:
            row = Adw.ActionRow(title=f"{p.name}  ·  {p.pid}", subtitle=p.cmdline or "—", use_markup=False,
                                activatable=True, title_lines=1, subtitle_lines=1)
            row.identity = (p.pid, p.start_time)
            row.search = f"{p.name} {p.pid} {p.cmdline}".casefold()
            row.set_tooltip_text(p.cmdline)
            rows.append(row)
        entry.connect("search-changed", self._search, rows)
        rows.connect("row-activated", self._activate, pick)
        self.set_focus(entry)

    @staticmethod
    def _search(entry, rows) -> None:
        query = entry.get_text().strip().casefold()
        rows.set_filter_func(lambda row: query in row.search)

    @staticmethod
    def _activate(rows, row, pick) -> None:
        rows.get_ancestor(ProcessPicker).close()
        pick(*row.identity)
