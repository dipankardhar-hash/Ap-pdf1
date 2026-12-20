# PDF → InDesign Studio

**Developed by Dipankar Dhar** · version 2.1.0

A Streamlit web app that converts PDF files into editable Adobe InDesign packages (`.idml`).
The `.idml` opens in every InDesign version from CS4 onward and can be saved as `.indd`
with the included one-click InDesign script.

## What it does

- **Flowing paragraphs** – PDF lines are rebuilt into real paragraphs; hyphens at line ends are removed.
- **Automatic styles** – repeated formatting becomes paragraph styles (Body, Heading 1 …) and character styles (Bold, Italic).
- **Print colour kept** – CMYK colours in the PDF stay CMYK swatches; pure black text uses the [Black] swatch.
- **Self-contained file** – images are embedded in the `.idml` (no missing links); JPEGs are copied untouched, transparency is kept.
- **Real tables** – ruled tables become InDesign tables with merged cells, cell colours and borders.
- **Linked text** – when text runs on into the next column or page, the frames are threaded into one story.
- **Faithful artwork** – drawing order, transparency, cropped image shapes (circles, rounded boxes), gradients,
  rotated text, superscripts, rotated pages and facing-page spreads.
- **Indic text** – Bengali, Hindi and other complex scripts use the Adobe World-Ready Paragraph Composer.
- **Honest about problem pages** – scanned pages and text without character codes are detected and reported; unreadable pages can be placed as images.
- **Reference layer** – a hidden, locked picture of every PDF page for side-by-side checking in InDesign.
- **Package check** – every converted file is checked for structure and internal references before download.
- **Batch conversion** – upload several PDFs and download one ZIP.

## Deploy on Streamlit Community Cloud

1. Create a new **public** GitHub repository and upload every file and folder from this package
   (keep the folder layout: `app.py`, `requirements.txt`, `pdf2idml/`, `.streamlit/` …).
2. Go to <https://share.streamlit.io>, click **Create app**, pick the repository, branch `main`,
   and main file `app.py`. Under **Advanced settings** choose Python 3.12.
3. Click **Deploy**. The first build takes a few minutes.

## Run locally

```bash
pip install -r requirements.txt
streamlit run app.py
```

## Files

| Path | Purpose |
|---|---|
| `app.py` | The Streamlit user interface |
| `pdf2idml/parser.py` | Reads the PDF (PyMuPDF): paragraphs, shapes, images, page checks |
| `pdf2idml/colors.py` | Recovers original CMYK / gray colour values |
| `pdf2idml/fonts.py` | Maps PDF font names to InDesign family + style |
| `pdf2idml/styles.py` | Builds paragraph and character styles |
| `pdf2idml/tables.py` | Finds ruled tables and builds cells, spans, fills and borders |
| `pdf2idml/flow.py` | Links (threads) text frames across columns and pages |
| `pdf2idml/idml.py` | Writes the IDML package |
| `pdf2idml/validate.py` | Checks the package before download |
| `pdf2idml/jsx.py` | The Finish-in-InDesign script (.jsx) |
| `pdf2idml/preview.py` | In-browser preview of converted pages |

## Limits

Gradients are placed as high-resolution images rather than editable gradient swatches; patterns and
clipped vector artwork are not converted (compare with the reference layer). Tables drawn without
ruling lines stay as text frames. Text in scanned pages is not recognised (no OCR yet). Fonts must
be installed on the computer that opens the file. Up to 300 pages and 100 MB per PDF.

## Licence

© 2026 Dipankar Dhar. This program is free software licensed under the GNU Affero General Public
License v3 (see `LICENSE`), as required by its PDF engine, PyMuPDF (© Artifex Software, AGPL-3.0).
Adobe and InDesign are trademarks of Adobe Inc.; this project is not affiliated with Adobe.
