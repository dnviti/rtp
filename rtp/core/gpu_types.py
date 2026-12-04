"""One backend reading, before combining devices for the public contract."""

from collections.abc import Callable
from dataclasses import dataclass

from .api import GpuSample


@dataclass(slots=True)
class Device:
    system: GpuSample
    memory: dict[int, int | None]
    utilization: dict[int, float]
    session_util: float | None = None  # busiest engine class across measured clients


# Each monitor owns its reader state: PIDs, interval in seconds, first device index.
ReadDevices = Callable[[set[int], float, int], list[Device]]
