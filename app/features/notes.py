"""Your own notes on ski lines: skied it, how it was, a few words. Only on the own map (app/mode.py leaves it off the public one).

  GET    /api/notes        [{id, skied, rating, note, updated, spot}], newest first. spot = the line as /api/spots gives it
  PUT    /api/notes/{id}   {skied, rating, note} -> the same. Saves the line itself too, so it stays when the lines are worked out again
  DELETE /api/notes/{id}

User data that can't be rebuilt: DATA_DIR/notes.sqlite. A line's id is the place of its top, so notes find their line again after a rebuild
if it moved less than 150 m; one that is gone is still listed, as it was when it was saved.
"""
from __future__ import annotations

import json
import time
from contextlib import closing
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import spots
from .segments import connect, guard

router = APIRouter(prefix="/notes")
MAX_NOTES = 2000
SCHEMA = """CREATE TABLE IF NOT EXISTS notes (id TEXT PRIMARY KEY, skied INTEGER NOT NULL, rating TEXT NOT NULL, note TEXT NOT NULL, updated REAL NOT NULL, spot TEXT NOT NULL)"""


class Note(BaseModel):
    skied: bool = False
    rating: Literal["", "great", "good", "thick", "skip"] = ""
    note: str = Field("", max_length=2000)


def _rows(where: str = "", args=()) -> list[dict]:
    with closing(connect("notes.sqlite", SCHEMA)) as db:
        return [{**dict(r), "skied": bool(r["skied"]), "spot": json.loads(r["spot"])} for r in db.execute(f"SELECT * FROM notes {where} ORDER BY updated DESC", args)]


@router.get("")
def notes(request: Request):
    out = []
    for n in _rows():
        now = spots.one(n["id"], request.app.state.store)
        out.append({**n, "spot": now or n["spot"], "gone": now is None})
    return out


@router.put("/{sid}", dependencies=[Depends(guard)])
def save(request: Request, sid: str, new: Note):
    old, spot = _rows("WHERE id = ?", (sid,)), spots.one(sid, request.app.state.store)
    if not spot and not old:
        raise HTTPException(404, "No such ski line")
    spot = {**(spot or old[0]["spot"]), "snow": None}      # today's snow is not worth keeping
    row = (sid, int(new.skied), new.rating, new.note.strip(), time.time(), json.dumps(spot, separators=(",", ":")))
    with closing(connect("notes.sqlite", SCHEMA)) as db, db:
        if not old and db.execute("SELECT COUNT(*) FROM notes").fetchone()[0] >= MAX_NOTES:
            raise HTTPException(409, f"There are already {MAX_NOTES} notes; delete some first")
        db.execute("INSERT OR REPLACE INTO notes (id, skied, rating, note, updated, spot) VALUES (?,?,?,?,?,?)", row)
    return next(n for n in notes(request) if n["id"] == sid)


@router.delete("/{sid}", dependencies=[Depends(guard)])
def delete(sid: str):
    with closing(connect("notes.sqlite", SCHEMA)) as db, db:
        if not db.execute("DELETE FROM notes WHERE id = ?", (sid,)).rowcount:
            raise HTTPException(404, "No such note")
    return {"deleted": sid}
