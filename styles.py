"""Group repeated formatting into named paragraph and character styles."""
from __future__ import annotations

import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .model import Color, Document, Paragraph, Run

MAX_PARA_STYLES = 30


@dataclass
class ParaStyle:
    sid: str                 # IDML Self, e.g. "ParagraphStyle/Body"
    name: str
    family: str
    style: str
    size: float
    color: Color
    leading: float
    align: str
    space_before: float
    world_ready: bool
    chars: int = 0


@dataclass
class CharStyle:
    sid: str
    name: str
    font_style: str


@dataclass
class Stylesheet:
    paragraph: list[ParaStyle] = field(default_factory=list)
    character: list[CharStyle] = field(default_factory=list)
    by_id: dict = field(default_factory=dict)
    char_by_fontstyle: dict = field(default_factory=dict)
    default_family: str = "Arial"


def _sig(p: Paragraph) -> tuple:
    r = p.dominant_run()
    return (r.family, r.style, round(r.size * 2) / 2, r.color)


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9 _()\-]", "", name).strip() or "Style"


def build_styles(doc: Document, auto_styles: bool = True) -> Stylesheet:
    paras: list[Paragraph] = [p for pg in doc.pages for f in pg.frames for p in f.paragraphs]
    paras += [p for pg in doc.pages for tb in pg.tables for c in tb.cells for p in c.paragraphs]
    sheet = Stylesheet()
    if not paras:
        return sheet

    groups: dict = defaultdict(list)
    chars = Counter()
    for p in paras:
        s = _sig(p) if auto_styles else ("__all__",)
        groups[s].append(p)
        chars[s] += len(p.text)

    if not auto_styles:
        body = paras[0].dominant_run()
        ps = ParaStyle("ParagraphStyle/Body", "Body", body.family, body.style, body.size, body.color,
                       round(body.size * 1.2, 2), "LeftAlign", 0.0, any(p.world_ready for p in paras), chars[("__all__",)])
        sheet.paragraph.append(ps)
        sheet.by_id[ps.sid] = ps
        sheet.default_family = body.family
        for p in paras:
            p.style_id = ps.sid
        return sheet

    ranked = [s for s, _ in chars.most_common()]
    keep = ranked[:MAX_PARA_STYLES]
    body_sig = keep[0]
    body_size = body_sig[2]
    sheet.default_family = body_sig[0]

    def is_texty(s) -> bool:          # long running text is never a heading
        members = groups[s]
        return chars[s] / max(1, len(members)) > 120

    bigger = sorted({s[2] for s in keep if s[2] > body_size + 0.4 and not is_texty(s)}, reverse=True)
    smaller = sorted({s[2] for s in keep if s[2] < body_size - 0.4}, reverse=True)
    used_names: Counter = Counter()

    def name_for(s) -> str:
        fam, sty, size, col = s
        if s == body_sig:
            base = "Body"
        elif size > body_size + 0.4 and is_texty(s):
            base = f"Body {size:g}pt"
        elif size in bigger:
            base = f"Heading {bigger.index(size) + 1}"
        elif size in smaller:
            base = f"Small {smaller.index(size) + 1}"
        else:
            base = "Body " + (sty if sty != body_sig[1] else (fam if fam != body_sig[0] else "Alt"))
        used_names[base] += 1
        return _safe(base if used_names[base] == 1 else f"{base} ({used_names[base]})")

    sig_to_style: dict = {}
    for s in keep:
        members = groups[s]
        fam, sty, size, col = s
        leading = statistics.median(p.leading for p in members)
        align = Counter(p.align for p in members).most_common(1)[0][0]
        sb = statistics.median(p.space_before for p in members)
        wr = sum(p.world_ready for p in members) * 2 >= len(members)
        nm = name_for(s)
        ps = ParaStyle(sid=f"ParagraphStyle/{nm}", name=nm, family=fam, style=sty, size=size, color=col,
                       leading=round(leading, 2), align=align, space_before=round(sb, 2), world_ready=wr,
                       chars=chars[s])
        sheet.paragraph.append(ps)
        sheet.by_id[ps.sid] = ps
        sig_to_style[s] = ps

    # rare formats borrow the style closest in size; their runs carry local overrides
    for s in ranked[MAX_PARA_STYLES:]:
        nearest = min(keep, key=lambda k: (abs(k[2] - s[2]), k[0] != s[0]))
        sig_to_style[s] = sig_to_style[nearest]

    for s, members in groups.items():
        for p in members:
            p.style_id = sig_to_style[s].sid

    # character styles for runs that differ from their paragraph style only in weight/italic
    for p in paras:
        ps = sheet.by_id[p.style_id]
        for r in p.runs:
            if r.family == ps.family and abs(r.size - ps.size) < 0.05 and r.color == ps.color \
                    and r.style != ps.style and r.style not in sheet.char_by_fontstyle:
                cs = CharStyle(sid=f"CharacterStyle/{_safe(r.style)}", name=_safe(r.style), font_style=r.style)
                sheet.character.append(cs)
                sheet.char_by_fontstyle[r.style] = cs
    sheet.paragraph.sort(key=lambda x: (-x.size, -x.chars))
    return sheet
