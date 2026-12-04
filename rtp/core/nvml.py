"""Optional NVML backend; only the provider owns the NVML init/shutdown pair."""

from __future__ import annotations

import ctypes as C
import time
from threading import Lock

from .api import GpuSample
from .gpu_types import Device, ReadDevices

U = C.c_uint
U64 = C.c_ulonglong
P = C.POINTER
HANDLE = C.c_void_p


class Process(C.Structure):
    # The v3 running-process functions take nvmlProcessInfo_t (v2 layout).
    _fields_ = [('pid', U), ('memory', U64), ('gpuInstanceId', U), ('computeInstanceId', U)]


class UtilSample(C.Structure):
    _fields_ = [('pid', U), ('timestamp', U64), ('sm', U), ('mem', U), ('enc', U), ('dec', U)]


class Memory(C.Structure):
    _fields_ = [('total', U64), ('free', U64), ('used', U64)]


class Rates(C.Structure):
    _fields_ = [('gpu', U), ('memory', U)]


class Pci(C.Structure):
    _fields_ = [('legacy', C.c_char * 16), ('domain', U), ('bus', U), ('device', U),
                ('device_id', U), ('subsystem_id', U), ('bus_id', C.c_char * 32)]


def available(value: int, sentinel: int = 0xFFFFFFFF) -> int | None:
    return None if value == sentinel else value


class Nvml:
    def __init__(self):
        self._lock = Lock()
        self._devices: list[tuple[int, HANDLE, str]] = []
        self.pci: set[str] = set()
        self._active = False
        try:
            lib = C.CDLL('libnvidia-ml.so.1')
        except OSError:
            return
        self._lib = lib
        signatures = {
            'nvmlInit_v2': [], 'nvmlShutdown': [], 'nvmlDeviceGetCount_v2': [P(U)],
            'nvmlDeviceGetHandleByIndex_v2': [U, P(HANDLE)],
            'nvmlDeviceGetName': [HANDLE, P(C.c_char), U], 'nvmlDeviceGetPciInfo_v3': [HANDLE, P(Pci)],
            'nvmlDeviceGetMemoryInfo': [HANDLE, P(Memory)], 'nvmlDeviceGetUtilizationRates': [HANDLE, P(Rates)],
            'nvmlDeviceGetTemperature': [HANDLE, U, P(U)], 'nvmlDeviceGetPowerUsage': [HANDLE, P(U)],
            'nvmlDeviceGetGraphicsRunningProcesses_v3': [HANDLE, P(U), P(Process)],
            'nvmlDeviceGetComputeRunningProcesses_v3': [HANDLE, P(U), P(Process)],
            'nvmlDeviceGetProcessUtilization': [HANDLE, P(UtilSample), P(U), U64],
        }
        for name, args in signatures.items():
            fn = getattr(lib, name, None)
            if fn is not None:
                fn.argtypes = args
                fn.restype = C.c_int
        if self._call('nvmlInit_v2') != 0:
            return
        self._active = True
        count = U()
        if self._call('nvmlDeviceGetCount_v2', C.byref(count)) != 0:
            return
        for index in range(count.value):
            handle = HANDLE()
            if self._call('nvmlDeviceGetHandleByIndex_v2', index, C.byref(handle)) != 0:
                continue
            name = C.create_string_buffer(96)
            self._call('nvmlDeviceGetName', handle, name, len(name))
            pci = Pci()
            if self._call('nvmlDeviceGetPciInfo_v3', handle, C.byref(pci)) == 0:
                bus_id = pci.bus_id.decode().lower().split(':', 1)
                if len(bus_id) == 2:
                    self.pci.add(f'{int(bus_id[0], 16):04x}:{bus_id[1]}')
            self._devices.append((index, handle, name.value.decode(errors='replace') or f'NVIDIA GPU {index}'))

    def _call(self, name: str, *args) -> int:
        fn = getattr(self._lib, name, None)
        return fn(*args) if fn else 3  # NVML_ERROR_NOT_SUPPORTED

    def close(self) -> None:
        with self._lock:
            if self._active:
                self._call('nvmlShutdown')
                self._active = False

    def _list(self, name: str, handle: HANDLE, layout, since: int | None = None):
        # Usually one driver call, even when there are no active contexts.
        capacity = 32
        for _ in range(3):
            buffer = (layout * capacity)()
            count = U(capacity)
            args = (C.byref(count), buffer) if since is None else (buffer, C.byref(count), since)
            rc = self._call(name, handle, *args)
            if rc == 0:
                return buffer[:count.value]
            if rc != 7:  # NVML_ERROR_INSUFFICIENT_SIZE, list grew during enumeration
                return None
            capacity = max(capacity * 2, count.value + 8)
        return None

    def reader(self) -> ReadDevices:
        cursors: dict[int, int] = {}

        def read(pids: set[int], elapsed: float, first: int) -> list[Device]:
            with self._lock:
                if not self._active:
                    return []
                return [self._read(first + index, handle, name, pids, cursors)
                        for index, handle, name in self._devices]
        return read

    def _read(self, index: int, handle: HANDLE, name: str, pids: set[int], cursors: dict[int, int]) -> Device:
        mem, rate, temp, power = Memory(), Rates(), U(), U()
        mem_ok = self._call('nvmlDeviceGetMemoryInfo', handle, C.byref(mem)) == 0
        util = available(rate.gpu) if self._call('nvmlDeviceGetUtilizationRates', handle, C.byref(rate)) == 0 else None
        temperature = available(temp.value) if self._call('nvmlDeviceGetTemperature', handle, 0, C.byref(temp)) == 0 else None
        mw = available(power.value) if self._call('nvmlDeviceGetPowerUsage', handle, C.byref(power)) == 0 else None
        system = GpuSample(index, name, util, available(mem.used, 2**64-1) if mem_ok else None,
                           available(mem.total, 2**64-1) if mem_ok else None, temperature, mw / 1000 if mw is not None else None)
        memory: dict[int, int | None] = {}
        complete = True
        for kind in ('Graphics', 'Compute'):
            rows = self._list(f'nvmlDeviceGet{kind}RunningProcesses_v3', handle, Process)
            if rows is None:
                complete = False
                continue
            for row in rows:
                if row.pid in pids:
                    # Graphics and compute report the same process allocation, not two allocations.
                    value = available(row.memory, 2**64-1)
                    old = memory.get(row.pid)
                    memory[row.pid] = value if old is None else old if value is None else max(old, value)
        since = cursors.get(index, time.time_ns() // 1000 - 1_000_000)
        latest: dict[int, tuple[int, float | None]] = {}
        samples = self._list('nvmlDeviceGetProcessUtilization', handle, UtilSample, since)
        for row in samples or ():
            since = max(since, row.timestamp)
            if row.pid in pids and (row.pid not in latest or row.timestamp > latest[row.pid][0]):
                latest[row.pid] = row.timestamp, float(row.sm) if row.sm <= 100 else None
        cursors[index] = since
        usage = {pid: pct for pid, (_, pct) in latest.items() if pct is not None}
        if complete:
            for pid in pids - memory.keys():
                memory[pid] = 0
                # The driver returned activity samples, and this PID had
                # neither a reported context nor activity. A failed/empty
                # utilization query, in contrast, is not a measured zero.
                if samples and pid not in latest:
                    usage[pid] = 0.
        return Device(system, memory, usage)
