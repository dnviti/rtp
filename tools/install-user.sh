#!/usr/bin/env bash
# Install only the launcher and desktop integration. Run without sudo.
set -euo pipefail
repo=$(cd -- "$(dirname -- "$0")/.." && pwd -P)
data=${XDG_DATA_HOME:-"$HOME/.local/share"}
launcher=$HOME/.local/bin/rtp
id=com.commandware.Rtp
mkdir -p -- "${launcher%/*}" "$data/applications"
printf '#!/usr/bin/env bash\ncd -- %q || exit 1\nexec python3 -m rtp "$@"\n' "$repo" > "$launcher"
chmod 755 "$launcher"
# Use an absolute Exec path: the graphical session need not inherit shell PATH.
python3 - "$repo/data/$id.desktop" "$data/applications/$id.desktop" "$launcher" <<'PY'
from pathlib import Path
import sys

source, target, program = sys.argv[1:]
# Desktop Entry Exec quoting, followed by key-file escaping.
quoted = ''.join('\\' + c if c in '\\"`$' else c for c in program).replace('%', '%%')
command = 'Exec="' + quoted.replace('\\', '\\\\') + '"'
Path(target).write_text(Path(source).read_text().replace('Exec=rtp\n', command + '\n'))
PY
install -Dm644 -- "$repo/data/$id.svg" "$data/icons/hicolor/scalable/apps/$id.svg"
install -Dm644 -- "$repo/data/$id-symbolic.svg" "$data/icons/hicolor/symbolic/apps/$id-symbolic.svg"
install -Dm644 -- "$repo/data/$id.metainfo.xml" "$data/metainfo/$id.metainfo.xml"
