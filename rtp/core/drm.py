"""Generic DRM client statistics (Linux drm-usage-stats fdinfo ABI)."""

from __future__ import annotations

import os
import re
from collections import defaultdict
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from .api import GpuSample
from .gpu_types import Device, ReadDevices
from .procfs import contents, display


@dataclass(slots=True)
class Client:
    driver: str
    pdev: str
    client_id: str
    counters: dict[str, int]
    capacities: dict[str, int]
    memory: int | None


_UNITS = {'': 1, 'B': 1, 'bytes': 1, 'KiB': 1024, 'MiB': 1024**2, 'GiB': 1024**3,
          'kB': 1000, 'MB': 1000**2, 'GB': 1000**3}


def parse_client(raw: bytes) -> Client | None:
    if b'drm-client-id:' not in raw or b'drm-driver:' not in raw:
        return None
    data = {}
    for line in raw.decode(errors='replace').splitlines():
        key, _, value = line.partition(':')
        if key.startswith('drm-'):
            data[key] = value.strip()
    counters = {}
    capacities = {}
    regions: dict[str, tuple[int, int]] = {}
    for key, value in data.items():
        fields = value.split()
        if not fields or not fields[0].isdecimal():
            continue
        number = int(fields[0])
        unit = fields[1] if len(fields) > 1 else ''
        if key.startswith(('drm-cycles-', 'drm-total-cycles-')):
            # Xe GPU-clock counters have no unit and are NOT drm-total-<memory>.
            if not unit:
                counters[key] = number
        elif key.startswith('drm-engine-') and unit == 'ns':
            counters[key] = number
        elif key.startswith('drm-engine-capacity-') and not unit and number > 0:
            capacities[key.removeprefix('drm-engine-capacity-')] = number
        elif unit in _UNITS:
            for priority, prefix in enumerate(('drm-total-', 'drm-memory-', 'drm-resident-'), 1):
                if key.startswith(prefix):
                    # These are alternative views of a region, not additive counters.
                    region = key[len(prefix):]
                    regions[region] = max(regions.get(region, (0, 0)), (priority, number * _UNITS[unit]))
                    break
    local = [size for region, (_, size) in regions.items() if region.startswith(('vram', 'local'))]
    # Integrated devices have no dedicated VRAM; report their GPU-accessible allocation.
    sizes = local or [size for _, size in regions.values()]
    return Client(data['drm-driver'], data.get('drm-pdev', '').lower(), data['drm-client-id'],
                  counters, capacities, sum(sizes) if sizes else None)


def activity(client: Client, old: dict[str, int], elapsed: float) -> dict[str, float]:
    """Percent per engine class. Drivers may temporarily regress a counter;
    retain its high-water mark until it catches up (drm-usage-stats ABI).
    """
    deltas = {}
    for key, value in client.counters.items():
        if key in old:
            client.counters[key] = max(value, old[key])
            deltas[key] = client.counters[key] - old[key]
    rates = {}
    for key, delta in deltas.items():
        if key.startswith('drm-engine-') and elapsed > 0:
            engine = key.removeprefix('drm-engine-')
            rates[engine] = delta / (elapsed * 10_000_000 * client.capacities.get(engine, 1))
    for key, delta in deltas.items():
        if key.startswith('drm-cycles-'):
            engine = key.removeprefix('drm-cycles-')
            total = deltas.get('drm-total-cycles-' + engine, 0)
            if total:
                rates[engine] = 100. * delta / (total * client.capacities.get(engine, 1))
    return rates


def metric(path: Path) -> int | None:
    try:
        return int(path.read_bytes())
    except (OSError, ValueError):
        return None


class Drm:
    def __init__(self, proc_root: str, sys_class: Path, excluded: set[str]):
        self.proc_root = proc_root
        self.excluded = excluded
        self.cards: dict[str, tuple[str, Path]] = {}
        self.hwmon: dict[str, Path] = {}
        all_cards = [p for p in sorted(sys_class.glob('card*')) if re.fullmatch(r'card\d+', p.name)]
        for card in all_cards:
            device = card / 'device'
            pdev = device.resolve().name
            if pdev not in excluded:
                self.cards[pdev] = (device.joinpath('driver').resolve().name, device)
                hwmon = next((device / 'hwmon').glob('hwmon*'), None)
                if hwmon is not None:
                    self.hwmon[pdev] = hwmon
        # Avoid walking thousands of descriptors on NVML-only machines.
        self.scan = bool(self.cards) or not all_cards

    def reader(self) -> ReadDevices:
        return partial(self._read, previous={})

    def _read(self, pids: set[int], elapsed: float, index: int, *,
              previous: dict[tuple[str, str], dict[str, int]]) -> list[Device]:
        if not self.scan:
            return []
        engines = {}
        memory: dict[str, dict[int, int | None]] = defaultdict(dict)
        busy_classes: dict[str, dict[int, dict[str, float]]] = defaultdict(dict)
        unknown_rates: dict[str, set[int]] = defaultdict(set)
        readable = set()
        names = {pdev: driver for pdev, (driver, _) in self.cards.items()}
        # An inherited fd can appear in several processes. Attribute a shared
        # client to the lowest visible PID, so session totals count it just once.
        for pid in sorted(pids):
            base = f'{self.proc_root}/{pid}/fdinfo'
            try:
                fds = os.listdir(base)
            except OSError:
                continue
            readable.add(pid)
            for fd in fds:
                # epoll/inotify fdinfo can be enormous. If the underlying fd
                # is visible, avoid opening fdinfo for non-device descriptors.
                drm_fd = False
                try:
                    device = os.stat(f'{self.proc_root}/{pid}/fd/{fd}').st_rdev
                    if not device:
                        continue
                    drm_fd = os.major(device) == 226
                except OSError:
                    pass  # fdinfo may still be accessible without the fd link
                try:
                    client = parse_client(contents(f'{base}/{fd}'))
                except FileNotFoundError:
                    continue
                except OSError:
                    readable.discard(pid)
                    continue
                if client is None:
                    if drm_fd:  # an actual DRM descriptor, but no client statistics
                        readable.discard(pid)
                    continue
                pdev = client.pdev or next((p for p, d in names.items() if d == client.driver), client.driver)
                key = (pdev, client.client_id)
                if pdev in self.excluded or key in engines:
                    continue
                names[pdev] = client.driver
                engines[key] = client.counters
                size = memory[pdev].get(pid, 0)
                memory[pdev][pid] = size + client.memory if size is not None and client.memory is not None else None
                rates = activity(client, previous.get(key, {}), elapsed)
                if not rates:
                    unknown_rates[pdev].add(pid)
                else:
                    classes = busy_classes[pdev].setdefault(pid, {})
                    for engine, rate in rates.items():
                        classes[engine] = classes.get(engine, 0.) + rate
        previous.clear()
        previous.update(engines)
        readings = []
        for pdev, name in sorted(names.items()):
            busy = used = total = None
            if pdev in self.cards:
                path = self.cards[pdev][1]
                busy = metric(path / 'gpu_busy_percent')
                used = metric(path / 'mem_info_vram_used')
                total = metric(path / 'mem_info_vram_total')
            temp = power = None
            if hwmon := self.hwmon.get(pdev):
                temp = metric(hwmon / 'temp1_input')
                power = metric(hwmon / 'power1_average')
                if power is None:
                    power = metric(hwmon / 'power1_input')
            system = GpuSample(index + len(readings), display(f'{name} ({pdev})'), busy, used, total,
                               temp / 1000 if temp is not None else None,
                               power / 1_000_000 if power is not None else None)
            usage = {}
            utilization = {}
            totals: dict[str, float] = defaultdict(float)
            for pid in readable:
                # With a complete fd scan, no client on this device is a known
                # zero. An unobservable PID or an unavailable metric is not.
                usage[pid] = memory[pdev].get(pid, 0)
                if pid not in unknown_rates[pdev]:
                    classes = busy_classes[pdev].get(pid, {})
                    utilization[pid] = min(100., max(classes.values(), default=0.))
                    for engine, rate in classes.items():
                        totals[engine] += rate
            readings.append(Device(system, usage, utilization, min(100., max(totals.values(), default=0.))))
        return readings
