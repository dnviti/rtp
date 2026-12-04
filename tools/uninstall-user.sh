#!/usr/bin/env bash
# Leave preferences, exported samples and the checkout untouched.
set -euo pipefail
data=${XDG_DATA_HOME:-"$HOME/.local/share"}
id=com.commandware.Rtp
rm -f -- "$HOME/.local/bin/rtp" "$data/applications/$id.desktop" \
    "$data/icons/hicolor/scalable/apps/$id.svg" "$data/icons/hicolor/symbolic/apps/$id-symbolic.svg" \
    "$data/metainfo/$id.metainfo.xml"
