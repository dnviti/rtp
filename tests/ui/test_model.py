from dataclasses import replace
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
import unittest

from rtp.ui.fake import FakeProvider, demo_sample
from rtp.ui.model import Controller, duration, load_follow, memory, percent, rate, save_follow, upper_bound


class DisplayValues(unittest.TestCase):
    def test_units_and_unknown(self):
        for formatter in (duration, percent, memory, rate):
            with self.subTest(format=formatter.__name__):
                self.assertEqual(formatter(None), "—")
        self.assertEqual(duration(3719.9), "1:01:59")
        self.assertEqual(duration(7), "0:07")
        self.assertEqual(percent(226.5), "226.5%")
        self.assertEqual(memory(1536 * 1024), "1.5 MiB")
        self.assertEqual(memory(1024**3), "1.0 GiB")
        self.assertEqual(rate(3_200_000), "3.2 MB/s")
        self.assertEqual(rate(0), "0 B/s")

    def test_plot_scale(self):
        self.assertEqual(upper_bound([4, None, 2.2]), 5)
        self.assertEqual(upper_bound([200]), 200)
        self.assertEqual(upper_bound([.14, 0]), .2)
        self.assertEqual(upper_bound([None, 0]), 1)
        self.assertEqual(upper_bound([.14], fixed=100), 100)

    def test_settings(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "rtp"
            self.assertTrue(load_follow(path))
            save_follow(path, False)
            self.assertFalse(load_follow(path))
            save_follow(path, True)
            self.assertTrue(load_follow(path))
            for broken in ("[]", "{", '{"follow":"false"}'):
                (path / "settings.json").write_text(broken)
                self.assertTrue(load_follow(path))


class Navigation(unittest.TestCase):
    def setUp(self):
        self.provider = FakeProvider(now=1_000_000)
        self.games = self.provider.sessions()
        self.pending = Queue()
        self.updated = []
        self.c = Controller(self.provider, lambda *args: self.pending.put(args), self.updated.append)
        self.addCleanup(self.c.close)

    def candidate(self, follow):
        return self.c.follow_candidate(self.provider.sessions(), follow)

    def test_follow_new_not_preexisting_or_previously_seen(self):
        first, second = self.games
        self.provider.games = [first]
        self.assertIsNone(self.candidate(True))
        self.provider.games = [second, first]
        self.assertEqual(self.candidate(True), second)
        self.assertIsNone(self.candidate(True))
        self.provider.games.clear()
        self.candidate(False)
        self.provider.games = [first]
        self.assertIsNone(self.candidate(False))
        self.assertIsNone(self.candidate(True))

    def test_file_wait_has_priority_and_can_be_cancelled(self):
        first, _ = self.games
        self.provider.games.clear()
        self.candidate(True)
        self.c.waiting = first.executable
        self.assertIsNone(self.provider.session_for_executable(self.c.waiting))
        self.provider.games.append(first)
        self.assertIsNone(self.candidate(True))
        self.assertEqual(self.provider.session_for_executable(self.c.waiting).root_pid, first.root_pid)
        self.c.close()
        self.assertIsNone(self.c.waiting)

    def test_picking_recycled_pid_never_attaches_to_replacement(self):
        process = self.provider.processes()[0]
        self.provider.games[0] = replace(self.games[0], started=self.games[0].started + 1)
        self.assertIsNone(self.provider.session_for_pid(process.pid, process.start_time))
        self.assertIsNotNone(self.provider.session_for_pid(process.pid))

    def test_live_and_ended_keep_history_and_discard_late_callbacks(self):
        def take():
            callback, *args = self.pending.get(timeout=3)
            return lambda: callback(*args)

        self.provider.length = 1
        self.c.open(self.games[0])
        take()()
        self.assertTrue(self.updated[-1].alive)
        take()()
        self.assertFalse(self.updated[-1].alive)
        self.assertEqual(len(self.c.history), 2)
        self.assertEqual(self.c.session, self.games[0])
        self.assertIsNone(self.c.monitor)
        self.c.open(self.games[1])
        delayed = take()
        self.c.close()
        delayed()
        self.assertEqual(len(self.c.history), 0)

    def test_history_evicts_oldest_samples(self):
        reading = demo_sample(self.games[0], 0, 0, 1_000_000)
        for i in range(345):
            self.c._accept(self.c.generation, replace(reading, time=i))
        self.assertEqual([s.time for s in self.c.history], list(range(45, 345)))
