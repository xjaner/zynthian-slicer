#!/bin/bash
# Test the Slicer package entry on a zynthian, before it is in the catalog.
#
# On the zynthian, as root, from a clone of this repository:
#   git clone --depth 1 https://github.com/xjaner/zynthian-slicer /tmp/zynthian-slicer
#   bash /tmp/zynthian-slicer/tests/device_install_test.sh
#
# This automates the zynthian-packages README's test recipe:
#   1. Refresh the device catalog (it must know the lv2_plugin type).
#   2. Copy package/Plugins/Slicer into the catalog as a temporary entry,
#      pointed at the rolling "latest" build. Pass --pin vX.Y.Z to test a
#      tagged release instead (once it exists).
#   3. Run the package script: install, installed, uninstall, installed.
#   4. Reinstall and print what to try by hand in the UI.
#
# Afterwards, remove the temporary entry (so the catalog's git pull stays
# clean once the real one is merged):
#   bash /tmp/zynthian-slicer/tests/device_install_test.sh --clean

set -u

SLICER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CATALOG="${ZYNTHIAN_DIR:-/zynthian}/zynthian-packages"
ENTRY="$CATALOG/Plugins/Slicer"
failed=0

banner() { echo; echo "=== $* ==="; }
fail() { echo "PROBLEM: $*"; failed=1; }

if [ "${1:-}" = "--clean" ]; then
    rm -rf "$ENTRY"
    echo "Removed the test entry $ENTRY"
    exit 0
fi
PIN="${1:-}"

[ "$(id -u)" = 0 ] || { echo "Run as root on the zynthian (ssh root@…)." >&2; exit 1; }
[ -f /zynthian/config/zynthian_envars.sh ] && source /zynthian/config/zynthian_envars.sh

banner "Device"
echo "arch: $(uname -m)"
UI_DIR="${ZYNTHIAN_UI_DIR:-/zynthian/zynthian-ui}"
if grep -q "get_plugin_zyngui_widget" "$UI_DIR/zyngine/zynthian_lv2.py" 2>/dev/null; then
    echo "zyngui:widget support: yes (the widget will load)"
else
    echo "zyngui:widget support: NO"
    echo "  The widget needs Tomita-era zynthian-ui. The plugin installs and"
    echo "  plays, but the control screen shows the plain knob pages."
fi
echo "zynthian-ui: $(git -C "$UI_DIR" describe --tags --always 2>/dev/null || echo unknown)"

banner "Refresh the catalog"
if ! git -C "$CATALOG" pull --ff-only 2>&1; then
    echo "catalog pull failed; continuing with what is there"
fi
if ! grep -q "lv2_plugin_install" "$CATALOG/zynpackage_lib.sh" 2>/dev/null; then
    fail "the device catalog has no lv2_plugin type: update the system (webconf > Software) first"
    exit "$failed"
fi

banner "Test entry in the catalog (temporary)"
rm -rf "$ENTRY"
mkdir -p "$CATALOG/Plugins"
cp -r "$SLICER_DIR/package/Plugins/Slicer" "$ENTRY"
if [ -n "$PIN" ]; then
    sed -i "s/^VERSION=\"v[^\"]*\"\$/VERSION=\"$PIN\"/" "$ENTRY/Slicer.sh"
else
    sed -i 's/^VERSION="v[^"]*"$/VERSION=""/' "$ENTRY/Slicer.sh"
fi
echo "$ENTRY:"
grep -E '^(PACKAGE_TYPE|GITHUB|VERSION|SYMBOL|PLUGIN_URI)=' "$ENTRY/Slicer.sh"

banner "install"
bash "$ENTRY/Slicer.sh" install

banner "installed"
out="$(bash "$ENTRY/Slicer.sh" installed)"
echo "$out"
[ "$out" = "installed" ] || fail "installed says: $out"

banner "Bundle and engines DB"
ls -l "${ZYNTHIAN_PLUGINS_DIR:-/zynthian/zynthian-plugins}/lv2/slicer.lv2"
CONFIG="${ZYNTHIAN_CONFIG_DIR:-/zynthian/zynthian-my-data/config}/engine_config.json"
python3 - "$CONFIG" <<'EOF' || failed=1
import json, sys
try:
    info = json.load(open(sys.argv[1])).get("JV/Slicer")
    if not info:
        print("PROBLEM: JV/Slicer is not in the engines DB")
        sys.exit(1)
    print("engines DB:", {k: info.get(k) for k in ("NAME", "CAT", "ENABLED", "URL")})
except OSError as e:
    print("PROBLEM: reading the engines DB failed:", e)
    sys.exit(1)
EOF

banner "uninstall"
bash "$ENTRY/Slicer.sh" uninstall
out="$(bash "$ENTRY/Slicer.sh" installed)"
echo "$out"
[ "$out" = "not installed" ] || fail "uninstall left the bundle behind"

banner "reinstall for the UI test"
bash "$ENTRY/Slicer.sh" install
out="$(bash "$ENTRY/Slicer.sh" installed)"
echo "$out"
[ "$out" = "installed" ] || fail "reinstall failed"

banner "Summary"
if [ "$failed" = 0 ]; then
    echo "Package script OK. Try it by hand now:"
    echo "  1. systemctl restart zynthian"
    echo "  2. Add a MIDI chain, pick Slicer (MIDI Synth > Synth)"
    echo "  3. Load a sample, check the waveform, slice markers and playhead;"
    echo "     play some slices, tap one, save and restore a snapshot"
    echo "  4. With the widget on screen, capture the Art screenshot (ask for the command)"
    echo "Then clean the test entry: bash $(basename "$0") --clean"
else
    echo "There were problems: see the PROBLEM lines above."
fi
exit "$failed"
