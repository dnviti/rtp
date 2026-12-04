"""Stable CSV schema; byte units and names match the sampling contract."""

import csv
from collections.abc import Sequence

from .api import Sample


HEADER = ('time', 'wall', 'alive', 'cpu_percent', 'threads', 'process_count', 'rss', 'swap',
          'read_bps', 'write_bps', 'vram', 'gpu_percent', 'system_cpu_percent_per_core',
          'system_mem_total', 'system_mem_available', 'system_swap_used', 'gpu_name',
          'gpu_util_percent', 'gpu_vram_used', 'gpu_vram_total', 'gpu_temperature_c', 'gpu_power_w')


def write_csv(path: str, samples: Sequence[Sample], gpu_index: int = 0) -> None:
    with open(path, 'w', encoding='utf-8', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(HEADER)
        for s in samples:
            sys = s.system
            g = next((gpu for gpu in sys.gpus if gpu.index == gpu_index), None)
            writer.writerow((s.time, s.wall, s.alive, s.cpu_percent, s.threads, s.process_count,
                             s.rss, s.swap, s.read_bps, s.write_bps, s.vram, s.gpu_percent,
                             ';'.join(map(str, sys.cpu_percent_per_core)), sys.mem_total,
                             sys.mem_available, sys.swap_used, g.name if g else None,
                             g.util_percent if g else None, g.vram_used if g else None,
                             g.vram_total if g else None, g.temperature_c if g else None, g.power_w if g else None))
