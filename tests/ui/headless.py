"""Opt-in GTK integration checks. Run under a private headless Mutter only."""

import gc
import os
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
import weakref

from tools.screenshot import headless_mutter_ancestor


def until(predicate, seconds=4):
    from gi.repository import GLib
    if predicate():
        return
    loop = GLib.MainLoop()
    deadline = time.monotonic() + seconds
    def check():
        if predicate() or time.monotonic() >= deadline:
            loop.quit()
            return False
        return True
    GLib.timeout_add(10, check)
    loop.run()
    if not predicate():
        raise AssertionError('Timed out waiting for GTK')


class WindowChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not headless_mutter_ancestor():
            raise unittest.SkipTest('requires private headless Mutter')
        cls.config = TemporaryDirectory()
        os.environ['XDG_CONFIG_HOME'] = cls.config.name
        from rtp.ui.app import Application
        from rtp.ui.fake import FakeProvider
        cls.provider = FakeProvider()
        cls.app = Application(cls.provider, isolated=True)
        cls.app.register(None)

    @classmethod
    def tearDownClass(cls):
        cls.provider.close()
        cls.config.cleanup()

    def setUp(self):
        self.app.activate()
        self.window = self.app.get_active_window()
        self.addCleanup(self.window.close)

    def test_three_profiles_release_widgets(self):
        refs = []
        for _ in range(3):
            self.window.open_profile(self.provider.sessions()[0])
            p = self.window.profile
            p.pages.set_visible_child_name('processes')
            until(lambda: p.table.store.get_n_items() > 0)
            refs.extend((type(w).__name__, weakref.ref(w)) for w in (p, p.table, p.cpu, p.gpu, p.cores))
            self.window.show_sessions()
            del p
        until(lambda: (gc.collect(), all(ref() is None for _, ref in refs))[1])
        self.assertEqual([name for name, ref in refs if ref() is not None], [])

    def test_vanished_process_picker_releases_dialog(self):
        from rtp.ui.sessions import ProcessPicker
        from rtp.ui.widgets import Gtk
        messages = []
        self.window.notice = messages.append
        self.window.choose_process()
        until(lambda: isinstance(self.window.get_visible_dialog(), ProcessPicker))
        picker = self.window.get_visible_dialog()
        ref = weakref.ref(picker)
        entry = picker.get_focus()
        while not isinstance(entry, Gtk.SearchEntry):
            entry = entry.get_parent()
        rows = entry.get_next_sibling().get_child().get_child()
        chosen = rows.get_row_at_index(0)
        games = self.provider.games
        self.provider.games = [replace(s, started=s.started + 1) for s in games]
        self.addCleanup(setattr, self.provider, 'games', games)
        rows.emit('row-activated', chosen)
        del rows, chosen, entry, picker
        until(lambda: bool(messages))
        self.assertEqual(messages, ['That process has ended'])
        self.assertIsNone(self.window.profile)
        until(lambda: (gc.collect(), ref() is None)[1])

    def test_switch_device_and_recycled_table_selection(self):
        from rtp.ui.fake import demo_sample
        from rtp.ui.model import DASH, NO_READING, UNREADABLE
        game = self.provider.sessions()[0]
        self.window.open_profile(game)
        p = self.window.profile
        def sample(t):
            s = demo_sample(game, t, t, time.time())
            device = replace(s.system.gpus[0], index=7, name='Secondary', util_percent=20+t)
            return replace(s, system=replace(s.system, gpus=(*s.system.gpus, device)), read_bps=None, write_bps=None)
        controller = self.window.controller
        for i in range(3):
            controller._accept(controller.generation, sample(i))
        p.picker.set_selected(1)
        self.assertEqual(p.gpu_index, 7)
        self.assertEqual([pair[1][1] for pair in p.gpu.points], [20, 21, 22])
        self.assertEqual(p.values[4].get_label(), DASH)
        self.assertEqual(p.gpu.lines[0][3].get_label(), NO_READING)
        self.assertEqual(p.disk.empty.get_label(), UNREADABLE)
        self.assertEqual(p.values[-1].get_tooltip_text(), UNREADABLE)
        # Substitute only the external file chooser; exercise the real save callback and writer.
        import csv
        from unittest.mock import patch
        from gi.repository import Gio
        from rtp.ui.widgets import Gtk
        dest = Path(self.config.name) / 'device.csv'
        with patch.object(Gtk, 'FileDialog') as chooser:
            dialog = chooser.return_value
            dialog.save_finish.return_value = Gio.File.new_for_path(str(dest))
            self.window.do_export()
            _, _, done, snapshot = dialog.save.call_args.args
            p.picker.set_selected(0)
            done(dialog, None, snapshot)
        with dest.open() as stream:
            export = list(csv.DictReader(stream))
        self.assertEqual([r['gpu_name'] for r in export], ['Secondary'] * 3)
        self.assertEqual([r['read_bps'] for r in export], [''] * 3)
        p.table.selection.set_selected(0)
        old = p.table.selection.get_selected_item()
        replacement = replace(old.sample, start_time=old.sample.start_time + 1)
        p.table.update((replacement,), True)
        self.assertIsNot(old, p.table.store.get_item(0))
        self.assertIsNone(p.table.selection.get_selected_item())


if __name__ == '__main__':
    unittest.main()
