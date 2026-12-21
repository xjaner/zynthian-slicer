#!/usr/bin/env python3
"""Tests for the Slicer widget without Zynthian.

The Zynthian GUI modules are replaced by small fakes, so this checks the
widget's own logic: reading the live slice file and the plugin's peaks file,
drawing the waveform, markers, selection by touch, audition and export
messages.
"""

import os
import sys
import types
import struct
import tempfile
import unittest
from array import array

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

    zyngui = types.ModuleType("zyngui")
    config = types.ModuleType("zyngui.zynthian_gui_config")
    config.color_on = "#ff0000"
    config.color_warn = "#ffaa00"

    base = types.ModuleType("zyngui.zynthian_widget_base")

    class zynthian_widget_base:
        def __init__(self, parent):
            self.processor = None
            self.monitors = None
            self.width = 400
            self.height = 100

        def set_processor(self, processor):
            self.processor = processor

    base.zynthian_widget_base = zynthian_widget_base

    audio_file = types.ModuleType("zyngui.zynthian_widget_audio_file")

    def hexcolor_to_opengl(hex_str):
        return tuple(int(hex_str[i:i + 2], 16) / 255 for i in (1, 3, 5))

    class FakeCanvas:
        def __init__(self):
            self.prog = True
            self.layout = types.SimpleNamespace(markers_count=2 * (400 // 16))
            self.calls = {}

        def __getattr__(self, name):
            def record(*args):
                self.calls[name] = args
                return True
            return record

        def winfo_height(self):
            return 100

    class zynthian_widget_audio_file(zynthian_widget_base):
        ENG_NONE = 0

        def __init__(self, parent):
            super().__init__(parent)
            self.widget_canvas = FakeCanvas()
            self.fpath = None
            self.fname = ""
            self.frames = 0
            self.channels = 0
            self.samplerate = None
            self.wave_data = None
            self.waveform_height = 1
            self.loading = False
            self.refreshing = False
            self.refresh_waveform = False
            self.update_markers = False
            self.first_update = True
            self.offset = 0
            self.zoom = 1
            self.vzoom = 1
            self.bmarker_color1 = (1, 1, 1)
            self.bmarker_color2 = (0.5, 0.5, 0.5)
            self.font_info = types.SimpleNamespace(measure=lambda s: 8)
            self.info_text_var = types.SimpleNamespace(value="", set=lambda v: setattr(self, "info", v))

        @staticmethod
        def format_time(time):
            return f"{time:.3f}"

    audio_file.hexcolor_to_opengl = hexcolor_to_opengl
    audio_file.zynthian_widget_audio_file = zynthian_widget_audio_file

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


class WidgetTests(unittest.TestCase):

    def setUp(self):
        messages.clear()
        self.ctrls = {"sample": Ctrl("/data/loop.wav"), "slice": Ctrl(1), "audition": Ctrl(0),
                      "zoom": Ctrl(1), "gain": Ctrl(0.0), "position": Ctrl(500)}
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

    def test_refresh_draws_slices(self):
        self.load()
        # The waveform is drawn from the plugin's peaks, channel by channel
        wave = self.canvas.calls["set_wave_data"][0]
        self.assertEqual(len(wave), 2 * 2 * 400)
        self.assertAlmostEqual(wave[0], 12.5, places=4)   # x 0, ch 0: min -0.5
        self.assertAlmostEqual(wave[1], 37.5, places=4)
        self.assertAlmostEqual(wave[2], 72.5, places=4)   # x 0, ch 1: min -0.1
        self.assertAlmostEqual(wave[3], 77.5, places=4)
        self.assertAlmostEqual(wave[4 * 250], 18.75, places=4)   # x 250: pair 2
        self.assertAlmostEqual(wave[4 * 250 + 1], 31.25, places=4)
        # Slice markers
        xs, colors = self.canvas.calls["set_beat_markers"]
        self.assertEqual(xs[:2], [100.0, 200.0])          # Selected slice edges first
        self.assertEqual(self.canvas.calls["set_marker_numbers"], ([0.0, 100.0, 200.0, 300.0], 36))
        self.assertEqual(self.canvas.calls["set_cursor_pos"], (-100,))
        self.assertEqual(self.canvas.calls["set_crop_markers"], (0.0, 400.0))  # Whole sample
        self.assertEqual(self.widget.info, "loop.wav [2/4 loop]")

        # A playing slice: cursor and shading
        self.widget.monitors.update({"playhead": 0.6, "active_0": 4.0})
        self.refresh()
        self.assertAlmostEqual(self.canvas.calls["set_cursor_pos"][0], 240.0)
        self.assertEqual(self.canvas.calls["set_loop_markers"], (200.0, 300.0))

        # Zoom x4: the view centres on the position knob (375 per mille puts
        # the selected slice back in the middle, as before)
        self.ctrls["zoom"].value = 4
        self.ctrls["position"].value = 375
        self.refresh()
        self.assertEqual(self.widget.offset, 24000)
        wave = self.canvas.calls["set_wave_data"][0]
        self.assertAlmostEqual(wave[0], 0.0, places=4)    # x 0 shows pair 1: min -1.0
        self.assertAlmostEqual(wave[1], 50.0, places=4)

        # Turning the position knob pans the zoomed view
        self.ctrls["position"].value = 750
        self.refresh()
        self.assertEqual(self.widget.offset, 60000)

    def test_new_live_version_is_read(self):
        self.load()
        with open(w.live_path(42), "w") as fh:
            fh.write(LIVE.replace("selected=1", "selected=3"))
        self.refresh()
        self.assertEqual(self.widget._selected(), 1)  # Same version: not re-read
        self.widget.monitors["live_version"] = 2.0
        self.refresh()
        self.assertEqual(self.widget._selected(), 3)
        # Same sample: the peaks are not re-read
        self.assertEqual(self.widget.peaks_sample, "/data/loop.wav")
        self.assertTrue(self.widget.peaks)

    def test_slices_of_another_sample_are_hidden(self):
        self.load()
        self.ctrls["sample"].value = "/data/other.wav"
        self.refresh()
        self.assertEqual(self.widget._slices(), [])
        self.assertIsNone(self.widget.peaks)
        self.assertEqual(self.widget.info, "Loading...")
        # The live file still describes loop.wav: no waveform for other.wav
        self.refresh()
        self.assertIsNone(self.widget.peaks)

    def test_region_shading(self):
        self.load()
        self.refresh()  # Consume the first-update redraw: steady state now
        self.assertEqual(self.canvas.calls["set_crop_markers"], (0.0, 400.0))
        # The region moves without the slices changing (hand edits, manual
        # mode): the shading must follow anyway
        with open(w.live_path(42), "w") as fh:
            fh.write(LIVE.replace("region_start=0", "region_start=24000")
                          .replace("region_end=96000", "region_end=72000"))
        self.widget.monitors["live_version"] = 2.0
        self.refresh()
        self.assertEqual(self.canvas.calls["set_crop_markers"], (100.0, 300.0))
        # The region edges are drawn as tall warning-colour lines, in front
        # of the waveform, so moving them is visible
        xs, colors = self.canvas.calls["set_beat_markers"]
        self.assertEqual(xs[:2], [100.0, 300.0])
        self.assertEqual(colors[:2], [w.audio_file.hexcolor_to_opengl("#ffaa00")] * 2)
        # And the slice markers are redrawn with it, unchanged as they are
        self.assertEqual(self.canvas.calls["set_marker_numbers"], ([0.0, 100.0, 200.0, 300.0], 36))

    def test_peaks_are_reloaded_when_the_sample_comes_back(self):
        self.load()
        # Switch away and back before the plugin reports anything new
        self.ctrls["sample"].value = "/data/other.wav"
        self.refresh()
        self.ctrls["sample"].value = "/data/loop.wav"
        self.refresh()
        self.refresh()
        self.assertTrue(self.widget.peaks)
        self.assertEqual(self.widget.frames, 96000)

    def test_touch_selects_and_auditions(self):
        self.load()
        self.widget.on_canvas_press(types.SimpleNamespace(x=250))
        self.assertEqual(self.ctrls["slice"].sent, [2])
        self.assertEqual(self.ctrls["audition"].sent, [3])
        self.widget.on_canvas_release(types.SimpleNamespace(x=250))
        self.assertEqual(self.ctrls["audition"].sent, [3, 0])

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
        self.assertEqual(self.widget.info, "No sample")


if __name__ == "__main__":
    unittest.main()
