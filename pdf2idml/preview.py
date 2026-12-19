"""An SVG impression of how a converted page will look in InDesign (text reflows like InDesign's)."""
from __future__ import annotations

import base64
import html

from .model import Page

_MIME = {"jpg": "image/jpeg", "png": "image/png"}
_ALIGN = {"LeftAlign": "left", "CenterAlign": "center", "RightAlign": "right", "LeftJustified": "justify"}


def _path_d(subpaths) -> str:
    parts = []
    for pts, closed in subpaths:
        first = pts[0][1]
        d = [f"M{first[0]:.2f},{first[1]:.2f}"]
        seq = pts + ([pts[0]] if closed else [])
        for prev, cur in zip(seq, seq[1:]):
            c1, c2, p = prev[2], cur[0], cur[1]
            if c1 == prev[1] and c2 == p:
                d.append(f"L{p[0]:.2f},{p[1]:.2f}")
            else:
                d.append(f"C{c1[0]:.2f},{c1[1]:.2f} {c2[0]:.2f},{c2[1]:.2f} {p[0]:.2f},{p[1]:.2f}")
        if closed:
            d.append("Z")
        parts.append(" ".join(d))
    return " ".join(parts)


def page_svg(page: Page, show_frames: bool = True, max_image_bytes: int = 4_000_000) -> str:
    w, h = page.width, page.height
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.1f} {h:.1f}" '
           f'style="width:100%;height:100%;background:#fff">']
    art = [(s.z, "s", s) for s in page.shapes] + [(im.z, "i", im) for im in page.images]
    for _, kind, o in sorted(art, key=lambda x: x[0]):
        if kind == "s":
            fill = o.fill.css if o.fill else "none"
            stroke = o.stroke.css if o.stroke else "none"
            dash = f' stroke-dasharray="{" ".join(str(x) for x in o.dashes)}"' if o.dashes else ""
            out.append(f'<path d="{_path_d(o.subpaths)}" fill="{fill}" stroke="{stroke}" '
                       f'stroke-width="{o.stroke_width if o.stroke else 0}" opacity="{o.opacity:.2f}"{dash}/>')
        else:
            if o.ext in _MIME and len(o.data) <= max_image_bytes:
                b64 = base64.b64encode(o.data).decode()
                a, b, c, d, e, f = o.transform
                out.append(f'<image href="data:{_MIME[o.ext]};base64,{b64}" x="0" y="0" width="1" height="1" '
                           f'preserveAspectRatio="none" transform="matrix({a} {b} {c} {d} {e} {f})"/>')
            else:
                x0, y0, x1, y1 = o.bbox
                out.append(f'<rect x="{x0}" y="{y0}" width="{x1 - x0}" height="{y1 - y0}" fill="#e2e8f0"/>')
    for fr in page.frames:
        fw, fh = fr.x1 - fr.x0, fr.y1 - fr.y0
        tf = f' transform="translate({fr.origin[0]:.2f},{fr.origin[1]:.2f}) rotate({fr.angle:.2f})"' if fr.angle else ""
        body = []
        for i, p in enumerate(fr.paragraphs):
            runs = []
            for r in p.runs:
                weight = "bold" if any(k in r.style for k in ("Bold", "Black", "Heavy", "Semibold")) else "normal"
                style = "italic" if "Italic" in r.style else "normal"
                sup = "vertical-align:super;font-size:60%;" if r.superscript else f"font-size:{r.size:.2f}px;"
                text = html.escape(r.text).replace("\u2028", "<br/>")
                runs.append(f'<span style="font-family:\'{html.escape(r.family)}\',sans-serif;{sup}'
                            f'font-weight:{weight};font-style:{style};color:{r.color.css}">{text}</span>')
            mt = p.space_before if i else 0
            body.append(f'<p style="margin:{mt:.2f}px 0 0 {p.left_indent:.2f}px;text-indent:{p.first_indent:.2f}px;'
                        f'line-height:{p.leading:.2f}px;text-align:{_ALIGN.get(p.align, "left")}">{"".join(runs)}</p>')
        lead0 = fr.paragraphs[0].leading if fr.paragraphs else 12
        pad = max(0.0, fr.first_baseline_offset - lead0 * 0.78)
        outline = ' outline:0.6px dashed rgba(37,99,235,.7);' if show_frames else ""
        out.append(f'<g{tf}><foreignObject x="{fr.x0:.2f}" y="{fr.y0:.2f}" width="{fw:.2f}" height="{fh * 1.6 + 20:.2f}">'
                   f'<div xmlns="http://www.w3.org/1999/xhtml" style="width:{fw:.2f}px;padding-top:{pad:.2f}px;'
                   f'box-sizing:border-box;{outline}">{"".join(body)}</div></foreignObject></g>')
    out.append("</svg>")
    return "".join(out)
