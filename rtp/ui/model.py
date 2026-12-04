"""Display-independent presentation logic. All controller methods run on the UI thread."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterable
import json
from math import ceil, floor, log10
from pathlib import Path
from tempfile import NamedTemporaryFile

from rtp.core.api import Monitor, Provider, Sample, Session

DASH = "—"
WINDOW = 60.0
UNAVAILABLE = "Not available on this system"
UNREADABLE = "Not readable for this process"
NO_READING = "No reading this interval"


def percent(value: float | None) -> str:
    return DASH if value is None else f"{value:.1f}%"


def memory(value: float | None) -> str:
    if value is None:
        return DASH
    for unit in ("B", "KiB", "MiB", "GiB"):
        if abs(value) < 1024 or unit == "GiB":
            return f"{value:.0f} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024


def rate(value: float | None) -> str:
    if value is None:
        return DASH
    for unit in ("B/s", "kB/s", "MB/s", "GB/s"):
        if abs(value) < 1000 or unit == "GB/s":
            return f"{value:.0f} B/s" if unit == "B/s" else f"{value:.1f} {unit}"
        value /= 1000


def duration(seconds: float | None) -> str:
    if seconds is None:
        return DASH
    mins, secs = divmod(max(0, int(seconds)), 60)
    hours, mins = divmod(mins, 60)
    return f"{hours}:{mins:02}:{secs:02}" if hours else f"{mins}:{secs:02}"


def upper_bound(values: Iterable[float | None], fixed: float | None = None) -> float:
    """Use a 1/2/5/10 scale; zero-only traces still have a drawable range."""
    if fixed is not None:
        return fixed
    highest = max((v for v in values if v is not None), default=0)
    if highest <= 0:
        return 1.0
    unit = 10 ** floor(log10(highest))
    return unit * next(n for n in (1, 2, 5, 10) if n >= ceil(highest / unit))


def load_follow(directory: Path) -> bool:
    try:
        settings = json.loads((directory / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    return not isinstance(settings, dict) or settings.get("follow") is not False


def save_follow(directory: Path, follow: bool) -> None:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=directory, encoding="utf-8", delete=False) as file:
        path = Path(file.name)
        try:
            json.dump({"follow": follow}, file)
            file.close()
            path.replace(directory / "settings.json")
        finally:
            path.unlink(missing_ok=True)


class Controller:
    def __init__(self, provider: Provider, dispatch: Callable, updated: Callable[[Sample], None]):
        self.provider = provider
        self.dispatch = dispatch
        self.updated = updated
        self.history: deque[Sample] = deque(maxlen=300)
        self.session: Session | None = None
        self.waiting: str | None = None
        self.monitor: Monitor | None = None
        self.known: set[str] | None = None
        self.generation = 0

    def follow_candidate(self, sessions: list[Session], follow: bool) -> Session | None:
        candidate = None
        if self.known is not None and follow and not self.session and not self.waiting:
            candidate = next((s for s in sessions if s.key not in self.known), None)
        self.known = {s.key for s in sessions}
        return candidate

    def open(self, session: Session) -> None:
        self.close()
        self.session = session
        generation = self.generation
        self.monitor = self.provider.monitor(
            session, 1.0, lambda s: self.dispatch(self._accept, generation, s)
        )

    def _accept(self, generation: int, sample: Sample) -> bool:
        if generation == self.generation:
            self.history.append(sample)
            self.updated(sample)
            if not sample.alive:
                self._stop()
        return False  # GLib.SOURCE_REMOVE

    def _stop(self) -> None:
        if self.monitor is not None:
            self.monitor.stop()
            self.monitor = None

    def close(self) -> None:
        # An idle callback from the previous monitor may already be queued.
        self.generation += 1
        self._stop()
        self.history.clear()
        self.session = self.waiting = None
