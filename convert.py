"""One call from PDF bytes to a checked IDML package plus a report."""
from __future__ import annotations

import csv
import io
from collections import Counter
from dataclasses import dataclass, field

from .about import APP_NAME, CREDIT, VERSION
from .idml import BuiltIDML, IDMLOptions, build_idml
from .model import Document
from .parser import ParseOptions, parse_pdf
from .styles import Stylesheet, build_styles
from .validate import validate_idml

# fonts found on a standard Windows + Adobe Creative Cloud install
COMMON_FONTS = {
    "Arial", "Arial Black", "Arial Narrow", "Times New Roman", "Courier New", "Calibri", "Cambria", "Candara",
    "Consolas", "Constantia", "Corbel", "Georgia", "Verdana", "Tahoma", "Trebuchet MS", "Segoe UI", "Symbol",
    "Wingdings", "Book Antiqua", "Palatino Linotype", "Century Gothic", "Garamond", "Impact", "Lucida Console",
    "Minion Pro", "Myriad Pro", "Adobe Garamond Pro", "Nirmala UI", "Vrinda", "Mangal", "Shonar Bangla",
    "Kohinoor Bangla", "Adobe Devanagari",
}


@dataclass
class ConversionOptions:
    page_range: str = ""
    rebuild_paragraphs: bool = True
    auto_styles: bool = True
    auto_grow_frames: bool = True
    preserve_cmyk: bool = True
    map_black: bool = True
    keep_transparency: bool = True
    facing_pages: bool = False
    reference_layer: bool = True
    reference_dpi: int = 96
    image_fallback_unreadable: bool = True
    cmyk_profile: str = "Coated FOGRA39 (ISO 12647-2:2004)"
    password: str = ""
    max_pages: int = 300
    detect_tables: bool = True
    thread_frames: bool = True


@dataclass
class ConversionResult:
    document: Document
    styles: Stylesheet
    idml: BuiltIDML
    validation: dict
    stats: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    @property
    def stem(self) -> str:
        n = self.document.source_name
        return n[:-4] if n.lower().endswith(".pdf") else n


def _stats(doc: Document, sheet: Stylesheet, built: BuiltIDML) -> dict:
    fonts = Counter()
    colours = set()
    words = paras = frames = shapes = images = tables = clipped = gradients = 0
    for pg in doc.pages:
        frames += len(pg.frames)
        tables += len(pg.tables)
        clipped += sum(1 for im in pg.images if im.clip_subpaths)
        gradients += sum(1 for im in pg.images if im.label == "Gradient")
        shapes += len(pg.shapes)
        images += len(pg.images)
        for s in pg.shapes:
            for c in (s.fill, s.stroke):
                if c is not None:
                    colours.add(c)
        for fr in pg.frames:
            for p in fr.paragraphs:
                paras += 1
                words += len(p.text.split())
                for r in p.runs:
                    fonts[(r.family, r.style)] += len(r.text)
                    colours.add(r.color)
    return {
        "pages": len(doc.pages),
        "pages_in_pdf": doc.page_count_total,
        "text_frames": frames,
        "paragraphs": paras,
        "words": words,
        "paragraph_styles": len(sheet.paragraph),
        "character_styles": len(sheet.character),
        "shapes": shapes,
        "images": images,
        "tables": tables,
        "threaded_links": int(doc.metadata.get("threaded_links", 0)),
        "clipped_images": clipped,
        "gradients": gradients,
        "colours_cmyk": sum(1 for c in colours if c.space == "CMYK"),
        "colours_rgb": sum(1 for c in colours if c.space == "RGB"),
        "print_mode": doc.print_mode,
        "fonts": [{"family": fam, "style": sty, "characters": n, "common": fam in COMMON_FONTS}
                  for (fam, sty), n in fonts.most_common()],
        "idml_bytes": len(built.data),
    }


def convert_pdf(pdf_bytes: bytes, filename: str, opts: ConversionOptions | None = None,
                progress=None) -> ConversionResult:
    opts = opts or ConversionOptions()
    popts = ParseOptions(page_range=opts.page_range, rebuild_paragraphs=opts.rebuild_paragraphs,
                         preserve_cmyk=opts.preserve_cmyk, map_black=opts.map_black,
                         keep_transparency=opts.keep_transparency, reference_layer=opts.reference_layer,
                         reference_dpi=opts.reference_dpi,
                         image_fallback_unreadable=opts.image_fallback_unreadable,
                         password=opts.password, max_pages=opts.max_pages,
                         detect_tables=opts.detect_tables, thread_frames=opts.thread_frames)
    doc = parse_pdf(pdf_bytes, filename, popts, progress=progress)
    if progress:
        progress(1, 1, "Building styles and the IDML package")
    sheet = build_styles(doc, opts.auto_styles)
    built = build_idml(doc, sheet, IDMLOptions(facing_pages=opts.facing_pages,
                                               auto_grow_frames=opts.auto_grow_frames,
                                               cmyk_profile=opts.cmyk_profile))
    report = validate_idml(built.data)
    stats = _stats(doc, sheet, built)
    warnings = []
    for pg in doc.pages:
        for note in pg.notes:
            warnings.append(f"Page {pg.number}: {note}")
    uncommon = [f["family"] for f in stats["fonts"] if not f["common"]]
    if uncommon:
        names = ", ".join(sorted(set(uncommon))[:8])
        warnings.append(f"Fonts that may not be installed on your PC: {names}. InDesign will ask to replace them.")
    if not report["valid"]:
        warnings.append("The package check found problems; see the Check tab.")
    return ConversionResult(document=doc, styles=sheet, idml=built, validation=report, stats=stats, warnings=warnings)


def report_csv(res: ConversionResult) -> bytes:
    """Page-by-page report for a spreadsheet."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([f"{APP_NAME} {VERSION} - {CREDIT}"])
    w.writerow(["Source", res.document.source_name])
    w.writerow([])
    w.writerow(["Page", "Width pt", "Height pt", "Text frames", "Paragraphs", "Shapes", "Images",
                "Characters", "Unmapped characters", "Scanned", "Placed as image", "Notes"])
    for pg in res.document.pages:
        w.writerow([pg.number, round(pg.width, 1), round(pg.height, 1), len(pg.frames),
                    sum(len(f.paragraphs) for f in pg.frames), len(pg.shapes), len(pg.images),
                    pg.char_count, pg.unreadable_chars, "yes" if pg.scanned else "",
                    "yes" if pg.replaced_by_image else "", " | ".join(pg.notes)])
    return buf.getvalue().encode("utf-8-sig")
