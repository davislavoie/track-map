#!/usr/bin/env python3
"""Contour art from real terrain: Mount Mansfield's elevation as stepped forest-green bands, cream at the top, the 3,000 ft line in gold.

  GEO_DIR=... python pipeline/contour_art.py      -> static/art/mansfield.webp (tall, for the loading screen and the welcome card)
                                                     static/art/mansfield-wide.webp (header strips), static/icon-{180,192,512}.png

The look follows pictures Davis liked (29 Dec 2026): flowing stepped greens with fine dark lines. Smoothed 30 m terrain, so the shapes
flow and the files stay small. Nothing personal in it.
"""
import os
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import rasterio
from matplotlib.colors import ListedColormap
from pyproj import Transformer
from rasterio.windows import from_bounds
from scipy.ndimage import gaussian_filter

GEO = Path(os.getenv("GEO_DIR", Path.home() / ".cache/track-map-data"))
OUT = Path(__file__).resolve().parent.parent / "static"
SUMMIT = (-72.8143, 44.5437)          # Mount Mansfield, the Chin
BANDS = ["#0b3320", "#11452b", "#1b5e36", "#2b7841", "#47924d", "#6fae5c", "#a3c975", "#d3df9c", "#efe9c8"]   # low to high
LINE, GOLD, FT = "#0a2616", "#f5b03a", 0.3048


def terrain(w_km, h_km, step=3):
    x, y = Transformer.from_crs(4326, 3857, always_xy=True).transform(*SUMMIT)
    k = 1 / np.cos(np.radians(SUMMIT[1]))   # web mercator metres per ground metre
    hw, hh = w_km * 500 * k, h_km * 500 * k
    with rasterio.open(GEO / "grid/dem.tif") as d:
        a = d.read(1, window=from_bounds(x - hw, y - hh, x + hw, y + hh, d.transform))[::step, ::step].astype(float)
    a[~np.isfinite(a)] = np.nanmin(a)
    return gaussian_filter(a, 1.6)


def draw(a, path, size, lines=True, dpi=100):
    lo, hi = np.percentile(a, 2), a.max()
    levels = np.linspace(lo, hi + 1, len(BANDS) + 1)
    levels[0] = a.min() - 1
    fig = plt.figure(figsize=(size[0] / dpi, size[1] / dpi), dpi=dpi)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.axis("off")
    ax.contourf(a, levels=levels, cmap=ListedColormap(BANDS), origin="upper", antialiased=True)
    if lines:   # fine lines every 50 m, like the pictures' hatching, and one gold line at 3,000 ft
        ax.contour(a, levels=np.arange(np.ceil(a.min() / 50) * 50, hi, 50), colors=LINE, linewidths=.35, alpha=.45, origin="upper")
        ax.contour(a, levels=[3000 * FT], colors=GOLD, linewidths=1.4, origin="upper")
    ax.set_xlim(0, a.shape[1] - 1)
    ax.set_ylim(a.shape[0] - 1, 0)
    png = path.with_suffix(".png")
    fig.savefig(png, dpi=dpi, transparent=False, facecolor=BANDS[0])
    plt.close(fig)
    if path.suffix == ".webp":   # SVG came out at 800 KB; a WebP picture at twice the size shown is ~100 KB
        from PIL import Image
        Image.open(png).convert("RGB").save(path, "WEBP", quality=82, method=6)
        png.unlink()
    print(path, f"{path.stat().st_size // 1024} KB")


def main():
    (OUT / "art").mkdir(exist_ok=True)
    draw(terrain(6, 10.7), OUT / "art/mansfield.webp", (900, 1600), dpi=200)
    draw(terrain(16, 4), OUT / "art/mansfield-wide.webp", (1600, 400), dpi=200)
    sq = terrain(5, 5, step=2)
    for n in (180, 192, 512):
        draw(sq, OUT / f"icon-{n}.png", (n, n), lines=n >= 192)


if __name__ == "__main__":
    sys.exit(main())
