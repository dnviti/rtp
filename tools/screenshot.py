"""Capture the real GTK window under a private headless Mutter (see README)."""

import argparse
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


def headless_mutter_ancestor() -> bool:
    pid = os.getppid()
    while pid > 1:
        proc = Path(f"/proc/{pid}")
        cmd = (proc / "cmdline").read_bytes().split(b"\0")
        if cmd[0].rsplit(b"/", 1)[-1] == b"mutter" and b"--headless" in cmd:
            return True
        status = (proc / "status").read_text()
        pid = int(next(line.split()[1] for line in status.splitlines() if line.startswith("PPid:")))
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--page", choices=("sessions", "profile"), required=True)
    parser.add_argument("--theme", choices=("light", "dark"), default="dark")
    parser.add_argument("--seconds", type=float, default=3)
    parser.add_argument("--output", type=Path, required=True)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--demo", action="store_true")
    source.add_argument("--pid", type=int)
    parser.add_argument("--empty", action="store_true", help="show the empty demo sessions page")
    args = parser.parse_args()
    if args.empty and (not args.demo or args.page != "sessions"):
        parser.error("--empty requires --demo --page sessions")
    if args.pid and args.page != "profile":
        parser.error("--pid requires --page profile")
    if not headless_mutter_ancestor():
        parser.error("Run this command inside mutter --headless, not on your desktop")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="rtp-config-", dir=args.output.parent) as config:
        os.environ.update(XDG_CONFIG_HOME=config, LANG="en_US.UTF-8", GDK_BACKEND="wayland")
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from rtp.ui.app import Adw, Application, GLib, Gtk
        from gi.repository import Graphene
        if args.demo:
            from rtp.ui.fake import FakeProvider
            provider = FakeProvider(empty=args.empty, length=max(90, int(args.seconds) + 2))
        else:
            from rtp.core import default_provider
            provider = default_provider()
        session = None
        if args.page == "profile":
            session = (provider.session_for_pid(args.pid) if args.pid is not None
                       else next(iter(provider.sessions()), None))
            if session is None:
                parser.error("No such live session; specify --demo or --pid PID")
        app = Application(provider, isolated=True)
        captured = False

        def ready(app):
            window = app.get_active_window()
            Adw.StyleManager.get_default().set_color_scheme(
                Adw.ColorScheme.FORCE_DARK if args.theme == "dark" else Adw.ColorScheme.FORCE_LIGHT)
            if session:
                window.open_profile(session)
            paintable = Gtk.WidgetPaintable(widget=window)

            def capture():
                nonlocal captured
                try:
                    w, h = window.get_width(), window.get_height()
                    snapshot = Gtk.Snapshot()
                    paintable.snapshot(snapshot, w, h)
                    node = snapshot.to_node()
                    bounds = Graphene.Rect().init(0, 0, w, h)
                    if node is None:
                        raise RuntimeError("The window has not rendered a frame yet")
                    texture = window.get_renderer().render_texture(node, bounds)
                    captured = texture.save_to_png(str(args.output))
                finally:
                    window.close()
                return GLib.SOURCE_REMOVE

            GLib.timeout_add(max(100, int(args.seconds * 1000)), capture)

        app.connect_after("activate", ready)
        code = app.run([sys.argv[0]])
        return code if captured else 1


if __name__ == "__main__":
    raise SystemExit(main())
