# House style

Shared with the sunset dashboard. Tokens live at the top of `static/style.css`; use the variables, never raw colours.

**Feeling.** Calm, near-grey surfaces so the map and the data carry the colour. Nothing decorative.

| | Light | Dark | For |
|---|---|---|---|
| `--page` | `#f2f6f8` | `#202125` | behind everything |
| `--surface` / `--surface-2` | `#ffffff` / `#f2f5f8` | `#2a2b2f` / `#35363b` | panels / fields and quiet boxes |
| `--text` / `--text-2` | `#3a3b3f` / `#6d7582` | `#f2f4f8` / `#a3a6ad` | text / labels |
| `--accent` ("ink") | `#3a3b3f` | `#f2f4f8` | pressed, selected, links |
| `--sun` | `#e07b00` | `#f39c12` | the ski spot finder: scores and pins. Never for controls |
| `--good` `--warn` `--bad` | | | status only, always with words |

**Type.** Titillium Web, 400 and 600. Sentence case. Group labels in menus are small capitals. Numbers are tabular.

**Shape.** Radius 6 for chips, 8 for buttons, 12 for panels. Soft shadow on what floats over the map, hairlines inside panels.

**Activity colours.** Ride `#2f6bff`, Run `#d81b60`, Hike `#e0a800`, Ski `#f2641a`, Water `#00a0b4`, Other `#8b93a0`. Checked against each other
for colour blindness, and by eye on snow, forest and topo. Same in light and dark.

**Lines on the map.** Every line has three parts: a soft dark shadow, a white edge (near-black on the dark topo map), then the colour.
That keeps it readable on snow and forest alike. Found ski lines use a sunset gradient, gold at the top to plum at the bottom, so they
can't be mistaken for a track and show which way is down. Planned routes are purple.

**Base maps.** Winter is the default from November to April. Satellite is toned down on purpose. Names sit above the tracks, trails below.

**Wording.** Plain words, numbers with units, and say where a number comes from. Never call a slope safe.
