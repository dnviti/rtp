# Real Time Profiler

Real Time Profiler (RTP) is a native GNOME app for watching a running game's CPU, memory, graphics and storage activity. It runs alongside the game: no overlay, injection or special launch command.

## Run from the checkout

On Linux, use Python 3.12 or newer with the distribution's PyGObject, pycairo and GI cairo bindings, GTK 4.14+ and libadwaita 1.5+. GPU readings are optional: use an NVIDIA driver providing `libnvidia-ml.so.1` or a DRM driver exposing client `fdinfo` counters. No Python packages need to be downloaded when these system bindings are present.

```sh
python3 -m rtp          # run from the repository root
python3 -m rtp --demo   # deterministic synthetic activity, no game required
```

Choose a running Steam game on **Sessions**. By default, a newly started Steam session (native or Proton) opens automatically; turn off **Follow new Steam sessions** to keep browsing. **Choose Executable…** waits for a matching native executable or Windows program, without launching it. **Attach to Process…** lets you search your processes by name, PID or command line.

## Reading a profile

* **CPU and threads:** once a second, RTP compares Linux `/proc` counters for the process tree. 100% CPU means one fully occupied core; totals can exceed 100%. The system cores strip shows activity across the whole machine, not just the game.
* **Memory:** RSS and swap are summed across the session. Shared resident pages can appear in more than one process's RSS.
* **Graphics:** compare the session's utilisation and VRAM with the selected device's readings. GPU temperature and power are device-wide. Device utilisation includes activity from other applications; it never replaces the session reading. Some drivers report process utilisation only intermittently. An em dash means there was no measurement, not zero.
* **Storage:** read and write rates are changes in kernel storage byte counters, not logical application reads served from cache. Session totals include only readable processes; an em dash means none were readable. Rates use decimal units (MB/s); memory uses binary units (MiB/GiB).

The overview plots the last 60 seconds. Switch to **Processes** and click a column heading to sort. **Export CSV…** saves the most recent 300 session samples with timestamps, totals, and the selected graphics device. An ended profile stays open until you return to Sessions. RTP does **not** measure frame rate or frame times.

## Optional desktop launcher (current user)

The system PyGObject and cairo bindings described above are still required. From the checkout, run either script **as your own user**, without `sudo`:

```sh
tools/install-user.sh      # add RTP to the applications menu
tools/uninstall-user.sh    # remove just the launcher and desktop integration
```

The installer puts a checkout-specific launcher at `~/.local/bin/rtp`, and the desktop entry, icons and AppStream metainfo under `${XDG_DATA_HOME:-$HOME/.local/share}`. The installed entry uses the absolute launcher path, so it works even if the graphical session doesn't search `~/.local/bin`. Run the installer again if you move the checkout. Uninstalling leaves the checkout, exports and settings in place.

The follow preference is stored in `${XDG_CONFIG_HOME:-$HOME/.config}/rtp/settings.json`; profiling history stays in memory unless you export it.

## Tests and screenshots

```sh
python3 -m unittest discover -s tests -t .
dbus-run-session -- mutter --headless --wayland --no-x11 --virtual-monitor 1100x800 -- \
  python3 -m tests.ui.headless
dbus-run-session -- mutter --headless --wayland --no-x11 --virtual-monitor 1100x800 -- \
  python3 tools/screenshot.py --page profile --theme dark --seconds 25 --demo --output profile.png
```

The screenshot tool uses the real GTK renderer inside a private compositor and temporary config directory. Use `--page sessions --demo --empty` for the empty state or `--page profile --pid PID` for a process you own.