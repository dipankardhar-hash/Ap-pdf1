"""Recover the original CMYK / gray colours that PyMuPDF reports as RGB.

PyMuPDF converts every colour to RGB. We read the colour operators in the page's
content streams, convert each CMYK or gray value with MuPDF itself, and build a
lookup from the converted RGB back to the original value.
"""
from __future__ import annotations

import re
from functools import lru_cache

import pymupdf

from .model import Color

_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)"
_RE_CMYK = re.compile(rf"(?<![\w.])({_NUM})\s+({_NUM})\s+({_NUM})\s+({_NUM})\s+(k|K|scn|SCN|sc|SC)(?![\w])")
_RE_GRAY = re.compile(rf"(?<![\w.])({_NUM})\s+(g|G)(?![\w])")


def _streams(doc: pymupdf.Document, page: pymupdf.Page) -> list[bytes]:
    out = []
    try:
        out.append(page.read_contents() or b"")
    except Exception:
        pass
    try:
        for xo in page.get_xobjects():
            try:
                data = doc.xref_stream(xo[0])
                if data:
                    out.append(data)
            except Exception:
                continue
    except Exception:
        pass
    return out


def _key(rgb) -> tuple:
    if isinstance(rgb, int):
        return ((rgb >> 16) & 255, (rgb >> 8) & 255, rgb & 255)
    return tuple(max(0, min(255, round(v * 255))) for v in rgb[:3])


@lru_cache(maxsize=4096)
def _mupdf_rgb(components: tuple) -> tuple:
    """Ask MuPDF how it converts a gray or CMYK colour to RGB."""
    d = pymupdf.open()
    p = d.new_page(width=20, height=20)
    p.draw_rect(pymupdf.Rect(2, 2, 10, 10), color=None, fill=components)
    dr = p.get_drawings()
    rgb = dr[0]["fill"] if dr and dr[0].get("fill") else (0, 0, 0)
    d.close()
    return _key(rgb)


def build_color_map(doc: pymupdf.Document, page: pymupdf.Page) -> tuple[dict, bool]:
    """Return ({rgb_key: Color}, uses_cmyk) for one page."""
    cmap: dict = {}
    uses_cmyk = False
    grays = set()
    cmyks = set()
    for data in _streams(doc, page):
        try:
            text = data.decode("latin-1")
        except Exception:
            continue
        for m in _RE_CMYK.finditer(text):
            try:
                vals = tuple(round(float(m.group(i)), 4) for i in range(1, 5))
            except ValueError:
                continue
            if all(0 <= v <= 1 for v in vals):
                cmyks.add(vals)
        for m in _RE_GRAY.finditer(text):
            try:
                v = round(float(m.group(1)), 4)
            except ValueError:
                continue
            if 0 <= v <= 1:
                grays.add(v)
    if len(cmyks) > 400:            # pathological files: keep it fast
        cmyks = set(list(cmyks)[:400])
    for vals in cmyks:
        uses_cmyk = True
        key = _mupdf_rgb(vals)
        cmap.setdefault(key, Color("CMYK", tuple(round(v * 100, 1) for v in vals)))
    for g in list(grays)[:200]:
        key = _mupdf_rgb((g,))
        cmap.setdefault(key, Color("CMYK", (0, 0, 0, round((1 - g) * 100, 1))))
    return cmap, uses_cmyk


def resolve(rgb, cmap: dict, print_mode: bool, map_black: bool = True) -> Color:
    """Map a PyMuPDF RGB value to the best original colour."""
    key = _key(rgb)
    col = cmap.get(key)
    if col is None and cmap:
        best, best_d = None, 9
        for k, c in cmap.items():
            d = abs(k[0] - key[0]) + abs(k[1] - key[1]) + abs(k[2] - key[2])
            if d < best_d:
                best, best_d = c, d
        col = best
    if col is None:
        col = Color("RGB", key)
    if map_black and col.space == "RGB" and col.values == (0, 0, 0):
        col = Color("CMYK", (0, 0, 0, 100))
    if col.space == "CMYK" and not print_mode:
        # a gray in an RGB document stays a neutral RGB grey
        c, m, y, k = col.values
        if c == m == y == 0 and k not in (0, 100):
            col = Color("RGB", key)
    return col
