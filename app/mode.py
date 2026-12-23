"""One app, two maps. The base is the public map: ski lines, snow, terrain, land, places. mine.py puts one person's own data on top.

PUBLIC=1 runs the base alone. It is an allow-list: a new feature stays off the public map until its name is added here
(tests/test_public.py checks every address the public map answers).
"""
import os

PUBLIC = os.getenv("PUBLIC") == "1"
# app/features/<name>.py and static/features/<name>.js
SERVER = {"gaps", "here", "land", "places", "powder", "resorts", "shelters", "snow", "spots", "terrain", "traces", "trees", "winter", "zones"}
PAGE = {"gaps", "here", "land", "places", "pois", "powder", "resorts", "sky", "snow", "spots", "terrain", "traces", "trails", "trees", "zones"}
