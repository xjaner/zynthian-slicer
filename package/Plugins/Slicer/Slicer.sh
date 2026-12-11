#!/bin/bash
# Package script of Slicer: the complete LV2 bundle (plugin, Zynthian widget
# and help page) built by the repository's CI, downloaded from its releases
# into zynthian-plugins/lv2. Nothing is compiled on the device. It uses the
# zynthian-packages library, so it needs the catalog at
# $ZYNTHIAN_DIR/zynthian-packages.
#
# PACKAGE_TYPE lv2_plugin installs slicer-lv2-<arch>.tar.gz from the release
# VERSION (from the rolling "latest" build when empty) and enables the plugin
# in the engines DB. SYMBOL is the bundle name: slicer.lv2.

source "$ZYNTHIAN_DIR/zynthian-packages/zynpackage_lib.sh"

PACKAGE_TYPE="lv2_plugin"
GITHUB="xjaner/zynthian-slicer"
VERSION="v0.1.0"
SYMBOL="slicer"
PLUGIN_URI="https://github.com/xjaner/zynthian-slicer"

zynpackage_main "$@"
