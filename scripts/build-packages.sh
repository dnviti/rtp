#!/usr/bin/env bash
# Build the release artifacts of Real Time Profiler into dist/ using throw-away
# podman containers.
#
#   scripts/build-packages.sh [--only rpm|deb]... [--test-install]
#
# Artifacts:
#   real-time-profiler-<ver>.tar.gz                source tarball
#   real-time-profiler-<ver>-1.fc<N>.noarch.rpm    Fedora           (rpm)
#   real-time-profiler_<ver>-1_all.deb             Debian / Ubuntu  (deb)
#   SHA256SUMS
#
# --test-install installs every selected package in a fresh container of its
# distribution (plus Ubuntu for the deb) with its hard dependencies only, imports
# the installed modules, then runs `rtp --demo` under a headless mutter.
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
DIST=$ROOT/dist
NAME=real-time-profiler
VERSION=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$ROOT/rtp/__init__.py")
[[ -n $VERSION ]] || { echo "cannot read __version__ from rtp/__init__.py" >&2; exit 1; }
TARBALL=$NAME-$VERSION.tar.gz
TOPDIR=$NAME-$VERSION

IMAGE_FEDORA=${IMAGE_FEDORA:-docker.io/library/fedora:45}
IMAGE_DEBIAN=${IMAGE_DEBIAN:-docker.io/library/debian:13-slim}
IMAGE_UBUNTU=${IMAGE_UBUNTU:-docker.io/library/ubuntu:24.04}

ALL_TARGETS=(rpm deb)
TARGETS=()
TEST_INSTALL=0

usage() {
  sed -n '2,/^set -euo/p' "${BASH_SOURCE[0]}" | sed '$d; s/^# \{0,1\}//'
}

log() { printf '\n==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

while (($#)); do
  case $1 in
    --only)
      [[ $# -ge 2 ]] || die "--only needs a value"
      for t in ${2//,/ }; do
        [[ " ${ALL_TARGETS[*]} " == *" $t "* ]] || die "unknown target '$t' (rpm|deb)"
        TARGETS+=("$t")
      done
      shift 2 ;;
    --test-install) TEST_INSTALL=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; die "unknown option '$1'" ;;
  esac
done
((${#TARGETS[@]})) || TARGETS=("${ALL_TARGETS[@]}")

command -v podman >/dev/null || die "podman is required"

STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$DIST"

# run_container IMAGE OUTDIR SCRIPT: run SCRIPT with bash in a fresh container.
# The source tarball is mounted read-only at /in, OUTDIR is writable at /out.
# Inside the container root maps to the invoking user, so files written to /out
# belong to the host user.
run_container() {
  local image=$1 outdir=$2 script=$3
  mkdir -p "$outdir"
  podman run --rm --security-opt label=disable \
    -e VERSION="$VERSION" -e TARBALL="$TARBALL" -e TOPDIR="$TOPDIR" -e NAME="$NAME" \
    -v "$DIST/$TARBALL:/in/$TARBALL:ro" \
    -v "$outdir:/out" \
    "$image" bash -euo pipefail -c "$script"
}

# --- source tarball ---------------------------------------------------------
# Snapshot of the working tree (no git history needed). Group/other write bits
# are dropped so packaged file modes do not depend on the developer's umask.
build_source() {
  log "source tarball $TARBALL"
  rm -f "$DIST/$TARBALL"
  tar -C "$ROOT" \
    --exclude-vcs --anchored \
    --exclude='./dist' --exclude='./build' --exclude='./build-*' \
    --no-anchored --exclude='__pycache__' --exclude='*.pyc' --exclude='*.egg-info' \
    --exclude='.*_cache' \
    --sort=name --owner=0 --group=0 --numeric-owner --mode='go-w' \
    --transform "s|^\.|$TOPDIR|" \
    -czf "$DIST/$TARBALL" .
}

# --- rpm (Fedora) -----------------------------------------------------------
build_rpm() {
  log "rpm for Fedora ($IMAGE_FEDORA)"
  rm -f "$DIST/$NAME"-*.noarch.rpm
  run_container "$IMAGE_FEDORA" "$STAGE/rpm" '
    dnf -y install rpm-build "dnf-command(builddep)"
    tar -xzf /in/$TARBALL -C /tmp $TOPDIR/packaging/rpm/$NAME.spec
    spec=/tmp/$TOPDIR/packaging/rpm/$NAME.spec
    dnf -y builddep "$spec"
    mkdir -p /tmp/rpmbuild/SOURCES
    cp /in/$TARBALL /tmp/rpmbuild/SOURCES/
    rpmbuild -bb --define "_topdir /tmp/rpmbuild" "$spec"
    cp /tmp/rpmbuild/RPMS/noarch/*.rpm /out/
  '
  mv "$STAGE"/rpm/*.rpm "$DIST/"
}

# --- deb (Debian, Ubuntu) ---------------------------------------------------
build_deb() {
  log "deb ($IMAGE_DEBIAN)"
  rm -f "$DIST/$NAME"_*_all.deb
  run_container "$IMAGE_DEBIAN" "$STAGE/deb" '
    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    # dpkg-buildpackage verifies the Build-Depends of debian/control itself.
    apt-get install -y --no-install-recommends \
      build-essential debhelper dh-python fakeroot meson python3 desktop-file-utils appstream
    mkdir /tmp/build
    # 3.0 (quilt) wants the upstream tarball as <source>_<version>.orig.tar.gz
    cp /in/$TARBALL /tmp/build/${NAME}_${VERSION}.orig.tar.gz
    tar -xzf /in/$TARBALL -C /tmp/build
    cd /tmp/build/$TOPDIR
    cp -r packaging/debian debian
    dpkg-buildpackage -us -uc -b
    cp /tmp/build/${NAME}_*_all.deb /out/
  '
  mv "$STAGE"/deb/*.deb "$DIST/"
}

# --- install tests ----------------------------------------------------------
# Import every installed module with nothing but the package's dependencies.
# shellcheck disable=SC2016
IMPORT_CHECK='
import importlib, pkgutil, platform, sys
sys.path.insert(0, "/usr/share/rtp")
import rtp
assert rtp.__file__.startswith("/usr/share/rtp/"), rtp.__file__
names = [m.name for m in pkgutil.walk_packages(rtp.__path__, "rtp.")]
for name in names:
    importlib.import_module(name)
assert "rtp.ui.app" in names, names
import gi
gi.require_foreign("cairo")
from gi.repository import Adw, Gtk
print("imported %d modules; Python %s, GTK %d.%d.%d, libadwaita %d.%d.%d" % (
    len(names), platform.python_version(),
    Gtk.get_major_version(), Gtk.get_minor_version(), Gtk.get_micro_version(),
    Adw.get_major_version(), Adw.get_minor_version(), Adw.get_micro_version()))
'

# Start the installed app in a private compositor: it must still be running when
# timeout stops it (status 124), without having printed a traceback.
# shellcheck disable=SC2016
GUI_CHECK='
export XDG_RUNTIME_DIR=$(mktemp -d) XDG_CONFIG_HOME=$(mktemp -d) PYTHONDONTWRITEBYTECODE=1
dbus-run-session -- mutter --headless --wayland --no-x11 --virtual-monitor 1100x800 -- \
  bash -c "status=0; timeout 10 rtp --demo >/tmp/rtp.log 2>&1 || status=\$?; echo \$status >/tmp/rtp.status" \
  >/tmp/mutter.log 2>&1 || true
cat /tmp/rtp.log
if [[ $(cat /tmp/rtp.status 2>/dev/null) != 124 ]] || grep -q Traceback /tmp/rtp.log; then
  echo "rtp --demo failed (status: $(cat /tmp/rtp.status 2>/dev/null || echo none))" >&2
  cat /tmp/mutter.log >&2
  exit 1
fi
echo "rtp --demo ran for 10 s under headless mutter"
'

# test_install LABEL IMAGE INSTALL_COMMAND TOOLS_COMMAND: install the package
# from /pkgs in a fresh container and check it. The compositor is installed only
# after the imports pass, so it cannot hide a missing dependency.
test_install() {
  local label=$1 image=$2 install=$3 tools=$4
  log "install test: $label ($image)"
  podman run --rm --security-opt label=disable \
    -e VERSION="$VERSION" -e IMPORT_CHECK="$IMPORT_CHECK" -e GUI_CHECK="$GUI_CHECK" \
    -v "$DIST:/pkgs:ro" \
    "$image" bash -euo pipefail -c "
      $install
      out=\$(rtp --version)
      echo \"rtp --version: \$out\"
      [[ \$out == \"rtp \$VERSION\" ]]
      python3 -B -c \"\$IMPORT_CHECK\"
      $tools
      bash -euo pipefail -c \"\$GUI_CHECK\"
    "
  echo "install test passed: $label"
}

install_test_target() {
  case $1 in
    rpm)
      test_install fedora "$IMAGE_FEDORA" \
        "dnf -y --setopt=install_weak_deps=False install /pkgs/$NAME-$VERSION-1.fc*.noarch.rpm" \
        "dnf -y install mutter dbus-daemon" ;;
    deb)
      local install="export DEBIAN_FRONTEND=noninteractive
        apt-get update
        apt-get install -y --no-install-recommends /pkgs/${NAME}_${VERSION}-1_all.deb"
      local tools="apt-get install -y mutter dbus"
      test_install debian "$IMAGE_DEBIAN" "$install" "$tools"
      test_install ubuntu-24.04 "$IMAGE_UBUNTU" "$install" "$tools" ;;
  esac
}

# --- main -------------------------------------------------------------------
build_source

for target in "${TARGETS[@]}"; do
  case $target in
    rpm) build_rpm ;;
    deb) build_deb ;;
  esac
done

log "SHA256SUMS"
(cd "$DIST" && find . -maxdepth 1 -type f -name "$NAME*" -printf '%P\n' | sort | xargs sha256sum >SHA256SUMS)
cat "$DIST/SHA256SUMS"

if ((TEST_INSTALL)); then
  for target in "${TARGETS[@]}"; do
    install_test_target "$target"
  done
  log "all install tests passed"
fi

log "artifacts in $DIST"
ls -l "$DIST"
