project(
  'rtp',
  version: '0.1.0',
  license: 'MIT',
  meson_version: '>= 0.62.0',
)

py = import('python').find_installation(get_option('python'))
gnome = import('gnome')

# rtp/__init__.py is the single source of truth for the version.
# Fail early if the meson project version drifts away from it.
package_version = run_command(
  py, '-c',
  '''
import re, sys
with open(sys.argv[1], encoding="utf-8") as f:
    print(re.search(r'^__version__ = "([^"]+)"', f.read(), re.M).group(1))
''',
  files('rtp/__init__.py'),
  check: true,
).stdout().strip()
if package_version != meson.project_version()
  error('meson version (@0@) differs from rtp.__version__ (@1@)'.format(
    meson.project_version(), package_version))
endif

prefix = get_option('prefix')
bindir = prefix / get_option('bindir')
datadir = prefix / get_option('datadir')
pkgdatadir = datadir / meson.project_name()

# The application lives in <pkgdatadir>/rtp, outside any versioned
# site-packages directory, so one noarch package serves every Python release.
install_subdir(
  'rtp',
  install_dir: pkgdatadir,
  exclude_directories: [
    '__pycache__',
    'core/__pycache__',
    'ui/__pycache__',
  ],
)

launcher_conf = configuration_data()
launcher_conf.set('PYTHON', py.full_path())
launcher_conf.set('pkgdatadir', pkgdatadir)
configure_file(
  input: 'bin/rtp.in',
  output: 'rtp',
  configuration: launcher_conf,
  install: true,
  install_dir: bindir,
  install_mode: 'rwxr-xr-x',
)

subdir('data')

# Refresh the icon cache and the desktop database after a manual
# `meson install`. Packages skip this (DESTDIR is set and the distribution's
# triggers do the job), so the tools are not required at build time.
gnome.post_install(
  gtk_update_icon_cache: find_program(
    'gtk4-update-icon-cache', 'gtk-update-icon-cache', required: false,
  ).found(),
  update_desktop_database: find_program(
    'update-desktop-database', required: false,
  ).found(),
)
