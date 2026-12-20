"""pipeline/spots_trace.c: the fall-line rule, flow accumulation and the diagonal-slip rule. Needs a C compiler (not in the image)."""
import ctypes
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

pytestmark = pytest.mark.skipif(not shutil.which("cc"), reason="no C compiler")
SRC = Path(__file__).resolve().parents[1] / "pipeline/spots_trace.c"


@pytest.fixture(scope="module")
def lib(tmp_path_factory):
    so = tmp_path_factory.mktemp("trace") / "t.so"
    subprocess.run(["cc", "-O2", "-shared", "-fPIC", "-o", so, SRC, "-lm"], check=True)
    L = ctypes.CDLL(str(so))
    f, i = np.ctypeslib.ndpointer("f4", flags="C"), np.ctypeslib.ndpointer("i4", flags="C")
    L.trace.argtypes = [f, f, ctypes.c_int, ctypes.c_int, ctypes.c_float, f, i, ctypes.c_float, ctypes.c_float, ctypes.c_float]
    L.flowacc.argtypes = [f, ctypes.c_int, ctypes.c_int, f]
    return L


def run(lib, z, q, fall=(.35, .7)):
    h, w = z.shape
    best, nxt = np.empty((h, w), "f4"), np.empty((h, w), "i4")
    assert lib.trace(np.ascontiguousarray(z, "f4"), np.ascontiguousarray(q, "f4"), h, w, 10., best, nxt, .12, *fall) == 0
    return best, nxt


def path(nxt, start):
    p, j = [], start
    while j >= 0:
        p.append(j); j = int(nxt.flat[j])
    return np.divmod(np.array(p), nxt.shape[1])


def test_goes_down_the_fall_line_not_across(lib):
    # a plane falling to the south (row index up = downhill), 30 % grade; good ground everywhere
    h, w = 40, 40
    z = (400 - 3. * np.arange(h))[:, None] + np.zeros((1, w))
    best, nxt = run(lib, z, np.ones((h, w)))
    r, c = path(nxt, 0 * w + 20)
    assert r[-1] == h - 1                                   # all the way down
    assert np.abs(np.diff(c)).sum() <= np.diff(r).sum()     # never more than 45 degrees off the fall line


def test_a_traverse_across_a_steep_face_earns_nothing(lib):
    # a 45 degree face falling south; the south is closed, so the only way down is east, 14 degrees across the face
    h, w = 3, 40
    z = (300 - 10. * np.arange(h))[:, None] - 2.5 * np.arange(w)[None, :]
    q = np.ones((h, w)); q[1:] = -1
    old, _ = run(lib, z, q, fall=(-9, -8))      # without the fall-line rule this traverse earned its whole drop
    new, _ = run(lib, z, q)
    assert old[0, 0] > 80 and new[0, 0] == 0


def test_flowacc_counts_the_ground_above(lib):
    z = np.array([[3, 3, 3], [2, 2, 2], [1, 0, 1]], "f4")
    acc = np.empty_like(z)
    assert lib.flowacc(z, 3, 3, acc) == 0
    assert acc[2, 1] == 9                       # everything drains to the bottom middle
    assert acc[0, 0] == 1


def test_no_diagonal_slip_between_two_blocked_cells(lib):
    z = np.array([[2, 1], [1, 0]], "f4")
    q = np.array([[1, -1], [-1, 1]], "f4")       # a stream drawn corner to corner
    best, nxt = run(lib, z, q)
    assert nxt[0, 0] == -1
