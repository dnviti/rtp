"""Per-monitor delta state and drift-free worker scheduling."""

from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Callable

from .api import ProcessSample, Sample, Session, SystemSample
from .gpu_types import ReadDevices
from .procfs import ProcFS, Stat, children, descendants

_LOG = logging.getLogger(__name__)


Counters = dict[int, tuple[Stat, tuple[int, int] | None]]


def waited_io(previous: Counters, current: Counters) -> dict[int, tuple[int, int]]:
    """Linux rolls a waited-for child's lifetime I/O into its parent's /io.
    Remove already observed bytes, including pre-attachment I/O. If multiple
    generations vanish together, charge their surviving ancestor just once.
    """
    result = {}
    for pid, (old, io) in previous.items():
        if io is None or (pid in current and current[pid][0].start == old.start):
            continue
        parent = old.ppid
        while parent in previous:
            if parent in current and current[parent][0].start == previous[parent][0].start:
                read, write = result.get(parent, (0, 0))
                result[parent] = read + io[0], write + io[1]
                break
            parent = previous[parent][0].ppid
    return result


class Sampler:
    def __init__(self, proc: ProcFS, session: Session, readers: tuple[ReadDevices, ...]):
        self.proc, self.session, self.readers = proc, session, readers
        self.started = time.monotonic()
        self.last: float | None = None
        self.previous: Counters = {}
        self.boot_ticks = 0
        self.cores: dict[int, tuple[int, int]] = {}
        self.older: dict[int, int] = {}
        # Our session keys carry the start jiffy: a recycled PID is not an attachment.
        prefix = f'{session.kind.value}:{session.root_pid}:'
        tail = session.key.removeprefix(prefix)
        self.root_start = int(tail) if session.key.startswith(prefix) and tail.isdecimal() else None

    def sample(self, now: float | None = None) -> Sample:
        now = time.monotonic() if now is None else now
        elapsed = now - self.last if self.last is not None else 0.
        boot_ticks = int(time.clock_gettime(time.CLOCK_BOOTTIME) * self.proc.hz)
        stats = self.proc.session_stats(self.root_start or 0, self.older)
        root = stats.get(self.session.root_pid)
        roots = [pid for pid, (old, _) in self.previous.items() if pid in stats and stats[pid].start == old.start]
        if root and (self.root_start is None or root.start == self.root_start):
            roots.append(root.pid)
            self.root_start = root.start
        current: Counters = {}
        details = {}
        for pid in descendants(roots, children(stats)):
            stat = stats[pid]
            status = self.proc.status(pid)
            if status is None or status[0] != self.proc.uid:
                continue
            if stat.state in (b'Z', b'X'):
                # Not a live member, but retain accounted bytes until wait(2).
                old = self.previous.get(pid)
                io = old[1] if old and old[0].start == stat.start else self.proc.io(pid)
                current[pid] = stat, io
                continue
            current[pid] = stat, self.proc.io(pid)
            details[pid] = self.proc.command(pid), status[1], status[2]

        pids = set(details)
        devices = []
        for read in self.readers:
            devices.extend(read(pids, elapsed, devices[-1].system.index + 1 if devices else 0))
        memory: dict[int, int | None] = {}
        utilization: dict[int, float | None] = {}
        session_util = 0. if devices and pids else None
        for dev in devices:
            for pid in pids:
                size = dev.memory.get(pid)
                old_size = memory.get(pid, 0)
                memory[pid] = old_size + size if old_size is not None and size is not None else None
                pct = dev.utilization.get(pid)
                old_pct = utilization.get(pid, 0.)
                utilization[pid] = max(pct, old_pct) if pct is not None and old_pct is not None else None
            if not pids.issubset(dev.utilization):
                session_util = None
            elif session_util is not None:
                # DRM aggregates simultaneous engines before taking the busiest.
                busy = dev.session_util if dev.session_util is not None else min(100., sum(dev.utilization.values()))
                session_util = max(session_util, busy)

        collected = waited_io(self.previous, current)
        rows = []
        total_read = total_write = 0.
        has_io = False
        for pid, (cmdline, rss, swap) in details.items():
            stat, io = current[pid]
            old = self.previous.get(pid)
            ticks, baseline = stat.ticks, None
            if old and old[0].start == stat.start:
                ticks, baseline = old[0].ticks, old[1]
            elif self.last is not None and stat.start > self.boot_ticks:
                ticks, baseline = 0, (0, 0)
            cpu = max(0, stat.ticks - ticks) * 100. / (self.proc.hz * elapsed) if elapsed > 0 else 0.
            read = write = None
            if io is not None and baseline is not None and elapsed > 0:
                child_read, child_write = collected.get(pid, (0, 0))
                read = max(0, io[0] - baseline[0] - child_read) / elapsed
                write = max(0, io[1] - baseline[1] - child_write) / elapsed
                total_read += read
                total_write += write
                has_io = True
            rows.append(ProcessSample(pid, stat.name, cmdline, stat.threads, cpu, rss, swap,
                                      read, write, memory.get(pid), utilization.get(pid), stat.start))
        rows.sort(key=lambda r: (-r.cpu_percent, r.pid))
        cores = self.proc.cores()
        # Preserve CPU IDs even when e.g. CPU1 is offline but CPU2 is online.
        percents = [0.] * (max(cores, default=-1) + 1)
        for index, (total, idle) in cores.items():
            prev = self.cores.get(index)
            delta = total - prev[0] if prev else 0
            if delta > 0:
                percents[index] = max(0., min(100., 100. * (1. - (idle - prev[1]) / delta)))
        system = SystemSample(tuple(percents), *self.proc.memory(), tuple(d.system for d in devices))
        self.previous, self.last, self.cores = current, now, cores
        self.boot_ticks = boot_ticks
        return Sample(now - self.started, time.time(), bool(rows), sum(r.cpu_percent for r in rows),
                      sum(r.threads for r in rows), len(rows), sum(r.rss for r in rows), sum(r.swap for r in rows),
                      total_read if has_io else None, total_write if has_io else None,
                      sum(memory.values()) if memory and None not in memory.values() else None,
                      session_util, tuple(rows), system)


class Worker(threading.Thread):
    def __init__(self, sampler: Sampler, interval: float, callback: Callable[[Sample], None]):
        if not math.isfinite(interval) or interval <= 0:
            raise ValueError('interval must be a positive finite number of seconds')
        super().__init__(daemon=True, name=f'rtp-monitor-{sampler.session.root_pid}')
        self.sampler, self.interval, self.callback = sampler, interval, callback
        self._quit = threading.Event()
        # Capture identities/counters at attach, not at the first public tick.
        try:
            self.sampler.sample()
        except Exception:
            _LOG.exception('Could not establish baseline for %s', sampler.session.key)

    def run(self) -> None:
        deadline = time.monotonic() + self.interval
        while not self._quit.wait(max(0., deadline - time.monotonic())):
            had_baseline = self.sampler.last is not None
            try:
                sample = self.sampler.sample()
            except Exception:
                _LOG.exception('Could not sample session %s', self.sampler.session.key)
            else:
                if self._quit.is_set():
                    break
                if had_baseline:
                    try:
                        self.callback(sample)
                    except Exception:
                        _LOG.exception('Sample callback failed for %s', self.sampler.session.key)
                    if not sample.alive:
                        break
            now = time.monotonic()
            deadline += self.interval * (1 + max(0, math.floor((now - deadline) / self.interval)))

    def stop(self) -> None:
        self._quit.set()
        if threading.current_thread() is not self:
            self.join()
