Name:           real-time-profiler
Version:        0.1.0
Release:        1%{?dist}
Summary:        GNOME resource profiler for games and processes

License:        MIT
URL:            https://github.com/dnviti/rtp
Source0:        %{url}/releases/download/v%{version}/%{name}-%{version}.tar.gz

BuildArch:      noarch

BuildRequires:  meson >= 0.62
BuildRequires:  python3
BuildRequires:  desktop-file-utils
BuildRequires:  appstream

Requires:       python3 >= 3.12
# python3-gobject (unlike python3-gobject-base) includes the GI cairo bindings
Requires:       python3-gobject
Requires:       python3-cairo
Requires:       gtk4 >= 4.14
Requires:       libadwaita >= 1.5
# cairo-1.0.typelib, needed by the Gtk typelib; gtk4 does not require it itself
Requires:       gobject-introspection

%description
Real Time Profiler watches the CPU, memory, graphics and storage activity of a
running game or process, without an overlay, injection or a special launch
command. It discovers Steam sessions, can wait for a chosen executable or attach
to a process, and exports recent session samples as CSV.

%prep
%autosetup

%build
# Pin the interpreter: PATH lookups can resolve to /usr/sbin/python3 on merged-usr systems
%meson -Dpython=%{_bindir}/python3
%meson_build

%install
%meson_install

%check
# Runs desktop-file-validate and appstreamcli validate --no-net
%meson_test

%files
%license LICENSE
%doc README.md
%{_bindir}/rtp
%{_datadir}/rtp/
%{_datadir}/applications/com.commandware.Rtp.desktop
%{_datadir}/metainfo/com.commandware.Rtp.metainfo.xml
%{_datadir}/icons/hicolor/scalable/apps/com.commandware.Rtp.svg
%{_datadir}/icons/hicolor/symbolic/apps/com.commandware.Rtp-symbolic.svg

%changelog
* Wed Dec 30 2026 Daniele Viti <dnviti@gmail.com> - 0.1.0-1
- Initial release
