"""Application lifecycle, navigation, and the GTK main-thread sampling boundary."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from .widgets import Adw, Gtk, icon_button
from gi.repository import Gio, GLib

from rtp import __version__
from rtp.core.api import Provider, Session, write_csv
from .model import Controller, load_follow, save_follow
from .profile import Profile
from .scans import Scans
from .sessions import ProcessPicker, Sessions

APP_ID = "com.commandware.Rtp"
NAME = "Real Time Profiler"


class Window(Adw.ApplicationWindow):
    def __init__(self, app: Application, provider: Provider):
        super().__init__(application=app, title=NAME, default_width=1040, default_height=740)
        self.set_icon_name(APP_ID)
        self.settings_dir = Path(GLib.get_user_config_dir()) / "rtp"
        self.follow = load_follow(self.settings_dir)
        self.controller = Controller(provider, GLib.idle_add, self.on_sample)
        self.scans = Scans(GLib.idle_add, self.scan_error)
        self.cancellable = Gio.Cancellable()
        self.profile: Profile | None = None
        self.file_prompt = False
        self.closed = False
        self.toolbar = Adw.ToolbarView()
        self.toasts = Adw.ToastOverlay(child=self.toolbar)
        self.set_content(self.toasts)
        bar = Adw.HeaderBar()
        self.back = icon_button("go-previous-symbolic", "Back to Sessions")
        self.back_handler = self.back.connect("clicked", self.show_sessions)
        bar.pack_start(self.back)
        self.export = Gtk.Button(label="Export CSV…", tooltip_text="Save the last 300 samples to a CSV file")
        self.export_handler = self.export.connect("clicked", self.do_export)
        bar.pack_end(self.export)
        self.toolbar.add_top_bar(bar)
        self.stack = Gtk.Stack()
        self.stack.set_hhomogeneous(False)
        self.stack.set_vhomogeneous(False)
        self.toolbar.set_content(self.stack)
        self.sessions_page = Sessions(self.choose_file, self.choose_process, self.open_profile, self.follow, self.set_follow)
        self.stack.add_named(self.sessions_page, "sessions")
        self.wait_page = Adw.StatusPage(title="Waiting for executable", icon_name="appointment-soon-symbolic")
        cancel = Gtk.Button(label="Cancel", halign=Gtk.Align.CENTER)
        self.cancel_handler = cancel.connect("clicked", self.show_sessions)
        self.wait_page.set_child(cancel)
        self.stack.add_named(self.wait_page, "waiting")
        self.wait_timer = 0
        self.session_timer = 0
        self.show_sessions()
        self.close_handler = self.connect("close-request", self._closing)

    def set_follow(self, follow: bool) -> None:
        self.follow = follow
        try:
            save_follow(self.settings_dir, follow)
        except OSError as exc:
            self.notice(f"Could not save your preference: {exc}")

    def notice(self, text: str) -> None:
        self.toasts.add_toast(Adw.Toast(title=text, use_markup=False))

    def scan_error(self, message: str) -> None:
        self.file_prompt = False
        self.notice(message)

    def show_sessions(self, *_args) -> None:
        self.file_prompt = False
        self.scans.invalidate()
        self.controller.close()
        self._stop_wait()
        self.stack.set_visible_child(self.sessions_page)
        self.back.set_visible(False)
        self.export.set_visible(False)
        self._release_profile()
        self.controller.known = None  # Games launched while profiling are not new discoveries.
        self.poll_sessions()
        if not self.session_timer:
            self.session_timer = GLib.timeout_add_seconds(2, self.poll_sessions)

    def _release_profile(self) -> None:
        if self.profile:
            self.profile.teardown()
            self.stack.remove(self.profile)
            self.profile = None

    def _stop_sessions(self) -> None:
        if self.session_timer:
            GLib.source_remove(self.session_timer)
            self.session_timer = 0
        self.scans.invalidate()

    def poll_sessions(self) -> bool:
        if not self.file_prompt and self.get_visible_dialog() is None:
            self.scans.submit("sessions", self.controller.provider.sessions, self._sessions_found)
        return GLib.SOURCE_CONTINUE

    def _sessions_found(self, sessions: list[Session]) -> None:
        self.sessions_page.update(sessions)
        candidate = self.controller.follow_candidate(sessions, self.follow)
        if candidate:
            self.open_profile(candidate)

    def open_profile(self, session: Session) -> None:
        self.file_prompt = False
        self._stop_sessions()
        self._stop_wait()
        self.profile = Profile(session, self.controller.history)
        self.stack.add_named(self.profile, "profile")
        self.stack.set_visible_child(self.profile)
        self.back.set_visible(True)
        self.export.set_visible(True)
        self.export.set_sensitive(False)
        self.controller.open(session)

    def on_sample(self, sample) -> None:
        self.profile.update(sample)
        self.export.set_sensitive(True)

    def choose_process(self, *_args) -> None:
        if self.file_prompt:
            return
        self.file_prompt = True
        self.scans.invalidate()
        self.scans.submit("processes", self.controller.provider.processes, self._show_processes)

    def _show_processes(self, processes) -> None:
        self.file_prompt = False
        ProcessPicker(processes, self._attach).present(self)

    def _attach(self, pid: int, start_time: int) -> None:
        self.file_prompt = True
        self.scans.submit("attach", self.controller.provider.session_for_pid, self._attached, pid, start_time)

    def _attached(self, session: Session | None) -> None:
        self.file_prompt = False
        if session:
            self.open_profile(session)
        else:
            self.notice("That process has ended")

    def choose_file(self, *_args) -> None:
        if self.file_prompt:
            return
        self.scans.invalidate()
        self.file_prompt = True
        dialog = Gtk.FileDialog(title="Choose Executable")
        dialog.open(self, self.cancellable, self._chosen)

    def _chosen(self, dialog, result) -> None:
        if self.closed:
            return
        self.file_prompt = False
        path = self._local_path(dialog.open_finish, result)
        if path:
            self._stop_sessions()
            self.controller.waiting = path
            self.wait_page.set_description(GLib.markup_escape_text(path))
            self.stack.set_visible_child(self.wait_page)
            self.poll_wait()
            self.wait_timer = GLib.timeout_add_seconds(1, self.poll_wait)

    def poll_wait(self) -> bool:
        self.scans.submit("executable", self.controller.provider.session_for_executable,
                          self._executable_found, self.controller.waiting)
        return GLib.SOURCE_CONTINUE

    def _executable_found(self, match: Session | None) -> None:
        if match:
            self.open_profile(match)

    def _stop_wait(self) -> None:
        if getattr(self, "wait_timer", 0):
            GLib.source_remove(self.wait_timer)
            self.wait_timer = 0

    def _local_path(self, finish, result) -> str | None:
        try:
            path = finish(result).get_path()
            if path is None:
                self.notice("Choose a file on the local filesystem")
            return path
        except GLib.Error as exc:
            if not (exc.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED) or
                    exc.matches(Gtk.dialog_error_quark(), Gtk.DialogError.CANCELLED)):
                self.notice(exc.message)
            return None

    def do_export(self, *_args) -> None:
        dialog = Gtk.FileDialog(title="Export CSV", initial_name="rtp-samples.csv")
        dialog.save(self, self.cancellable, self._save, (tuple(self.controller.history), self.profile.gpu_index))

    def _save(self, dialog, result, snapshot) -> None:
        if self.closed:
            return
        path = self._local_path(dialog.save_finish, result)
        if path:
            try:
                write_csv(path, *snapshot)
                self.notice("Profile exported")
            except OSError as exc:
                self.notice(f"Could not export profile: {exc}")

    def _closing(self, *_args) -> bool:
        self.shutdown()
        return False

    def shutdown(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.cancellable.cancel()
        self.controller.close()
        self._stop_wait()
        self._stop_sessions()
        self.scans.close()
        self._release_profile()
        self.sessions_page.teardown()
        self.back.disconnect(self.back_handler)
        self.export.disconnect(self.export_handler)
        self.wait_page.get_child().disconnect(self.cancel_handler)
        self.disconnect(self.close_handler)


class Application(Adw.Application):
    def __init__(self, provider: Provider, *, isolated: bool = False):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE if isolated else Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.provider = provider
        GLib.set_application_name(NAME)

    def do_activate(self) -> None:
        window = self.get_active_window() or Window(self, self.provider)
        window.present()

    def do_shutdown(self) -> None:
        for window in self.get_windows():
            window.shutdown()
        self.provider.close()
        Adw.Application.do_shutdown(self)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rtp", description="Profile a game or process on Linux")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--demo", action="store_true", help="use a synthetic workload instead of real processes")
    args = parser.parse_args(argv)
    if args.demo:
        from .fake import FakeProvider
        provider = FakeProvider()
    else:
        from rtp.core import default_provider
        provider = default_provider()
    return Application(provider, isolated=args.demo).run([sys.argv[0]])
