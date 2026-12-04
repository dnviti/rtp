"""Reproducible sample streams for the demo and display-independent tests."""

from collections.abc import Callable
from dataclasses import replace
from math import cos, sin
from threading import Event, Thread
from time import time

from rtp.core.api import GpuSample, ProcessInfo, ProcessSample, Sample, Session, SessionKind, SystemSample

MiB = 1024**2


class DemoMonitor:
    def __init__(self, session: Session, interval: float, callback: Callable[[Sample], None],
                 length: int, wall_start: float):
        self.cancel = Event()

        def run() -> None:
            for i in range(length + 1):
                if self.cancel.wait(interval):
                    break
                elapsed = (i + 1) * interval
                callback(demo_sample(session, i, elapsed, wall_start + elapsed, i < length))

        self.thread = Thread(target=run, daemon=True, name="rtp-demo")
        self.thread.start()

    def stop(self) -> None:
        self.cancel.set()
        self.thread.join()


def demo_sample(session: Session, tick: int, elapsed: float, wall: float, alive: bool = True) -> Sample:
    parts = []
    for i, name in enumerate((session.title, "Render worker", "Audio service")):
        wave = sin(tick * .44 + i) + .4 * cos(tick * .91 + i)
        cpu = (120, 26, 4)[i] * (1 + .26 * wave)
        parts.append(ProcessSample(session.root_pid + i, name, f"/demo/{name}", (28, 12, 4)[i], cpu,
                                   int((1620, 480, 64)[i] * (1 + .09 * wave) * MiB), 8 * MiB,
                                   1e6 * (2 + wave) / (i + 1), 180_000 * (2 - wave),
                                   None if i == 2 else (780 - i * 120) * MiB,
                                   None if i == 2 else 32 + wave * 6, int(session.started) + i))
    gpu = GpuSample(0, "Demo graphics", 77 + 8 * sin(tick * .32),
                    int((3150 + 240 * sin(tick * .25)) * MiB), 8192 * MiB,
                    62 + 3 * sin(tick / 13), 117 + 13 * cos(tick / 5))
    system = SystemSample(tuple(40 + 35 * sin(tick * .31 + i) for i in range(12)),
                          32 * 1024 * MiB, 18 * 1024 * MiB, 24 * MiB, (gpu,))
    return Sample(elapsed, wall, alive, sum(p.cpu_percent for p in parts),
                  sum(p.threads for p in parts), len(parts), sum(p.rss for p in parts),
                  sum(p.swap for p in parts), sum(p.read_bps for p in parts), sum(p.write_bps for p in parts),
                  sum(p.vram for p in parts if p.vram is not None), None, tuple(parts), system)


class FakeProvider:
    def __init__(self, *, empty: bool = False, now: float | None = None, length: int = 90):
        self.length = length
        self.fixed_time = now
        epoch = time() if now is None else now
        self.games = [Session(f"demo:{pid}", SessionKind.STEAM, title, pid, appid,
                              f"/demo/{slug}/{slug}", epoch - 540 - i * 1800)
                      for i, (pid, appid, title, slug) in enumerate(((4100, 10101, "Meridian Drift", "meridian"),
                                                                    (5200, 20202, "Signal Garden", "signal-garden")))]
        if empty:
            self.games.clear()

    def sessions(self) -> list[Session]:
        return self.games.copy()

    def processes(self) -> list[ProcessInfo]:
        return [ProcessInfo(s.root_pid, s.title, f"{s.executable} --demo", s.executable, int(s.started))
                for s in self.games]

    def session_for_pid(self, pid: int, start_time: int | None = None) -> Session | None:
        return next((replace(s, kind=SessionKind.PROCESS) for s in self.games if s.root_pid == pid
                     and (start_time is None or start_time == int(s.started))), None)

    def session_for_executable(self, path: str) -> Session | None:
        return next((replace(s, kind=SessionKind.EXECUTABLE) for s in self.games if s.executable == path), None)

    def monitor(self, session: Session, interval: float, on_sample: Callable[[Sample], None]) -> DemoMonitor:
        def deliver(sample: Sample) -> None:
            if not sample.alive:
                self.games = [s for s in self.games if s.key != session.key]
            on_sample(sample)

        wall = time() if self.fixed_time is None else self.fixed_time
        return DemoMonitor(session, interval, deliver, self.length, wall)

    def close(self) -> None:
        self.games.clear()
