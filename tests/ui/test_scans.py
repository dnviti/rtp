from queue import Queue
from threading import Event, get_ident
import unittest

from rtp.ui.scans import Scans


class DiscoveryWorker(unittest.TestCase):
    def test_slow_duplicate_and_stale_scan_do_not_replace_new_page(self):
        replies, calls = Queue(), []
        scan = Scans(lambda *args: replies.put(args), self.fail)
        self.addCleanup(scan.close)
        started, release = Event(), Event()
        self.addCleanup(release.set)

        def slow():
            calls.append(get_ident())
            started.set()
            release.wait(2)
            return 'old'

        visible = []
        scan.submit('sessions', slow, visible.append)
        self.assertTrue(started.wait(1))
        scan.submit('sessions', slow, visible.append)
        scan.invalidate()
        scan.submit('sessions', lambda: 'new', visible.append)
        release.set()
        for _ in range(2):
            deliver, *args = replies.get(timeout=2)
            deliver(*args)
        self.assertEqual(visible, ['new'])
        self.assertEqual(len(calls), 1)
        self.assertNotEqual(calls[0], get_ident())
