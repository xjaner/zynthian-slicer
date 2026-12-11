#!/bin/bash
# Check a packaged Slicer bundle: untar it into a fresh LV2 path whose name
# has a space (paths like that must work too), and let lilv discover the
# plugin from the TTLs. The binary itself is exercised by the test host in
# "make test"; this checks the package lilv sees on a device.
#
#   tests/check_bundle.sh dist/slicer-lv2-<arch>.tar.gz
#
# Needs lilv-utils (lv2ls, lv2info).

set -euo pipefail

tarball="${1:?usage: check_bundle.sh TARBALL}"
uri="https://github.com/xjaner/zynthian-slicer"

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mkdir "$work/lv2 path"
tar -xzf "$tarball" -C "$work/lv2 path"

bundle="$work/lv2 path/slicer.lv2"
for file in manifest.ttl slicer.ttl zynthian_widget_slicer.py zynthian_widget_slicer.html slicer.so; do
    test -s "$bundle/$file" || { echo "The bundle is missing $file" >&2; exit 1; }
done

found="$(LV2_PATH="$work/lv2 path" lv2ls)"
if [ "$found" != "$uri" ]; then
    echo "lilv didn't find exactly the Slicer plugin in the bundle:" >&2
    echo "$found" >&2
    exit 1
fi
LV2_PATH="$work/lv2 path" lv2info "$uri" >"$work/info.txt"
grep -q "zyngui#widget" "$work/info.txt" \
    || { echo "lilv doesn't see the plugin's zyngui:widget UI:" >&2; cat "$work/info.txt" >&2; exit 1; }
grep -q "zynthian_widget_slicer.py" "$work/info.txt" \
    || { echo "lilv doesn't see the widget module:" >&2; cat "$work/info.txt" >&2; exit 1; }
echo "Bundle OK: lilv discovers $uri with its zyngui:widget UI"
