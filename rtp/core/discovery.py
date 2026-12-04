"""Session discovery: the Steam reaper is the lifetime anchor, not Wine's loader."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

from .api import ProcessInfo, Session, SessionKind
from .procfs import ProcFS, Stat, children, contents, descendants, display


def basename(arg: str) -> str:
    return arg.replace('\\', '/').rsplit('/', 1)[-1]


def wine_path(arg: str) -> str:
    path = arg.replace('\\', '/')
    return path[2:] if path[:3].lower() == 'z:/' else path


_SERVICES = {'services.exe', 'winedevice.exe', 'plugplay.exe', 'explorer.exe', 'rpcss.exe',
             'svchost.exe', 'tabtip.exe', 'xalia.exe', 'steam.exe', 'wineboot.exe',
             'rundll32.exe', 'conhost.exe', 'start.exe', 'cmd.exe', 'reg.exe', 'regsvr32.exe'}


def wrapper(name: str) -> bool:
    return (name in {'reaper', 'proton', 'bwrap', 'env', 'bash', 'sh', 'dash', 'wineserver',
                     'steam', 'steam-runtime-launcher-interface', 'umu-run'} or
            name.startswith(('steam-launch', 'pressure-vessel', 'pv-', 'srt-', 'python', 'gameoverlayui',
                             'iscriptevaluator', 'steam-runtime-', 'steamwebhelper', 'wineserver')))


def plumbing(name: str) -> bool:
    return wrapper(name) or name in _SERVICES or name.startswith(('gameoverlayui', 'iscriptevaluator'))


def windows_program(argv: tuple[str, ...]) -> str | None:
    # A .exe argument to an editor, launcher, or pipe viewer is not a running
    # Windows program. Only argv[0] or the loader's program slot identifies it.
    if not argv:
        return None
    program = argv[0]
    loader = basename(program).lower()
    if loader in ('wine', 'wine64', 'wine-preloader', 'wine64-preloader') and len(argv) > 1:
        program = argv[1]
    elif loader == 'proton' and len(argv) > 2 and argv[1] in ('run', 'waitforexitandrun'):
        program = argv[2]
    return wine_path(program) if program.lower().endswith('.exe') and not plumbing(basename(program).lower()) else None


def app_id(argv: tuple[str, ...]) -> int | None:
    if (len(argv) >= 4 and basename(argv[0]) == 'reaper' and argv[1] == 'SteamLaunch'
            and argv[2].startswith('AppId=') and argv[2][6:].isascii() and argv[2][6:].isdigit()
            and argv[3] == '--'):
        return int(argv[2][6:])
    return None


def unescape(value: str) -> str:
    return re.sub(r'\\([\\"])', r'\1', value)


class Libraries:
    def __init__(self, home: Path):
        self.roots = tuple(home / p / 'steamapps' for p in ('.local/share/Steam', '.steam/steam',
                           '.var/app/com.valvesoftware.Steam/.local/share/Steam'))
        self._refresh = 0.0
        self._paths: tuple[Path, ...] = ()
        self._manifests: dict[Path, tuple[int, tuple[str | None, str | None]]] = {}

    def paths(self) -> tuple[Path, ...]:
        now = time.monotonic()
        if self._paths and now < self._refresh:
            return self._paths
        paths = {path.resolve(): None for path in self.roots}
        for path in tuple(paths):
            try:
                text = (path / 'libraryfolders.vdf').read_text(errors='replace')
            except OSError:
                continue
            for value in re.findall(r'"(?:path|\d+)"\s*"((?:\\.|[^"\\])*)"', text, re.I):
                value = unescape(value)
                if os.path.isabs(value):
                    paths[(Path(value) / 'steamapps').resolve()] = None
        self._paths = tuple(paths)
        self._refresh = now + 30
        return self._paths

    def manifest(self, app: int) -> tuple[str | None, str | None]:
        for path in self.paths():
            manifest = path / f'appmanifest_{app}.acf'
            try:
                stamp = manifest.stat().st_mtime_ns
                cached = self._manifests.get(manifest)
                if cached and cached[0] == stamp:
                    return cached[1]
                text = manifest.read_text(errors='replace')
                fields = {k.lower(): unescape(v) for k, v in
                          re.findall(r'"(name|installdir)"\s*"((?:\\.|[^"\\])*)"', text, re.I)}
                folder = fields.get('installdir')
                result = fields.get('name'), str(path / 'common' / folder) if folder else None
                self._manifests[manifest] = stamp, result
                return result
            except OSError:
                continue
        return None, None


class Discovery:
    def __init__(self, proc: ProcFS, home: Path):
        self.proc = proc
        self.home = home
        self.libraries = Libraries(home)

    def _session(self, stat: Stat, kind: SessionKind, title: str, exe: str | None,
                 app: int | None = None) -> Session:
        return Session(f'{kind.value}:{stat.pid}:{stat.start}', kind, display(title), stat.pid, app, display(exe) if exe else None,
                       self.proc.boot + stat.start / self.proc.hz if self.proc.boot else 0.0)

    def processes(self) -> list[ProcessInfo]:
        result = []
        for pid in self.proc.pids():
            if self.proc.ours(pid) and (p := self.proc.stat(pid)) and p.state != b'Z':
                exe = self.proc.executable(pid)
                result.append(ProcessInfo(pid, p.name, self.proc.command(pid), display(exe) if exe else None, p.start))
        return result

    def session_for_pid(self, pid: int, start_time: int | None = None) -> Session | None:
        stat = self.proc.stat(pid)
        if stat is None or stat.state == b'Z' or (start_time is not None and stat.start != start_time) or not self.proc.ours(pid):
            return None
        return self._session(stat, SessionKind.PROCESS, stat.name, self.proc.executable(pid))

    def _steam(self, root: Stat, app: int, tree: dict[int, list[int]]) -> Session:
        # A manifest install directory and the launch target after Steam's last
        # -- are stronger evidence than an unrelated executable starting first.
        title, install = self.libraries.manifest(app)
        launch = self.proc.argv(root.pid)
        last = max((i for i, arg in enumerate(launch) if arg == '--'), default=-1)
        tail = launch[last + 1:]
        target = windows_program(tail) or (tail[0] if tail else '')
        prefixes = tuple(f'{p}/common/' for p in self.libraries.paths())
        best = (0, 0, '')
        for pid in descendants(tree.get(root.pid, []), tree):
            if not self.proc.ours(pid):
                continue
            argv = self.proc.argv(pid)
            exe = self.proc.executable(pid)
            if program := windows_program(argv):
                rank = 5 if '/' in program else 4
            elif exe and not plumbing(basename(exe).lower()) and not basename(exe).lower().startswith('wine'):
                program = exe
                rank = 5 if exe.startswith(prefixes) else 1 if exe.startswith(('/usr/', '/bin/')) else 3
            else:
                continue
            if install and program.startswith(install + '/'):
                rank = 6
            if target and (program.casefold() == target.casefold() or
                           ('/' not in target and basename(program).casefold() == target.casefold())):
                rank = 7
            lowered = program.casefold()
            if ('launcher' in basename(lowered) or '/windows/' in lowered or
                    any(segment.startswith(('proton ', 'steamlinuxruntime')) for segment in lowered.split('/'))):
                rank = 1
            best = max(best, (rank, -pid, program))
        program = best[2] or None
        title = title or (basename(program) if program else f'Steam App {app}')
        return self._session(root, SessionKind.STEAM, title, program, app)

    def sessions(self) -> list[Session]:
        roots = [(pid, app) for pid in self.proc.reapers()
                 if (app := app_id(self.proc.argv(pid))) is not None and self.proc.ours(pid)]
        if not roots:
            return []
        stats = self.proc.snapshot()
        tree = children(stats)
        found = [self._steam(stats[pid], app, tree) for pid, app in roots if pid in stats and stats[pid].name == 'reaper']
        return sorted(found, key=lambda s: s.started, reverse=True)

    def _wine_file(self, pid: int, candidate: str) -> str | None:
        if candidate.startswith('/'):
            return os.path.realpath(candidate)
        if '/' not in candidate:
            return None
        if re.match(r'^[A-Za-z]:/', candidate):
            # C: (unlike Z:) is prefix-specific. Only trust a known drive mapping.
            try:
                env = contents(f'{self.proc.root}/{pid}/environ').split(b'\0')
            except OSError:
                return None
            prefix = next((os.fsdecode(v[11:]) for v in env if v.startswith(b'WINEPREFIX=')), str(self.home / '.wine'))
            drive = os.path.join(prefix, 'dosdevices', candidate[:2].lower())
            return os.path.realpath(os.path.join(drive, candidate[3:])) if os.path.isdir(drive) else None
        try:
            return os.path.realpath(os.path.join(os.readlink(f'{self.proc.root}/{pid}/cwd'), candidate))
        except OSError:
            return None

    def session_for_executable(self, path: str) -> Session | None:
        path = os.path.realpath(path)
        target = basename(path).casefold()
        windows = target.endswith('.exe')
        try:
            target_stat = os.stat(path)
        except OSError:
            target_stat = None
        matches: dict[int, int] = {}
        for pid in self.proc.pids():
            if windows:
                candidate = windows_program(self.proc.argv(pid))
                if not candidate or basename(candidate).casefold() != target:
                    continue
                resolved = self._wine_file(pid, candidate)
                if resolved is not None:
                    same = resolved.casefold() == path.casefold()
                    if target_stat is not None:
                        try:
                            same = os.path.samestat(target_stat, os.stat(resolved))
                        except OSError:
                            pass  # Wine's spelling can differ in case on a Linux mount
                    if not same:
                        continue
                score = 2 if resolved is not None else 1
            elif target_stat is not None:
                try:
                    if not os.path.samestat(target_stat, os.stat(f'{self.proc.root}/{pid}/exe')):
                        continue
                except OSError:
                    continue
                score = 2
            elif self.proc.executable(pid) == path:
                score = 2
            else:
                continue
            if self.proc.ours(pid):
                matches[pid] = score
        if not matches:
            return None
        stats = self.proc.snapshot()
        matches = {pid: score for pid, score in matches.items() if pid in stats and stats[pid].state != b'Z'}
        if not matches:
            return None
        best = max(matches.values())
        pid = min((p for p, rank in matches.items() if rank == best), key=lambda p: (stats[p].start, p))
        selected = stats[pid]
        visited = set()
        while pid in stats and pid not in visited:
            visited.add(pid)
            if (app := app_id(self.proc.argv(pid))) is not None and self.proc.ours(pid):
                return self._steam(stats[pid], app, children(stats))
            if pid in matches:
                selected = stats[pid]
            pid = stats[pid].ppid
        return self._session(selected, SessionKind.EXECUTABLE, basename(path), path)
