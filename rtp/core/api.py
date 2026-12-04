"""Contract between the sampling core and the user interface.

Units: bytes, seconds, bytes per second. CPU percent counts one full core as
100, so a session can exceed 100. GPU percent is 0-100 of one device.
``None`` means "not measured", never zero: not measurable on this system, not
readable for this process, or no reading in this interval.
Every string is valid text, safe to display.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Protocol


class SessionKind(Enum):
    STEAM = "steam"  # launched by Steam (native or Proton)
    EXECUTABLE = "executable"  # a file the user picked
    PROCESS = "process"  # a running process the user picked


@dataclass(frozen=True)
class Session:
    """A game session: one root process and everything it started."""

    key: str  # stable while the session lives, unique among live sessions
    kind: SessionKind
    title: str  # game name when known, else the executable's name
    root_pid: int
    app_id: int | None = None  # Steam app id
    executable: str | None = None  # main game executable when known
    started: float = 0.0  # unix time, 0 when unknown


@dataclass(frozen=True)
class ProcessInfo:
    """A running process of this user, for the attach dialog."""

    pid: int
    name: str
    cmdline: str
    executable: str | None
    start_time: int  # clock ticks since boot; with ``pid`` it names one process


@dataclass(frozen=True)
class ProcessSample:
    pid: int
    name: str
    cmdline: str
    threads: int
    cpu_percent: float
    rss: int
    swap: int
    read_bps: float | None  # storage bytes actually read, not page-cache hits
    write_bps: float | None
    vram: int | None
    gpu_percent: float | None
    start_time: int  # clock ticks since boot; with ``pid`` it names one process


@dataclass(frozen=True)
class GpuSample:
    index: int
    name: str
    util_percent: float | None
    vram_used: int | None
    vram_total: int | None
    temperature_c: float | None
    power_w: float | None


@dataclass(frozen=True)
class SystemSample:
    cpu_percent_per_core: tuple[float, ...]  # 0-100 each
    mem_total: int
    mem_available: int
    swap_used: int
    gpus: tuple[GpuSample, ...]


@dataclass(frozen=True)
class Sample:
    """One reading of a session. Rates cover the time since the previous one."""

    time: float  # seconds since the monitor started, monotonic
    wall: float  # unix time
    alive: bool  # False once: the session ended, no sample follows
    cpu_percent: float
    threads: int
    process_count: int
    rss: int
    swap: int
    read_bps: float | None  # over the processes whose I/O is readable
    write_bps: float | None
    vram: int | None
    gpu_percent: float | None
    processes: tuple[ProcessSample, ...]  # highest CPU first
    system: SystemSample


class Monitor(Protocol):
    def stop(self) -> None:
        """Stops sampling. No callback runs after this returns."""


class Provider(Protocol):
    def sessions(self) -> list[Session]:
        """Running Steam sessions, newest first. Cheap: polled every 2 s."""

    def processes(self) -> list[ProcessInfo]:
        """This user's running processes."""

    def session_for_pid(self, pid: int, start_time: int | None = None) -> Session | None:
        """A session rooted at ``pid``, or None when it is gone or not ours.

        With ``start_time``, None also when the pid now names another process.
        """

    def session_for_executable(self, path: str) -> Session | None:
        """A session for a running process started from the file ``path``.

        ``path`` is a native binary or a Windows program run through Wine or
        Proton. None while no such process runs: the caller polls.
        """

    def monitor(self, session: Session, interval: float, on_sample: Callable[[Sample], None]) -> Monitor:
        """Samples ``session`` every ``interval`` seconds.

        ``on_sample`` runs on a worker thread. The first call comes one
        interval after the start, so every rate is a real one. The last call
        carries ``alive=False``.
        """

    def close(self) -> None:
        """Releases what the provider holds. Call once, after every monitor stopped."""


def write_csv(path: str, samples: Sequence[Sample], gpu_index: int = 0) -> None:
    """Writes session totals, one row per sample, with the GPU ``gpu_index``."""
    from .export import write_csv as write

    write(path, samples, gpu_index)
