import os
import time

from app import fetch


def test_prune_deletes_only_old_copies(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch, "CACHE", tmp_path)
    old, new = tmp_path / "a", tmp_path / "b"
    old.write_bytes(b"x"); new.write_bytes(b"y")
    long_ago = time.time() - (fetch.KEEP_DAYS + 1) * 86400
    os.utime(old, (long_ago, long_ago))
    assert fetch.prune() == 1
    assert not old.exists() and new.exists()
    monkeypatch.setattr(fetch, "CACHE", tmp_path / "missing")
    assert fetch.prune() == 0                         # no cache folder yet: nothing to do, no error
