"""One fixed-time plot shared by every graph. Missing readings leave gaps."""

from collections import deque
from collections.abc import Callable, Sequence
from itertools import chain
import math

import cairo

from .model import DASH, NO_READING, UNAVAILABLE, WINDOW, percent, upper_bound
from .widgets import Gtk, column, label, margins


class Graph(Gtk.Box):
    def __init__(self, title: str, names: tuple[str, ...], fmt: Callable, fixed: float | None = None,
                 missing: str = UNAVAILABLE):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, css_classes=["card"], hexpand=True)
        self.names, self.fmt, self.fixed = names, fmt, fixed
        self.missing = missing
        self.points: deque[tuple[float, Sequence[float | None]]] = deque()
        self.maximum = fixed or 1.0
        inner = column(5)
        margins(inner, 14)
        self.append(inner)
        heading = Gtk.Box(spacing=8)
        self.title = label(title, "heading")
        self.title.set_hexpand(True)
        heading.append(self.title)
        self.limit = label("", "caption", "dim-label")
        heading.append(self.limit)
        inner.append(heading)
        self.area = Gtk.DrawingArea(content_height=54, hexpand=True)
        self.area.set_draw_func(self.draw)
        overlay = Gtk.Overlay(child=self.area)
        self.empty = label("Waiting for a sample…", "caption", "dim-label", align=.5)
        overlay.add_overlay(self.empty)
        inner.append(overlay)
        self.lines = []
        for i, name in enumerate(names):
            row = Gtk.Box(spacing=5)
            swatch = label("●", ("accent", "success", "warning")[i], "caption")
            row.append(swatch)
            tag = label(name, "caption")
            row.append(tag)
            current = label(DASH, "caption", "numeric")
            row.append(current)
            stats = label("", "caption", "dim-label", align=1)
            stats.set_hexpand(True)
            row.append(stats)
            inner.append(row)
            self.lines.append((row, swatch, current, stats))

    def add(self, t: float, values: Sequence[float | None]) -> None:
        self.append_point(t, values)
        self.refresh()

    def append_point(self, t: float, values: Sequence[float | None]) -> None:
        self.points.append((t, values))
        while self.points[0][0] < t - WINDOW:
            self.points.popleft()

    def refresh(self, first_missing: str | None = None) -> None:
        values = self.points[-1][1]
        self.maximum = upper_bound(chain.from_iterable(v for _, v in self.points), self.fixed)
        available = any(v is not None for v in values)
        self.empty.set_label(first_missing or self.missing)
        self.empty.set_visible(not available)
        self.limit.set_label("0 – " + self.fmt(self.maximum) if available else DASH)
        for i, (row, _, current, stats) in enumerate(self.lines):
            series = [v[i] for _, v in self.points if v[i] is not None]
            current.set_label(self.fmt(values[i]))
            reason = first_missing if i == 0 and first_missing else self.missing
            if reason == UNAVAILABLE and series:
                reason = NO_READING
            text = (f"min {self.fmt(min(series))}   max {self.fmt(max(series))}"
                    if values[i] is not None else reason)
            stats.set_label(text)
            row.set_tooltip_text(f"{self.names[i]}: {self.fmt(values[i])} · {text}")
        self.area.queue_draw()

    def draw(self, widget: Gtk.DrawingArea, ctx: cairo.Context, width: int, height: int) -> None:
        if not self.points:
            return
        grid = widget.get_color()
        ctx.set_source_rgba(grid.red, grid.green, grid.blue, .12)
        ctx.set_line_width(1)
        for y in (.5, height / 2 + .5, height - .5):
            ctx.move_to(0, y)
            ctx.line_to(width, y)
        ctx.stroke()
        start = self.points[-1][0] - WINDOW
        for i, (_, swatch, _, _) in enumerate(self.lines):
            color = swatch.get_color()
            ctx.set_source_rgba(color.red, color.green, color.blue, 1)
            ctx.set_line_width(2)
            ctx.set_line_join(cairo.LINE_JOIN_ROUND)
            running = False
            for t, values in self.points:
                value = values[i]
                if value is None:
                    running = False
                    continue
                x = (t - start) * (width - 2) / WINDOW + 1
                y = (height - 3) * (1 - min(1.0, value / self.maximum)) + 1.5
                if running:
                    ctx.line_to(x, y)
                else:
                    ctx.move_to(x - .5, y)
                    ctx.line_to(x, y)
                    running = True
            ctx.stroke()


class CoreStrip(Gtk.DrawingArea):
    def __init__(self):
        super().__init__(content_height=16, hexpand=True, css_classes=["accent"], focusable=True)
        self.values = ()
        self.set_draw_func(self.draw)

    def update(self, values: tuple[float, ...]) -> None:
        self.values = values
        detail = ", ".join(f"CPU {i}: {percent(v)}" for i, v in enumerate(values))
        self.set_tooltip_text(detail or "Not available on this system")
        self.update_property([Gtk.AccessibleProperty.LABEL], [detail or "No core readings"])
        self.queue_draw()

    def draw(self, widget: Gtk.DrawingArea, ctx: cairo.Context, width: int, height: int) -> None:
        if not self.values:
            return
        color = widget.get_color()
        columns = min(len(self.values), max(1, width // 6))
        w, h = width / columns, height / math.ceil(len(self.values) / columns)
        for i, value in enumerate(self.values):
            ctx.set_source_rgba(color.red, color.green, color.blue, .12 + .88 * min(1, value / 100))
            ctx.rectangle(i % columns * w, i // columns * h, max(1, w - 2), max(1, h - 1))
            ctx.fill()
