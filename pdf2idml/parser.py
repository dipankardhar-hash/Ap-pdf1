"""Read a PDF with PyMuPDF and rebuild it as editable frames, shapes and images."""
from __future__ import annotations

import io
import math
import re
import statistics
from dataclasses import dataclass, field
from typing import Optional

import pymupdf
from PIL import Image

from . import colors as colmod
from .fonts import is_complex_script, parse_font
from .model import Color, Document, Page, Paragraph, PlacedImage, Run, Shape, TextFrame


class PDFPasswordError(Exception):
    pass


@dataclass
class ParseOptions:
    page_range: str = ""
    rebuild_paragraphs: bool = True
    preserve_cmyk: bool = True
    map_black: bool = True
    keep_transparency: bool = True
    reference_layer: bool = True
    reference_dpi: int = 96
    image_fallback_unreadable: bool = True
    unreadable_threshold: float = 0.2
    password: str = ""
    max_pages: int = 300
    max_shapes_per_page: int = 4000


# ---------------------------------------------------------------- helpers

def parse_page_range(spec: str, total: int) -> list[int]:
    """'1-3,5,9-' -> sorted 0-based indices. Empty means all pages."""
    spec = (spec or "").strip()
    if not spec:
        return list(range(total))
    out = set()
    for part in spec.replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            start = int(a) if a else 1
            end = int(b) if b else total
        else:
            start = end = int(part)
        if start > end:
            start, end = end, start
        for n in range(max(1, start), min(total, end) + 1):
            out.add(n - 1)
    if not out:
        raise ValueError(f"Page range '{spec}' selects no pages (the PDF has {total}).")
    return sorted(out)


def _dist(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _pt(p) -> tuple:
    return (float(p.x), float(p.y))


def _parse_dashes(d) -> tuple:
    if not d:
        return ()
    nums = re.findall(r"[-+]?\d*\.?\d+", str(d).split("]")[0])
    vals = tuple(round(float(n), 2) for n in nums if float(n) > 0)
    return vals if vals else ()


# ---------------------------------------------------------------- text

@dataclass
class _Line:
    spans: list
    x0: float
    x1: float
    top: float
    bottom: float
    baseline: float
    size: float
    dir: tuple
    bbox: tuple
    text: str = ""


def _make_line(line: dict) -> Optional[_Line]:
    spans = [s for s in line["spans"] if s["text"] != ""]
    if not spans or not "".join(s["text"] for s in spans).strip():
        return None
    main = max(spans, key=lambda s: (s["size"] if not (s["flags"] & 1) else 0, len(s["text"])))
    x0, y0, x1, y1 = line["bbox"]
    return _Line(spans=spans, x0=x0, x1=x1, top=y0, bottom=y1, baseline=main["origin"][1],
                 size=main["size"], dir=tuple(line["dir"]), bbox=tuple(line["bbox"]),
                 text="".join(s["text"] for s in spans))


def _merge_same_baseline(lines: list[_Line]) -> list[_Line]:
    """Join pieces that MuPDF split but that sit on one visual line (e.g. superscripts)."""
    out: list[_Line] = []
    for ln in lines:
        if out:
            prev = out[-1]
            overlap = min(prev.bottom, ln.bottom) - max(prev.top, ln.top)
            height = min(prev.bottom - prev.top, ln.bottom - ln.top) or 1
            complex_ = is_complex_script(prev.text) or is_complex_script(ln.text)
            same_base = abs(prev.baseline - ln.baseline) < 0.25 * max(prev.size, ln.size)
            forward = ln.x0 >= prev.x1 - 2
            if prev.dir == ln.dir and overlap / height > 0.45 and (forward or (complex_ and same_base)):
                gap = ln.x0 - prev.x1
                if forward and not complex_ and gap > prev.size * 0.25 and not prev.text.endswith(" "):
                    prev.spans[-1] = dict(prev.spans[-1], text=prev.spans[-1]["text"] + " ")
                prev.spans.extend(ln.spans)
                prev.x0, prev.x1 = min(prev.x0, ln.x0), max(prev.x1, ln.x1)
                prev.top, prev.bottom = min(prev.top, ln.top), max(prev.bottom, ln.bottom)
                if ln.size > prev.size:
                    prev.size, prev.baseline = ln.size, ln.baseline
                prev.text = "".join(s["text"] for s in prev.spans)
                continue
        out.append(ln)
    return out


def _block_alignment(lines: list[_Line], page_w: float) -> str:
    if len(lines) == 1:
        ln = lines[0]
        centre = (ln.x0 + ln.x1) / 2
        if abs(centre - page_w / 2) < 3 and ln.x0 > page_w * 0.12:
            return "CenterAlign"
        return "LeftAlign"
    left = min(l.x0 for l in lines)
    right = max(l.x1 for l in lines)
    tol = max(1.5, 0.12 * statistics.median(l.size for l in lines))
    lefts_ok = sum(abs(l.x0 - left) < tol for l in lines)
    rights_ok = sum(abs(l.x1 - right) < tol for l in lines[:-1])
    centres = [(l.x0 + l.x1) / 2 for l in lines]
    mid = (left + right) / 2
    centred = sum(abs(c - mid) < tol for c in centres)
    n = len(lines)
    if rights_ok >= max(1, n - 1) * 0.8 and lefts_ok >= n * 0.7 and n >= 3:
        return "LeftJustified"
    if centred == n and lefts_ok < n:
        return "CenterAlign"
    if sum(abs(l.x1 - right) < tol for l in lines) == n and lefts_ok < n:
        return "RightAlign"
    return "LeftAlign"


def _runs_from_spans(spans, cmap, print_mode, map_black, hidden) -> list[Run]:
    runs: list[Run] = []
    main = max((s["size"] for s in spans), default=0)
    for s in spans:
        if hidden and hidden(s["bbox"]):
            continue
        fam, sty = parse_font(s["font"], bool(s["flags"] & 16), bool(s["flags"] & 2))
        col = colmod.resolve(s["color"], cmap, print_mode, map_black)
        runs.append(Run(text=s["text"], family=fam, style=sty, size=round(s["size"], 2), color=col,
                        superscript=bool(s["flags"] & 1) and s["size"] < 0.85 * main, raw_font=s["font"]))
    return runs


def _same_look(a: Run, b: Run) -> bool:
    return (a.family, a.style, abs(a.size - b.size) < 0.05, a.color, a.superscript) == \
           (b.family, b.style, True, b.color, b.superscript)


def _compact(runs: list[Run]) -> list[Run]:
    out: list[Run] = []
    for r in runs:
        if not r.text:
            continue
        if out and _same_look(out[-1], r):
            out[-1] = Run(out[-1].text + r.text, r.family, r.style, r.size, r.color, r.superscript, r.raw_font)
        else:
            out.append(r)
    return out


def _join(prev_runs: list[Run], next_runs: list[Run], sep: str) -> None:
    """Append next_runs to prev_runs, removing line-end hyphens."""
    if not prev_runs:
        prev_runs.extend(next_runs)
        return
    last = prev_runs[-1]
    t = last.text.rstrip(" ")
    nxt = next_runs[0].text.lstrip() if next_runs else ""
    if sep == " " and len(t) > 1 and t[-1] in "-\u00ad" and t[-2].isalpha() and nxt[:1].islower():
        last.text = t[:-1]
        joiner = ""
    elif sep == " " and t.endswith("\u00ad"):
        last.text = t[:-1]
        joiner = ""
    else:
        last.text = t
        joiner = sep
    if next_runs:
        first = next_runs[0]
        first.text = first.text.lstrip(" ")
        if joiner:
            last.text += joiner
    prev_runs.extend(next_runs)


def _paragraphs_from_lines(lines: list[_Line], align: str, rebuild: bool, cmap, print_mode,
                           map_black, hidden, horizontal: bool = True) -> list[tuple[Paragraph, list[_Line]]]:
    if not lines:
        return []
    gaps = [b.baseline - a.baseline for a, b in zip(lines, lines[1:]) if b.baseline > a.baseline]
    pitch = statistics.median(gaps) if gaps else lines[0].size * 1.2
    left = min(l.x0 for l in lines)
    right = max(l.x1 for l in lines)
    width = max(1.0, right - left)
    groups: list[list[_Line]] = [[lines[0]]]
    for prev, ln in zip(lines, lines[1:]):
        new_para = not rebuild
        gap = ln.baseline - prev.baseline
        if abs(ln.size - prev.size) > 0.9:
            new_para = True
        elif gap > pitch * 1.35 and gap > prev.size * 1.3:
            new_para = True
        elif gap <= 0:
            new_para = True
        elif align in ("LeftAlign", "LeftJustified"):
            indent_now = ln.x0 - left
            if indent_now > ln.size * 0.8 and (prev.x0 - left) < ln.size * 0.5:
                new_para = True
            elif prev.x1 < right - max(2 * prev.size, 0.18 * width) and len(groups[-1]) >= 1 \
                    and prev.text.rstrip()[-1:] in ".!?:;\"”’)।॥":
                new_para = True
        if new_para:
            groups.append([ln])
        else:
            groups[-1].append(ln)

    paras = []
    sep = "\u2028" if align in ("CenterAlign", "RightAlign") else " "
    for g in groups:
        runs: list[Run] = []
        for ln in g:
            lr = _runs_from_spans(ln.spans, cmap, print_mode, map_black, hidden)
            if lr:
                _join(runs, lr, sep)
        runs = _compact(runs)
        if not runs or not "".join(r.text for r in runs).strip():
            continue
        runs[-1].text = runs[-1].text.rstrip()
        lg = [b.baseline - a.baseline for a, b in zip(g, g[1:]) if b.baseline > a.baseline]
        leading = round(statistics.median(lg), 2) if lg else round(max(l.size for l in g) * 1.2, 2)
        p = Paragraph(runs=runs, align=align, leading=leading)
        first_x = g[0].x0
        if not horizontal:
            pass
        elif align in ("LeftAlign", "LeftJustified") and len(g) > 1:
            rest = min(l.x0 for l in g[1:])
            p.left_indent = round(max(0.0, rest - left), 2) if rest - left > 1 else 0.0
            fi = first_x - (left + p.left_indent)
            p.first_indent = round(fi, 2) if abs(fi) > 1 else 0.0
        elif align in ("LeftAlign", "LeftJustified") and first_x - left > 1:
            p.left_indent = round(first_x - left, 2)
        p.world_ready = is_complex_script(p.text)
        paras.append((p, g))
    return paras


@dataclass
class _Block:
    lines: list
    align: str
    paras: list = field(default_factory=list)   # (Paragraph, [lines])
    x0: float = 0
    x1: float = 0
    top: float = 0
    bottom: float = 0
    angle: float = 0.0
    dir: tuple = (1.0, 0.0)


def _frames_for_page(td: dict, page_w: float, cmap, print_mode, opts: ParseOptions, hidden, pno) -> list[TextFrame]:
    blocks: list[_Block] = []
    raw: list = []
    for b in td.get("blocks", []):
        if b.get("type") != 0:
            continue
        lines = [l for l in (_make_line(x) for x in b["lines"]) if l]
        if not lines:
            continue
        # split a block when its lines change direction
        by_dir: list[list[_Line]] = []
        for ln in lines:
            d = (round(ln.dir[0], 3), round(ln.dir[1], 3))
            if by_dir and (round(by_dir[-1][0].dir[0], 3), round(by_dir[-1][0].dir[1], 3)) == d:
                by_dir[-1].append(ln)
            else:
                by_dir.append([ln])
        for group in by_dir:
            horizontal = abs(group[0].dir[1]) < 0.01 and group[0].dir[0] > 0
            if horizontal:
                group = _merge_same_baseline(group)
            raw.append((group, horizontal))

    # MuPDF often splits right-aligned or centred lines into separate blocks: re-join them
    joined: list = []
    for group, horizontal in raw:
        if joined and horizontal and joined[-1][1]:
            pg_, _ = joined[-1]
            a, b = pg_[-1], group[0]
            gap = b.baseline - a.baseline
            size_ok = abs(a.size - b.size) < 0.6 and 0 < gap < 1.7 * a.size
            right_ok = abs(a.x1 - b.x1) < 1.5 and abs(a.x0 - b.x0) > 1.5
            centre_ok = abs((a.x0 + a.x1) / 2 - (b.x0 + b.x1) / 2) < 1.5 and abs(a.x0 - b.x0) > 1.5
            if size_ok and (right_ok or centre_ok) and len(group) <= 3:
                pg_.extend(group)
                continue
        joined.append((list(group), horizontal))

    for group, horizontal in joined:
        if True:
            align = _block_alignment(group, page_w) if horizontal else "LeftAlign"
            blk = _Block(lines=group, align=align, dir=group[0].dir)
            blk.x0 = min(l.x0 for l in group)
            blk.x1 = max(l.x1 for l in group)
            blk.top = min(l.top for l in group)
            blk.bottom = max(l.bottom for l in group)
            if not horizontal:
                blk.angle = math.degrees(math.atan2(group[0].dir[1], group[0].dir[0]))
            blk.paras = _paragraphs_from_lines(group, align, opts.rebuild_paragraphs and horizontal,
                                               cmap, print_mode, opts.map_black, hidden, horizontal)
            if blk.paras:
                blocks.append(blk)

    # merge blocks that continue the same column into one frame (one story)
    merged: list[_Block] = []
    for blk in blocks:
        if merged and opts.rebuild_paragraphs:
            prev = merged[-1]
            same_axis = prev.angle == 0 and blk.angle == 0
            ov = min(prev.x1, blk.x1) - max(prev.x0, blk.x0)
            narrow = min(prev.x1 - prev.x0, blk.x1 - blk.x0) or 1
            size = blk.lines[0].size
            gap = blk.top - prev.bottom
            aligns_ok = {prev.align, blk.align} <= {"LeftAlign", "LeftJustified"}
            if same_axis and aligns_ok and abs(prev.x0 - blk.x0) < 3 and ov / narrow > 0.9 \
                    and -1 < gap < max(2.5 * size, 18):
                prev.paras.extend(blk.paras)
                prev.lines.extend(blk.lines)
                prev.x1 = max(prev.x1, blk.x1)
                prev.bottom = max(prev.bottom, blk.bottom)
                continue
        merged.append(blk)

    frames: list[TextFrame] = []
    for i, blk in enumerate(merged):
        # space before each paragraph reproduces the original vertical rhythm
        last_base = None
        for p, g in blk.paras:
            if last_base is not None:
                extra = (g[0].baseline - last_base) - p.leading
                p.space_before = round(extra, 2) if extra > 0.5 else 0.0
            last_base = g[-1].baseline
        fid = f"p{pno}_tf{i + 1}"
        if blk.angle == 0:
            first = blk.paras[0][1][0]
            top = min(blk.top, first.baseline - first.size * 0.95)
            w = blk.x1 - blk.x0
            extra = 0.0 if blk.align == "LeftJustified" else 0.04 * w + 2
            x0, x1 = blk.x0, blk.x1
            if blk.align == "LeftAlign":
                x1 += extra
            elif blk.align == "RightAlign":
                x0 -= extra
            elif blk.align == "CenterAlign":
                x0 -= extra / 2
                x1 += extra / 2
            frames.append(TextFrame(frame_id=fid, x0=x0, y0=top, x1=x1, y1=blk.bottom + 2,
                                    first_baseline_offset=round(first.baseline - top, 3),
                                    paragraphs=[p for p, _ in blk.paras]))
        else:
            d = blk.dir
            perp = (-d[1], d[0])
            first = blk.paras[0][1][0]
            o = first.spans[0]["origin"]
            us, vs = [], []
            for ln in blk.lines:
                x0, y0, x1, y1 = ln.bbox
                for cx, cy in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
                    us.append((cx - o[0]) * d[0] + (cy - o[1]) * d[1])
                    vs.append((cx - o[0]) * perp[0] + (cy - o[1]) * perp[1])
            umin, umax = min(us), max(us)
            vmin, vmax = min(min(vs), -first.size * 0.95), max(vs)
            length = umax - umin
            frames.append(TextFrame(frame_id=fid, x0=umin, y0=vmin, x1=umax + 0.05 * length + 2, y1=vmax + 2,
                                    first_baseline_offset=round(-vmin, 3),
                                    paragraphs=[p for p, _ in blk.paras],
                                    angle=blk.angle, origin=(o[0], o[1])))
    return frames


# ---------------------------------------------------------------- vectors

def _subpaths(items, closed_hint: bool) -> list:
    subs = []
    cur = None
    for it in items:
        op = it[0]
        if op == "re":
            r = it[1]
            pts = [(r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1)]
            subs.append([[[p, p, p] for p in pts], True])
            cur = None
        elif op == "qu":
            q = it[1]
            pts = [_pt(q.ul), _pt(q.ur), _pt(q.lr), _pt(q.ll)]
            subs.append([[[p, p, p] for p in pts], True])
            cur = None
        elif op in ("l", "c"):
            p1 = _pt(it[1])
            if cur is None or _dist(cur[-1][1], p1) > 0.01:
                cur = [[p1, p1, p1]]
                subs.append([cur, False])
            if op == "l":
                p2 = _pt(it[2])
                cur.append([p2, p2, p2])
            else:
                c1, c2, p2 = _pt(it[2]), _pt(it[3]), _pt(it[4])
                cur[-1][2] = c1
                cur.append([c2, p2, p2])
    for sp in subs:
        pts, closed = sp
        if not closed and closed_hint:
            sp[1] = True
        if sp[1] and len(pts) > 2 and _dist(pts[0][1], pts[-1][1]) < 0.01:
            pts[0][0] = pts[-1][0]
            pts.pop()
    return [(pts, closed) for pts, closed in subs if len(pts) >= 2]


def _shapes_for_page(drawings, cmap, print_mode, opts: ParseOptions, pno) -> tuple[list[Shape], bool]:
    shapes = []
    capped = False
    for n, d in enumerate(drawings):
        if n >= opts.max_shapes_per_page:
            capped = True
            break
        fill = colmod.resolve(d["fill"], cmap, print_mode, opts.map_black) if d.get("fill") is not None else None
        stroke = colmod.resolve(d["color"], cmap, print_mode, opts.map_black) if d.get("color") is not None and "s" in d.get("type", "") else None
        if fill is None and stroke is None:
            continue
        subs = _subpaths(d["items"], closed_hint=fill is not None or bool(d.get("closePath")))
        if not subs:
            continue
        items = d["items"]
        if len(items) == 1 and items[0][0] == "re":
            kind = "rect"
        elif len(subs) == 1 and len(subs[0][0]) == 2 and not subs[0][1] and fill is None:
            kind = "line"
        else:
            kind = "poly"
        if fill is not None and stroke is None:
            op = d.get("fill_opacity")
        elif stroke is not None and fill is None:
            op = d.get("stroke_opacity")
        else:
            op = d.get("fill_opacity")
        op = 1.0 if op is None else float(op)
        r = d["rect"]
        shapes.append(Shape(shape_id=f"p{pno}_v{n}", subpaths=subs, kind=kind, fill=fill, stroke=stroke,
                            stroke_width=round(float(d.get("width") or 1.0), 3),
                            dashes=_parse_dashes(d.get("dashes")), opacity=op,
                            z=int(d.get("seqno", n)), bbox=(r.x0, r.y0, r.x1, r.y1)))
    return shapes, capped


# ---------------------------------------------------------------- images

def _native_size(data: bytes, px_w: int, px_h: int) -> tuple[float, float]:
    dpi_x = dpi_y = 72.0
    try:
        im = Image.open(io.BytesIO(data))
        dpi = im.info.get("dpi")
        if dpi and dpi[0] and dpi[0] > 1:
            dpi_x, dpi_y = float(dpi[0]), float(dpi[1] or dpi[0])
    except Exception:
        pass
    return px_w * 72.0 / dpi_x, px_h * 72.0 / dpi_y


def _pix_bytes(pix: pymupdf.Pixmap) -> tuple[bytes, str]:
    pix.set_dpi(72, 72)
    if pix.colorspace and pix.colorspace.n == 4 and not pix.alpha:
        try:
            return pix.tobytes("psd"), "psd"
        except Exception:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    if pix.colorspace and pix.colorspace.n not in (1, 3):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    return pix.tobytes("png"), "png"


def _extract(doc, xref: int, keep_alpha: bool) -> Optional[tuple[bytes, str, int, int, str]]:
    info = doc.extract_image(xref)
    if not info:
        return None
    ext = (info.get("ext") or "").lower()
    smask = info.get("smask") or 0
    w, h = info.get("width", 0), info.get("height", 0)
    cs = {1: "Gray", 3: "RGB", 4: "CMYK"}.get(info.get("colorspace", 3), "RGB")
    if smask and keep_alpha:
        base = pymupdf.Pixmap(doc, xref)
        if base.colorspace and base.colorspace.n != 3:
            base = pymupdf.Pixmap(pymupdf.csRGB, base)
        if base.alpha:
            base = pymupdf.Pixmap(base, 0)
        mask = pymupdf.Pixmap(doc, smask)
        pix = pymupdf.Pixmap(base, mask)
        pix.set_dpi(72, 72)
        return pix.tobytes("png"), "png", pix.width, pix.height, "RGB"
    if ext in ("jpeg", "jpg"):
        return info["image"], "jpg", w, h, cs
    if ext == "png":
        return info["image"], "png", w, h, cs
    pix = pymupdf.Pixmap(doc, xref)
    data, e = _pix_bytes(pix)
    return data, e, pix.width, pix.height, cs


def _images_for_page(doc, page, bboxlog, cache: dict, opts: ParseOptions, pno) -> list[PlacedImage]:
    out = []
    pr = page.rect
    img_log = [(i, b) for i, (kind, b) in enumerate(bboxlog) if kind == "fill-image"]
    used = set()
    for n, info in enumerate(page.get_image_info(xrefs=True)):
        bbox = pymupdf.Rect(info["bbox"])
        if bbox.is_empty or bbox.width < 1 or bbox.height < 1 or not bbox.intersects(pr):
            continue
        xref = info.get("xref", 0)
        z = 10 ** 6 + n
        for i, b in img_log:
            if i not in used and abs(b[0] - bbox.x0) < 1 and abs(b[1] - bbox.y0) < 1 \
                    and abs(b[2] - bbox.x1) < 1 and abs(b[3] - bbox.y1) < 1:
                used.add(i)
                z = i
                break
        got = None
        if xref:
            if xref in cache:
                got = cache[xref]
            else:
                try:
                    got = _extract(doc, xref, opts.keep_transparency)
                except Exception:
                    got = None
                cache[xref] = got
        transform = tuple(info["transform"])
        if got is None:
            # inline image or an image we cannot decode: render its area instead
            clip = bbox & pr
            pix = page.get_pixmap(clip=clip, dpi=200)
            data, ext = pix.tobytes("png"), "png"
            pw, ph, cs = pix.width, pix.height, "RGB"
            transform = (clip.width, 0, 0, clip.height, clip.x0, clip.y0)
            bbox = clip
            nat_w, nat_h = pw * 72 / 200, ph * 72 / 200
        else:
            data, ext, pw, ph, cs = got
            nat_w, nat_h = _native_size(data, pw, ph) if ext != "psd" else (float(pw), float(ph))
        out.append(PlacedImage(image_id=f"p{pno}_img{n + 1}", bbox=(bbox.x0, bbox.y0, bbox.x1, bbox.y1),
                               transform=transform, data=data, ext=ext, px_w=pw, px_h=ph,
                               native_w=nat_w, native_h=nat_h, colorspace=cs, z=z))
    return out


def _page_image(page, pno, dpi=200) -> PlacedImage:
    pix = page.get_pixmap(dpi=dpi)
    data = pix.tobytes("jpeg", jpg_quality=88)
    r = page.rect
    return PlacedImage(image_id=f"p{pno}_pageimg", bbox=(0, 0, r.width, r.height),
                       transform=(r.width, 0, 0, r.height, 0, 0), data=data, ext="jpg",
                       px_w=pix.width, px_h=pix.height, native_w=pix.width * 72 / dpi,
                       native_h=pix.height * 72 / dpi, z=0, is_page_image=True)


# ---------------------------------------------------------------- main entry

def open_pdf(pdf_bytes: bytes, password: str = "") -> pymupdf.Document:
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    if doc.needs_pass:
        if not password or not doc.authenticate(password):
            raise PDFPasswordError("This PDF is password-protected. Enter its password in the sidebar.")
    return doc


def parse_pdf(pdf_bytes: bytes, filename: str, opts: Optional[ParseOptions] = None, progress=None) -> Document:
    opts = opts or ParseOptions()
    doc = open_pdf(pdf_bytes, opts.password)
    total = doc.page_count
    indices = parse_page_range(opts.page_range, total)
    if len(indices) > opts.max_pages:
        raise ValueError(f"{len(indices)} pages selected; the limit is {opts.max_pages}. "
                         "Use the page range box to convert the document in parts.")

    meta = {k: v for k, v in (doc.metadata or {}).items() if v}
    result = Document(source_name=filename, page_count_total=total, metadata=meta)

    # colour maps first: the document is a print job if any page uses CMYK
    cmaps = {}
    any_cmyk = False
    for i in indices:
        pg = doc[i]
        cm, uses = colmod.build_color_map(doc, pg) if opts.preserve_cmyk else ({}, False)
        cmaps[i] = cm
        any_cmyk = any_cmyk or uses
    result.print_mode = any_cmyk

    flags = (pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP)
    img_cache: dict = {}
    for k, i in enumerate(indices):
        if progress:
            progress(k, len(indices), f"Reading page {i + 1}")
        pg = doc[i]
        rot = pg.rotation
        if rot:
            pg.remove_rotation()
        pno = i + 1
        page = Page(number=pno, width=round(pg.rect.width, 3), height=round(pg.rect.height, 3), rotated_from=rot)
        if rot:
            page.notes.append(f"Page was rotated {rot}° in the PDF; it is converted as displayed.")

        # invisible text (an OCR layer over a scan) is detected from the text trace
        hidden_boxes = []
        try:
            for sp in pg.get_texttrace():
                if sp.get("type") == 3 or (sp.get("opacity") is not None and sp["opacity"] == 0):
                    hidden_boxes.append(sp["bbox"])
        except Exception:
            pass

        def hidden(b, boxes=hidden_boxes):
            if not boxes:
                return False
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            return any(h[0] - 0.5 <= cx <= h[2] + 0.5 and h[1] - 0.5 <= cy <= h[3] + 0.5 for h in boxes)

        td = pg.get_text("dict", flags=flags)
        chars = 0
        bad = 0
        for b in td.get("blocks", []):
            for ln in b.get("lines", []):
                for s in ln.get("spans", []):
                    t = s["text"]
                    chars += len(t.strip())
                    bad += t.count("\ufffd")
        page.char_count = chars
        page.unreadable_chars = bad

        try:
            bboxlog = pg.get_bboxlog()
        except Exception:
            bboxlog = []

        cm = cmaps[i]
        page_text = "".join(s["text"] for b in td.get("blocks", []) for ln in b.get("lines", []) for s in ln.get("spans", []))
        threshold = min(opts.unreadable_threshold, 0.01) if is_complex_script(page_text) else opts.unreadable_threshold
        unreadable = chars > 0 and bad / max(chars, 1) >= threshold
        if unreadable and opts.image_fallback_unreadable:
            page.images = [_page_image(pg, pno)]
            page.replaced_by_image = True
            page.notes.append(f"{bad} of {chars} characters have no Unicode mapping; "
                              "the page was placed as an image so it looks right.")
        else:
            if unreadable:
                page.notes.append(f"{bad} of {chars} characters have no Unicode mapping and will show as boxes.")
            page.frames = _frames_for_page(td, page.width, cm, result.print_mode, opts, hidden if hidden_boxes else None, pno)
            try:
                drawings = pg.get_drawings()
            except Exception:
                drawings = []
            page.shapes, capped = _shapes_for_page(drawings, cm, result.print_mode, opts, pno)
            if capped:
                page.notes.append(f"Only the first {opts.max_shapes_per_page} vector shapes were kept "
                                  "(the page has more); see the reference layer for the rest.")
            page.images = _images_for_page(doc, pg, bboxlog, img_cache, opts, pno)
            if any(kind == "fill-shade" for kind, _ in bboxlog):
                page.notes.append("Gradients on this page are not converted; check against the reference layer.")
            img_area = sum((im.bbox[2] - im.bbox[0]) * (im.bbox[3] - im.bbox[1]) for im in page.images)
            if chars < 20 and img_area > 0.6 * page.width * page.height:
                page.scanned = True
                page.notes.append("Looks like a scanned page (an image with no text). Text is not editable.")
            if hidden_boxes and chars > 0:
                page.notes.append("Invisible (OCR) text on this page was left out.")

        if opts.reference_layer:
            pix = pg.get_pixmap(dpi=opts.reference_dpi)
            page.reference_jpg = pix.tobytes("jpeg", jpg_quality=70)
        result.pages.append(page)
    doc.close()
    return result
