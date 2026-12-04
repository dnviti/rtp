"""Keep row objects (and the user's selection) alive across samples and sorts."""

from gi.repository import Gio, GObject

from rtp.core.api import ProcessSample
from .model import NO_READING, UNAVAILABLE, UNREADABLE, memory, percent, rate
from .widgets import Gtk, label

COLUMNS = (("Name", "name", str), ("PID", "pid", str), ("CPU", "cpu_percent", percent),
           ("Threads", "threads", str), ("RSS", "rss", memory), ("VRAM", "vram", memory),
           ("GPU", "gpu_percent", percent), ("Read/s", "read_bps", rate), ("Write/s", "write_bps", rate))


class Row(GObject.Object):
    __gsignals__ = {"updated": (GObject.SignalFlags.RUN_LAST, None, ())}

    def __init__(self, sample: ProcessSample, device_reading: bool):
        super().__init__()
        self.sample = sample
        self.device_reading = device_reading


class ProcessTable(Gtk.ScrolledWindow):
    def __init__(self):
        super().__init__(vexpand=True)
        self.store = Gio.ListStore.new(Row)
        self.rows: dict[tuple[int, int], Row] = {}
        model = Gtk.SortListModel(model=self.store)
        self.selection = Gtk.SingleSelection(model=model, autoselect=False, can_unselect=True)
        self.view = Gtk.ColumnView(model=self.selection, show_row_separators=True)
        self.set_child(self.view)
        for title, field, fmt in COLUMNS:
            factory = Gtk.SignalListItemFactory()
            factory.connect("setup", self._setup, field)
            factory.connect("bind", self._bind, field, fmt)
            factory.connect("unbind", self._unbind)
            col = Gtk.ColumnViewColumn(title=title, factory=factory, resizable=True, expand=field == "name")
            col.set_sorter(Gtk.CustomSorter.new(self._compare, field))
            self.view.append_column(col)
            if field == "cpu_percent":
                self.view.sort_by_column(col, Gtk.SortType.DESCENDING)
        model.set_sorter(self.view.get_sorter())

    @staticmethod
    def _compare(a: Row, b: Row, field: str) -> int:
        x, y = getattr(a.sample, field), getattr(b.sample, field)
        if x is None or y is None:
            return (x is not None) - (y is not None)
        return (x > y) - (x < y)

    @staticmethod
    def _setup(_factory, item, field) -> None:
        cell = label(align=0 if field == "name" else 1)
        if field == "name":
            cell.set_width_chars(14)
            cell.set_max_width_chars(32)
        else:
            cell.set_ellipsize(0)  # Do not truncate units; scroll the table instead.
            cell.add_css_class("numeric")
        item.set_child(cell)

    @staticmethod
    def _bind(_factory, item, field, fmt) -> None:
        cell = item.get_child()

        def refresh(row):
            value = getattr(row.sample, field)
            cell.set_label(fmt(value))
            if field == "name":
                cell.set_tooltip_text(row.sample.cmdline)
            elif field in ("read_bps", "write_bps"):
                cell.set_tooltip_text(UNREADABLE if value is None else None)
            elif field == "gpu_percent":
                reason = NO_READING if row.device_reading else UNAVAILABLE
                cell.set_tooltip_text(reason if value is None else None)

        row = item.get_item()
        item.row_handler = row.connect("updated", refresh)
        refresh(row)

    @staticmethod
    def _unbind(_factory, item) -> None:
        item.get_item().disconnect(item.row_handler)

    def teardown(self) -> None:
        self.view.set_model(None)  # Releases bound cells and disconnects their row handlers.
        self.selection.set_model(None)
        self.store.remove_all()
        self.rows.clear()

    def update(self, samples: tuple[ProcessSample, ...], device_reading: bool) -> None:
        gone = self.rows.keys() - {(p.pid, p.start_time) for p in samples}
        if gone:
            for i in reversed(range(self.store.get_n_items())):
                sample = self.store.get_item(i).sample
                identity = (sample.pid, sample.start_time)
                if identity in gone:
                    self.store.remove(i)
                    del self.rows[identity]
        for p in samples:
            identity = (p.pid, p.start_time)
            row = self.rows.get(identity)
            if row is None:
                row = self.rows[identity] = Row(p, device_reading)
                self.store.append(row)
            else:
                row.sample = p
                row.device_reading = device_reading
                row.emit("updated")
        self.view.get_sorter().changed(Gtk.SorterChange.DIFFERENT)
