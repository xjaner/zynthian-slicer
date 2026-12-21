# Slicer Studio — widget redesign

`feat/modern-widget` · Dec 2026 · status: **implemented, logic-tested, not yet
seen on hardware**

A ground-up redesign of the Slicer's control-screen widget around one idea:
**a long sample is a map, and editing it should feel like working on a map.**

The conservative widget stays on `feat/lv2-plugin`; this branch is the
creative exploration. The plugin (C), the LV2 data, the properties and the
monitors are unchanged — the redesign is entirely the widget module.

## Layout: overview + detail

```
┌──────────────────────────────────────────────────┐
│ overview: the WHOLE sample, always               │ ← top 22% of the height
│ [dimmed] ▶ region band with grab handles ◀ ▶     │    slice ticks, viewport
│ [dimmed]            viewport ┌──┐    playhead    │    rectangle, playhead
├──────────────────────────────────────────────────┤
│ detail: the zoomed window                        │
│ waveform · selected slice band · slice numbers   │
│ region edges (when they don't line up)           │
│ digits · playhead                                 │
├──────────────────────────────────────────────────┤
│ loop.wav | 0:00.5-0:01.5 / 0:02.0 | 2/4 loop | x4 │ ← info line
└──────────────────────────────────────────────────┘
```

Why: with a 5-minute sample, the previous single-waveform view answered
none of the three questions a musician has while editing — *where am I,
where is the region, what am I looking at*. The overview answers all
three permanently; the detail band is where precision work happens. This
is the standard DAW clip-editor pattern (overview + detail), which every
modern audio editor uses for the same reason.

Full height: a complex widget is entitled to the whole control area (the
page list is still one switch-press away, like every full-height Zynthian
widget).

## Touch: grab what you see

| Gesture | Where | Effect |
|---|---|---|
| Drag a region handle (▲◀ / ▶▲) | overview edges | Moves `sample start` / `sample end` |
| Drag the region band | overview, inside | Slides the whole region, length kept, clamped to the sample |
| Drag empty space | overview outside the region, or detail after a press moves | Pans the view (`position`) — press outside the region also jumps there |
| Tap a slice | detail | Selects it and auditions it as a held key; release stops it |
| Press + move | detail | The audition cancels and the drag pans the view |
| Mouse wheel | anywhere | Zoom in/out (the view stays centred on `position`) |

Every touch writes the same controllers the knobs drive
(`sample_start`, `sample_end`, `position`, `slice`, `audition`), so the
plugin's clamping, knob-follows feedback, snapshots and MIDI-learn apply
to touch edits unchanged. A press that starts on a slice auditions
immediately (no tap-wait); if it becomes a drag, the audition stops and
the pan takes over.

## Visual language

- **Region** = a muted amber band with bright amber triangular handles
  pointing inwards — the one hue reserved for "this is the region", used
  nowhere else
- **Outside the region** = dimmed background in the overview
- **Selected slice** = a soft tinted band behind the waveform + the bright
  boundary marks, so the selection reads at a glance
- **Playing slices** = green boundary marks (Zynthian's "on" colour)
- **Playhead** = the same green line in both bands, always locatable
- **Viewport** = a thin rectangle in the overview showing exactly what
  the detail band displays
- **Slice numbers** (MIDI notes) = vector digits in the detail band only
- **Info line** = `name | region start-end / total | slice n/m mode | zoom`

## What did NOT change (the rules)

The redesign keeps every constraint that makes a Zynthian widget legit:

- Data flow is monitors/controllers only; touch edits go through the
  plugin's own properties, never a side channel
- No threads, no polling, no timers: everything happens in the host's
  ~32ms refresh cycle; the overview waveform is computed once per sample
  load or resize, the detail window only when zoom/position/gain change
- One vertex buffer, created once, updated in place; per tick only the
  cheap ranges (playhead, region band, viewport) are touched, and only
  when their values changed
- Peaks come from the plugin-published file, never decoded here; the
  same live-file/monitors protocol as the conservative widget
- The custom canvas (`SlicerCanvas`) extends Zynthian's own
  `WaveformCanvas` — same shader, same VBO machinery, same render pass
  split (lines first, then triangles)

## Validation status

- All suites green with `-Werror`, locally and in the CI's Debian trixie
  container (103 model checks, 80 host checks, 22 widget tests including
  the touch state machine and exact vertex/NDC math against the fake GL
  context)
- **Not yet seen on hardware**: the visual result (band proportions,
  handle size, colours on the real theme, touch grab radii on the real
  touchscreen) needs eyes on a Zynthian before this could merge. The
  device test is the same `tests/device_install_test.sh` flow.
