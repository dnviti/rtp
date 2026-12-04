"""Small synthetic procfs/Steam trees; independent of the host and GPU."""

import os
import tempfile
import unittest
from pathlib import Path

from rtp.core.discovery import Discovery
from rtp.core.procfs import ProcFS
from rtp.core.sampler import Sampler


class TreeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.root = self.home / 'proc'
        self.root.mkdir()
        self.cores(20, 80)
        (self.root / 'meminfo').write_text('MemTotal: 1024 kB\nMemAvailable: 600 kB\nSwapTotal: 80 kB\nSwapFree: 77 kB\n')
        self.proc = ProcFS(self.root, uid=1234)
        self.discovery = Discovery(self.proc, self.home)

    def cores(self, user, idle):
        (self.root / 'stat').write_text(f'cpu 0 0 0 0\ncpu0 {user} 0 0 {idle} 0 0 0 0 7 0\ncpu2 1 0 0 4 0\nbtime 1000000000\n')

    def process(self, pid, ppid=1, argv=('demo',), *, exe='/bin/demo', name=None, uid=1234,
                ticks=0, threads=1, start=None, rss=16, swap=2, io=(0, 0), state='S'):
        base = self.root / str(pid)
        base.mkdir(exist_ok=True)
        fields = [state, str(ppid)] + ['0'] * 25
        fields[11] = str(ticks // 2)
        fields[12] = str(ticks - ticks // 2)
        fields[17] = str(threads)
        fields[19] = str(pid * 10 if start is None else start)
        comm = name or os.path.basename(argv[0])
        (base / 'comm').write_bytes(os.fsencode(comm) + b'\n')
        (base / 'stat').write_text(f'{pid} ({comm}) ' + ' '.join(fields) + '\n')
        (base / 'status').write_text(f'Name:\t{comm}\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\nVmRSS:\t{rss} kB\nVmSwap:\t{swap} kB\n')
        (base / 'cmdline').write_bytes(b'\0'.join(os.fsencode(arg) for arg in argv) + b'\0')
        (base / 'exe').unlink(missing_ok=True)
        if exe:
            (base / 'exe').symlink_to(exe)
        (base / 'io').unlink(missing_ok=True)
        if io is not None:
            (base / 'io').write_text(f'rchar: 12345\nwchar: 567\nread_bytes: {io[0]}\nwrite_bytes: {io[1]}\n')
        return base

    def reaper(self, pid=40, app=100):
        self.process(pid, argv=('/runtime/reaper', 'SteamLaunch', f'AppId={app}', '--', 'proton', '/games/forwarded.exe'), exe='/runtime/reaper')

    def sampler(self, pid, *readers):
        return Sampler(self.proc, self.discovery.session_for_pid(pid), readers)
