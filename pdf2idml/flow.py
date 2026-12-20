"""Link text frames whose text runs on into another column or page (InDesign threading)."""
from __future__ import annotations

import copy

from .model import Document, Paragraph, TextFrame


def _size(p: Paragraph) -> float:
    return p.dominant_run().size


def _family(p: Paragraph) -> str:
    return p.dominant_run().family


def _compatible(a: TextFrame, b: TextFrame) -> bool:
    if b.angle or not (b.starts_flush or b.starts_open) or b.prev_id or not a.paragraphs or not b.paragraphs:
        return False
    pa, pb = a.paragraphs[-1], b.paragraphs[0]
    wa, wb = a.x1 - a.x0, b.x1 - b.x0
    return abs(_size(pa) - _size(pb)) < 0.6 and _family(pa) == _family(pb) and abs(wa - wb) <= 0.2 * max(wa, wb)


def _chain_has(start: TextFrame, target_id: str, by_id: dict) -> bool:
    cur = start
    while cur.prev_id:
        if cur.prev_id == target_id:
            return True
        cur = by_id[cur.prev_id][1]
    return False


def thread_frames(doc: Document) -> int:
    """Set next_id/prev_id on continued frames. Returns the number of links made."""
    by_id = {f.frame_id: (pg, f) for pg in doc.pages for f in pg.frames}
    links = 0
    for pi, page in enumerate(doc.pages):
        frames = sorted((f for f in page.frames if not f.angle), key=lambda f: (round(f.x0 / 20), f.y0))
        for a in frames:
            if not (a.ends_full or a.ends_open) or a.next_id:
                continue
            cands = [b for b in page.frames if b is not a and _compatible(a, b)]
            below = [b for b in cands if abs(b.x0 - a.x0) < 4 and b.y0 >= a.y1 - 2]
            right = [b for b in cands if b.x0 > a.x0 + 0.5 * (a.x1 - a.x0) and b.y0 < a.y1]
            pick = None
            if below:
                pick = min(below, key=lambda b: b.y0)
            elif right:
                pick = min(right, key=lambda b: (b.x0, b.y0))
            elif pi + 1 < len(doc.pages) and doc.pages[pi + 1].number == page.number + 1:
                later_right = [b for b in page.frames if b is not a and not b.angle and b.x0 > a.x1 - 4 and b.y0 < a.y1]
                if not later_right:          # only the last column on a page continues overleaf
                    nxt = [b for b in doc.pages[pi + 1].frames if _compatible(a, b)]
                    if nxt:
                        pick = min(nxt, key=lambda b: (round(b.x0 / 20), b.y0))
            if pick is not None and not _chain_has(a, pick.frame_id, by_id):
                a.next_id, pick.prev_id = pick.frame_id, a.frame_id
                links += 1
    return links


def chains(doc: Document) -> list[list[TextFrame]]:
    """Every story as its ordered list of frames (unthreaded frames are chains of one)."""
    by_id = {f.frame_id: f for pg in doc.pages for f in pg.frames}
    out = []
    for pg in doc.pages:
        for f in pg.frames:
            if f.prev_id and f.prev_id in by_id:
                continue
            chain, cur, seen = [f], f, {f.frame_id}
            while cur.next_id and cur.next_id in by_id and cur.next_id not in seen:
                cur = by_id[cur.next_id]
                chain.append(cur)
                seen.add(cur.frame_id)
            out.append(chain)
    return out


def story_paragraphs(chain: list[TextFrame]) -> list[Paragraph]:
    """The story's paragraphs, re-joining a paragraph that was split across two frames."""
    from .parser import _compact, _join

    paras: list[Paragraph] = []
    for i, fr in enumerate(chain):
        mine = [copy.deepcopy(p) for p in fr.paragraphs]
        if i and paras and mine and (chain[i - 1].ends_open or fr.starts_open):
            head = paras[-1]
            first = mine.pop(0)
            runs = head.runs
            _join(runs, first.runs, " ")
            head.runs = _compact(runs)
        paras.extend(mine)
    return paras
