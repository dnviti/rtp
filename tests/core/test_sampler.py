import csv
import shutil
import threading
from dataclasses import replace
from unittest.mock import patch

from rtp.core.api import GpuSample, write_csv
from rtp.core.gpu_types import Device
from rtp.core.sampler import Worker

from .fixtures import TreeTest


class SamplingTests(TreeTest):
    def test_jiffy_io_delta_threads_cores_and_session_totals(self):
        hz = self.proc.hz
        self.process(10, ticks=4 * hz, threads=3, io=(4000, 8000))
        self.process(20, 10, ticks=3 * hz, io=None)
        self.process(30)  # unrelated
        sampler = self.sampler(10)
        first = sampler.sample(10.)
        self.assertEqual((first.process_count, first.cpu_percent, first.read_bps), (2, 0., None))
        self.assertEqual(first.system.cpu_percent_per_core, (0., 0., 0.))
        self.assertEqual((first.system.mem_total, first.system.mem_available, first.system.swap_used),
                         (1024**2, 600*1024, 3*1024))
        self.process(10, ticks=5 * hz, threads=3, io=(4020, 8100))
        self.process(20, 10, ticks=7 * hz, io=(1999, 3000))
        self.cores(60, 90)
        second = sampler.sample(12.)
        self.assertEqual([p.pid for p in second.processes], [20, 10])
        self.assertEqual((second.cpu_percent, second.threads, second.rss, second.swap), (250., 4, 32*1024, 4*1024))
        self.assertEqual((second.read_bps, second.write_bps), (10., 50.))
        self.assertEqual(second.system.cpu_percent_per_core, (80., 0., 0.))
        self.process(10, ticks=5 * hz, io=None)
        third = sampler.sample(14.)
        self.assertEqual(third.write_bps, 0.)

    def test_multi_device_totals_choose_busiest_and_preserve_unavailable(self):
        self.process(10)
        self.process(11, 10)
        def gpu_a(pids, elapsed, first):
            return [Device(GpuSample(first, 'a', 90, 400, 1000, None, None),
                           {10: 100, 11: 10}, {10: 70, 11: 5})]
        def gpu_b(pids, elapsed, first):
            return [Device(GpuSample(first, 'b', 60, 300, 1000, None, None),
                           {10: 200, 11: None}, {10: 10, 11: 50})]
        sample = self.sampler(10, gpu_a, gpu_b).sample()
        self.assertEqual([g.index for g in sample.system.gpus], [0, 1])
        self.assertEqual([(p.vram, p.gpu_percent) for p in sample.processes], [(300, 70), (None, 50)])
        self.assertEqual(sample.gpu_percent, 75)
        self.assertIsNone(sample.vram)

    def test_membership_tracks_reparent_and_survivors_and_rejects_recycled_root(self):
        self.reaper(10); self.process(11, 10); self.process(12, 11)
        sampler = self.sampler(10)
        self.assertEqual(sampler.sample().process_count, 3)
        shutil.rmtree(self.root / '11'); self.process(12, 10)
        self.assertEqual(sampler.sample().process_count, 2)
        self.process(10, state='Z'); self.process(12, 1)
        self.assertEqual([r.pid for r in sampler.sample().processes], [12])
        self.process(10, start=9999); self.process(12, 1); self.process(13, 12)
        self.assertEqual([r.pid for r in sampler.sample().processes], [12, 13])
        self.process(12, state='Z'); shutil.rmtree(self.root / '13')
        self.assertFalse(sampler.sample().alive)

    def test_vanishing_stat_status_and_optional_metadata(self):
        self.process(10, exe=None, io=None); child = self.process(11, 10)
        original = self.proc.status
        def vanish(pid):
            if pid == 11:
                shutil.rmtree(child)
            return original(pid)
        sampler = self.sampler(10)
        with patch.object(self.proc, 'status', side_effect=vanish):
            sample = sampler.sample()
        self.assertEqual([r.pid for r in sample.processes], [10])
        self.assertIsNone(self.proc.executable(10))
        self.assertIsNone(self.proc.io(10))
        shutil.rmtree(self.root / '10')
        self.assertFalse(sampler.sample().alive)

    def test_worker_recovers_after_sampling_error_and_stops_once(self):
        self.process(10)
        sampler = self.sampler(10)
        original = sampler.sample
        calls = []
        def read():
            if not calls:
                calls.append('failure')
                raise OSError('synthetic read interruption')
            return original()
        alive = []
        def receive(s):
            alive.append(s.alive)
            if s.alive:
                shutil.rmtree(self.root / '10')
        worker = Worker(sampler, .005, receive)
        with patch.object(sampler, 'sample', side_effect=read), self.assertLogs('rtp.core.sampler', level='ERROR'):
            worker.start(); worker.join(2)
        self.assertFalse(worker.is_alive()); worker.stop()
        self.assertEqual(alive, [True, False])

    def test_stop_waits_for_callback_and_wakes_sleeping_worker(self):
        self.process(10); entered, release, stopped = (threading.Event() for _ in range(3))
        def receive(sample):
            entered.set(); release.wait(2)
        worker = Worker(self.sampler(10), .02, receive)
        worker.start()
        try:
            self.assertTrue(entered.wait(2))
            stopper = threading.Thread(target=lambda: (worker.stop(), stopped.set()))
            stopper.start()
            self.assertFalse(stopped.wait(.02))
        finally:
            release.set(); worker.stop()
        stopper.join(1)
        self.assertTrue(stopped.is_set())

    def test_csv_rows_first_gpu_and_empty_values(self):
        self.process(10)
        s = self.sampler(10).sample()
        gpu = GpuSample(0, 'GPU, one', 30., 101, 800, None, 12.)
        s2 = replace(s, system=replace(s.system, gpus=(gpu, replace(gpu, name='two'))))
        file = self.home / 'history.csv'; write_csv(str(file), [s, s2])
        with file.open(newline='') as stream:
            row1, row2 = csv.DictReader(stream)
        self.assertEqual((row1['process_count'], row1['gpu_name'], row1['vram']), ('1', '', ''))
        self.assertEqual((row2['gpu_name'], row2['gpu_vram_used'], row2['gpu_temperature_c']), ('GPU, one', '101', ''))
        self.assertEqual(row2['system_mem_available'], str(600*1024))
