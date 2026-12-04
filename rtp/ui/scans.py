"""Serialize discovery off the main thread; never deliver results to an old page."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor


class Scans:
    def __init__(self, dispatch: Callable, error: Callable[[str], None]):
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rtp-discovery")
        self.dispatch = dispatch
        self.error = error
        self.pending: dict[str, Future] = {}

    def submit(self, name: str, work: Callable, done: Callable, *args) -> None:
        if name in self.pending:
            return  # A slow scan must not build up a queue of polling ticks.
        future = self.pool.submit(work, *args)
        self.pending[name] = future
        future.add_done_callback(lambda f: self.dispatch(self._deliver, name, f, done))

    def _deliver(self, name: str, future: Future, done: Callable) -> bool:
        if self.pending.get(name) is future:
            del self.pending[name]
            try:
                value = future.result()
            except OSError as exc:
                self.error(str(exc))
            else:
                done(value)
        return False

    def invalidate(self) -> None:
        for future in self.pending.values():
            future.cancel()
        self.pending.clear()

    def close(self) -> None:
        self.invalidate()
        self.pool.shutdown(wait=True, cancel_futures=True)
