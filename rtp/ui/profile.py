"""A session's overview and sortable process view."""

from rtp.core.api import Sample, Session, SessionKind
from .graphs import CoreStrip, Graph
from .model import DASH, NO_READING, UNAVAILABLE, UNREADABLE, WINDOW, duration, memory, percent, rate
from .process_table import ProcessTable
from .widgets import Gtk, column, label, margins, scroll

KINDS = {SessionKind.STEAM: "Steam", SessionKind.EXECUTABLE: "Executable", SessionKind.PROCESS: "Process"}


def temperature(v: float | None) -> str:
    return DASH if v is None else f"{v:.0f} °C"


def power(v: float | None) -> str:
    return DASH if v is None else f"{v:.1f} W"


class Profile(Gtk.Box):
    def __init__(self, session: Session, history):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.session = session
        self.history = history
        self.devices: tuple[tuple[int, str], ...] = ()
        self.last_live: Sample | None = None
        self.pages = Gtk.Stack(vexpand=True)
        self.pages.set_vhomogeneous(False)
        self.table = ProcessTable()
        body = column(16)
        margins(body, 20)
        top = Gtk.Box(spacing=8)
        titles = column(2)
        titles.set_hexpand(True)
        titles.append(label(session.title, "title-1"))
        self.subtitle = label("", "dim-label")
        titles.append(self.subtitle)
        top.append(titles)
        self.state = label("Connecting", "heading")
        top.append(self.state)
        body.append(top)
        switch = Gtk.StackSwitcher(stack=self.pages, halign=Gtk.Align.START)
        body.append(switch)
        self.append(body)
        self.append(self.pages)

        overview = column(16)
        overview.set_margin_start(20)
        overview.set_margin_end(20)
        overview.set_margin_bottom(20)
        self.pages.add_titled(scroll(overview), "overview", "Overview")
        self.pages.add_titled(self.table, "processes", "Processes")
        tiles = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, row_spacing=6,
                            column_spacing=6, min_children_per_line=3, max_children_per_line=7)
        overview.append(tiles)
        self.values = []
        for title in ("CPU", "Threads", "Memory RSS", "VRAM", "GPU · session", "Disk read", "Disk write"):
            tile = column(5)
            tile.add_css_class("card")
            tile.set_size_request(128, -1)
            inner = column(3)
            margins(inner, 10)
            caption = label(title, "caption", "dim-label")
            inner.append(caption)
            value = label(DASH, "heading", "numeric")
            inner.append(value)
            tile.append(inner)
            child = Gtk.FlowBoxChild(child=tile, focusable=False)
            tiles.append(child)
            self.values.append(value)

        head = Gtk.Box(spacing=12)
        heading = label("Resource history", "title-3")
        heading.set_hexpand(True)
        head.append(heading)
        head.append(label("Last 60 seconds", "caption", "dim-label"))
        self.picker = Gtk.DropDown(visible=False, tooltip_text="Graphics device for device-wide readings")
        self.picker.update_property([Gtk.AccessibleProperty.LABEL], ["Graphics device"])
        self.picker_handler = self.picker.connect("notify::selected", self._device_selected)
        head.append(self.picker)
        overview.append(head)
        grid = Gtk.Grid(column_homogeneous=True, column_spacing=10, row_spacing=10)
        overview.append(grid)
        self.cpu = Graph("CPU activity", ("Session",), percent)
        self.cores = CoreStrip()
        strip = Gtk.Box(spacing=8)
        strip.set_margin_start(14)
        strip.set_margin_end(14)
        strip.set_margin_bottom(12)
        self.cores_label = label("System cores", "caption", "dim-label")
        strip.append(self.cores_label)
        strip.append(self.cores)
        self.cpu.append(strip)
        self.ram = Graph("Memory", ("RSS", "Swap"), memory)
        self.gpu = Graph("GPU utilisation", ("Session", "Device"), percent, 100)
        self.vram = Graph("Video memory", ("Session", "Device used", "Device total"), memory)
        self.disk = Graph("Storage I/O", ("Read", "Write"), rate, missing=UNREADABLE)
        self.temp = Graph("GPU temperature", ("Device",), temperature)
        self.power = Graph("GPU power", ("Device",), power)
        self.device_graphs = (self.gpu, self.vram, self.temp, self.power)
        for i, g in enumerate((self.cpu, self.ram, self.gpu, self.vram, self.disk, self.temp, self.power)):
            grid.attach(g, i % 2, i // 2, 1, 1)
        self._timing(None)

    def _timing(self, sample: Sample | None) -> None:
        elapsed = (sample.wall - self.session.started if sample and self.session.started else
                   sample.time if sample else None)
        self.subtitle.set_label(f"{KINDS[self.session.kind]}   ·   PID {self.session.root_pid}   ·   {duration(elapsed)} elapsed")

    @property
    def gpu_index(self) -> int:
        selected = self.picker.get_selected()
        return self.devices[selected][0] if selected < len(self.devices) else 0

    def _append_gpu(self, sample: Sample) -> None:
        index = self.gpu_index
        gpu = next((g for g in sample.system.gpus if g.index == index), None)
        self.gpu.append_point(sample.time, (sample.gpu_percent, gpu.util_percent if gpu else None))
        self.vram.append_point(sample.time, (sample.vram, gpu.vram_used if gpu else None, gpu.vram_total if gpu else None))
        self.temp.append_point(sample.time, (gpu.temperature_c if gpu else None,))
        self.power.append_point(sample.time, (gpu.power_w if gpu else None,))

    def _refresh_gpu(self) -> None:
        session, device = self.gpu.points[-1][1]
        reason = NO_READING if device is not None else UNAVAILABLE
        self.values[4].set_tooltip_text(reason if session is None else None)
        self.gpu.refresh(reason)
        for graph in (self.vram, self.temp, self.power):
            graph.refresh()

    def _device_selected(self, *_args) -> None:
        for graph in self.device_graphs:
            graph.points.clear()
        if self.last_live:
            for sample in self.history:
                if sample.alive and sample.time >= self.last_live.time - WINDOW:
                    self._append_gpu(sample)
            if self.gpu.points:
                self._refresh_gpu()

    def teardown(self) -> None:
        self.picker.disconnect(self.picker_handler)
        for graph in (self.cpu, self.ram, self.disk, *self.device_graphs):
            graph.area.set_draw_func(None)
        self.cores.set_draw_func(None)
        self.table.teardown()

    def update(self, sample: Sample) -> None:
        self._timing(sample)
        self.state.set_label("Live" if sample.alive else "Ended")
        self.state.set_css_classes(["heading", "success" if sample.alive else "dim-label"])
        if not sample.alive and self.last_live:
            return  # Keep the last actual readings and processes on screen.
        self.last_live = sample
        values = (percent(sample.cpu_percent), str(sample.threads), memory(sample.rss), memory(sample.vram),
                  percent(sample.gpu_percent), rate(sample.read_bps), rate(sample.write_bps))
        for widget, text in zip(self.values, values):
            widget.set_label(text)
        for widget, value in zip(self.values[-2:], (sample.read_bps, sample.write_bps)):
            widget.set_tooltip_text(UNREADABLE if value is None else None)
        self.cpu.add(sample.time, (sample.cpu_percent,))
        self.ram.add(sample.time, (sample.rss, sample.swap))
        self.cores.update(sample.system.cpu_percent_per_core)
        self.cores_label.set_label("System cores" if sample.system.cpu_percent_per_core else "Not available on this system")
        self.disk.add(sample.time, (sample.read_bps, sample.write_bps))
        devices = tuple((g.index, g.name) for g in sample.system.gpus)
        if devices != self.devices:
            self.devices = devices
            self.picker.handler_block(self.picker_handler)
            self.picker.set_model(Gtk.StringList.new([f"GPU {i} · {name}" for i, name in devices]))
            self.picker.set_selected(0)
            self.picker.handler_unblock(self.picker_handler)
            for graph in self.device_graphs:
                graph.points.clear()
            self.picker.set_visible(bool(devices))
        self._append_gpu(sample)
        self._refresh_gpu()
        self.table.update(sample.processes, any(g.util_percent is not None for g in sample.system.gpus))
