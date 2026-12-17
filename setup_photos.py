#!/usr/bin/env python3
"""Show your Immich photos on the track map. Run once on the server:  python3 setup_photos.py
Asks for your Immich login (not saved) and makes a key that can only view photos, in secrets/immich-key.
To turn it off, delete that file."""
import getpass, json, os, sys, urllib.error, urllib.request
from pathlib import Path

URL = os.environ.get("IMMICH_URL", "http://localhost:2283") + "/api"
KEY = Path(__file__).resolve().parent / "secrets/immich-key"


def post(path, body, token=None):
    req = urllib.request.Request(URL + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        sys.exit(f"Immich refused: {e.code} {e.read().decode()[:300]}")


token = post("/auth/login", {"email": input("Immich email: ").strip(), "password": getpass.getpass("Immich password (not saved): ")})["accessToken"]
try:
    secret = post("/api-keys", {"name": "track-map", "permissions": ["asset.read", "asset.view"]}, token)["secret"]
    KEY.parent.mkdir(exist_ok=True)
    KEY.touch(mode=0o600); KEY.chmod(0o600); KEY.write_text(secret + "\n")
finally:
    post("/auth/logout", {}, token)
print("Done: key saved. Photos appear on the map within 10 minutes.")
