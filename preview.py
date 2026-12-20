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


def _para_html(p, i: int) -> str:
    runs = []
    for r in p.runs:
        weight = "bold" if any(k in r.style for k in ("Bold", "Black", "Heavy", "Semibold")) else "normal"
        style = "italic" if "Italic" in r.style else "normal"
        sup = "vertical-align:super;font-size:60%;" if r.superscript else f"font-size:{r.size:.2f}px;"
        text = html.escape(r.text).replace("\u2028", "<br/>")
        runs.append(f'<span style="font-family:\'{html.escape(r.family)}\',sans-serif;{sup}'
                    f'font-weight:{weight};font-style:{style};color:{r.color.css}">{text}</span>')
    mt = p.space_before if i else 0
    return (f'<p style="margin:{mt:.2f}px 0 0 {p.left_indent:.2f}px;text-indent:{p.first_indent:.2f}px;'
            f'line-height:{p.leading:.2f}px;text-align:{_ALIGN.get(p.align, "left")}">{"".join(runs)}</p>')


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
                clip = ""
                if o.clip_subpaths:
                    cid = f"clip_{o.image_id}"
                    out.append(f'<clipPath id="{cid}"><path d="{_path_d(o.clip_subpaths)}"/></clipPath>')
                    clip = f' clip-path="url(#{cid})"'
                else:
                    x0, y0, x1, y1 = o.bbox
                    cid = f"clip_{o.image_id}"
                    out.append(f'<clipPath id="{cid}"><rect x="{x0}" y="{y0}" width="{x1 - x0}" height="{y1 - y0}"/></clipPath>')
                    clip = f' clip-path="url(#{cid})"'
                out.append(f'<g{clip}><image href="data:{_MIME[o.ext]};base64,{b64}" x="0" y="0" width="1" height="1" '
                           f'preserveAspectRatio="none" transform="matrix({a} {b} {c} {d} {e} {f})"/></g>')
            else:
                x0, y0, x1, y1 = o.bbox
                out.append(f'<rect x="{x0}" y="{y0}" width="{x1 - x0}" height="{y1 - y0}" fill="#e2e8f0"/>')
    for tb in page.tables:
        x_edges = [tb.x0]
        for w_ in tb.col_widths:
            x_edges.append(x_edges[-1] + w_)
        y_edges = [tb.y0]
        for h_ in tb.row_heights:
            y_edges.append(y_edges[-1] + h_)
        for c in tb.cells:
            cx0, cx1 = x_edges[c.col], x_edges[c.col + c.colspan]
            cy0, cy1 = y_edges[c.row], y_edges[c.row + c.rowspan]
            fill = c.fill.css if c.fill else "none"
            stroke = c.stroke.css if c.stroke else "#000"
            out.append(f'<rect x="{cx0:.2f}" y="{cy0:.2f}" width="{cx1 - cx0:.2f}" height="{cy1 - cy0:.2f}" fill="{fill}"/>')
            for side, (xa, ya, xb, yb) in (("top", (cx0, cy0, cx1, cy0)), ("bottom", (cx0, cy1, cx1, cy1)),
                                           ("left", (cx0, cy0, cx0, cy1)), ("right", (cx1, cy0, cx1, cy1))):
                if c.edges.get(side):
                    out.append(f'<line x1="{xa:.2f}" y1="{ya:.2f}" x2="{xb:.2f}" y2="{yb:.2f}" stroke="{stroke}" '
                               f'stroke-width="{c.edges[side]}"/>')
            ti, li, bi, ri = c.insets
            body = "".join(_para_html(p, i) for i, p in enumerate(c.paragraphs))
            out.append(f'<foreignObject x="{cx0 + li:.2f}" y="{cy0 + ti:.2f}" width="{max(1, cx1 - cx0 - li - ri):.2f}" '
                       f'height="{max(1, cy1 - cy0 - ti):.2f}"><div xmlns="http://www.w3.org/1999/xhtml">{body}</div>'
                       f'</foreignObject>')
        if show_frames:
            out.append(f'<rect x="{tb.x0:.2f}" y="{tb.y0:.2f}" width="{tb.x1 - tb.x0:.2f}" height="{tb.y1 - tb.y0:.2f}" '
                       f'fill="none" stroke="rgba(22,163,74,.8)" stroke-width="0.8" stroke-dasharray="3 2"/>')
    for fr in page.frames:
        fw, fh = fr.x1 - fr.x0, fr.y1 - fr.y0
        tf = f' transform="translate({fr.origin[0]:.2f},{fr.origin[1]:.2f}) rotate({fr.angle:.2f})"' if fr.angle else ""
        body = [_para_html(p, i) for i, p in enumerate(fr.paragraphs)]
        lead0 = fr.paragraphs[0].leading if fr.paragraphs else 12
        pad = max(0.0, fr.first_baseline_offset - lead0 * 0.78)
        colour = "rgba(234,88,12,.85)" if (fr.next_id or fr.prev_id) else "rgba(37,99,235,.7)"
        outline = f' outline:0.6px dashed {colour};' if show_frames else ""
        out.append(f'<g{tf}><foreignObject x="{fr.x0:.2f}" y="{fr.y0:.2f}" width="{fw:.2f}" height="{fh * 1.6 + 20:.2f}">'
                   f'<div xmlns="http://www.w3.org/1999/xhtml" style="width:{fw:.2f}px;padding-top:{pad:.2f}px;'
                   f'box-sizing:border-box;{outline}">{"".join(body)}</div></foreignObject></g>')
    out.append("</svg>")
    return "".join(out)
