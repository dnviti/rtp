"""Linux procfs counters. Process files can disappear independently at any time."""

from __future__ import annotations

import os
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Stat:
    pid: int
    name: str
    ppid: int
    ticks: int
    threads: int
    start: int
    state: bytes


def contents(path: str) -> bytes:
    with open(path, 'rb', buffering=0) as stream:
        return stream.read()


def display(value: str) -> str:
    """Keep syscall strings lossless internally, never expose surrogate escapes."""
    return value if value.isascii() else os.fsencode(value).decode(errors='replace')


def children(stats: dict[int, Stat]) -> dict[int, list[int]]:
    result = defaultdict(list)
    for proc in stats.values():
        result[proc.ppid].append(proc.pid)
    return result


def descendants(roots: list[int], tree: dict[int, list[int]]) -> set[int]:
    found = set()
    stack = roots.copy()
    while stack:
        pid = stack.pop()
        if pid not in found:
            found.add(pid)
            stack.extend(tree.get(pid, ()))
    return found


class ProcFS:
    def __init__(self, root: str | Path = '/proc', uid: int | None = None):
        self.root = os.fspath(root)
        self.uid = os.getuid() if uid is None else uid
        self.hz = os.sysconf('SC_CLK_TCK')
        self.boot = 0
        for line in contents(f'{self.root}/stat').splitlines():
            if line.startswith(b'btime '):
                self.boot = int(line.split()[1])
                break

    def stat(self, pid: int) -> Stat | None:
        try:
            # The fixed kernel fields through starttime fit in a page; a sized
            # read avoids stat/EOF syscalls for every PID on the sampling path.
            with open(f'{self.root}/{pid}/stat', 'rb', buffering=0) as stream:
                raw = stream.read(4096)
            head, tail = raw.rsplit(b')', 1)  # comm may contain ')', spaces and newlines
            f = tail.split(None, 20)
            return Stat(pid, head.split(b'(', 1)[1].decode(errors='replace'), int(f[1]),
                        int(f[11]) + int(f[12]), int(f[17]), int(f[19]), f[0])
        except (OSError, ValueError, IndexError):
            return None

    def snapshot(self) -> dict[int, Stat]:
        return {p.pid: p for s in os.listdir(self.root) if s.isdecimal()
                if (p := self.stat(int(s))) is not None}

    def session_stats(self, start: int, older: dict[int, int]) -> dict[int, Stat]:
        """A child cannot predate its ancestor. Skip known older tasks, but
        look again if procfs assigns a PID to a new process (new dir inode).
        Never cache PPIDs or negative membership for younger processes.
        """
        stats = {}
        with os.scandir(self.root) as entries:
            for entry in entries:
                if not entry.name.isdecimal():
                    continue
                pid = int(entry.name)
                if entry.inode() == older.get(pid):
                    continue
                stat = self.stat(pid)
                if stat is not None:
                    if stat.start < start:
                        older[pid] = entry.inode()
                    else:
                        stats[pid] = stat
        return stats

    def pids(self):
        return (int(s) for s in os.listdir(self.root) if s.isdecimal())

    def reapers(self):
        for pid in self.pids():
            try:
                with open(f'{self.root}/{pid}/comm', 'rb', buffering=0) as stream:
                    if stream.read(16) == b'reaper\n':
                        yield pid
            except FileNotFoundError:
                # Minimal procfs mounts/fixtures can expose only stat's comm.
                stat = self.stat(pid)
                if stat and stat.name == 'reaper':
                    yield pid
            except OSError:
                continue

    def status(self, pid: int) -> tuple[int, int, int] | None:
        try:
            uid = None
            rss = swap = 0
            for line in contents(f'{self.root}/{pid}/status').splitlines():
                if line.startswith(b'Uid:'):
                    uid = int(line.split()[1])
                elif line.startswith(b'VmRSS:'):
                    rss = int(line.split()[1]) * 1024
                elif line.startswith(b'VmSwap:'):
                    swap = int(line.split()[1]) * 1024
            return None if uid is None else (uid, rss, swap)
        except (OSError, ValueError, IndexError):
            return None

    def ours(self, pid: int) -> bool:
        try:
            with open(f'{self.root}/{pid}/status', 'rb', buffering=0) as stream:
                data = stream.read(1024)
                uid = (data[4:] if data.startswith(b'Uid:') else data.partition(b'\nUid:')[2]).split(None, 1)
            return bool(uid) and int(uid[0]) == self.uid
        except (OSError, ValueError):
            return False

    def io(self, pid: int) -> tuple[int, int] | None:
        try:
            counters = dict(line.split(b': ', 1) for line in contents(f'{self.root}/{pid}/io').splitlines())
            return int(counters[b'read_bytes']), int(counters[b'write_bytes'])
        except (OSError, ValueError, KeyError):
            return None

    def argv(self, pid: int) -> tuple[str, ...]:
        try:
            raw = contents(f'{self.root}/{pid}/cmdline').rstrip(b'\0')
            return tuple(os.fsdecode(a) for a in raw.split(b'\0')) if raw else ()
        except OSError:
            return ()

    def command(self, pid: int) -> str:
        try:
            return contents(f'{self.root}/{pid}/cmdline').rstrip(b'\0').replace(b'\0', b' ').decode(errors='replace')
        except OSError:
            return ''

    def executable(self, pid: int) -> str | None:
        try:
            return os.readlink(f'{self.root}/{pid}/exe')
        except OSError:
            return None

    def cores(self) -> dict[int, tuple[int, int]]:
        result = {}
        for line in contents(f'{self.root}/stat').splitlines():
            if not line.startswith(b'cpu'):
                break
            label, *values = line.split()
            if label == b'cpu':
                continue
            ticks = list(map(int, values[:8]))  # guest and guest_nice already in user/nice
            idle = ticks[3] + (ticks[4] if len(ticks) > 4 else 0)
            result[int(label[3:])] = sum(ticks), idle
        return result

    def memory(self) -> tuple[int, int, int]:
        data = {}
        for line in contents(f'{self.root}/meminfo').splitlines():
            key, value = line.split(b':', 1)
            if key in (b'MemTotal', b'MemAvailable', b'SwapTotal', b'SwapFree'):
                data[key] = int(value.split()[0]) * 1024
        return data[b'MemTotal'], data[b'MemAvailable'], data[b'SwapTotal'] - data[b'SwapFree']
