"""Linux profiling provider. No hardware library is loaded on module import."""

from collections.abc import Callable
from pathlib import Path
from threading import Lock
from weakref import WeakSet

from .api import Provider, Sample, Session
from .discovery import Discovery
from .drm import Drm
from .nvml import Nvml
from .procfs import ProcFS
from .sampler import Sampler, Worker


class LinuxProvider(Discovery):
    def __init__(self, proc: ProcFS | None = None, home: Path | None = None,
                 sys_class: Path = Path('/sys/class/drm')):
        super().__init__(proc or ProcFS(), home or Path.home())
        self.nvml = Nvml()
        self.drm = Drm(self.proc.root, sys_class, self.nvml.pci)
        self._workers: WeakSet[Worker] = WeakSet()
        self._lock = Lock()
        self._closed = False

    def monitor(self, session: Session, interval: float, on_sample: Callable[[Sample], None]) -> Worker:
        with self._lock:
            if self._closed:
                raise RuntimeError('provider is closed')
            sampler = Sampler(self.proc, session, (self.nvml.reader(), self.drm.reader()))
            worker = Worker(sampler, interval, on_sample)
            self._workers.add(worker)
            worker.start()
        return worker

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            workers = list(self._workers)
        for worker in workers:
            worker.stop()
        self.nvml.close()


def default_provider() -> Provider:
    return LinuxProvider()
