"""Find ruled tables on a page and turn them into InDesign tables (cells, spans, fills, borders)."""
from __future__ import annotations

from collections import Counter

from .model import Shape, Table, TableCell


def _cluster(values: list[float], tol: float = 1.5) -> list[float]:
    out: list[float] = []
    for v in sorted(values):
        if out and abs(v - out[-1]) <= tol:
            out[-1] = (out[-1] + v) / 2
        else:
            out.append(v)
    return out


def _index(grid: list[float], v: float) -> int:
    return min(range(len(grid)), key=lambda i: abs(grid[i] - v))


def _straight(shape: Shape) -> bool:
    return all(l == a == r for pts, _ in shape.subpaths for l, a, r in pts)


def _segments(shape: Shape) -> list[tuple]:
    """Straight segments (x0, y0, x1, y1, weight, colour) a rule-like shape draws."""
    x0, y0, x1, y1 = shape.bbox
    w, h = x1 - x0, y1 - y0
    if shape.fill is not None and shape.stroke is None and min(w, h) < 2.5:
        if w >= h:   # a filled hairline rectangle used as a horizontal rule
            return [(x0, (y0 + y1) / 2, x1, (y0 + y1) / 2, max(h, 0.25), shape.fill)]
        return [((x0 + x1) / 2, y0, (x0 + x1) / 2, y1, max(w, 0.25), shape.fill)]
    if shape.stroke is None:
        return []
    segs = []
    for pts, closed in shape.subpaths:
        anchors = [a for _, a, _ in pts]
        pairs = list(zip(anchors, anchors[1:])) + ([(anchors[-1], anchors[0])] if closed else [])
        for p, q in pairs:
            segs.append((p[0], p[1], q[0], q[1], shape.stroke_width, shape.stroke))
    return segs


def _covered(segs, horizontal: bool, at: float, lo: float, hi: float) -> float:
    """Stroke weight drawn along the edge [lo, hi] at coordinate `at` (0 when under half of it is drawn)."""
    spans, weight, col = [], 0.0, None
    for x0, y0, x1, y1, w, c in segs:
        if horizontal and abs(y0 - y1) < 0.6 and abs(y0 - at) < 1.6:
            a, b = sorted((x0, x1))
        elif not horizontal and abs(x0 - x1) < 0.6 and abs(x0 - at) < 1.6:
            a, b = sorted((y0, y1))
        else:
            continue
        a, b = max(a, lo), min(b, hi)
        if b > a:
            spans.append((a, b))
            weight, col = max(weight, w), c
    if not spans or hi <= lo:
        return 0.0
    spans.sort()
    total, cur_a, cur_b = 0.0, spans[0][0], spans[0][1]
    for a, b in spans[1:]:
        if a <= cur_b:
            cur_b = max(cur_b, b)
        else:
            total += cur_b - cur_a
            cur_a, cur_b = a, b
    total += cur_b - cur_a
    return weight if total / (hi - lo) >= 0.5 else 0.0


def find_tables(pg, lines, shapes: list[Shape], build_paragraphs, pno: int):
    """Return (tables, rects_to_exclude_from_text, ids_of_shapes_now_part_of_tables).

    `lines(rect)` returns the text lines inside a cell (parser._Line); `build_paragraphs(lines, align)`
    makes paragraphs from them.
    """
    try:
        found = pg.find_tables(strategy="lines")
    except Exception:
        return [], [], set()
    tables, exclude, consumed = [], [], set()
    for ti, t in enumerate(found.tables):
        if t.row_count < 2 or t.col_count < 2:
            continue
        cells = [tuple(c) for c in t.cells if c]
        if len(cells) < 4:
            continue
        xs = _cluster([v for c in cells for v in (c[0], c[2])])
        ys = _cluster([v for c in cells for v in (c[1], c[3])])
        if len(xs) < 3 or len(ys) < 3:
            continue
        nrows, ncols = len(ys) - 1, len(xs) - 1
        occupied = [[False] * ncols for _ in range(nrows)]
        placed = []
        ok = True
        for c in cells:
            c0, c1 = _index(xs, c[0]), _index(xs, c[2])
            r0, r1 = _index(ys, c[1]), _index(ys, c[3])
            if c1 <= c0 or r1 <= r0:
                continue
            for r in range(r0, r1):
                for k in range(c0, c1):
                    if occupied[r][k]:
                        ok = False
                    occupied[r][k] = True
            placed.append((r0, c0, r1 - r0, c1 - c0))
        if not ok:
            continue
        for r in range(nrows):
            for k in range(ncols):
                if not occupied[r][k]:
                    placed.append((r, k, 1, 1))
        placed.sort()

        tx0, ty0, tx1, ty1 = xs[0], ys[0], xs[-1], ys[-1]
        tb = (tx0 - 2, ty0 - 2, tx1 + 2, ty1 + 2)

        def inside(b, box=tb):
            return b[0] >= box[0] and b[1] >= box[1] and b[2] <= box[2] and b[3] <= box[3]

        rule_shapes = [s for s in shapes if inside(s.bbox) and s.opacity > 0.99 and _straight(s) and _segments(s)]
        segs = [seg for s in rule_shapes for seg in _segments(s)]
        fill_shapes = [s for s in shapes if inside(s.bbox) and s.fill is not None and s.kind in ("rect", "poly")
                       and _straight(s) and min(s.bbox[2] - s.bbox[0], s.bbox[3] - s.bbox[1]) >= 2.5]
        stroke_col = Counter(seg[5] for seg in segs).most_common(1)[0][0] if segs else None

        table = Table(table_id=f"p{pno}_tbl{ti + 1}", x0=tx0, y0=ty0, x1=tx1, y1=ty1,
                      col_widths=[xs[i + 1] - xs[i] for i in range(ncols)],
                      row_heights=[ys[i + 1] - ys[i] for i in range(nrows)])
        for r0, c0, rs, cs in placed:
            cx0, cy0, cx1, cy1 = xs[c0], ys[r0], xs[c0 + cs], ys[r0 + rs]
            cl = sorted(lines((cx0, cy0, cx1, cy1)), key=lambda ln: (ln.baseline, ln.x0))
            cell = TableCell(row=r0, col=c0, rowspan=rs, colspan=cs)
            if cl:
                left_m = min(ln.x0 for ln in cl) - cx0
                right_m = cx1 - max(ln.x1 for ln in cl)
                if abs(left_m - right_m) < 2.5 and left_m > 2:
                    align = "CenterAlign"
                elif right_m < left_m - 2:
                    align = "RightAlign"
                else:
                    align = "LeftAlign"
                paras = [p for p, _ in build_paragraphs(cl, align)]
                for p in paras:
                    p.align, p.first_indent, p.left_indent = align, 0.0, 0.0
                cell.paragraphs = paras
                top = max(0.0, min(12.0, cl[0].top - cy0))
                lft = max(0.0, min(12.0, left_m)) if align == "LeftAlign" else 2.0
                rgt = max(0.0, min(12.0, right_m)) if align == "RightAlign" else 2.0
                cell.insets = (round(top, 2), round(lft, 2), 0.0, round(rgt, 2))
            # borders actually drawn in the PDF
            edges = {"top": _covered(segs, True, cy0, cx0, cx1), "bottom": _covered(segs, True, cy1, cx0, cx1),
                     "left": _covered(segs, False, cx0, cy0, cy1), "right": _covered(segs, False, cx1, cy0, cy1)}
            cell.edges = {k: round(v, 3) for k, v in edges.items()}
            cell.stroke = stroke_col
            # background colour: the smallest filled box under the cell centre
            mx, my = (cx0 + cx1) / 2, (cy0 + cy1) / 2
            under = [s for s in fill_shapes if s.bbox[0] <= mx <= s.bbox[2] and s.bbox[1] <= my <= s.bbox[3]]
            if under:
                best = min(under, key=lambda s: (s.bbox[2] - s.bbox[0]) * (s.bbox[3] - s.bbox[1]))
                cell.fill = best.fill
            table.cells.append(cell)
        tables.append(table)
        exclude.append((tx0, ty0, tx1, ty1))
        consumed.update(s.shape_id for s in rule_shapes)
        consumed.update(s.shape_id for s in fill_shapes)
    return tables, exclude, consumed
