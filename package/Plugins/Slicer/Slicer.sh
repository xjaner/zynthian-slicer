#!/bin/bash
# Package script of Slicer: the complete LV2 bundle (plugin, Zynthian widget
# and help page) built by the repository's CI, downloaded from its releases
# into zynthian-plugins/lv2. Nothing is compiled on the device. It uses the
# zynthian-packages library, so it needs the catalog at
# $ZYNTHIAN_DIR/zynthian-packages.

source "$ZYNTHIAN_DIR/zynthian-packages/zynpackage_lib.sh"

PACKAGE_TYPE="lv2_plugin"
GITHUB="xjaner/zynthian-slicer"
VERSION="v0.1.0"        # release tag, or "" for the latest build
SYMBOL="slicer"         # bundle slicer.lv2, assets slicer-lv2-<arch>.tar.gz
PLUGIN_URI="https://github.com/xjaner/zynthian-slicer"

zynpackage_main "$@"
