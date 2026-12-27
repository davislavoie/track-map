"""The area is set once for Python and once for the browser: the two must agree, and nothing may keep an older one."""
import json
import re
from pathlib import Path

from app.area import REGION
from app.features import _snow_grids as grids
from app.features import land, winter

ROOT = Path(__file__).resolve().parents[1]


def test_browser_has_the_same_area():
    text = (ROOT / "static/area.js").read_text()
    assert json.loads(re.search(r"AREA = (\[.*?\])", text)[1]) == list(REGION)


def test_everything_uses_it():
    assert winter.REGION == grids.REGION == REGION
    assert land.EDGE[1] < REGION[1] and land.EDGE[3] > REGION[3]


def test_past_weather_window_covers_it():
    from pipeline import powder_weather as p
    rows, cols = p.cell([REGION[1], REGION[1], REGION[3], REGION[3]], [REGION[0], REGION[2], REGION[0], REGION[2]])
    assert rows.min() >= 1 and rows.max() <= p.J1 - p.J0 - 2 and cols.min() >= 1 and cols.max() <= p.I1 - p.I0 - 2
    assert 750 <= p.J0 < p.J1 <= 900 and 1500 <= p.I0 < p.I1 <= 1650      # one chunk of the archive
