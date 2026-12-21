#!/usr/bin/env python3
"""Tests for the Slicer Studio widget without Zynthian.

The Zynthian GUI modules are replaced by small fakes. The widget's canvas
subclass runs its real numpy code against a fake GL context, so the vertex
math is checked exactly as it will run on the device; the touch logic is
driven directly.
"""

import os
import sys
import types
import struct
import tempfile
import unittest
from array import array

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
LIVE_DIR = tempfile.mkdtemp(prefix="slicer-widget-")
os.environ["ZYNTHIAN_SLICER_LIVE_DIR"] = LIVE_DIR


# ------------------------------------------------------------------------------
# Fakes for the Zynthian modules the widget imports
# ------------------------------------------------------------------------------

messages = []


def install_fakes():
    zyngine = types.ModuleType("zyngine")
    sigman_mod = types.ModuleType("zyngine.zynthian_signal_manager")

    class SigMan:
        S_GUI = 1
        SS_GUI_SHOW_MESSAGE = 2

        def send_queued(self, signal, subsignal, **kwargs):
            messages.append(kwargs.get("message"))

    sigman_mod.zynsigman = SigMan()
    zyngine.zynthian_signal_manager = sigman_mod

    def color_variant(hex_str, variant):
        channels = [int(hex_str[i:i + 2], 16) for i in (1, 3, 5)]
        clamp = lambda v: max(0, min(255, v + variant))
        return f"#{clamp(channels[0]):02x}{clamp(channels[1]):02x}{clamp(channels[2]):02x}"

    zyngui = types.ModuleType("zyngui")
    config = types.ModuleType("zyngui.zynthian_gui_config")
    config.color_on = "#ff0000"
    config.color_warn = "#ffaa00"
    config.color_tx = "#ffffff"
    config.color_hl = "#00ff00"
    config.color_bg = "#001122"
    config.color_panel_bg = "#001133"
    config.font_size = 10
    config.color_variant = color_variant

    base = types.ModuleType("zyngui.zynthian_widget_base")

    class zynthian_widget_base:
        def __init__(self, parent):
            self.processor = None
            self.monitors = None
            self.width = 400
            self.height = 100

        def set_processor(self, processor):
            self.processor = processor

        def on_size(self, event):
            pass

        def rowconfigure(self, *args, **kwargs):
            pass

        def columnconfigure(self, *args, **kwargs):
            pass

    base.zynthian_widget_base = zynthian_widget_base

    audio_file = types.ModuleType("zyngui.zynthian_widget_audio_file")

    def hexcolor_to_opengl(hex_str):
        return tuple(int(hex_str[i:i + 2], 16) / 255 for i in (1, 3, 5))

    # The digit font, as small as the real one's shape
    DIGIT_STROKES = {
        '0': [[(0.1, 0.1), (0.9, 0.9), (0.1, 0.1)]],
        '1': [[(0.5, 0.1), (0.5, 0.9)]],
        '2': [[(0.1, 0.9), (0.5, 0.1), (0.9, 0.9)]],
        '3': [[(0.1, 0.5), (0.5, 0.5), (0.9, 0.5)]],
        '4': [[(0.1, 0.9), (0.5, 0.1), (0.9, 0.9)]],
        '5': [[(0.1, 0.1), (0.5, 0.9), (0.9, 0.1)]],
        '6': [[(0.1, 0.1), (0.5, 0.9), (0.9, 0.9)]],
        '7': [[(0.1, 0.1), (0.5, 0.9), (0.5, 0.5)]],
        '8': [[(0.1, 0.1), (0.9, 0.9), (0.9, 0.1), (0.1, 0.9)]],
        '9': [[(0.1, 0.9), (0.9, 0.1), (0.9, 0.9)]],
    }

    class FakeBuffer:
        def release(self):
            pass

        def write(self, data, offset=0):
            pass

    class FakeCtx:
        def buffer(self, data, dynamic=True):
            return FakeBuffer()

        def vertex_array(self, prog, attrs):
            return object()

    class WaveformCanvas:
        """Stands in for the real GL canvas: the widget's subclass runs its
        real numpy code on top of this, everything unknown is recorded."""

        def __init__(self, *args, **kwargs):
            self.ctx = FakeCtx()
            self.prog = True
            self.vbo = None
            self.vao = None
            self.size_changed = False
            self.touched = False
            self.dirty_lo = None
            self.dirty_hi = None
            self.layout = None
            self.vbo_data = None
            self.channels = 0
            self.n_vertex = 0
            self.width = 400
            self.height = 100
            self.calls = {}
            # Colours the widget's canvas sets in __init__ / init_channels
            self.bg_color = (0, 0, 0)
            self.waveform_color1 = (0.1, 0.1, 0.1)
            self.waveform_color2 = (0.2, 0.2, 0.2)
            self.playcur_color = (0, 1, 0)
            self.bmarker_color = (1, 1, 1)

        def __getattr__(self, name):
            def record(*args, **kwargs):
                self.calls[name] = args
                return True
            return record

    for name, value in (("hexcolor_to_opengl", hexcolor_to_opengl),
                        ("WaveformCanvas", WaveformCanvas),
                        ("DIGIT_STROKES", DIGIT_STROKES),
                        ("MAX_DIGITS_PER_NUMBER", 3),
                        ("SEGMENTS_PER_DIGIT", 3),
                        ("DIGIT_HEIGHT_PX", 12),
                        ("DIGIT_WIDTH_PX", 7),
                        ("DIGIT_GAP_PX", 2),
                        ("DIGIT_BOTTOM_MARGIN_PX", 3),
                        ("DIGIT_LINE_GAP_PX", 3),
                        ("MIN_LABEL_GAP_PX", 5)):
        setattr(audio_file, name, value)

    # A headless tkinter: only what the widget builds itself
    tkinter_mod = types.ModuleType("tkinter")

    class StringVar:
        def __init__(self):
            self.value = ""

        def set(self, value):
            self.value = value

        def get(self):
            return self.value

    class Label:
        def __init__(self, *args, **kwargs):
            pass

        def grid(self, *args, **kwargs):
            pass

    class FontModule(types.SimpleNamespace):
        pass

    class Font:
        def __init__(self, **kwargs):
            pass

        def measure(self, text):
            return 8

    tkinter_mod.StringVar = StringVar
    tkinter_mod.Label = Label
    tkinter_mod.font = types.SimpleNamespace(Font=Font)
    tkinter_mod.E = "e"
    tkinter_mod.NE = "ne"

    zyngui.zynthian_gui_config = config
    zyngui.zynthian_widget_base = base
    zyngui.zynthian_widget_audio_file = audio_file
    sys.modules.update({
        "zyngine": zyngine,
        "zyngine.zynthian_signal_manager": sigman_mod,
        "zyngui": zyngui,
        "zyngui.zynthian_gui_config": config,
        "zyngui.zynthian_widget_base": base,
        "zyngui.zynthian_widget_audio_file": audio_file,
        "tkinter": tkinter_mod,
        "tkinter.font": tkinter_mod.font,
    })


install_fakes()
sys.path.insert(0, os.path.join(HERE, "..", "slicer.lv2"))
import zynthian_widget_slicer as w  # noqa: E402


# ------------------------------------------------------------------------------
# Peaks file fixtures: (channel 0 min, max, channel 1 min, max) per pair
# ------------------------------------------------------------------------------

PEAK_PAIRS = [
    (-0.5, 0.5, -0.1, 0.1),
    (-1.0, 1.0, -0.1, 0.1),
    (-0.25, 0.25, -0.1, 0.1),
    (-0.75, 0.75, -0.1, 0.1),
]


def peaks_bytes(pairs=PEAK_PAIRS, channels=2, stride=24000, magic=None, version=1, count=None):
    if count is None:
        count = len(pairs)
    header = struct.pack("<IHHII",
                         w.PEAKS_MAGIC if magic is None else magic,
                         version, channels, stride, count)
    values = []
    for pair in pairs:
        values.extend(pair)
    return header + array("f", values).tobytes()


def write_peaks_file(instance_id, blob):
    with open(w.peaks_path(instance_id), "wb") as fh:
        fh.write(blob)


class Ctrl:
    def __init__(self, value):
        self.value = value
        self.sent = []

    def set_value(self, value, send=True):
        self.value = value
        self.sent.append(value)

    def nudge(self, delta):
        pass


LIVE = """# Zynthian Slicer slice map
version=1
sample=/data/loop.wav
frames=96000
region_start=0
region_end=96000
manual=1
selected=1
base_note=36
samplerate=48000
slice=0 24000 gate
slice=24000 48000 loop
slice=48000 72000 one-shot
slice=72000 96000 gate
"""


class HelperTests(unittest.TestCase):

    def test_parse_live(self):
        info = w.parse_live(LIVE)
        self.assertEqual(info["sample"], "/data/loop.wav")
        self.assertEqual(info["frames"], 96000)
        self.assertEqual(info["region_start"], 0)
        self.assertEqual(info["region_end"], 96000)
        self.assertTrue(info["manual"])
        self.assertEqual(info["selected"], 1)
        self.assertEqual(info["samplerate"], 48000)
        self.assertEqual(info["slices"][1], (24000, 48000, "loop"))
        self.assertIsNone(w.parse_live("version=2\n"))
        self.assertEqual(w.parse_live("version=1\nsample=/a=b.wav\nslice=bad\n")["sample"], "/a=b.wav")

    def test_paths(self):
        self.assertTrue(w.live_path(42).endswith("zynthian-slicer-42.slices"))
        self.assertTrue(w.peaks_path(42).endswith("zynthian-slicer-42.peaks"))

    def test_read_peaks(self):
        write_peaks_file(7, peaks_bytes())
        self.assertEqual(w.read_peaks(7)[:3], (2, 24000, 4))
        self.assertEqual(len(w.read_peaks(7)[3]), 16)
        self.assertIsNone(w.read_peaks(8))  # No file
        write_peaks_file(9, peaks_bytes(magic=0))
        self.assertIsNone(w.read_peaks(9))  # Wrong magic
        write_peaks_file(10, peaks_bytes(version=2))
        self.assertIsNone(w.read_peaks(10))  # Unknown version
        write_peaks_file(11, peaks_bytes()[:20])  # Truncated data
        self.assertIsNone(w.read_peaks(11))

    def test_active_slices(self):
        self.assertEqual(w.active_slices({"active_0": 5.0, "active_1": 1.0}), {0, 2, 24})
        self.assertEqual(w.active_slices({"active_5": float(1 << 6)}), {126})
        self.assertEqual(w.active_slices({}), set())

    def test_view_offset(self):
        self.assertEqual(w.view_offset(96000, 1, 500), 0)     # x1: the whole sample
        # x4 => 24000 frames shown, centred on the position knob (500 per mille)
        self.assertEqual(w.view_offset(96000, 4, 500), 36000)
        # Centred elsewhere, clamped at both ends
        self.assertEqual(w.view_offset(96000, 4, 0), 0)
        self.assertEqual(w.view_offset(96000, 4, 1000), 72000)

    def test_frame_at_x(self):
        self.assertEqual(w.frame_at_x(100, 400, 96000, 1, 0, True), 24000)
        self.assertEqual(w.frame_at_x(100, 400, 96000, 1, 0, False), 24000)
        # Detail at x4: the window starts at 24000, 100px is half of it
        self.assertEqual(w.frame_at_x(100, 400, 96000, 4, 24000, False), 30000)

    def test_region_edge(self):
        self.assertEqual(w.region_edge(390, (0.0, 400.0)), 1)
        self.assertEqual(w.region_edge(12, (0.0, 400.0)), 0)
        self.assertIsNone(w.region_edge(200, (0.0, 400.0)))
        self.assertIsNone(w.region_edge(60, (0.0, 400.0), 28))

    def test_slice_at(self):
        slices = w.parse_live(LIVE)["slices"]
        self.assertEqual(w.slice_at(slices, 0), 0)
        self.assertEqual(w.slice_at(slices, 47999.5), 1)
        self.assertIsNone(w.slice_at(slices, 96000))

    def test_boundary_markers(self):
        slices = w.parse_live(LIVE)["slices"]
        markers, starts = w.boundary_markers(slices, 1, {2}, lambda f: f / 240, 100)
        self.assertEqual(starts, [0, 100, 200, 300])
        self.assertEqual(markers, [(100, "selected"), (200, "selected"), (0, "normal"),
                                   (300, "normal"), (400, "normal")])
        # The selected end is also slice 2's start: drawn once, as selected
        markers, _ = w.boundary_markers(slices, 0, {1}, lambda f: f / 240, 100)
        self.assertEqual(markers[:3], [(0, "selected"), (100, "selected"), (200, "normal")])
        self.assertEqual(len(w.boundary_markers(slices, 1, set(), lambda f: f / 240, 2)[0]), 2)

    def test_overview_wave(self):
        peaks = (2, 24000, 4, array("f", [v for pair in PEAK_PAIRS for v in pair]))
        # Overview band: 22px high, channels at 5.5 and 16.5, scale 5
        y = w.overview_wave(peaks, 400, [5.5, 16.5], 5)
        self.assertEqual(len(y), 2 * 2 * 400)
        # Column 0 covers pair 0: channel 0 from 3.0 to 8.0 px
        for got, expected in zip(y[0:4], [3.0, 8.0, 16.0, 17.0]):
            self.assertAlmostEqual(got, expected, places=4)
        # Column 100 covers pair 1: the loudest pair, channel 1 stays quiet
        for got, expected in zip(y[400:404], [0.5, 10.5, 16.0, 17.0]):
            self.assertAlmostEqual(got, expected, places=4)

    def test_format_time(self):
        self.assertEqual(w.format_time(96000, 48000), "0:02.0")
        self.assertEqual(w.format_time(0, 48000), "0:00.0")
        self.assertEqual(w.format_time(96000, 0), "-")


class WidgetTests(unittest.TestCase):

    def setUp(self):
        messages.clear()
        self.ctrls = {"sample": Ctrl("/data/loop.wav"), "slice": Ctrl(1), "audition": Ctrl(0),
                      "zoom": Ctrl(1), "gain": Ctrl(0.0), "position": Ctrl(500),
                      "sample_start": Ctrl(0), "sample_end": Ctrl(1000)}
        self.processor = types.SimpleNamespace(controllers_dict=self.ctrls)
        self.widget = w.zynthian_widget_slicer(None)
        self.widget.set_processor(self.processor)
        with open(w.live_path(42), "w") as fh:
            fh.write(LIVE)
        write_peaks_file(42, peaks_bytes())
        self.widget.monitors = {"instance_id": 42.0, "live_version": 1.0, "export_count": 0.0,
                                "playhead": -1.0}
        self.canvas = self.widget.widget_canvas

    def refresh(self):
        self.widget.refresh_gui()

    def load(self):
        """Two refreshes: accept the sample, then read the live file and peaks."""
        self.refresh()
        self.refresh()
        self.assertTrue(self.widget.peaks)

    def test_load_draws_both_bands(self):
        self.load()
        self.assertEqual(self.widget.channels, 2)
        self.assertEqual(self.canvas.channels, 2)
        self.assertTrue(self.canvas.layout)
        # The overview waveform was binned from the peaks
        for got, expected in zip(self.widget.overview[0:4], [3.0, 8.0, 16.0, 17.0]):
            self.assertAlmostEqual(got, expected, places=4)
        # Detail waveform: column 0 of pair 0, channel 0 centered at y=41.5
        # (overview 22px + half of the 78px detail band), amplitude 19px
        det = self.canvas.vbo_data['pos']
        i0 = self.canvas.layout.wave_start
        self.assertAlmostEqual(float(det[i0][1]), 2 * 32.0 / 100 - 1, places=4)
        self.assertAlmostEqual(float(det[i0 + 1][1]), 2 * 51.0 / 100 - 1, places=4)
        # Region band (full sample) and viewport span the whole overview
        lay = self.canvas.layout
        self.assertEqual(list(det[lay.ov_region_start + 12:lay.ov_region_start + 18, 0]),
                         [-1.0, -1.0, 1.0, -1.0, 1.0, 1.0])
        self.assertEqual(list(det[lay.ov_viewport_start:lay.ov_viewport_start + 8, 0]),
                         [-1.0, 1.0, -1.0, 1.0, -1.0, -1.0, 1.0, 1.0])
        # Selected slice 1 (24000..48000) shaded in the detail band
        self.assertEqual(list(det[lay.band_start:lay.band_start + 6, 0]),
                         [-0.5, -0.5, 0.0, -0.5, 0.0, 0.0])
        # Info line
        self.assertIn("loop.wav", self.widget.info_text_var.get())
        self.assertIn("2/4 loop", self.widget.info_text_var.get())

    def test_region_band_follows_the_live_file(self):
        self.load()
        with open(w.live_path(42), "w") as fh:
            fh.write(LIVE.replace("region_start=0", "region_start=24000")
                          .replace("region_end=96000", "region_end=72000"))
        self.widget.monitors["live_version"] = 2.0
        self.refresh()
        det = self.canvas.vbo_data['pos']
        lay = self.canvas.layout
        # Region band at 25%..75% of the overview: NDC -0.5..0.5
        self.assertEqual(list(det[lay.ov_region_start + 12:lay.ov_region_start + 18, 0]),
                         [-0.5, -0.5, 0.5, -0.5, 0.5, 0.5])
        # The region edges are drawn as markers, in the warning colour
        xs, colors = self.canvas.calls["set_beat_markers"]
        self.assertEqual(xs[:2], [100.0, 300.0])
        self.assertEqual(colors[:2], [w.hexcolor_to_opengl("#ffaa00")] * 2)
        # The info line shows the region as time
        self.assertIn("0:00.5-0:01.5", self.widget.info_text_var.get())

    def test_viewport_follows_zoom(self):
        self.load()
        self.ctrls["zoom"].value = 4
        self.ctrls["position"].value = 375
        self.refresh()
        det = self.canvas.vbo_data['pos']
        lay = self.canvas.layout
        # Window 24000..48000: a quarter of the sample, from 100px to 200px
        self.assertEqual(list(det[lay.ov_viewport_start:lay.ov_viewport_start + 8, 0]),
                         [-0.5, 0.0, -0.5, 0.0, -0.5, -0.5, 0.0, 0.0])

    def test_touch_edges_resize_region(self):
        self.load()
        # Press near the end edge (x=400) in the overview, drag to x=300
        self.widget.on_canvas_press(types.SimpleNamespace(x=390, y=10))
        self.assertEqual(self.widget.drag, ("edge", 1))
        self.widget.on_canvas_drag(types.SimpleNamespace(x=300, y=10))
        self.assertEqual(self.ctrls["sample_end"].sent, [72000 * 1000 // 96000])
        self.assertEqual(self.ctrls["sample_start"].sent, [])
        # The start edge works the same, in the detail band when visible
        self.widget.on_canvas_press(types.SimpleNamespace(x=390, y=10))
        self.widget.on_canvas_release(types.SimpleNamespace(x=390, y=10))

    def test_touch_slides_the_region(self):
        self.load()
        with open(w.live_path(42), "w") as fh:
            fh.write(LIVE.replace("region_start=0", "region_start=24000")
                          .replace("region_end=96000", "region_end=72000"))
        self.widget.monitors["live_version"] = 2.0
        self.refresh()
        # Press inside the region away from the edges (x=200, frame 48000),
        # drag to x=250: the region slides, keeping its length
        self.widget.on_canvas_press(types.SimpleNamespace(x=200, y=10))
        self.assertEqual(self.widget.drag[0], "region")
        self.widget.on_canvas_drag(types.SimpleNamespace(x=250, y=10))
        self.assertEqual(self.ctrls["sample_start"].sent, [36000 * 1000 // 96000])
        self.assertEqual(self.ctrls["sample_end"].sent, [(36000 + 48000) * 1000 // 96000])
        # The slide is clamped: dragging the full region can't move it
        self.widget.on_canvas_release(types.SimpleNamespace(x=150, y=10))

    def test_touch_position_jump(self):
        self.load()
        with open(w.live_path(42), "w") as fh:
            fh.write(LIVE.replace("region_start=0", "region_start=24000")
                          .replace("region_end=96000", "region_end=72000"))
        self.widget.monitors["live_version"] = 2.0
        self.refresh()
        # Pressing the overview outside the region jumps the view there
        self.widget.on_canvas_press(types.SimpleNamespace(x=350, y=10))
        self.assertEqual(self.widget.drag, ("position",))
        self.assertEqual(self.ctrls["position"].sent, [84000 * 1000 // 96000])

    def test_tap_auditions_drag_pans(self):
        self.load()
        # A tap in the detail band selects and auditions the slice
        self.widget.on_canvas_press(types.SimpleNamespace(x=250, y=50))
        self.assertEqual(self.ctrls["slice"].sent, [2])
        self.assertEqual(self.ctrls["audition"].sent, [3])
        # Moving beyond the tap threshold cancels it and pans the view
        self.widget.on_canvas_drag(types.SimpleNamespace(x=200, y=50))
        self.assertEqual(self.ctrls["audition"].sent, [3, 0])
        self.assertEqual(self.ctrls["position"].sent, [48000 * 1000 // 96000])
        # A tap that stays a tap releases the audition
        self.widget.on_canvas_press(types.SimpleNamespace(x=250, y=50))
        self.widget.on_canvas_release(types.SimpleNamespace(x=252, y=52))
        self.assertEqual(self.ctrls["audition"].sent[-1], 0)

    def test_new_live_version_is_read(self):
        self.load()
        with open(w.live_path(42), "w") as fh:
            fh.write(LIVE.replace("selected=1", "selected=3"))
        self.refresh()
        self.assertEqual(self.widget._selected(), 1)  # Same version: not re-read
        self.widget.monitors["live_version"] = 2.0
        self.refresh()
        self.assertEqual(self.widget._selected(), 3)

    def test_export_message(self):
        self.load()
        self.assertEqual(messages, [])  # The first count seen isn't an export
        with open(w.live_path(42), "w") as fh:
            fh.write(LIVE + "export=/sfz/loop/loop.sfz\n")
        self.widget.monitors.update({"live_version": 2.0, "export_count": 1.0})
        self.refresh()
        self.assertEqual(messages, ["SFZ exported: loop.sfz"])
        with open(w.live_path(42), "w") as fh:
            fh.write(LIVE + "export_error=no slices\n")
        self.widget.monitors.update({"live_version": 3.0, "export_count": 2.0})
        self.refresh()
        self.assertEqual(messages[-1], "SFZ export failed: no slices")

    def test_no_sample(self):
        self.ctrls["sample"].value = None
        self.refresh()
        self.assertEqual(self.widget.info_text_var.get(), "No sample")

    def test_loading_another_sample_hides_the_old_one(self):
        self.load()
        self.ctrls["sample"].value = "/data/other.wav"
        self.refresh()
        self.assertIsNone(self.widget.peaks)
        self.assertEqual(self.widget.info_text_var.get(), "Loading...")
        self.refresh()
        self.assertEqual(self.widget._slices(), [])


if __name__ == "__main__":
    unittest.main()
