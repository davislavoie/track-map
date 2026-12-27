"""The area the maps cover: west, south, east, north. Vermont, most of New Hampshire and New York's lake shore.

The one place it is set for the app and pipeline/; static/area.js holds the same numbers for the browser (tests/test_area.py compares them).
After a change every raster has to be built again: pipeline/build_area.sh.
"""
REGION = (-73.5, 42.72, -71.0, 45.02)
