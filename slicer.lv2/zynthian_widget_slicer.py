#!/usr/bin/python3
# -*- coding: utf-8 -*-
# ******************************************************************************
# ZYNTHIAN PROJECT: Zynthian GUI
#
# Zynthian widget for the Slicer LV2 plugin
# (https://github.com/xjaner/zynthian-slicer)
#
# "Slicer Studio" layout: an overview strip of the whole sample on top
# (the region as a bright band with grab handles, the slice ticks, the
# viewport rectangle and the playhead), the zoomed detail band below it,
# where the slices are edited, and an info line. Touch first: drag the
# region edges to resize them, drag the region to slide it, drag anywhere
# else to pan the view, tap a slice to audition it.
#
# It is part of the plugin's LV2 bundle: its manifest.ttl declares it as a
# zyngui:widget UI, so Zynthian finds it through lilv, like any other UI.
#
# The plugin publishes everything the widget shows through LV2 monitors and
# two small files that its worker thread rewrites in the background:
#  - the live slice file /tmp/zynthian-slicer-<instance_id>.slices: the
#    current slices and region, after every change. The instance_id and
#    live_version monitors tell the widget which file to read and when.
#  - the peaks file /tmp/zynthian-slicer-<instance_id>.peaks: the waveform
#    as min/max pairs, written once per loaded sample.
# Touch edits go the other way through the plugin's own controllers
# (sample_start, sample_end, position): every knob-follows, snapshot and
# feedback loop applies to them unchanged. Nothing runs outside the host's
# refresh cycle, and canvas items are created once and only updated.
#
# ******************************************************************************
#
# This program is free software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License as
# published by the Free Software Foundation; either version 3 of
# the License, or any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# For a full copy of the GNU General Public License see the LICENSE.txt file.
#
# ******************************************************************************

import os
import sys
import tkinter
import logging
import struct
from array import array
from math import pow, modf
from os.path import basename
from collections import namedtuple

import numpy as np

from zyngine.zynthian_signal_manager import zynsigman
from zyngui import zynthian_gui_config
from zyngui import zynthian_widget_base
from zyngui import zynthian_widget_audio_file as audio_file
from zyngui.zynthian_widget_audio_file import WaveformCanvas, hexcolor_to_opengl

LIVE_DIR = os.environ.get("ZYNTHIAN_SLICER_LIVE_DIR") or "/tmp"
ACTIVE_PORTS = 6    # active_0 .. active_5
ACTIVE_BITS = 24    # Slices per active_N port
DEFAULT_BASE_NOTE = 36
PEAKS_MAGIC = 0x4B50535A     # "ZSPK", as the plugin writes it (little-endian)
PEAKS_HEADER = 16            # magic, version, channels, stride, count
OVERVIEW_FRACTION = 0.22      # Top strip share of the canvas height
EDGE_GRAB_PX = 28            # Touch distance that grabs a region edge
TAP_PX = 8                   # Movement that turns a press into a drag


# ------------------------------------------------------------------------------
# Helpers (no GUI, unit tested)
# ------------------------------------------------------------------------------

def live_path(instance_id):
    return os.path.join(LIVE_DIR, f"zynthian-slicer-{int(instance_id)}.slices")


def peaks_path(instance_id):
    return os.path.join(LIVE_DIR, f"zynthian-slicer-{int(instance_id)}.peaks")


def read_peaks(instance_id):
    """Read the peaks file the plugin published, or None if it isn't usable.

    Returns (channels, stride, count, floats): one min/max pair per stride
    source frames, interleaved pair, channel, min, max.
    """
    try:
        with open(peaks_path(instance_id), "rb") as fh:
            header = fh.read(PEAKS_HEADER)
            if len(header) < PEAKS_HEADER:
                return None
            magic, version, channels, stride, count = struct.unpack("<IHHII", header)
            if magic != PEAKS_MAGIC or version != 1:
                return None
            if not 1 <= channels <= 2 or stride < 1 or count < 1:
                return None
            data = array("f")
            data.fromfile(fh, count * channels * 2)   # EOFError if truncated
    except (OSError, EOFError):
        return None
    if sys.byteorder != "little":
        data.byteswap()
    return channels, stride, count, data


def parse_live(text):
    """Parse a slice file. Returns a dict, or None if it isn't valid."""
    info = {"sample": "", "frames": 0, "region_start": 0, "region_end": 0,
            "manual": False, "selected": 0, "base_note": DEFAULT_BASE_NOTE,
            "samplerate": 0, "export": "", "export_error": "", "slices": []}
    version = None
    for line in text.splitlines():
        if line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        try:
            if key == "version":
                version = int(value)
            elif key in ("sample", "export", "export_error"):
                info[key] = value
            elif key in ("frames", "selected", "base_note", "samplerate",
                         "region_start", "region_end"):
                info[key] = int(value)
            elif key == "manual":
                info["manual"] = value.strip() == "1"
            elif key == "slice":
                parts = value.split()
                info["slices"].append((int(parts[0]), int(parts[1]), parts[2] if len(parts) > 2 else "gate"))
        except (ValueError, IndexError):
            continue
    return info if version == 1 else None


def active_slices(monitors):
    """Return the set of playing slice indexes from the active_N monitors."""
    active = set()
    for port in range(ACTIVE_PORTS):
        bits = int(monitors.get(f"active_{port}", 0) or 0)
        for bit in range(ACTIVE_BITS):
            if bits >> bit & 1:
                active.add(port * ACTIVE_BITS + bit)
    return active


def slice_at(slices, frame):
    """Index of the slice containing a frame, or None."""
    for index, sl in enumerate(slices):
        if sl[0] <= frame < sl[1]:
            return index
    return None


def boundary_markers(slices, selected, active, to_x, capacity):
    """Slice boundary marker positions and kinds, most important first.

    Kinds: "selected" (both edges of the selected slice), "active" (start of a
    playing slice) and "normal". Markers on the same pixel are drawn once and
    the list is cut to the canvas capacity.
    Returns: (markers [(x, kind)], slice start x positions for the numbers)
    """
    starts = [to_x(sl[0]) for sl in slices]
    selected_x, active_x, normal_x = [], [], []
    for index, sl in enumerate(slices):
        x = starts[index]
        if index == selected:
            selected_x += [x, to_x(sl[1])]
        elif index in active:
            active_x.append(x)
        else:
            normal_x.append(x)
    if slices and selected != len(slices) - 1:
        # The last end is the only boundary that isn't another slice's start
        end_x = to_x(slices[-1][1])
        (active_x if len(slices) - 1 in active else normal_x).append(end_x)
    markers = []
    for kind, xs in (("selected", selected_x), ("active", active_x), ("normal", normal_x)):
        for x in xs:
            if not any(abs(x - mx) < 0.5 for mx, _ in markers):
                markers.append((x, kind))
    return markers[:max(0, capacity)], starts


def view_offset(frames, zoom, position):
    """First frame shown in the detail band: the window is centred on the
    position (per mille of the sample) when zoomed in."""
    if not frames or zoom <= 1:
        return 0
    view = max(1, frames // zoom)
    offset = position * frames // 1000 - view // 2
    return max(0, min(offset, frames - view))


def frame_at_x(x, width, frames, zoom, offset, overview):
    """The sample frame a touch x position lands on."""
    if not frames:
        return 0
    if overview:
        return int(x / width * frames)
    view = max(1, frames // max(1, zoom))
    return int(offset + x / width * view)


def region_edge(x, region_xs, edge_px=EDGE_GRAB_PX):
    """Index (0 start, 1 end) of the region edge within grab distance, or None."""
    for index, rx in enumerate(region_xs):
        if abs(x - rx) <= edge_px:
            return index
    return None


def overview_wave(peaks, width, y_offsets, scale):
    """The overview waveform as full-canvas pixel values, one min/max column
    per x pixel: the whole sample compressed, cheap to draw and stable.

    peaks: (channels, stride, count, floats) as read_peaks returns
    y_offsets: per-channel vertical centers, in canvas pixels
    scale: amplitude scale in pixels
    """
    channels, stride, count, data = peaks
    ydata = [0.0] * 2 * channels * width
    pos = 0
    for x in range(width):
        i1 = x * count // width
        i2 = max(i1 + 1, min(count, (x + 1) * count // width + 1))
        step = 2 * channels
        for chan in range(channels):
            first = (i1 * channels + chan) * 2
            last = ((i2 - 1) * channels + chan) * 2
            lo = min(data[first:last + 1:step])
            hi = max(data[first + 1:last + 2:step])
            ydata[pos] = y_offsets[chan] + lo * scale
            ydata[pos + 1] = y_offsets[chan] + hi * scale
            pos += 2
    return ydata


def format_time(frames, samplerate):
    """frames as m:ss.d (tenths), like Zynthian's audio file widgets."""
    if not samplerate:
        return "-"
    seconds = frames / samplerate
    return f"{int(seconds / 60)}:{f'{int(seconds % 60):02d}'}.{int(modf(seconds)[0] * 10)}"


# ------------------------------------------------------------------------------
# Canvas: the base waveform canvas plus the overview strip
# ------------------------------------------------------------------------------

# Single source of truth for the vertex buffer layout. All line-type ranges
# come first (they render as moderngl.LINES up to crop_start); quads and
# triangles follow (rendered from crop_start on). The base class methods use
# the wave, markers, digits and cursor fields by those names.
Layout = namedtuple("Layout", [
    "axis_start", "axis_count",              # Detail channel separators
    "wave_start", "wave_count",               # Detail waveform
    "markers_start", "markers_count",        # Slice boundaries + region edges
    "digits_start", "digits_count",          # Slice numbers
    "ov_axis_start", "ov_axis_count",        # Overview channel separators
    "ov_wave_start", "ov_wave_count",        # Overview waveform
    "ov_viewport_start", "ov_viewport_count",  # Detail viewport rectangle
    "crop_start",                            # Triangles start here
    "band_start", "band_count",              # Selected slice band
    "ov_region_start", "ov_region_count",    # Region fill, handles, dimming
    "cursor_start", "cursor_count",          # Playhead, detail band
    "ov_cursor_start", "ov_cursor_count",    # Playhead, overview strip
    "total",
])


def compute_layout(nchans, width):
    max_markers = max(1, width // 16)
    axis_count = nchans * 2
    wave_count = 2 * nchans * width
    markers_count = 2 * max_markers
    digits_count = max_markers * audio_file.MAX_DIGITS_PER_NUMBER * audio_file.SEGMENTS_PER_DIGIT * 2
    ov_viewport_count = 8
    axis_start = 0
    wave_start = axis_start + axis_count
    markers_start = wave_start + wave_count
    digits_start = markers_start + markers_count
    ov_axis_start = digits_start + digits_count
    ov_wave_start = ov_axis_start + axis_count
    ov_viewport_start = ov_wave_start + wave_count
    crop_start = ov_viewport_start + ov_viewport_count
    band_start = crop_start
    ov_region_start = band_start + 6
    cursor_start = ov_region_start + 24
    ov_cursor_start = cursor_start + 6
    total = ov_cursor_start + 6
    return Layout(axis_start, axis_count, wave_start, wave_count,
                  markers_start, markers_count, digits_start, digits_count,
                  ov_axis_start, axis_count, ov_wave_start, wave_count,
                  ov_viewport_start, ov_viewport_count,
                  crop_start, band_start, 6, ov_region_start, 24,
                  cursor_start, 6, ov_cursor_start, 6, total)


class SlicerCanvas(WaveformCanvas):
    """The base waveform canvas with a second, compressed view of the whole
    sample on top, a region band with grab handles in it, the viewport
    rectangle and a selected-slice band in the detail area."""

    def __init__(self, *args, **kwargs):
        self.overview_fraction = OVERVIEW_FRACTION
        # Band geometry, in canvas pixels (filled by init_channels)
        self.ov_y0 = self.ov_h = 0
        self.det_y0 = self.det_h = 0
        super().__init__(*args, **kwargs)

        # Colours of the new parts
        cfg = zynthian_gui_config
        self.ov_wave_color = hexcolor_to_opengl(cfg.color_variant(cfg.color_hl, -100))
        self.ov_axis_color = hexcolor_to_opengl(cfg.color_variant(cfg.color_tx, -80))
        self.band_color = hexcolor_to_opengl(cfg.color_variant(cfg.color_hl, -120))
        self.ov_dim_color = hexcolor_to_opengl(cfg.color_variant(cfg.color_bg, 25))
        self.region_fill_color = hexcolor_to_opengl(cfg.color_variant(cfg.color_warn, -140))
        self.region_edge_color = hexcolor_to_opengl(cfg.color_warn)
        self.viewport_color = hexcolor_to_opengl(cfg.color_variant(cfg.color_tx, -60))

    def compute_bands(self):
        """Vertical split of the canvas into the overview and detail bands."""
        self.ov_h = max(8, int(self.height * self.overview_fraction))
        self.ov_y0 = 0
        self.det_y0 = self.ov_h
        self.det_h = max(8, self.height - self.ov_h)

    def ndc_x(self, x_px):
        return 2 * x_px / self.width - 1.0

    def ndc_y(self, y_px):
        return 2 * y_px / self.height - 1.0

    def init_channels(self, nchans=None):
        if not self.ctx or not self.prog:
            return False
        if nchans is None:
            nchans = self.channels
        if nchans == 0:
            self.channels = 0
            self.n_vertex = 0
            self.layout = None
            self.vbo_data = None
            if self.vbo:
                self.vbo.release()
                self.vbo = None
            self.vao = None
            self.touched = True
            self.dirty_lo = None
            self.dirty_hi = None
            return True

        self.compute_bands()
        layout = compute_layout(nchans, self.width)
        if self.vbo_data is None or nchans != self.channels or layout.total != self.n_vertex:
            logging.debug(f"Resetting VBO & VAO => {nchans}, {self.width}")
            self.channels = nchans
            self.layout = layout
            self.n_vertex = layout.total
            self.vbo_data = np.zeros(self.n_vertex, dtype=[
                ('pos', 'f4', 3),
                ('col', 'f4', 3)
            ])

            # Channel separator lines: one per band, spanning the full width
            for start, band_h, band_y0 in ((layout.axis_start, self.det_h, self.det_y0),
                                          (layout.ov_axis_start, self.ov_h, self.ov_y0)):
                i0, i1 = start, start + nchans * 2
                yaxix = band_y0 - 1.0 + band_h / nchans
                for _ in range(nchans):
                    self.vbo_data['pos'][i0, 0] = -1.0
                    self.vbo_data['pos'][i0 + 1, 0] = 1.0
                    self.vbo_data['pos'][i0:i0 + 2, 1] = self.ndc_y(yaxix)
                    self.vbo_data['pos'][i0:i0 + 2, 2] = 0.5
                    yaxix += 2.0 * band_h / nchans
                    i0 += 2
                self.vbo_data['col'][start:start + nchans * 2] = self.ov_axis_color

            # Waveform X coordinates, both bands: min and max per column
            x_coords = np.linspace(-1.0, 1.0, self.width, dtype=np.float32)
            for start in (layout.wave_start, layout.ov_wave_start):
                i0, i1 = start, start + 2 * nchans * self.width
                self.vbo_data['pos'][i0:i1, 0] = np.repeat(x_coords, 2 * nchans)
                self.vbo_data['col'][i0:i1:2] = self.waveform_color1
                self.vbo_data['col'][i0 + 1:i1:2] = self.waveform_color2
            i0 = layout.ov_wave_start
            self.vbo_data['col'][i0:i0 + 2 * nchans * self.width] = self.ov_wave_color

            # Slice markers and the viewport rectangle
            i0 = layout.markers_start
            i1 = i0 + layout.markers_count
            self.vbo_data['col'][i0:i1] = self.bmarker_color
            i0 = layout.ov_viewport_start
            i1 = i0 + layout.ov_viewport_count
            self.vbo_data['pos'][i0:i1] = [2.0, 2.0, 0.0]
            self.vbo_data['col'][i0:i1] = self.viewport_color

            # Digits, parked off-screen until they are drawn
            i0 = layout.digits_start
            i1 = i0 + layout.digits_count
            self.vbo_data['pos'][i0:i1] = [2.0, 2.0, 0.0]
            self.vbo_data['col'][i0:i1] = self.bmarker_color

            # Selected slice band, region band, playheads
            self.vbo_data['col'][layout.band_start:layout.band_start + 6] = self.band_color
            self.vbo_data['col'][layout.ov_region_start:layout.ov_region_start + 6] = self.ov_dim_color
            self.vbo_data['col'][layout.ov_region_start + 6:layout.ov_region_start + 12] = self.ov_dim_color
            self.vbo_data['col'][layout.ov_region_start + 12:layout.ov_region_start + 18] = self.region_fill_color
            self.vbo_data['col'][layout.ov_region_start + 18:layout.ov_region_start + 24] = self.region_edge_color
            self.vbo_data['col'][layout.cursor_start:layout.cursor_start + 6] = self.playcur_color
            self.vbo_data['col'][layout.ov_cursor_start:layout.ov_cursor_start + 6] = self.playcur_color

            if self.vbo:
                self.vbo.release()
            self.vbo = self.ctx.buffer(self.vbo_data.tobytes(), dynamic=True)
            self.vao = self.ctx.vertex_array(
                self.prog,
                [(self.vbo, '3f 3f', 'in_position', 'in_color')],
            )
            self.dirty_lo = 0
            self.dirty_hi = 4
            self.touched = True
        return True

    # -- Detail band ----------------------------------------------------------

    def set_wave_data(self, ydata):
        """Detail waveform: ydata in canvas pixels (top of canvas = 0)."""
        try:
            i0 = self.layout.wave_start
            i1 = i0 + self.layout.wave_count
            self.vbo_data['pos'][i0:i1, 1] = (2 * np.array(ydata, dtype=np.float32) / self.height) - 1.0
            self.mark_dirty(i0, i1)
        except Exception as e:
            logging.error(f"Can't set wave data ... => {e}")

    def set_selected_band(self, x1, x2):
        """Shade the selected slice in the detail band."""
        try:
            i0 = self.layout.band_start
            x1 = self.ndc_x(x1)
            x2 = self.ndc_x(x2)
            y1 = self.ndc_y(self.det_y0)
            y2 = self.ndc_y(self.det_y0 + self.det_h)
            self.vbo_data['pos'][i0:i0 + 6, 0] = [x1, x1, x2, x1, x2, x2]
            self.vbo_data['pos'][i0:i0 + 6, 1] = [y1, y2, y1, y1, y2, y2]
            self.vbo_data['pos'][i0:i0 + 6, 2] = 0.4
            self.mark_dirty(i0, i0 + 6)
        except Exception as e:
            logging.error(f"Can't set selected band ... => {e}")

    def set_cursor_pos(self, xpos):
        """Playhead line in the detail band."""
        try:
            i0 = self.layout.cursor_start
            x = self.ndc_x(xpos)
            w = 2 / self.width
            x1, x2 = x - w, x + w
            y1 = self.ndc_y(self.det_y0)
            y2 = self.ndc_y(self.det_y0 + self.det_h)
            self.vbo_data['pos'][i0:i0 + 6, 0] = [x1, x1, x2, x2, x2, x1]
            self.vbo_data['pos'][i0:i0 + 6, 1] = [y1, y2, y1, y1, y2, y2]
            self.vbo_data['pos'][i0:i0 + 6, 2] = -0.8
            self.mark_dirty(i0, i0 + 6)
        except Exception as e:
            logging.error(f"Can't set cursor position ... => {e}")

    def set_marker_numbers(self, xdata, num1):
        """Slice numbers, drawn below the detail band like the base canvas.

        Reimplemented because the base parks the whole digits range up to
        crop_start, which here contains the overview ranges.
        """
        try:
            layout = self.layout
            i0 = layout.digits_start
            i1 = i0 + layout.digits_count
            slot_size = audio_file.MAX_DIGITS_PER_NUMBER * audio_file.SEGMENTS_PER_DIGIT * 2
            # Park everything off-screen first so stale digits don't linger
            self.vbo_data['pos'][i0:i1] = [2.0, 2.0, 0.0]
            px_to_ndc_x = 2.0 / self.width
            px_to_ndc_y = 2.0 / self.height
            digit_h = audio_file.DIGIT_HEIGHT_PX * px_to_ndc_y
            digit_w = audio_file.DIGIT_WIDTH_PX * px_to_ndc_x
            digit_gap = audio_file.DIGIT_GAP_PX * px_to_ndc_x
            label_area = (audio_file.DIGIT_BOTTOM_MARGIN_PX + audio_file.DIGIT_HEIGHT_PX
                          + audio_file.DIGIT_LINE_GAP_PX)
            y_bottom = self.ndc_y(self.det_y0 + self.det_h - label_area)
            max_markers = (i1 - i0) // slot_size
            last_right_px = None
            for n, xpix in enumerate(xdata[:max_markers]):
                digits = str(num1 + n)[:audio_file.MAX_DIGITS_PER_NUMBER]
                label_w_px = len(digits) * audio_file.DIGIT_WIDTH_PX + (len(digits) - 1) * audio_file.DIGIT_GAP_PX
                left_px = xpix - label_w_px / 2
                right_px = xpix + label_w_px / 2
                if last_right_px is not None and left_px < last_right_px + audio_file.MIN_LABEL_GAP_PX:
                    continue
                last_right_px = right_px
                total_w = len(digits) * digit_w + (len(digits) - 1) * digit_gap
                x_left = self.ndc_x(xpix) - total_w / 2
                v = i0 + n * slot_size
                for di, ch in enumerate(digits):
                    dx = x_left + di * (digit_w + digit_gap)
                    for stroke in audio_file.DIGIT_STROKES.get(ch, []):
                        for (px0, py0), (px1, py1) in zip(stroke, stroke[1:]):
                            self.vbo_data['pos'][v] = [dx + px0 * digit_w, y_bottom + py0 * digit_h, -0.9]
                            v += 1
                            self.vbo_data['pos'][v] = [dx + px1 * digit_w, y_bottom + py1 * digit_h, -0.9]
                            v += 1
            self.mark_dirty(i0, i1)
        except Exception as e:
            logging.error(f"Can't set marker numbers ... => {e}")

    # -- Overview strip -------------------------------------------------------

    def set_overview_wave(self, ydata):
        """Overview waveform: ydata in canvas pixels, like set_wave_data."""
        try:
            i0 = self.layout.ov_wave_start
            i1 = i0 + self.layout.ov_wave_count
            self.vbo_data['pos'][i0:i1, 1] = (2 * np.array(ydata, dtype=np.float32) / self.height) - 1.0
            self.mark_dirty(i0, i1)
        except Exception as e:
            logging.error(f"Can't set overview wave data ... => {e}")

    def set_overview_region(self, x1, x2):
        """The region as a band in the overview strip: dimmed outside, filled
        inside, a triangular grab handle on each edge."""
        try:
            i0 = self.layout.ov_region_start
            y1 = self.ndc_y(self.ov_y0)
            y2 = self.ndc_y(self.ov_y0 + self.ov_h)
            ym = self.ndc_y(self.ov_y0 + self.ov_h / 2)
            xa = self.ndc_x(x1)
            xb = self.ndc_x(x2)
            # Dimming outside the region (2 quads), region fill (1 quad)
            self.vbo_data['pos'][i0:i0 + 6, 0] = [-1.0, -1.0, xa, xa, xa, -1.0]
            self.vbo_data['pos'][i0 + 6:i0 + 12, 0] = [1.0, 1.0, xb, xb, xb, 1.0]
            self.vbo_data['pos'][i0 + 12:i0 + 18, 0] = [xa, xa, xb, xa, xb, xb]
            for a, b in ((i0, i0 + 6), (i0 + 6, i0 + 12), (i0 + 12, i0 + 18)):
                self.vbo_data['pos'][a:b, 1] = [y1, y2, y1, y1, y2, y2]
            # Handles pointing inwards, centered vertically
            hw = 10 * 2 / self.width
            hh = (y2 - y1) / 3
            self.vbo_data['pos'][i0 + 18:i0 + 21] = [[xa, ym - hh, -0.75], [xa, ym + hh, -0.75], [xa + hw, ym, -0.75]]
            self.vbo_data['pos'][i0 + 21:i0 + 24] = [[xb, ym - hh, -0.75], [xb, ym + hh, -0.75], [xb - hw, ym, -0.75]]
            self.mark_dirty(i0, i0 + 24)
        except Exception as e:
            logging.error(f"Can't set overview region ... => {e}")

    def set_overview_viewport(self, x1, x2):
        """The detail band's window as a rectangle in the overview strip."""
        try:
            i0 = self.layout.ov_viewport_start
            y1 = self.ndc_y(self.ov_y0)
            y2 = self.ndc_y(self.ov_y0 + self.ov_h)
            xa = self.ndc_x(x1)
            xb = self.ndc_x(x2)
            self.vbo_data['pos'][i0:i0 + 8, 0] = [xa, xb, xa, xb, xa, xa, xb, xb]
            self.vbo_data['pos'][i0:i0 + 8, 1] = [y1, y1, y2, y2, y1, y2, y1, y2]
            self.vbo_data['pos'][i0:i0 + 8, 2] = -0.4
            self.mark_dirty(i0, i0 + 8)
        except Exception as e:
            logging.error(f"Can't set viewport ... => {e}")

    def set_overview_cursor(self, xpos):
        """Playhead line in the overview strip."""
        try:
            i0 = self.layout.ov_cursor_start
            x = self.ndc_x(xpos)
            w = 2 / self.width
            x1, x2 = x - w, x + w
            y1 = self.ndc_y(self.ov_y0)
            y2 = self.ndc_y(self.ov_y0 + self.ov_h)
            self.vbo_data['pos'][i0:i0 + 6, 0] = [x1, x1, x2, x2, x2, x1]
            self.vbo_data['pos'][i0:i0 + 6, 1] = [y1, y2, y1, y1, y2, y2]
            self.vbo_data['pos'][i0:i0 + 6, 2] = -0.6
            self.mark_dirty(i0, i0 + 6)
        except Exception as e:
            logging.error(f"Can't set overview cursor ... => {e}")


# ------------------------------------------------------------------------------
# Widget
# ------------------------------------------------------------------------------

class zynthian_widget_slicer(zynthian_widget_base.zynthian_widget_base):

    def __init__(self, parent):
        super().__init__(parent)
        self.fpath = None           # Sample path the view is showing
        self.fname = ""
        self.channels = 0
        self.frames = 0
        self.samplerate = None
        self.refreshing = False
        self.live = None            # Parsed live slice file
        self.live_key = None        # (instance_id, live_version) of self.live
        self.instance_id = 0        # Plugin instance the live file belongs to
        self.peaks = None           # (channels, stride, count, floats), or None
        self.peaks_sample = None    # Sample path the peaks were read for
        self.overview = None        # Overview waveform ydata (canvas pixels)
        self.export_count = None
        self.signature = None       # What the markers were last drawn for
        self.auditioning = False
        self.drag = None             # Active touch: ("edge", i) | ("region", delta) |
                                    # ("position",) | ("press", x, y)
        self.zoom = 1
        self.offset = 0
        self.vzoom = 1.0
        self.refresh_waveform = False
        self.refresh_overview = False
        self.update_markers = False
        self.first_update = True

        cfg = zynthian_gui_config
        self.active_marker_color = hexcolor_to_opengl(cfg.color_on)
        self.region_marker_color = hexcolor_to_opengl(cfg.color_warn)
        self.bmarker_color1 = hexcolor_to_opengl(cfg.color_tx)
        self.bmarker_color2 = hexcolor_to_opengl(cfg.color_variant(cfg.color_tx, -80))

        self.rowconfigure(0, weight=1)     # Canvas expands
        self.rowconfigure(1, weight=0)     # Info line stays at the bottom
        self.columnconfigure(0, weight=1)

        self.widget_canvas = SlicerCanvas(self, bd=0, highlightthickness=0,
                                          relief='flat', bg=cfg.color_bg)
        self.widget_canvas.bind('<ButtonPress-1>', self.on_canvas_press)
        self.widget_canvas.bind('<B1-Motion>', self.on_canvas_drag)
        self.widget_canvas.bind('<ButtonRelease-1>', self.on_canvas_release)
        self.widget_canvas.bind('<Button-4>', self.on_wheel)
        self.widget_canvas.bind('<Button-5>', self.on_wheel)
        self.widget_canvas.grid(row=0, column=0, sticky='news')

        self.font_info = tkinter.font.Font(font=("DejaVu Sans Mono", int(0.85 * cfg.font_size)))
        self.info_text_var = tkinter.StringVar()
        self.info_text_var.set("No sample")
        self.info_text = tkinter.Label(self, textvar=self.info_text_var,
                                       bg=cfg.color_panel_bg, fg=cfg.color_tx,
                                       font=self.font_info, anchor=tkinter.E,
                                       padx=5, pady=2)
        self.info_text.grid(row=1, column=0, sticky='news')

    def set_processor(self, processor):
        zynthian_widget_base.zynthian_widget_base.set_processor(self, processor)
        self.zctrl = self.processor.controllers_dict.get("sample") if self.processor else None
        self.live = None
        self.live_key = None
        self.export_count = None
        self.signature = None
        self.drag = None
        self.auditioning = False

    # -------------------------------------------------------------------------
    # Plugin state
    # -------------------------------------------------------------------------

    def _ctrl(self, symbol, default=0):
        try:
            value = self.processor.controllers_dict[symbol].value
            return default if value is None else value
        except (KeyError, AttributeError):
            return default

    def _set_ctrl(self, symbol, value):
        try:
            self.processor.controllers_dict[symbol].set_value(value)
        except Exception as e:
            logging.warning(f"Can't set {symbol}: {e}")

    def _update_live(self):
        """Re-read the live slice file when the plugin rewrote it."""
        monitors = self.monitors or {}
        instance_id = int(monitors.get("instance_id", 0) or 0)
        if not instance_id:
            return
        self.instance_id = instance_id
        key = (instance_id, monitors.get("live_version"))
        if key != self.live_key:
            try:
                with open(live_path(instance_id), encoding="utf-8") as fh:
                    live = parse_live(fh.read())
                if live is not None:
                    self.live = live
                    self.live_key = key
            except OSError:
                pass
        export_count = monitors.get("export_count")
        if export_count is not None and export_count != self.export_count:
            if self.export_count is not None and self.live_key == key and self.live:
                self._show_export_result()
            self.export_count = export_count

    def _show_export_result(self):
        if self.live["export_error"]:
            message = f"SFZ export failed: {self.live['export_error']}"
        else:
            message = f"SFZ exported: {basename(self.live['export'])}"
        zynsigman.send_queued(zynsigman.S_GUI, zynsigman.SS_GUI_SHOW_MESSAGE, message=message)

    def load_peaks(self):
        """Read the peaks the plugin published for the loaded sample.

        Called from the refresh cycle: the plugin's worker did the heavy work
        on the audio, so this only reads a small file, and only for the
        sample the plugin actually loaded.
        """
        live = self.live
        self.peaks = None
        self.overview = None
        self.channels = 0
        self.frames = 0
        self.samplerate = None
        if live and live["sample"] == self.fpath and live["frames"] and self.instance_id:
            peaks = read_peaks(self.instance_id)
            if peaks:
                self.peaks = peaks
                self.peaks_sample = live["sample"]
                self.channels = peaks[0]
                self.frames = live["frames"]
                self.samplerate = live["samplerate"] or None
                self.offset = 0
                self.refresh_waveform = True
                self.refresh_overview = True
                return True
        self.info_text_var.set("Loading...")
        return False

    def _slices(self):
        live = self.live
        if live and live["sample"] == self.fpath:
            return live["slices"]
        return []

    def _selected(self):
        return self.live["selected"] if self.live else 0

    def _region(self):
        """The region as frames, or None when unknown or the whole sample."""
        live = self.live
        if live and live["sample"] == self.fpath and live["region_end"]:
            return (live["region_start"], live["region_end"])
        if self.frames:
            return (0, self.frames)
        return None

    # -------------------------------------------------------------------------
    # Touch
    # -------------------------------------------------------------------------

    def _frame_at(self, x, overview):
        return frame_at_x(x, self.width, self.frames, self.zoom, self.offset, overview)

    def _region_xs(self, overview):
        """The region edges as x pixels, in one of the bands."""
        region = self._region()
        if not region or not self.frames:
            return None
        if overview:
            w = self.width / self.frames
            return (region[0] * w, region[1] * w)
        f = self.width / self.frames * self.zoom
        return (f * (region[0] - self.offset), f * (region[1] - self.offset))

    def on_canvas_press(self, event):
        if not self.peaks or not self.frames:
            return
        overview = event.y <= self.widget_canvas.ov_h
        region_xs = self._region_xs(overview)
        if region_xs:
            edge = region_edge(event.x, region_xs)
            if edge is not None:
                self.drag = ("edge", edge)
                return
        if overview:
            if region_xs and region_xs[0] <= event.x <= region_xs[1]:
                # Drag the region, keeping the grab point under the finger
                self.drag = ("region", self._frame_at(event.x, True) - self._region()[0])
                return
            self.drag = ("position",)
            self._set_ctrl("position", min(1000, max(0, self._frame_at(event.x, True) * 1000 // self.frames)))
            return
        # Detail band: audition right away; a drag cancels it and pans
        self.drag = ("press", event.x, event.y)
        slices = self._slices()
        frame = self._frame_at(event.x, False)
        index = slice_at(slices, frame)
        if index is None:
            return
        try:
            self.processor.controllers_dict["slice"].set_value(index)
            self.processor.controllers_dict["audition"].set_value(index + 1)
            self.auditioning = True
        except Exception as e:
            logging.warning(f"Can't audition slice: {e}")

    def on_canvas_drag(self, event):
        if not self.drag or not self.peaks or not self.frames:
            return
        kind = self.drag[0]
        if kind == "press":
            x0, y0 = self.drag[1], self.drag[2]
            if abs(event.x - x0) <= TAP_PX and abs(event.y - y0) <= TAP_PX:
                return  # Still a tap
            # It became a drag: stop the audition and pan the view instead
            if self.auditioning:
                self.auditioning = False
                try:
                    self.processor.controllers_dict["audition"].set_value(0)
                except Exception as e:
                    logging.warning(f"Can't release audition: {e}")
            self.drag = ("position",)
            kind = "position"
        if kind == "edge":
            frame = self._frame_at(event.x, event.y <= self.widget_canvas.ov_h)
            pm = min(1000, max(0, frame * 1000 // self.frames))
            self._set_ctrl("sample_start" if self.drag[1] == 0 else "sample_end", pm)
        elif kind == "region":
            region = self._region()
            if not region:
                return
            length = region[1] - region[0]
            start = self._frame_at(event.x, True) - self.drag[1]
            start = min(max(0, start), self.frames - length)
            self._set_ctrl("sample_start", start * 1000 // self.frames)
            self._set_ctrl("sample_end", (start + length) * 1000 // self.frames)
        elif kind == "position":
            frame = self._frame_at(event.x, event.y <= self.widget_canvas.ov_h)
            self._set_ctrl("position", min(1000, max(0, frame * 1000 // self.frames)))

    def on_canvas_release(self, event):
        if self.drag and self.drag[0] == "press" and self.auditioning:
            # It stayed a tap: release the auditioned slice
            self.auditioning = False
            try:
                self.processor.controllers_dict["audition"].set_value(0)
            except Exception as e:
                logging.warning(f"Can't release audition: {e}")
        self.drag = None

    def on_wheel(self, event):
        """Mouse wheel: zoom in and out (the position keeps the view centred)."""
        try:
            if event.num == 5 or event.delta == -120:
                self.processor.controllers_dict['zoom'].nudge(-1)
            elif event.num == 4 or event.delta == 120:
                self.processor.controllers_dict['zoom'].nudge(1)
        except Exception:
            pass

    # -------------------------------------------------------------------------
    # Drawing
    # -------------------------------------------------------------------------

    def on_size(self, event):
        if event.width == self.width and event.height == self.height:
            return
        super().on_size(event)
        self.refresh_overview = True
        self.refresh_waveform = True

    def refresh_gui(self):
        if not self.widget_canvas.prog or not self.zctrl:
            return
        if self.refreshing:
            return
        self.refreshing = True
        try:
            self._refresh()
        except Exception as e:
            logging.exception(f"Slicer widget refresh failed: {e}")
        finally:
            self.refreshing = False

    def _clear_view(self):
        self.peaks = None
        self.peaks_sample = None
        self.overview = None
        self.channels = 0
        self.frames = 0
        self.samplerate = None
        self.signature = None
        self.drag = None
        self.widget_canvas.init_channels(0)
        self.widget_canvas.clear()

    def _refresh(self):
        fpath = self.zctrl.value
        if not fpath or fpath == "_":
            if self.fpath:
                self.fpath = ""
                self.fname = ""
                self._clear_view()
            self.info_text_var.set("No sample")
            return
        if fpath != self.fpath:
            # The plugin loads it in its worker: wait for the live file to
            # name the new sample (its peaks file is written just before).
            self.fpath = fpath
            self.fname = basename(fpath)
            self.signature = None
            self.live = None
            self.live_key = None
            self._clear_view()
            self.info_text_var.set("Loading...")
            return

        self._update_live()
        if self.live and self.live["sample"] != self.peaks_sample:
            self.load_peaks()
            if not self.peaks:
                return  # The plugin is still loading the sample
        if not self.widget_canvas.init_channels(self.channels):
            return

        slices = self._slices()
        selected = self._selected()
        monitors = self.monitors or {}
        canvas = self.widget_canvas

        zoom = max(1, int(self._ctrl("zoom", 1)))
        offset = view_offset(self.frames, zoom, int(self._ctrl("position", 500)))
        vzoom = pow(1.26, float(self._ctrl("gain", 0.0)))
        if zoom != self.zoom or offset != self.offset or vzoom != self.vzoom:
            self.zoom = zoom
            self.offset = offset
            self.vzoom = vzoom
            self.refresh_waveform = True

        # Detail waveform
        if self.refresh_waveform:
            length = self.frames // self.zoom
            self.offset = max(0, min(self.offset, self.frames - length))
            if not self.draw_waveform(self.offset, length, self.vzoom):
                return
            self.refresh_waveform = False
            self.update_markers = True

        # Overview waveform (the whole sample, once per peaks load or resize)
        if self.refresh_overview:
            y0 = canvas.ov_h // self.channels if self.channels else canvas.ov_h
            y_offsets = [canvas.ov_y0 + y0 * (i + 0.5) for i in range(self.channels)]
            self.overview = overview_wave(self.peaks, self.width, y_offsets, y0 // 2)
            canvas.set_overview_wave(self.overview)
            self.refresh_overview = False

        if not self.frames:
            return
        f = self.width / self.frames * self.zoom

        def to_x(frame):
            return f * (frame - self.offset)

        active = active_slices(monitors)
        playhead = monitors.get("playhead", -1.0)
        playhead_frame = int(playhead * self.frames) if playhead is not None and playhead >= 0 else None
        playing = slice_at(slices, playhead_frame) if playhead_frame is not None else None
        region = self._region()

        # Markers, selected band and region edges (detail band)
        signature = (tuple(slices), selected, tuple(sorted(active)), playing,
                     self.zoom, self.offset, self.width, region)
        if signature != self.signature:
            self.signature = signature
            self.update_markers = True

        if self.update_markers:
            if slices and selected < len(slices):
                canvas.set_selected_band(to_x(slices[selected][0]), to_x(slices[selected][1]))
            else:
                canvas.set_selected_band(0, 0)
            capacity = canvas.layout.markers_count // 2 if canvas.layout else 0
            markers, starts = boundary_markers(slices, selected, active, to_x, capacity)
            # Region edges that don't line up with the outer slice boundaries
            # are drawn as tall warning-colour lines, in front of everything
            if region and slices:
                edges = []
                if region[0] != slices[0][0]:
                    edges.append((to_x(region[0]), "region"))
                if region[1] != slices[-1][1]:
                    edges.append((to_x(region[1]), "region"))
                if edges:
                    markers = (edges + markers)[:max(0, capacity)]
            colors = {"selected": self.bmarker_color1, "active": self.active_marker_color,
                      "normal": self.bmarker_color2, "region": self.region_marker_color}
            canvas.set_beat_markers([x for x, _ in markers], [colors[kind] for _, kind in markers])
            base_note = self.live["base_note"] if self.live else DEFAULT_BASE_NOTE
            canvas.set_marker_numbers(starts, base_note)

        # Overview: region band, viewport and playhead, cheap every tick
        if region:
            w = self.width / self.frames
            canvas.set_overview_region(region[0] * w, region[1] * w)
            length = max(1, self.frames // self.zoom)
            canvas.set_overview_viewport(self.offset / self.frames * self.width,
                                         (self.offset + length) / self.frames * self.width)
        if playhead_frame is not None:
            x = playhead_frame / self.frames * self.width
            canvas.set_overview_cursor(x)
            canvas.set_cursor_pos(to_x(playhead_frame))
        else:
            canvas.set_overview_cursor(-100)
            canvas.set_cursor_pos(-100)

        # Info line: name, region, selection, zoom
        rate = self.samplerate or 0
        info = self.fname
        if region:
            info += f" | {format_time(region[0], rate)}-{format_time(region[1], rate)}"
            if self.samplerate:
                info += f" / {format_time(self.frames, rate)}"
        if slices:
            mode = slices[selected][2] if selected < len(slices) else ""
            info += f" | {selected + 1}/{len(slices)} {mode}"
        info += f" | x{self.zoom}"
        n = (self.width // max(1, self.font_info.measure("x"))) - 2
        if len(info) > n > 3:
            info = info[:n - 3] + "..."
        self.info_text_var.set(info)

        canvas.update()
        self.update_markers = False
        if self.first_update:
            self.refresh_waveform = True
            self.refresh_overview = True
            self.first_update = False

    def draw_waveform(self, start, length, vzoom=1.0):
        """Draw a window of the detail band from the plugin's peaks."""
        if not self.peaks:
            self.info_text_var.set("No data!")
            return False
        channels, stride, count, data = self.peaks
        length = min(self.frames, length)
        canvas = self.widget_canvas

        y0 = canvas.det_h // channels if channels else canvas.det_h
        y_offsets = [canvas.det_y0 + y0 * (i + 0.5) for i in range(channels)]
        y0 = int(vzoom * y0 / 2)

        frames_per_pixel = max(1, length // self.width)
        start = min(start, self.frames - length)
        # Align the start to whole pixels, like the base widget, to avoid flicker
        start = (start // frames_per_pixel) * frames_per_pixel

        step = 2 * channels  # Distance between the mins of consecutive pairs
        ydata = [0.0] * (2 * channels * self.width)
        pos = 0
        for x in range(self.width):
            frame1 = start + x * frames_per_pixel
            frame2 = min(self.frames, frame1 + frames_per_pixel)
            i1 = frame1 // stride
            i2 = max(i1 + 1, min(count, (frame2 + stride - 1) // stride))
            for chan in range(channels):
                first = (i1 * channels + chan) * 2
                last = ((i2 - 1) * channels + chan) * 2
                lo = min(data[first:last + 1:step])
                hi = max(data[first + 1:last + 2:step])
                ymin = y_offsets[chan] + lo * y0
                ymax = y_offsets[chan] + hi * y0
                if hi == 0:
                    ydata[pos] = ymax
                    ydata[pos + 1] = ymin
                else:
                    ydata[pos] = ymin
                    ydata[pos + 1] = ymax
                pos += 2

        canvas.set_wave_data(ydata)
        return True

# ******************************************************************************
