"""Small PNGs, quickly. A colour table with one byte per pixel is a third of the size of RGBA, and quicker to pack."""
import io

import numpy as np
from PIL import Image


def indexed(index: np.ndarray, table: np.ndarray) -> bytes:
    """index: uint8 (h, w). table: up to 256 RGBA rows. Exact."""
    im = Image.fromarray(np.ascontiguousarray(index, dtype="u1"))      # grey, until it gets its colours
    table = np.asarray(table, dtype="u1")
    im.putpalette(table[:, :3].tobytes(), "RGB")
    out = io.BytesIO()
    im.save(out, "PNG", compress_level=6, transparency=table[:, 3].tobytes())
    return out.getvalue()


def quantised(rgba: np.ndarray) -> bytes:
    """Any RGBA picture in its 256 best colours. For overlays: the difference can't be seen on a map."""
    im = Image.fromarray(rgba, "RGBA").quantize(256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
    out = io.BytesIO()
    im.save(out, "PNG", compress_level=6)
    return out.getvalue()
