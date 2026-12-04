"""Opt-in real-driver smoke: RTP_LIVE_TEST=1 python3 -m unittest tests.core.test_live."""

import os
import threading
import unittest

from rtp.core import default_provider


@unittest.skipUnless(os.environ.get('RTP_LIVE_TEST') == '1' and os.path.exists('/proc/self/stat'),
                     'requires Linux and RTP_LIVE_TEST=1')
class LiveSmoke(unittest.TestCase):
    def test_sample_current_process(self):
        provider = default_provider()
        self.addCleanup(provider.close)
        session = provider.session_for_pid(os.getpid())
        self.assertIsNotNone(session)
        done = threading.Event()
        samples = []
        def receive(s):
            if s.time >= 1.95:
                samples.append(s); done.set()
        monitor = provider.monitor(session, .5, receive)
        try:
            self.assertTrue(done.wait(5))
        finally:
            monitor.stop()
        sample = samples[0]
        self.assertTrue(sample.alive)
        self.assertEqual(sample.processes[0].pid, os.getpid())
        self.assertGreater(sample.rss, 0)
        print(sample)
