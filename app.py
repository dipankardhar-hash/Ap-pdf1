"""PDF → InDesign Studio — Streamlit app.  Developed by Dipankar Dhar."""
from __future__ import annotations

import io
import zipfile

import pymupdf
import streamlit as st
import streamlit.components.v1 as components

from pdf2idml.about import APP_NAME, AUTHOR, COPYRIGHT, CREDIT, VERSION
from pdf2idml.convert import ConversionOptions, convert_pdf, report_csv
from pdf2idml.jsx import FINISH_SCRIPT
from pdf2idml.parser import PDFPasswordError
from pdf2idml.preview import page_svg

st.set_page_config(page_title=APP_NAME, page_icon="📐", layout="wide")

st.markdown("""
<style>
.block-container {padding-top: 1.6rem;}
.hero {background: linear-gradient(90deg,#0f172a,#1e3a8a); color:#fff; padding:18px 24px; border-radius:14px; margin-bottom:14px}
.hero h1 {color:#fff; font-size:1.7rem; margin:0}
.hero p {color:#cbd5e1; margin:4px 0 0 0}
.credit {color:#64748b; font-size:0.85rem}
.pill {display:inline-block; padding:2px 10px; border-radius:999px; font-size:0.8rem; margin-right:6px}
.ok {background:#dcfce7; color:#166534} .warn {background:#fef3c7; color:#92400e} .bad {background:#fee2e2; color:#991b1b}
</style>
""", unsafe_allow_html=True)

st.markdown(f"""<div class="hero"><h1>{APP_NAME}</h1>
<p>Turn PDFs into editable Adobe InDesign files (.idml) with real paragraphs, styles, CMYK colour and embedded images.</p>
<p class="credit" style="color:#93c5fd">{CREDIT} · v{VERSION}</p></div>""", unsafe_allow_html=True)

# ---------------------------------------------------------------- sidebar options
with st.sidebar:
    st.header("Settings")
    st.caption("Defaults suit most documents.")
    with st.expander("Pages", expanded=True):
        page_range = st.text_input("Page range", "", placeholder="All pages, or e.g. 1-5, 8, 10-",
                                   help="Leave blank for every page. Up to 300 pages per conversion.")
        facing = st.checkbox("Facing pages (book spreads)", False,
                             help="Page 1 on the right, then left/right pairs, as in a book or magazine.")
        password = st.text_input("PDF password (if any)", "", type="password")
    with st.expander("Text", expanded=True):
        rebuild = st.checkbox("Rebuild paragraphs", True,
                              help="Joins PDF lines into flowing paragraphs and removes line-end hyphens.")
        auto_styles = st.checkbox("Create paragraph & character styles", True,
                                  help="Body, Heading 1, Heading 2… so you can restyle the whole document at once.")
        auto_grow = st.checkbox("Frames grow to fit text", True,
                                help="Prevents overset text when InDesign substitutes a font.")
        thread = st.checkbox("Link columns & pages (threading)", True,
                             help="When text runs on into the next column or page, the frames are linked into one "
                                  "story so edits flow through them, as in the original layout.")
        tables = st.checkbox("Convert ruled tables to InDesign tables", True,
                             help="Tables drawn with lines become real InDesign tables with merged cells, "
                                  "cell colours and borders.")
    with st.expander("Colour & images", expanded=False):
        keep_cmyk = st.checkbox("Keep original CMYK colours", True)
        map_black = st.checkbox("Pure black text → [Black] swatch", True)
        keep_alpha = st.checkbox("Keep image transparency", True)
        profile = st.selectbox("Document CMYK profile",
                               ["Coated FOGRA39 (ISO 12647-2:2004)", "U.S. Web Coated (SWOP) v2",
                                "Japan Color 2001 Coated", "Uncoated FOGRA29 (ISO 12647-2:2004)"])
    with st.expander("Checking aids", expanded=False):
        ref_layer = st.checkbox("Add hidden reference layer (picture of each PDF page)", True)
        ref_dpi = st.select_slider("Reference picture quality (dpi)", [72, 96, 150], value=96)
        fallback = st.checkbox("Place pages with unreadable text as images", True,
                               help="Some PDFs (often older Bengali/Hindi ones) store text without "
                                    "character codes. Such text would come out as garbage.")
    st.divider()
    st.markdown(f"<div class='credit'>{COPYRIGHT}<br>{CREDIT}</div>", unsafe_allow_html=True)

opts = ConversionOptions(page_range=page_range, rebuild_paragraphs=rebuild, auto_styles=auto_styles,
                         auto_grow_frames=auto_grow, preserve_cmyk=keep_cmyk, map_black=map_black,
                         keep_transparency=keep_alpha, facing_pages=facing, reference_layer=ref_layer,
                         reference_dpi=ref_dpi, image_fallback_unreadable=fallback, cmyk_profile=profile,
                         password=password, detect_tables=tables, thread_frames=thread)

# ---------------------------------------------------------------- upload
files = st.file_uploader("Upload one or more PDF files", type=["pdf"], accept_multiple_files=True)
go = st.button("Convert to InDesign", type="primary", disabled=not files)

if go and files:
    results, errors = [], []
    bar = st.progress(0.0, text="Starting…")
    for fi, up in enumerate(files):
        data = up.getvalue()

        def prog(k, n, msg, fi=fi):
            share = (fi + (k / max(n, 1))) / len(files)
            bar.progress(min(share, 1.0), text=f"{up.name}: {msg}")

        try:
            if not data.lstrip()[:5].startswith(b"%PDF"):
                raise ValueError("This does not look like a PDF file.")
            res = convert_pdf(data, up.name, opts, progress=prog)
            results.append((res, data))
        except PDFPasswordError as e:
            errors.append(f"**{up.name}** — {e}")
        except ValueError as e:
            errors.append(f"**{up.name}** — {e}")
        except Exception as e:  # keep the app alive for the other files
            errors.append(f"**{up.name}** — could not be converted ({type(e).__name__}: {e}).")
    bar.progress(1.0, text="Done")
    st.session_state["results"] = results
    st.session_state["errors"] = errors

results = st.session_state.get("results", [])
for e in st.session_state.get("errors", []):
    st.error(e)

if not results:
    st.info("Upload a PDF and press **Convert to InDesign**. You'll get an .idml file that opens in any "
            "InDesign version from CS4 onwards, plus a one-click script that saves it as .indd.")
    c1, c2, c3 = st.columns(3)
    c1.markdown("**Editable text**  \nLines are rebuilt into paragraphs; headings and body get their own styles.")
    c2.markdown("**Print-ready colour**  \nCMYK colours from the PDF stay CMYK; black text uses the Black swatch.")
    c3.markdown("**Self-contained**  \nImages are embedded, so there are no missing links.")
    c4, c5, c6 = st.columns(3)
    c4.markdown("**Real tables**  \nRuled tables become InDesign tables with merged cells, fills and borders.")
    c5.markdown("**Linked text**  \nColumns and pages are threaded, so edits flow through the whole story.")
    c6.markdown("**Faithful artwork**  \nCropped photo shapes, transparency and gradients are kept.")
    st.markdown(f"<p class='credit' style='text-align:center;margin-top:40px'>{COPYRIGHT}</p>", unsafe_allow_html=True)
    st.stop()

# ---------------------------------------------------------------- batch download
if len(results) > 1:
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as z:
        for res, _ in results:
            z.writestr(f"{res.stem}.idml", res.idml.data)
        z.writestr("Finish_in_InDesign.jsx", FINISH_SCRIPT)
    st.success(f"{len(results)} files converted.")
    st.download_button("⬇ Download all (.zip with every .idml + InDesign script)", zbuf.getvalue(),
                       "InDesign_conversions.zip", "application/zip", type="primary")
    st.dataframe([{"File": r.document.source_name, "Pages": r.stats["pages"], "Words": r.stats["words"],
                   "Styles": r.stats["paragraph_styles"], "Images": r.stats["images"],
                   "Check": "passed" if r.validation["valid"] else "problems",
                   "Warnings": len(r.warnings)} for r, _ in results], width="stretch", hide_index=True)

names = [r.document.source_name for r, _ in results]
pick = st.selectbox("Show details for", names) if len(results) > 1 else names[0]
res, pdf_bytes = results[names.index(pick)]
s = res.stats

# ---------------------------------------------------------------- single-file results
check = "<span class='pill ok'>Package check passed</span>" if res.validation["valid"] else \
        "<span class='pill bad'>Package check found problems</span>"
mode = "<span class='pill ok'>CMYK print colours kept</span>" if s["print_mode"] else \
       "<span class='pill warn'>RGB document</span>"
st.markdown(f"### {res.document.source_name} {check}{mode}", unsafe_allow_html=True)

m = st.columns(6)
m[0].metric("Pages", s["pages"])
m[1].metric("Text frames", s["text_frames"])
m[2].metric("Paragraphs", s["paragraphs"])
m[3].metric("Words", f"{s['words']:,}")
m[4].metric("Styles", f"{s['paragraph_styles']} + {s['character_styles']}")
m[5].metric("Images", s["images"])
extras = []
if s.get("tables"):
    extras.append(f"🟩 {s['tables']} table(s) converted")
if s.get("threaded_links"):
    extras.append(f"🟧 {s['threaded_links']} frame link(s) — text flows between columns/pages")
if s.get("clipped_images"):
    extras.append(f"✂ {s['clipped_images']} image(s) keep their cropped shape")
if s.get("gradients"):
    extras.append(f"🌈 {s['gradients']} gradient(s) placed as images")
if extras:
    st.caption("  ·  ".join(extras))

d1, d2, d3 = st.columns(3)
d1.download_button("⬇ InDesign file (.idml)", res.idml.data, f"{res.stem}.idml",
                   "application/vnd.adobe.indesign-idml-package", type="primary", width="stretch")
d2.download_button("⬇ Finish-in-InDesign script (.jsx)", FINISH_SCRIPT.encode("utf-8"), "Finish_in_InDesign.jsx",
                   "text/javascript", width="stretch",
                   help="Opens the .idml, enlarges any overflowing frames, lists missing fonts and saves .indd.")
d3.download_button("⬇ Page report (.csv)", report_csv(res), f"{res.stem}_report.csv", "text/csv",
                   width="stretch")

if res.warnings:
    with st.expander(f"⚠ {len(res.warnings)} thing(s) to check", expanded=True):
        for w in res.warnings:
            st.markdown(f"- {w}")

tab_prev, tab_styles, tab_pages, tab_check, tab_help = st.tabs(
    ["Preview", "Styles, fonts & colours", "Pages", "Check", "How to open in InDesign"])

with tab_prev:
    pages = res.document.pages
    labels = [f"Page {p.number}" for p in pages]
    sel = st.selectbox("Page", labels, key="prev_page") if len(pages) > 1 else labels[0]
    page = pages[labels.index(sel)]
    show_frames = st.toggle("Show frame outlines", True,
                            help="Blue = text frame · Orange = linked (threaded) frame · Green = table")
    c1, c2 = st.columns(2)
    with c1:
        st.caption("Original PDF")
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        if doc.needs_pass:
            doc.authenticate(opts.password)
        pg = doc[page.number - 1]
        if pg.rotation:
            pg.remove_rotation()
        st.image(pg.get_pixmap(dpi=110).tobytes("png"), width="stretch")
        doc.close()
    with c2:
        st.caption("Converted (approximate — text reflows with browser fonts)")
        svg = page_svg(page, show_frames)
        h = int(560 * page.height / max(page.width, 1))
        components.html(f"<div style='width:100%;max-width:560px;aspect-ratio:{page.width:.1f}/{page.height:.1f};"
                        f"margin:0 auto;border:1px solid #e2e8f0'>{svg}</div>",
                        height=h + 12, scrolling=False)
    for n in page.notes:
        st.warning(n)

with tab_styles:
    st.subheader("Paragraph styles")
    st.dataframe([{"Style": p.name, "Font": p.family, "Font style": p.style, "Size (pt)": p.size,
                   "Leading": p.leading, "Colour": p.color.name, "Alignment": p.align.replace("Left", "Left ")
                   .replace("Justified", "justified").strip(), "World-Ready": "yes" if p.world_ready else "",
                   "Characters": p.chars} for p in res.styles.paragraph], width="stretch", hide_index=True)
    if res.styles.character:
        st.caption("Character styles: " + ", ".join(c.name for c in res.styles.character))
    st.subheader("Fonts")
    st.dataframe([{"Font": f["family"], "Style": f["style"], "Characters": f["characters"],
                   "Usually installed": "yes" if f["common"] else "check"} for f in s["fonts"]],
                 width="stretch", hide_index=True)
    st.caption(f"Colours: {s['colours_cmyk']} CMYK, {s['colours_rgb']} RGB swatches.")

with tab_pages:
    st.dataframe([{"Page": p.number, "Size (pt)": f"{p.width:.0f} × {p.height:.0f}", "Frames": len(p.frames),
                   "Shapes": len(p.shapes), "Images": len(p.images), "Characters": p.char_count,
                   "Scanned": "yes" if p.scanned else "", "Placed as image": "yes" if p.replaced_by_image else "",
                   "Notes": " | ".join(p.notes)} for p in res.document.pages],
                 width="stretch", hide_index=True)

with tab_check:
    v = res.validation
    st.markdown(f"**{'Passed' if v['valid'] else 'Problems found'}** — {v['entries']} files in the package, "
                f"{v['stories']} stories ({v.get('threaded_stories', 0)} flowing through linked frames), "
                f"{v['text_frames']} text frames, {v.get('tables', 0)} tables (grid checked), "
                f"{v['images_ok']}/{v['images']} embedded images readable, "
                f"{v['references_checked']} internal references checked.")
    for i in v["issues"]:
        st.error(i)
    st.caption("This checks that the package is complete and every style, colour, layer and story it refers to "
               "exists. Fonts are checked by InDesign when you open the file.")

with tab_help:
    st.markdown(f"""
1. Download the **.idml** file and open it in InDesign (**File › Open**). Any version from CS4 onward works.
2. If InDesign lists missing fonts, choose replacements or install the fonts. Frames grow to fit, so nothing is lost.
3. The **Reference (original PDF)** layer is hidden and locked. Show it in the Layers panel to compare.
4. To save as **.indd** in one go (one file or a whole folder): copy **Finish_in_InDesign.jsx** into InDesign's
   Scripts folder (**Window › Utilities › Scripts**, right-click *User* › *Reveal in Explorer/Finder*), then
   double-click it in the Scripts panel.
5. Bengali, Hindi and other Indic text uses the **Adobe World-Ready Paragraph Composer** automatically.
6. Linked frames: choose **View › Extras › Show Text Threads** to see how the story flows between columns and pages.
7. Tables: click inside a converted table and use the **Table** panel or menu to edit rows, columns and cells.

<p class='credit'>{APP_NAME} v{VERSION} · {COPYRIGHT}</p>
""", unsafe_allow_html=True)

st.markdown(f"<hr><p class='credit' style='text-align:center'>{APP_NAME} v{VERSION} · {CREDIT}</p>",
            unsafe_allow_html=True)
