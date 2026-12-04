"""Regressions for process identity, interval boundaries and DRM attribution."""

import csv
import os
import shutil
import threading
import time
from dataclasses import replace
from unittest.mock import patch

from rtp.core.api import GpuSample, write_csv
from rtp.core.drm import Drm, parse_client
from rtp.core.gpu_types import Device
from rtp.core.sampler import Worker

from .fixtures import TreeTest


class DiscoveryRegression(TreeTest):
    def test_file_viewer_and_other_install_are_not_the_game(self):
        self.process(10, argv=('less', '/games/A/Game.exe'), exe='/usr/bin/less')
        self.assertIsNone(self.discovery.session_for_executable('/games/A/Game.exe'))
        self.process(11, argv=('wine', r'Z:\games\A\Game.exe'), exe='/bin/wine')
        self.assertIsNone(self.discovery.session_for_executable('/games/B/Game.exe'))
        self.assertEqual(self.discovery.session_for_executable('/games/A/Game.exe').root_pid, 11)
        a = self.home / 'Game.exe'
        b = self.home / 'game.exe'
        a.touch(); b.touch()
        self.process(11, argv=('wine', str(a)), exe='/bin/wine')
        self.assertIsNone(self.discovery.session_for_executable(str(b)))

    def test_nonreaper_comm_is_not_a_steam_session(self):
        self.process(10, argv=('reaper', 'SteamLaunch', 'AppId=777', '--', 'program'), name='other')
        self.assertEqual(self.discovery.sessions(), [])

    def test_byte_exact_attachment_safe_text_and_recycled_pid(self):
        target = os.fsdecode(b'/games/\xff')
        base = self.process(10, argv=('demo', target), exe=target)
        (base / 'stat').write_bytes((base / 'stat').read_bytes().replace(b'(demo)', b'(a\xff)'))
        found = self.discovery.session_for_executable(target)
        self.assertEqual((found.title, found.executable), ('\ufffd', '/games/\ufffd'))
        self.assertIsNone(self.discovery.session_for_executable('/games/\ufffd'))
        info, = self.discovery.processes()
        self.assertEqual((info.name, info.cmdline, info.start_time), ('a\ufffd', 'demo /games/\ufffd', 100))
        self.process(10, start=999)
        self.assertIsNone(self.discovery.session_for_pid(10, info.start_time))
        self.assertIsNotNone(self.discovery.session_for_pid(10, 999))

    def test_manifest_install_dir_beats_runtime_and_earlier_programs(self):
        apps = self.home / '.local/share/Steam/steamapps'
        apps.mkdir(parents=True)
        (apps / 'appmanifest_100.acf').write_text('"AppState" {"name" "Moon" "installdir" "Moon Game"}')
        self.reaper(10)
        real = str(apps / 'common/Moon Game/client.exe')
        for pid, arg in [(11,r'C:\windows\system32\dllhost.exe'), (12,'/apps/extra/frontend.exe'), (13,real)]:
            self.process(pid, 10, ('wine', arg), exe='/bin/wine')
        self.assertEqual(self.discovery.sessions()[0].executable, real)

    def test_last_launch_separator_identifies_shortcut(self):
        real = '/games/slot/client.exe'
        self.process(10, argv=('reaper','SteamLaunch','AppId=777','--','wrapper','--','wine',real))
        for pid, arg in [(11,'/runtime/ui.exe'), (12,real)]:
            self.process(pid, 10, ('wine', arg), exe='/bin/wine')
        self.assertEqual(self.discovery.sessions()[0].executable, real)


class SamplerRegression(TreeTest):
    def test_member_detaches_before_first_callback_and_outlives_root(self):
        self.process(10); self.process(11, 10)
        samples = []; done = threading.Event()
        def receive(s):
            samples.append(s)
            if s.alive:
                shutil.rmtree(self.root / '11', ignore_errors=True)
            else:
                done.set()
        worker = Worker(self.sampler(10), .05, receive)
        self.process(11, 1)
        shutil.rmtree(self.root / '10')
        started = time.monotonic()
        worker.start()
        try:
            self.assertTrue(done.wait(2))
        finally:
            worker.stop()
        self.assertEqual([s.alive for s in samples], [True, False])
        self.assertEqual([p.pid for p in samples[0].processes], [11])
        self.assertGreaterEqual(time.monotonic() - started, .095)
        self.assertGreaterEqual(samples[0].time, .05)

    def test_detached_member_while_root_still_lives(self):
        self.process(10); self.process(11, 10)
        sampler = self.sampler(10); sampler.sample()
        self.process(11, 1); self.process(12, 11)
        self.assertEqual([p.pid for p in sampler.sample().processes], [10, 11, 12])

    def test_reaped_child_does_not_repeat_before_or_after_attach_io(self):
        self.process(10, io=(500, 300)); self.process(11, 10, io=(700, 900))
        sampler = self.sampler(10); sampler.sample(10.)
        self.process(11, 10, io=(800,1200))
        self.assertEqual(sampler.sample(11.).write_bps, 300.)
        shutil.rmtree(self.root / '11'); self.process(10, io=(1300,1500))
        sample = sampler.sample(12.)
        self.assertEqual((sample.processes[0].read_bps, sample.write_bps), (0.,0.))

    def test_new_process_lifetime_contributes_and_missing_io_is_unknown(self):
        self.process(10, io=None)
        sampler = self.sampler(10)
        with patch('time.clock_gettime', return_value=10.):
            first = sampler.sample(10.)
        self.assertIsNone(first.read_bps)
        hz = self.proc.hz
        self.process(11,10,ticks=hz,io=(1000,600),start=11*hz)
        sample = sampler.sample(12.)
        child,parent = sample.processes
        self.assertEqual((child.start_time,child.cpu_percent,child.read_bps,sample.write_bps), (11*hz,50.,500.,300.))
        self.assertIsNone(parent.write_bps)

    def test_display_replaces_invalid_process_bytes(self):
        base = self.process(10)
        (base / 'cmdline').write_bytes(b'/games/\xff\0arg\0')
        self.assertEqual(self.sampler(10).sample().processes[0].cmdline, '/games/\ufffd arg')

    def test_export_device_index_not_tuple_offset_and_missing_io(self):
        self.process(10,io=None); sample = self.sampler(10).sample()
        g = GpuSample(5,'chosen',21.,200,1000,None,None)
        sample = replace(sample,system=replace(sample.system,gpus=(replace(g,index=2,name='other'),g)))
        dest = self.home / 'export.csv'; write_csv(str(dest),[sample],5)
        with dest.open() as stream: row, = csv.DictReader(stream)
        self.assertEqual((row['gpu_name'],row['gpu_util_percent'],row['read_bps']),('chosen','21.0',''))

    def test_missing_device_reading_is_unknown_not_zero(self):
        self.process(10)
        def gpu(pids,elapsed,first):
            g = GpuSample(first,'GPU',None,None,None,None,None)
            return [Device(g,{10:0},{10:0.}),Device(replace(g,index=first+1),{},{})]
        sample = self.sampler(10,gpu).sample()
        self.assertIsNone(sample.vram); self.assertIsNone(sample.gpu_percent)
        self.assertIsNone(sample.processes[0].gpu_percent)


class DrmRegression(TreeTest):
    def fd(self,pid,engine,values):
        base = self.root / str(pid) / 'fdinfo'; base.mkdir(parents=True,exist_ok=True)
        raw = f'drm-driver: xe\ndrm-pdev: 0000:03:00.0\ndrm-client-id: {pid}\n'
        raw += ''.join(f'drm-{key}-{engine}: {value}\n' for key,value in values.items())
        (base / '4').write_text(raw)
        return raw.encode()

    def test_xe_cycles_are_not_memory_and_capacity_is_respected(self):
        def values(busy,total): return {'cycles':busy,'total-cycles':total,'engine-capacity':2}
        raw = self.fd(10,'rcs',values(400000,1000000000))
        self.assertIsNone(parse_client(raw).memory)
        read = Drm(str(self.root),self.home/'drm',set()).reader(); read({10},0.,0)
        self.fd(10,'rcs',values(400080,1000000100))
        device, = read({10},1.,0)
        self.assertEqual(device.utilization[10],40.)

    def test_high_water_and_parallel_engine_session_busy(self):
        self.process(10); self.process(11,10)
        read = Drm(str(self.root),self.home/'drm',set()).reader()
        sampler = self.sampler(10,read)
        self.fd(10,'gfx',{'engine':'100000000 ns'}); self.fd(11,'copy',{'engine':'100000000 ns'})
        sampler.sample(1.)
        self.fd(10,'gfx',{'engine':'90000000 ns'}); sampler.sample(2.)
        self.fd(10,'gfx',{'engine':'105000000 ns'}); self.fd(11,'copy',{'engine':'140000000 ns'})
        sample = sampler.sample(3.)
        self.assertEqual({p.pid:p.gpu_percent for p in sample.processes},{10:.5,11:4.})
        self.assertEqual(sample.gpu_percent,4.)
