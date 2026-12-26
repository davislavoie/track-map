"""A click on the map gets weather straight away when there is any usable copy on disk."""
import json
import os
import threading
import time

import pytest

from app.features import _snow_point as p


@pytest.fixture
def disk(tmp_path, monkeypatch):
    monkeypatch.setattr(p, "DIR", tmp_path)
    asked = []
    monkeypatch.setattr(p, "_fetch_soon", asked.append)
    monkeypatch.setattr(p, "cells", lambda wanted: {c: {"fetched": time.time(), "who": "waited"} for c in wanted})

    def put(c, age):
        f = p._path(c)
        f.write_text(json.dumps({"fetched": time.time() - age, "who": list(c)}))
        os.utime(f, (time.time() - age,) * 2)
    return put, asked


def test_own_copy_first_and_refreshed_when_old(disk):
    put, asked = disk
    put((44.5, -72.8), 60)
    assert p.at_once((44.5, -72.8)) == (p._load((44.5, -72.8)), False) and not asked
    put((44.5, -72.8), 5 * 3600)
    assert p.at_once((44.5, -72.8))[1] is False and asked == [(44.5, -72.8)]


def test_neighbour_stands_in_nearest_first(disk):
    put, asked = disk
    put((44.6, -72.8), 60)
    put((44.5, -72.75), 60)
    d, near = p.at_once((44.5, -72.8))
    assert near and d["who"] == [44.5, -72.75] and asked == [(44.5, -72.8)]


def test_waits_only_with_nothing_near_or_only_very_old(disk):
    put, asked = disk
    put((44.5, -72.8), 25 * 3600)
    put((44.9, -72.8), 60)
    assert p.at_once((44.5, -72.8))[0]["who"] == "waited" and not asked


def test_waiting_for_the_minute_does_not_hold_up_others(monkeypatch):
    monkeypatch.setattr(p, "_calls", p.deque([(time.time(), 299)]))
    t = threading.Thread(target=p._allow, args=(50,), daemon=True)      # has to wait for the next minute
    t.start()
    time.sleep(.2)
    a = time.time()
    assert p._allow(1) and time.time() - a < .5 and t.is_alive()
    p._calls.clear()
    t.join(5)
