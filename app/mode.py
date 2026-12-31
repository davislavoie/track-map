"""One app, two maps. The base is the public map: ski lines, snow, terrain, land, places. mine.py puts one person's own data on top.

PUBLIC=1 runs the base alone. It is an allow-list: a new feature stays off the public map until its name is added here
(tests/test_public.py checks every address the public map answers).
"""
import os

PUBLIC = os.getenv("PUBLIC") == "1"
# What the app is called, everywhere people see it. Set APP_NAME in .env and rebuild; containers, folders and logs keep the name track-map.
NAME = os.getenv("APP_NAME", "").strip() or ("Vermont ski lines" if PUBLIC else "Track Map")
CONTACT = os.getenv("CONTACT_URL", "").strip()      # mailto: or https: address shown on the About page, for questions and landowners
# app/features/<name>.py and static/features/<name>.js
SERVER = {"cams", "foliage", "gaps", "here", "land", "places", "powder", "resorts", "routes", "shelters", "snow", "spots", "swims", "terrain", "traces", "trees", "winter", "zones"}
PAGE = {"cams", "foliage", "gaps", "here", "land", "places", "pois", "powder", "resorts", "routes", "sky", "snow", "spots", "terrain", "traces", "trails", "trees", "zones", "about"}
# pictures for layers only the own map has: the public map does not hand them out
OWN_PICTURES = {"my-tracks", "heatmap", "photos", "planned-routes"}
