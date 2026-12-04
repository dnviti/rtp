import ctypes as C
import unittest
from unittest.mock import patch

from rtp.core.drm import Drm, parse_client
from rtp.core.nvml import Memory, Nvml, Process, Rates, UtilSample

from .fixtures import TreeTest


class FdinfoTests(TreeTest):
    def client(self, pid, fd, client, render, *, size=20):
        directory = self.root / str(pid) / 'fdinfo'
        directory.mkdir(parents=True, exist_ok=True)
        (directory / str(fd)).write_text(f'drm-driver:\tamdgpu\ndrm-pdev:\t0000:01:00.0\n'
             f'drm-client-id:\t{client}\ndrm-engine-gfx:\t{render} ns\ndrm-engine-capacity-gfx:\t2\n'
             f'drm-resident-vram:\t{size} KiB\ndrm-total-vram:\t1 MiB\ndrm-memory-vram:\t1 MiB\n'
             'drm-memory-gtt:\t64 MiB\n')

    def test_sysfs_deltas_shared_fds_and_client_churn(self):
        device = self.home / 'devices/0000:01:00.0'; device.mkdir(parents=True)
        (device / 'driver').symlink_to('/drivers/amdgpu')
        card = self.home / 'drm/card0'; card.mkdir(parents=True); (card / 'device').symlink_to(device)
        hwmon = device / 'hwmon/hwmon1'
        hwmon.mkdir(parents=True)
        (hwmon / 'temp1_input').write_text('49500')
        (hwmon / 'power1_input').write_text('25017000')
        for name, value in [('gpu_busy_percent',42), ('mem_info_vram_used',16384), ('mem_info_vram_total',65536)]:
            (device / name).write_text(str(value))
        self.client(10, 4, 1, 200); self.client(10, 5, 1, 200); self.client(11, 9, 1, 200)
        self.client(11, 10, 2, 300, size=6)
        read = Drm(str(self.root), self.home / 'drm', set()).reader()
        first, = read({11, 10}, 0., 1)
        self.assertEqual(first.memory, {10:20*1024,11:6*1024}); self.assertEqual(first.utilization, {})
        self.assertEqual((first.system.index, first.system.util_percent, first.system.vram_used, first.system.vram_total),
                         (1, 42, 16384, 65536))
        self.assertEqual((first.system.temperature_c, first.system.power_w), (49.5, 25.017))
        for pid, fd in [(10,4),(10,5),(11,9)]: self.client(pid,fd,1,1_000_000_200)
        self.client(11,10,2,500_000_300)
        second, = read({10,11},2.,1)
        self.assertEqual(second.utilization, {10: 25., 11: 12.5})
        read(set(), 1., 1)
        self.assertEqual(read({11},1.,1)[0].utilization, {})
        excluded = Drm(str(self.root), self.home / 'drm', {'0000:01:00.0'}).reader()
        self.assertEqual(excluded({10}, 1., 0), [])

    def test_legacy_and_integrated_regions_units_and_unavailable(self):
        header = b'drm-driver: i915\ndrm-client-id: 7\n'
        self.assertIsNone(parse_client(b'pos: 0\nflags: 02\n'))
        self.assertIsNone(parse_client(header).memory)
        self.assertEqual(parse_client(header + b'drm-total-system0: 100 B\ndrm-total-system1: 2 MiB\n').memory, 100 + 2*1024**2)
        self.assertEqual(parse_client(header + b'drm-memory-local: 3 KiB\n').memory, 3072)


class NvmlTests(unittest.TestCase):
    def test_64_bit_structs_match_nvml_abi(self):
        self.assertEqual((C.sizeof(Process), Process.memory.offset, Process.gpuInstanceId.offset), (24,8,16))
        self.assertEqual((C.sizeof(UtilSample), UtilSample.timestamp.offset, UtilSample.sm.offset), (32,8,16))
        self.assertEqual((C.sizeof(Memory), C.sizeof(Rates)), (24,8))

    def test_process_lists_use_max_latest_util_and_unavailable_is_not_zero(self):
        backend = object.__new__(Nvml)
        def rows(name, handle, layout, since=None):
            if 'Graphics' in name:
                return [Process(10, 1024, 0, 0), Process(20, 2**64-1, 0, 0)]
            if 'Compute' in name:
                return [Process(10, 2048, 0, 0)]
            return [UtilSample(10, 105, 70), UtilSample(10, 101, 12), UtilSample(20, 110, 2**32-1)]
        cursors = {0:100}
        with patch.object(backend, '_call', return_value=3), patch.object(backend, '_list', side_effect=rows):
            d = backend._read(0, None, 'fixture', {10,20,30}, cursors)
        self.assertEqual(d.memory, {10: 2048, 20: None, 30: 0})
        self.assertEqual(d.utilization, {10: 70., 30: 0.})
        self.assertEqual(cursors, {0:110}); self.assertIsNone(d.system.vram_used)
