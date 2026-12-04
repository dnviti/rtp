import os
from unittest.mock import patch

from rtp.core.api import SessionKind

from .fixtures import TreeTest


class DiscoveryTests(TreeTest):
    def library(self):
        root = self.home / '.var/app/com.valvesoftware.Steam/.local/share/Steam/steamapps'
        root.mkdir(parents=True)
        library = self.home / 'My Games'
        (root / 'libraryfolders.vdf').write_text(f'"libraryfolders" {{ "4" {{ "path" "{library}" "apps" {{"100" "42"}} }} }}')
        apps = library / 'steamapps'
        apps.mkdir(parents=True)
        (apps / 'appmanifest_100.acf').write_text('"AppState" {"appid" "100" "name" "River \\"Blue\\""}')
        return apps

    def test_proton_tree_prefers_program_over_forwarders_and_services(self):
        self.library()
        self.reaper()
        target = '/games/Space Run/runner.exe'
        self.process(41, 40, ('steam-launch-wrapper', '--', target), exe='/runtime/steam-launch-wrapper')
        self.process(42, 41, ('/usr/bin/python3', 'proton', 'waitforexitandrun', target), exe='/usr/bin/python3.15')
        self.process(43, 42, ('wine64-preloader', 'C:\\windows\\system32\\services.exe', target), exe='/proton/wine64-preloader')
        self.process(44, 43, ('wine64-preloader', 'Z:\\games\\Space Run\\runner.exe'), exe='/proton/wine64-preloader')
        self.process(45, 40, ('gameoverlayui',), exe='/usr/bin/gameoverlayui')
        found, = self.discovery.sessions()
        self.assertEqual((found.title, found.executable, found.root_pid, found.app_id), ('River "Blue"', target, 40, 100))
        self.assertEqual(self.discovery.session_for_executable(target), found)
        with patch('pathlib.Path.read_text', side_effect=AssertionError('manifest should be cached')):
            self.assertEqual(self.discovery.sessions(), [found])

    def test_native_tree_external_library_and_shortcut(self):
        apps = self.library()
        self.reaper(); self.reaper(60, 321)
        exe = str(apps / 'common/Valley/valley.bin')
        self.process(41, 40, ('pv-bwrap', '--', exe), exe='/runtime/pv-bwrap')
        self.process(42, 41, (exe,), exe=exe)
        self.process(43, 40, ('/usr/bin/helper',), exe='/usr/bin/helper')
        self.process(61, 60, ('wine64-preloader', 'C:\\Lab\\Sketch.exe'), exe='/opt/wine64-preloader')
        shortcut, native = self.discovery.sessions()
        self.assertEqual((shortcut.title, shortcut.root_pid, shortcut.app_id), ('Sketch.exe', 60, 321))
        self.assertEqual(native.executable, exe)
        self.assertEqual(self.discovery.session_for_executable(exe), native)

    def test_topmost_native_match_and_pid_attach(self):
        exe = self.home / 'binary'; exe.touch()
        alias = self.home / 'alias'; alias.symlink_to(exe)
        self.process(80, argv=('pretend.exe',), exe=str(exe), name='a ) weird name')
        self.process(81, 80, ('worker',), exe=str(exe))
        self.process(82, 81, ('private',), exe=None, uid=9999)
        self.assertEqual(self.discovery.session_for_executable(str(alias)).root_pid, 80)
        root = self.discovery.session_for_pid(81)
        self.assertEqual((root.root_pid, root.kind), (81, SessionKind.PROCESS))
        self.assertIsNone(self.discovery.session_for_pid(82))
        self.assertIsNone(self.discovery.session_for_pid(999))
        self.assertIsNone(self.discovery.session_for_executable('/missing'))
        self.assertEqual({p.pid: p.name for p in self.discovery.processes()}, {80:'a ) weird name', 81:'worker'})

    def test_wine_matching_prefers_full_path_and_accepts_basename(self):
        target = str(self.home / 'Apps' / 'Cafe.EXE')
        self.process(10, argv=('cafe.exe',), exe=None)
        self.process(11, argv=('wine', target.lower()), exe='/bin/wine')
        self.process(12, 11, ('wine-preloader', 'Z:' + target.replace('/', '\\')), exe='/bin/wine64-preloader')
        self.assertEqual(self.discovery.session_for_executable(target).root_pid, 11)
        self.assertEqual(self.discovery.session_for_executable('/else/CaFe.ExE').root_pid, 10)
        self.process(13, argv=('not-reaper', 'SteamLaunch', 'AppId=200', '--', target), exe='/bin/not-reaper')
        self.assertEqual(self.discovery.sessions(), [])
