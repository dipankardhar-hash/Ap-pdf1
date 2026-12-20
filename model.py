"""Data model shared by the parser, style builder and IDML writer."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass(frozen=True)
class Color:
    """A colour in its original space. CMYK values are 0-100, RGB values 0-255."""
    space: str                      # "CMYK" or "RGB"
    values: tuple

    @property
    def is_black(self) -> bool:
        if self.space == "CMYK":
            c, m, y, k = self.values
            return c == 0 and m == 0 and y == 0 and k == 100
        return self.values == (0, 0, 0)

    @property
    def is_white(self) -> bool:
        if self.space == "CMYK":
            return self.values == (0, 0, 0, 0)
        return self.values == (255, 255, 255)

    @property
    def name(self) -> str:
        if self.space == "CMYK":
            c, m, y, k = self.values
            return f"C={c:g} M={m:g} Y={y:g} K={k:g}"
        r, g, b = self.values
        return f"R={r} G={g} B={b}"

    @property
    def css(self) -> str:
        if self.space == "RGB":
            r, g, b = self.values
        else:
            c, m, y, k = (v / 100 for v in self.values)
            r, g, b = (round(255 * (1 - x) * (1 - k)) for x in (c, m, y))
        return f"#{r:02x}{g:02x}{b:02x}"


@dataclass
class Run:
    """A run of characters sharing one look."""
    text: str
    family: str
    style: str                      # InDesign font style name, e.g. "Bold Italic"
    size: float
    color: Color
    superscript: bool = False
    raw_font: str = ""


@dataclass
class Paragraph:
    runs: list[Run] = field(default_factory=list)
    align: str = "LeftAlign"        # LeftAlign / CenterAlign / RightAlign / LeftJustified
    leading: float = 12.0
    space_before: float = 0.0
    first_indent: float = 0.0
    left_indent: float = 0.0
    style_id: str = ""              # filled by the style builder
    world_ready: bool = False

    @property
    def text(self) -> str:
        return "".join(r.text for r in self.runs)

    def dominant_run(self) -> Run:
        best, best_len = self.runs[0], -1
        tally: dict = {}
        for r in self.runs:
            key = (r.family, r.style, round(r.size * 2) / 2, r.color)
            tally[key] = tally.get(key, 0) + len(r.text.strip())
            if tally[key] > best_len:
                best, best_len = r, tally[key]
        return best


@dataclass
class TextFrame:
    frame_id: str
    x0: float
    y0: float
    x1: float
    y1: float
    first_baseline_offset: float    # from frame top to first baseline
    paragraphs: list[Paragraph] = field(default_factory=list)
    angle: float = 0.0              # degrees, clockwise in page (y-down) space
    origin: tuple = (0.0, 0.0)      # rotation pivot for angled frames
    ends_open: bool = False         # last line runs full width mid-sentence (text continues elsewhere)
    starts_open: bool = False       # first line continues a sentence from elsewhere
    ends_full: bool = False         # last line runs the full width (the column is full)
    starts_flush: bool = False      # first line has no indent (it can continue a story)
    next_id: str = ""               # threading: frame_id of the next frame in the story
    prev_id: str = ""


@dataclass
class Shape:
    shape_id: str
    subpaths: list                  # list of (points, closed); point = (left, anchor, right)
    kind: str                       # "rect", "line", "poly"
    fill: Optional[Color]
    stroke: Optional[Color]
    stroke_width: float
    dashes: tuple = ()
    opacity: float = 1.0
    z: int = 0
    bbox: tuple = (0, 0, 0, 0)


@dataclass
class PlacedImage:
    image_id: str
    bbox: tuple                     # frame bounds on the page
    transform: tuple                # (a, b, c, d, e, f) unit image square -> page
    data: bytes
    ext: str                        # "jpg", "png", "psd"
    px_w: int
    px_h: int
    native_w: float                 # size in points at the file's own resolution
    native_h: float
    colorspace: str = "RGB"
    z: int = 0
    is_page_image: bool = False
    clip_subpaths: Optional[list] = None   # frame shape when the PDF clips the image (circle, rounded box…)
    label: str = ""                        # e.g. "Gradient"


@dataclass
class TableCell:
    row: int
    col: int
    rowspan: int = 1
    colspan: int = 1
    paragraphs: list[Paragraph] = field(default_factory=list)
    fill: Optional[Color] = None
    edges: dict = field(default_factory=dict)        # "top"/"bottom"/"left"/"right" -> stroke weight
    stroke: Optional[Color] = None
    insets: tuple = (2.0, 4.0, 2.0, 4.0)              # top, left, bottom, right
    valign: str = "TopAlign"


@dataclass
class Table:
    table_id: str
    x0: float
    y0: float
    x1: float
    y1: float
    col_widths: list[float] = field(default_factory=list)
    row_heights: list[float] = field(default_factory=list)
    cells: list[TableCell] = field(default_factory=list)


@dataclass
class Page:
    number: int                     # 1-based number in the source PDF
    width: float
    height: float
    frames: list[TextFrame] = field(default_factory=list)
    shapes: list[Shape] = field(default_factory=list)
    images: list[PlacedImage] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    reference_jpg: Optional[bytes] = None
    preview_png: Optional[bytes] = None
    char_count: int = 0
    unreadable_chars: int = 0
    scanned: bool = False
    replaced_by_image: bool = False
    rotated_from: int = 0
    notes: list[str] = field(default_factory=list)


@dataclass
class Document:
    source_name: str
    page_count_total: int
    pages: list[Page] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    print_mode: bool = False        # True when the PDF uses CMYK colour
