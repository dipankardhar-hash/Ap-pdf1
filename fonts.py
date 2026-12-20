"""Turn PDF font names into InDesign family + style names."""
from __future__ import annotations

import re

_SUBSET = re.compile(r"^[A-Z]{6}\+")

# PDF base-14 and common PostScript names -> (family, style) that Windows/InDesign users have.
_ALIASES = {
    "helvetica": ("Arial", "Regular"),
    "helvetica-bold": ("Arial", "Bold"),
    "helvetica-oblique": ("Arial", "Italic"),
    "helvetica-boldoblique": ("Arial", "Bold Italic"),
    "times-roman": ("Times New Roman", "Regular"),
    "times-bold": ("Times New Roman", "Bold"),
    "times-italic": ("Times New Roman", "Italic"),
    "times-bolditalic": ("Times New Roman", "Bold Italic"),
    "courier": ("Courier New", "Regular"),
    "courier-bold": ("Courier New", "Bold"),
    "courier-oblique": ("Courier New", "Italic"),
    "courier-boldoblique": ("Courier New", "Bold Italic"),
    "symbol": ("Symbol", "Regular"),
    "zapfdingbats": ("Wingdings", "Regular"),
}

_FAMILY_FIX = {
    "TimesNewRoman": "Times New Roman",
    "CourierNew": "Courier New",
    "TrebuchetMS": "Trebuchet MS",
    "SegoeUI": "Segoe UI",
    "OpenSans": "Open Sans",
    "SourceSansPro": "Source Sans Pro",
    "MinionPro": "Minion Pro",
    "MyriadPro": "Myriad Pro",
    "BookAntiqua": "Book Antiqua",
    "PalatinoLinotype": "Palatino Linotype",
    "CenturyGothic": "Century Gothic",
    "ArialNarrow": "Arial Narrow",
    "ArialBlack": "Arial Black",
}

# style words in the order InDesign names them
_WEIGHTS = [
    ("extralight", "ExtraLight"), ("ultralight", "ExtraLight"), ("thin", "Thin"),
    ("semilight", "SemiLight"), ("light", "Light"), ("book", "Book"),
    ("medium", "Medium"), ("semibold", "Semibold"), ("demibold", "Semibold"),
    ("demi", "Semibold"), ("extrabold", "ExtraBold"), ("ultrabold", "ExtraBold"),
    ("heavy", "Heavy"), ("black", "Black"), ("bold", "Bold"),
]
_WIDTHS = [("condensed", "Condensed"), ("cond", "Condensed"), ("narrow", "Narrow"),
           ("extended", "Extended"), ("expanded", "Expanded")]


def strip_subset(name: str) -> str:
    return _SUBSET.sub("", name or "")


def _split_camel(s: str) -> str:
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s)
    s = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", s)
    return s.strip()


def parse_font(raw: str, bold_flag: bool = False, italic_flag: bool = False) -> tuple[str, str]:
    """Return (family, style) for a PDF font name such as 'ABCDEF+Arial-BoldItalicMT'."""
    name = strip_subset(raw).strip() or "Arial"
    key = name.lower()
    if key in _ALIASES:
        return _ALIASES[key]

    if "-" in name:
        fam, sty = name.split("-", 1)
    elif "," in name:
        fam, sty = name.split(",", 1)
    else:
        fam, sty = name, ""
        # names like "ArialBold" or "Calibri Bold"
        m = re.search(r"(Bold|Italic|Oblique|Light|Medium|Semibold|SemiBold|Black|Regular)+$", fam)
        if m and m.start() > 0:
            fam, sty = fam[: m.start()], fam[m.start():]

    fam = re.sub(r"(PSMT|PS|MT)$", "", fam.strip())
    fam = _FAMILY_FIX.get(fam, fam)
    if " " not in fam and re.search(r"[a-z][A-Z]", fam):
        fam = _split_camel(fam)
    fam = fam.replace("_", " ").strip() or "Arial"

    s = re.sub(r"(PSMT|MT)$", "", sty).lower()
    weight = ""
    for token, label in _WEIGHTS:
        if token in s:
            weight = label
            break
    width = ""
    for token, label in _WIDTHS:
        if token in s:
            width = label
            break
    italic = any(t in s for t in ("italic", "oblique", "slant", "ital", "it")) if s else False
    if s in ("it",):
        italic = True

    if bold_flag and not weight:
        weight = "Bold"
    if italic_flag:
        italic = True

    parts = [p for p in (width, weight) if p]
    if italic:
        parts.append("Italic")
    style = " ".join(parts) or "Regular"
    return fam, style


def is_complex_script(text: str) -> bool:
    """True for Indic, Arabic, Hebrew or Thai text, which needs the World-Ready composer."""
    for ch in text:
        o = ord(ch)
        if 0x0900 <= o <= 0x0DFF or 0x0590 <= o <= 0x06FF or 0x0E00 <= o <= 0x0E7F or 0xA8E0 <= o <= 0xA8FF:
            return True
    return False
