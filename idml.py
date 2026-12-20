"""Write a Document as an Adobe InDesign IDML package (opens in InDesign CS4 and later)."""
from __future__ import annotations

import base64
import io
import math
import re
import zipfile
from dataclasses import dataclass, field
from xml.sax.saxutils import escape, quoteattr

from PIL import Image

from .parser import _native_size as native_size
from .flow import chains, story_paragraphs
from .model import Color, Document, Page, Paragraph, PlacedImage, Run, Shape, Table, TextFrame
from .styles import Stylesheet

DOM = "18.0"
AID = '<?aid style="50" type="document" readerVersion="6.0" featureSet="257" product="18.0(124)" ?>'
NS = 'xmlns:idPkg="http://ns.adobe.com/AdobeInDesign/idml/1.0/packaging"'
HDR = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
MIMETYPE = b"application/vnd.adobe.indesign-idml-package"

LAYER_TEXT = LAYER_ART = "u_layer_content"
LAYER_REF = "u_layer_ref"
WORLD_READY = "$ID/HL Composer Optyca"

_BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


@dataclass
class IDMLOptions:
    facing_pages: bool = False
    auto_grow_frames: bool = True
    cmyk_profile: str = "Coated FOGRA39 (ISO 12647-2:2004)"
    rgb_profile: str = "sRGB IEC61966-2.1"


@dataclass
class BuiltIDML:
    data: bytes
    entries: list[str] = field(default_factory=list)
    stories: int = 0
    spreads: int = 0
    images: int = 0


def a(v) -> str:
    """Attribute value with quotes, escaped."""
    return quoteattr(str(v))


def t(v: str) -> str:
    return escape(_BAD_XML.sub("", v))


def f(n: float) -> str:
    s = f"{n:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


class _Ids:
    def __init__(self):
        self.n = 0

    def __call__(self, prefix="u") -> str:
        self.n += 1
        return f"{prefix}{self.n:x}"


# ------------------------------------------------------------------ colours

class _Swatches:
    def __init__(self):
        self.map: dict = {}

    def ref(self, c: Color | None) -> str:
        if c is None:
            return "Swatch/None"
        if c.space == "CMYK" and c.values == (0, 0, 0, 100):
            return "Color/Black"
        if c.is_white:
            return "Color/Paper"
        if c not in self.map:
            vals = "_".join(f(v) for v in c.values).replace(".", "p").replace("-", "m")
            self.map[c] = f"Color/u_{c.space.lower()}_{vals}"
        return self.map[c]

    def xml(self) -> str:
        out = []
        for c, sid in self.map.items():
            vals = " ".join(f(v) for v in c.values)
            out.append(f'  <Color Self={a(sid)} Model="Process" Space="{c.space}" ColorValue="{vals}" '
                       f'ColorOverride="Normal" BaseColor="n" SpotInkAlias="false" SpotInkName="" '
                       f'Name={a(c.name)} ColorEditable="true" ColorRemovable="true" Visible="true"/>')
        return "\n".join(out)


def _stroke_type(dashes: tuple, width: float) -> str:
    if not dashes:
        return "StrokeStyle/$ID/Solid"
    dash = dashes[0]
    gap = dashes[1] if len(dashes) > 1 else dash
    if dash <= max(1.2 * width, 1.0):
        return "StrokeStyle/$ID/Canned Dotted"
    if abs(dash - gap) / max(dash, gap) < 0.25:
        return "StrokeStyle/$ID/Canned Dashed 4x4"
    return "StrokeStyle/$ID/Canned Dashed 3x2"


# ------------------------------------------------------------------ resources

def _graphic_xml(sw: _Swatches) -> str:
    return f"""{HDR}<idPkg:Graphic {NS} DOMVersion="{DOM}">
  <Color Self="Color/Black" Model="Process" Space="CMYK" ColorValue="0 0 0 100" ColorOverride="Specialblack" BaseColor="n" SpotInkAlias="false" SpotInkName="" Name="Black" ColorEditable="false" ColorRemovable="false" Visible="true"/>
  <Color Self="Color/Paper" Model="Process" Space="CMYK" ColorValue="0 0 0 0" ColorOverride="Specialpaper" BaseColor="n" SpotInkAlias="false" SpotInkName="" Name="Paper" ColorEditable="true" ColorRemovable="false" Visible="true"/>
  <Color Self="Color/Registration" Model="Registration" Space="CMYK" ColorValue="100 100 100 100" ColorOverride="Specialregistration" BaseColor="n" SpotInkAlias="false" SpotInkName="" Name="Registration" ColorEditable="false" ColorRemovable="false" Visible="true"/>
{sw.xml()}
  <Ink Self="Ink/$ID/Process Cyan" Name="$ID/Process Cyan" IsProcessInk="true" AliasInkName="" Angle="75" ConvertToProcess="false" Frequency="70" NeutralDensity="0.61" PrintInk="true" TrapOrder="1" InkType="Normal"/>
  <Ink Self="Ink/$ID/Process Magenta" Name="$ID/Process Magenta" IsProcessInk="true" AliasInkName="" Angle="15" ConvertToProcess="false" Frequency="70" NeutralDensity="0.76" PrintInk="true" TrapOrder="2" InkType="Normal"/>
  <Ink Self="Ink/$ID/Process Yellow" Name="$ID/Process Yellow" IsProcessInk="true" AliasInkName="" Angle="0" ConvertToProcess="false" Frequency="70" NeutralDensity="0.16" PrintInk="true" TrapOrder="3" InkType="Normal"/>
  <Ink Self="Ink/$ID/Process Black" Name="$ID/Process Black" IsProcessInk="true" AliasInkName="" Angle="45" ConvertToProcess="false" Frequency="70" NeutralDensity="1.7" PrintInk="true" TrapOrder="4" InkType="Normal"/>
  <Swatch Self="Swatch/None" Name="None" ColorEditable="false" ColorRemovable="false" Visible="true" SwatchCreatorID="7937"/>
  <StrokeStyle Self="StrokeStyle/$ID/Solid" Name="$ID/Solid"/>
  <StrokeStyle Self="StrokeStyle/$ID/Canned Dashed 3x2" Name="$ID/Canned Dashed 3x2"/>
  <StrokeStyle Self="StrokeStyle/$ID/Canned Dashed 4x4" Name="$ID/Canned Dashed 4x4"/>
  <StrokeStyle Self="StrokeStyle/$ID/Canned Dotted" Name="$ID/Canned Dotted"/>
</idPkg:Graphic>
"""


def _styles_xml(sheet: Stylesheet, sw: _Swatches) -> str:
    default_font = t(sheet.default_family)
    ps_xml = []
    for ps in sheet.paragraph:
        comp = f' Composer="{WORLD_READY}"' if ps.world_ready else ""
        sb = f' SpaceBefore="{f(ps.space_before)}"' if ps.space_before else ""
        ps_xml.append(
            f'    <ParagraphStyle Self={a(ps.sid)} Name={a(ps.name)} Imported="false" NextStyle={a(ps.sid)} '
            f'KeyboardShortcut="0 0" FontStyle={a(ps.style)} PointSize="{f(ps.size)}" '
            f'FillColor={a(sw.ref(ps.color))} Justification="{ps.align}"{sb}{comp}>\n'
            f'      <Properties>\n'
            f'        <BasedOn type="object">ParagraphStyle/$ID/NormalParagraphStyle</BasedOn>\n'
            f'        <Leading type="unit">{f(ps.leading)}</Leading>\n'
            f'        <AppliedFont type="string">{t(ps.family)}</AppliedFont>\n'
            f'      </Properties>\n'
            f'    </ParagraphStyle>')
    cs_xml = [f'    <CharacterStyle Self={a(cs.sid)} Name={a(cs.name)} Imported="false" KeyboardShortcut="0 0" '
              f'FontStyle={a(cs.font_style)}>\n'
              f'      <Properties>\n        <BasedOn type="string">$ID/[No character style]</BasedOn>\n'
              f'      </Properties>\n    </CharacterStyle>' for cs in sheet.character]
    return f"""{HDR}<idPkg:Styles {NS} DOMVersion="{DOM}">
  <RootCharacterStyleGroup Self="u_csg">
    <CharacterStyle Self="CharacterStyle/$ID/[No character style]" Imported="false" Name="$ID/[No character style]"/>
{chr(10).join(cs_xml)}
  </RootCharacterStyleGroup>
  <RootParagraphStyleGroup Self="u_psg">
    <ParagraphStyle Self="ParagraphStyle/$ID/[No paragraph style]" Name="$ID/[No paragraph style]" Imported="false" NextStyle="ParagraphStyle/$ID/[No paragraph style]" KeyboardShortcut="0 0"/>
    <ParagraphStyle Self="ParagraphStyle/$ID/NormalParagraphStyle" Name="$ID/NormalParagraphStyle" Imported="false" NextStyle="ParagraphStyle/$ID/NormalParagraphStyle" KeyboardShortcut="0 0" FontStyle="Regular" PointSize="12" FillColor="Color/Black">
      <Properties>
        <BasedOn type="string">$ID/[No paragraph style]</BasedOn>
        <AppliedFont type="string">{default_font}</AppliedFont>
      </Properties>
    </ParagraphStyle>
{chr(10).join(ps_xml)}
  </RootParagraphStyleGroup>
  <RootCellStyleGroup Self="u_cellsg">
    <CellStyle Self="CellStyle/$ID/[None]" AppliedParagraphStyle="ParagraphStyle/$ID/[No paragraph style]" Name="$ID/[None]"/>
  </RootCellStyleGroup>
  <RootTableStyleGroup Self="u_tsg">
    <TableStyle Self="TableStyle/$ID/[No table style]" Name="$ID/[No table style]"/>
    <TableStyle Self="TableStyle/$ID/[Basic Table]" Name="$ID/[Basic Table]"/>
  </RootTableStyleGroup>
  <RootObjectStyleGroup Self="u_osg">
    <ObjectStyle Self="ObjectStyle/$ID/[None]" Name="$ID/[None]" AppliedParagraphStyle="ParagraphStyle/$ID/[No paragraph style]" FillColor="Swatch/None" StrokeColor="Swatch/None" StrokeWeight="0"/>
    <ObjectStyle Self="ObjectStyle/$ID/[Normal Graphics Frame]" Name="$ID/[Normal Graphics Frame]" FillColor="Swatch/None" StrokeColor="Swatch/None" StrokeWeight="0"/>
    <ObjectStyle Self="ObjectStyle/$ID/[Normal Text Frame]" Name="$ID/[Normal Text Frame]" FillColor="Swatch/None" StrokeColor="Swatch/None" StrokeWeight="0"/>
  </RootObjectStyleGroup>
</idPkg:Styles>
"""


def _preferences_xml(doc: Document, opts: IDMLOptions) -> str:
    p0 = doc.pages[0]
    return f"""{HDR}<idPkg:Preferences {NS} DOMVersion="{DOM}">
  <DocumentPreference PageHeight="{f(p0.height)}" PageWidth="{f(p0.width)}" PagesPerDocument="{len(doc.pages)}" FacingPages="{'true' if opts.facing_pages else 'false'}" DocumentBleedTopOffset="0" DocumentBleedBottomOffset="0" DocumentBleedInsideOrLeftOffset="0" DocumentBleedOutsideOrRightOffset="0" DocumentBleedUniformSize="true" SlugTopOffset="0" SlugBottomOffset="0" SlugInsideOrLeftOffset="0" SlugRightOrOutsideOffset="0" DocumentSlugUniformSize="false" PreserveLayoutWhenShuffling="true" AllowPageShuffle="true" OverprintBlack="true" PageBinding="LeftToRight" ColumnDirection="Horizontal" ColumnGuideLocked="true" MasterTextFrame="false" SnippetImportUsesOriginalLocation="false"/>
  <MarginPreference ColumnCount="1" ColumnGutter="12" Top="0" Bottom="0" Left="0" Right="0" ColumnDirection="Horizontal" ColumnsPositions="0 {f(p0.width)}"/>
  <ViewPreference HorizontalMeasurementUnits="Points" VerticalMeasurementUnits="Points" RulerOrigin="SpreadOrigin" ShowRulers="true" ShowFrameEdges="true" CursorKeyIncrement="1" GuideSnaptoZone="4" PointsPerInch="72"/>
</idPkg:Preferences>
"""


def _page_positions(pages: list[Page], facing: bool) -> list[list[tuple[Page, float, float]]]:
    """Group pages into spreads with each page's translation in spread coordinates."""
    spreads = []
    if not facing:
        for p in pages:
            spreads.append([(p, -p.width / 2, -p.height / 2)])
        return spreads
    rest = list(pages)
    first = rest.pop(0)
    spreads.append([(first, 0.0, -first.height / 2)])
    while rest:
        left = rest.pop(0)
        if rest:
            right = rest.pop(0)
            spreads.append([(left, -left.width, -left.height / 2), (right, 0.0, -right.height / 2)])
        else:
            spreads.append([(left, -left.width, -left.height / 2)])
    return spreads


def _page_xml(pid: str, p: Page, tx: float, ty: float, name: str, master: str) -> str:
    return (f'    <Page Self="{pid}" Name={a(name)} AppliedTrapPreset="TrapPreset/$ID/kDefaultTrapStyleName" '
            f'AppliedMaster="{master}" OverrideList="" TabOrder="" GridStartingPoint="TopOutside" UseMasterGrid="true" '
            f'GeometricBounds="0 0 {f(p.height)} {f(p.width)}" ItemTransform="1 0 0 1 {f(tx)} {f(ty)}" '
            f'MasterPageTransform="1 0 0 1 0 0">\n'
            f'      <Properties><PageColor type="enumeration">UseMasterColor</PageColor></Properties>\n'
            f'      <MarginPreference ColumnCount="1" ColumnGutter="12" Top="0" Bottom="0" Left="0" Right="0" '
            f'ColumnDirection="Horizontal" ColumnsPositions="0 {f(p.width)}"/>\n'
            f'    </Page>')


def _master_xml(doc: Document, opts: IDMLOptions) -> str:
    p0 = doc.pages[0]
    if opts.facing_pages:
        pages = [("u_mpL", -p0.width, "A"), ("u_mpR", 0.0, "A")]
    else:
        pages = [("u_mp", -p0.width / 2, "A")]
    body = "\n".join(
        f'    <Page Self="{pid}" Name="{nm}" AppliedTrapPreset="TrapPreset/$ID/kDefaultTrapStyleName" AppliedMaster="n" '
        f'OverrideList="" TabOrder="" GridStartingPoint="TopOutside" UseMasterGrid="false" '
        f'GeometricBounds="0 0 {f(p0.height)} {f(p0.width)}" ItemTransform="1 0 0 1 {f(tx)} {f(-p0.height / 2)}" '
        f'MasterPageTransform="1 0 0 1 0 0">\n'
        f'      <MarginPreference ColumnCount="1" ColumnGutter="12" Top="0" Bottom="0" Left="0" Right="0" '
        f'ColumnDirection="Horizontal" ColumnsPositions="0 {f(p0.width)}"/>\n    </Page>'
        for pid, tx, nm in pages)
    return f"""{HDR}<idPkg:MasterSpread {NS} DOMVersion="{DOM}">
  <MasterSpread Self="u_master" Name="A-Master" NamePrefix="A" BaseName="Master" ShowMasterItems="true" PageCount="{len(pages)}" OverriddenPageItemProps="" PrimaryTextFrame="n" ItemTransform="1 0 0 1 0 0">
{body}
  </MasterSpread>
</idPkg:MasterSpread>
"""


# ------------------------------------------------------------------ page items

def _path_xml(subpaths) -> str:
    out = ['      <Properties>\n        <PathGeometry>']
    for pts, closed in subpaths:
        out.append(f'          <GeometryPathType PathOpen="{"false" if closed else "true"}">\n            <PathPointArray>')
        for left, anchor, right in pts:
            out.append(f'              <PathPointType Anchor="{f(anchor[0])} {f(anchor[1])}" '
                       f'LeftDirection="{f(left[0])} {f(left[1])}" RightDirection="{f(right[0])} {f(right[1])}"/>')
        out.append('            </PathPointArray>\n          </GeometryPathType>')
    out.append('        </PathGeometry>\n      </Properties>')
    return "\n".join(out)


def _rect_sub(x0, y0, x1, y1):
    pts = [(x0, y0), (x0, y1), (x1, y1), (x1, y0)]
    return [([(p, p, p) for p in pts], True)]


def _transparency(op: float) -> str:
    if op >= 0.999:
        return ""
    return f'\n      <TransparencySetting>\n        <BlendingSetting BlendMode="Normal" Opacity="{f(max(0.0, op) * 100)}"/>\n      </TransparencySetting>'


def _shape_xml(s: Shape, ids: _Ids, sw: _Swatches, tx, ty) -> str:
    tag = {"rect": "Rectangle", "line": "GraphicLine"}.get(s.kind, "Polygon")
    stroke_w = s.stroke_width if s.stroke is not None else 0
    st = _stroke_type(s.dashes, stroke_w) if s.stroke is not None else "StrokeStyle/$ID/Solid"
    return (f'    <{tag} Self="{ids()}" ContentType="Unassigned" StoryTitle="$ID/" ItemLayer="{LAYER_ART}" '
            f'Visible="true" Name="$ID/" AppliedObjectStyle="ObjectStyle/$ID/[None]" '
            f'FillColor={a(sw.ref(s.fill))} StrokeColor={a(sw.ref(s.stroke))} StrokeWeight="{f(stroke_w)}" '
            f'StrokeType={a(st)} ItemTransform="1 0 0 1 {f(tx)} {f(ty)}">\n'
            f'{_path_xml(s.subpaths)}{_transparency(s.opacity)}\n    </{tag}>')


def _image_xml(im: PlacedImage, ids: _Ids, tx, ty, layer: str, locked: bool = False) -> str:
    x0, y0, x1, y1 = im.bbox
    gw, gh = max(im.native_w, 0.01), max(im.native_h, 0.01)
    ta, tb, tc, td, te, tf_ = im.transform
    itf = f"{f(ta / gw)} {f(tb / gw)} {f(tc / gh)} {f(td / gh)} {f(te)} {f(tf_)}"
    b64 = base64.b64encode(im.data).decode("ascii")
    fname = f"{im.image_id}.{im.ext}"
    lock = ' Locked="true"' if locked else ""
    tag = "Polygon" if im.clip_subpaths else "Rectangle"
    path = _path_xml(im.clip_subpaths if im.clip_subpaths else _rect_sub(x0, y0, x1, y1))
    name = a(im.label) if im.label else '"$ID/"'
    return (f'    <{tag} Self="{ids()}" ContentType="GraphicType" StoryTitle="$ID/" ItemLayer="{layer}" '
            f'Visible="true" Name={name} AppliedObjectStyle="ObjectStyle/$ID/[None]" FillColor="Swatch/None" '
            f'StrokeColor="Swatch/None" StrokeWeight="0" ItemTransform="1 0 0 1 {f(tx)} {f(ty)}"{lock}>\n'
            f'{path}\n'
            f'      <Image Self="{ids()}" ItemTransform="{itf}">\n'
            f'        <Properties>\n'
            f'          <GraphicBounds Left="0" Top="0" Right="{f(gw)}" Bottom="{f(gh)}"/>\n'
            f'          <Contents><![CDATA[{b64}]]></Contents>\n'
            f'        </Properties>\n'
            f'        <Link Self="{ids()}" LinkResourceURI={a("file:" + fname)} StoredState="Embedded"/>\n'
            f'      </Image>\n'
            f'    </{tag}>')


def _frame_xml(fr: TextFrame, story_id: str, self_id: str, tx, ty, auto_grow: bool,
               prev_id: str = "n", next_id: str = "n", baseline: str = "FixedHeight") -> str:
    if fr.angle:
        rad = math.radians(fr.angle)
        c, s_ = math.cos(rad), math.sin(rad)
        itf = f"{f(c)} {f(s_)} {f(-s_)} {f(c)} {f(fr.origin[0] + tx)} {f(fr.origin[1] + ty)}"
        grow = "Off"
    else:
        itf = f"1 0 0 1 {f(tx)} {f(ty)}"
        grow = "HeightOnly" if auto_grow else "Off"
    sizing = (f'AutoSizingType="{grow}" AutoSizingReferencePoint="TopCenterPoint" '
              f'UseMinimumHeightForAutoSizing="false" MinimumHeightForAutoSizing="0" UseNoLineBreaksForAutoSizing="false"')
    return (f'    <TextFrame Self="{self_id}" ParentStory="{story_id}" PreviousTextFrame="{prev_id}" NextTextFrame="{next_id}" '
            f'ContentType="TextType" StoryTitle="$ID/" ItemLayer="{LAYER_TEXT}" Visible="true" Name="$ID/" '
            f'AppliedObjectStyle="ObjectStyle/$ID/[None]" FillColor="Swatch/None" StrokeColor="Swatch/None" '
            f'StrokeWeight="0" ItemTransform="{itf}">\n'
            f'{_path_xml(_rect_sub(fr.x0, fr.y0, fr.x1, fr.y1))}\n'
            f'      <TextFramePreference TextColumnCount="1" TextColumnGutter="12" '
            f'FirstBaselineOffset="{baseline}" MinimumFirstBaselineOffset="{f(max(0.0, fr.first_baseline_offset))}" '
            f'VerticalJustification="TopAlign" IgnoreWrap="false" {sizing}>\n'
            f'        <Properties>\n          <InsetSpacing type="list">'
            f'<ListItem type="unit">0</ListItem><ListItem type="unit">0</ListItem>'
            f'<ListItem type="unit">0</ListItem><ListItem type="unit">0</ListItem></InsetSpacing>\n'
            f'        </Properties>\n      </TextFramePreference>\n'
            f'    </TextFrame>')


# ------------------------------------------------------------------ stories

def _paras_xml(paragraphs, sheet: Stylesheet, sw: _Swatches) -> str:
    out = []
    n = len(paragraphs)
    for i, p in enumerate(paragraphs):
        ps = sheet.by_id.get(p.style_id)
        pattrs = [f'AppliedParagraphStyle={a(p.style_id or "ParagraphStyle/$ID/NormalParagraphStyle")}']
        if ps is None or p.align != ps.align:
            pattrs.append(f'Justification="{p.align}"')
        sb = p.space_before
        if ps is None or abs(sb - ps.space_before) > 0.3:
            pattrs.append(f'SpaceBefore="{f(sb)}"')
        if p.first_indent:
            pattrs.append(f'FirstLineIndent="{f(p.first_indent)}"')
        if p.left_indent:
            pattrs.append(f'LeftIndent="{f(p.left_indent)}"')
        if p.world_ready and (ps is None or not ps.world_ready):
            pattrs.append(f'Composer="{WORLD_READY}"')
        out.append(f'    <ParagraphStyleRange {" ".join(pattrs)}>')
        base_size = ps.size if ps else p.dominant_run().size
        for j, r in enumerate(p.runs):
            cattrs = []
            props = []
            cs = None
            if ps is not None and r.family == ps.family and r.color == ps.color and r.style != ps.style \
                    and (abs(r.size - ps.size) < 0.05 or r.superscript):
                cs = sheet.char_by_fontstyle.get(r.style)
            cattrs.append(f'AppliedCharacterStyle={a(cs.sid if cs else "CharacterStyle/$ID/[No character style]")}')
            if ps is None or (r.style != ps.style and cs is None):
                cattrs.append(f"FontStyle={a(r.style)}")
            size = base_size if r.superscript else r.size
            if ps is None or abs(size - ps.size) > 0.05:
                cattrs.append(f'PointSize="{f(size)}"')
            if r.superscript:
                cattrs.append('Position="Superscript"')
            if ps is None or r.color != ps.color:
                cattrs.append(f"FillColor={a(sw.ref(r.color))}")
            if ps is None or r.family != ps.family:
                props.append(f'<AppliedFont type="string">{t(r.family)}</AppliedFont>')
            if ps is None or abs(p.leading - ps.leading) > 0.1:
                props.append(f'<Leading type="unit">{f(p.leading)}</Leading>')
            prop_xml = f"\n        <Properties>{''.join(props)}</Properties>" if props else ""
            br = "\n        <Br/>" if (j == len(p.runs) - 1 and i < n - 1) else ""
            out.append(f'      <CharacterStyleRange {" ".join(cattrs)}>{prop_xml}\n'
                       f'        <Content>{t(r.text)}</Content>{br}\n      </CharacterStyleRange>')
        out.append('    </ParagraphStyleRange>')
    return "\n".join(out)


def _story_xml(story_id: str, paragraphs, sheet: Stylesheet, sw: _Swatches, body: str | None = None) -> str:
    if body is None:
        body = _paras_xml(paragraphs, sheet, sw)
    return f"""{HDR}<idPkg:Story {NS} DOMVersion="{DOM}">
  <Story Self="{story_id}" AppliedTOCStyle="n" UserText="true" IsEndnoteStory="false" TrackChanges="false" StoryTitle="$ID/" AppliedNamedGrid="n">
    <StoryPreference OpticalMarginAlignment="false" OpticalMarginSize="12" FrameType="TextFrameType" StoryOrientation="Horizontal" StoryDirection="LeftToRightDirection"/>
    <InCopyExportOption IncludeGraphicProxies="true" IncludeAllResources="false"/>
{body}
  </Story>
</idPkg:Story>
"""


def _table_story_body(tb: Table, sheet: Stylesheet, sw: _Swatches) -> str:
    nrows, ncols = len(tb.row_heights), len(tb.col_widths)
    rows = "\n".join(f'        <Row Self="{tb.table_id}Row{i}" Name="{i}" SingleRowHeight="{f(h)}" '
                     f'MinimumHeight="{f(h)}" AutoGrow="true"/>' for i, h in enumerate(tb.row_heights))
    cols = "\n".join(f'        <Column Self="{tb.table_id}Col{i}" Name="{i}" SingleColumnWidth="{f(w)}"/>'
                     for i, w in enumerate(tb.col_widths))
    cells = []
    outer = {"top": 0.0, "bottom": 0.0, "left": 0.0, "right": 0.0}
    for c in tb.cells:
        stroke = sw.ref(c.stroke) if c.stroke is not None else "Color/Black"
        ti, li, bi, ri = c.insets
        edge = []
        for side, key in (("Top", "top"), ("Left", "left"), ("Bottom", "bottom"), ("Right", "right")):
            w = c.edges.get(key, 0.0)
            edge.append(f'{side}EdgeStrokeWeight="{f(w)}" {side}EdgeStrokeColor={a(stroke)} '
                        f'{side}EdgeStrokeType="StrokeStyle/$ID/Solid"')
        if c.row == 0:
            outer["top"] = max(outer["top"], c.edges.get("top", 0))
        if c.row + c.rowspan == nrows:
            outer["bottom"] = max(outer["bottom"], c.edges.get("bottom", 0))
        if c.col == 0:
            outer["left"] = max(outer["left"], c.edges.get("left", 0))
        if c.col + c.colspan == ncols:
            outer["right"] = max(outer["right"], c.edges.get("right", 0))
        content = _paras_xml(c.paragraphs, sheet, sw) if c.paragraphs else (
            '    <ParagraphStyleRange AppliedParagraphStyle="ParagraphStyle/$ID/NormalParagraphStyle">\n'
            '      <CharacterStyleRange AppliedCharacterStyle="CharacterStyle/$ID/[No character style]"/>\n'
            '    </ParagraphStyleRange>')
        cells.append(f'        <Cell Self="{tb.table_id}c{c.col}r{c.row}" Name="{c.col}:{c.row}" RowSpan="{c.rowspan}" '
                     f'ColumnSpan="{c.colspan}" AppliedCellStyle="CellStyle/$ID/[None]" AppliedCellStylePriority="0" '
                     f'FillColor={a(sw.ref(c.fill))}{" FillTint=\"100\"" if c.fill is not None else ""} TopInset="{f(ti)}" LeftInset="{f(li)}" BottomInset="{f(bi)}" '
                     f'RightInset="{f(ri)}" VerticalJustification="{c.valign}" {" ".join(edge)}>\n'
                     f'{content}\n        </Cell>')
    border = " ".join(f'{side}BorderStrokeWeight="{f(outer[key])}"'
                      for side, key in (("Top", "top"), ("Left", "left"), ("Bottom", "bottom"), ("Right", "right")))
    return (f'    <ParagraphStyleRange AppliedParagraphStyle="ParagraphStyle/$ID/NormalParagraphStyle">\n'
            f'      <CharacterStyleRange AppliedCharacterStyle="CharacterStyle/$ID/[No character style]">\n'
            f'        <Table Self="{tb.table_id}" HeaderRowCount="0" FooterRowCount="0" BodyRowCount="{nrows}" '
            f'ColumnCount="{ncols}" AppliedTableStyle="TableStyle/$ID/[Basic Table]" '
            f'TableDirection="LeftToRightDirection" {border}>\n'
            f'{rows}\n{cols}\n' + "\n".join(cells) + '\n        </Table>\n'
            f'      </CharacterStyleRange>\n    </ParagraphStyleRange>')


def _designmap_xml(doc: Document, opts: IDMLOptions, story_ids, spread_files, story_files, sections) -> str:
    title = re.sub(r"\.pdf$", "", doc.source_name, flags=re.I)
    spreads = "\n".join(f'  <idPkg:Spread src={a(s)}/>' for s in spread_files)
    stories = "\n".join(f'  <idPkg:Story src={a(s)}/>' for s in story_files)
    first_page, count = sections
    return f"""{HDR}{AID}
<Document {NS} DOMVersion="{DOM}" Self="d" StoryList={a(" ".join(story_ids))} Name={a(title + ".indd")} ZeroPoint="0 0" ActiveLayer="{LAYER_TEXT}" CMYKProfile={a(opts.cmyk_profile)} RGBProfile={a(opts.rgb_profile)} SolidColorIntent="UseColorSettings" AfterBlendingIntent="UseColorSettings" DefaultImageIntent="UseColorSettings" RGBPolicy="PreserveEmbeddedProfiles" CMYKPolicy="CombinationOfPreserveAndSafeCmyk" AccurateLABSpots="false">
  <Language Self="Language/$ID/English%3a USA" Name="$ID/English: USA" SingleQuotes="&#x2018;&#x2019;" DoubleQuotes="&#x201c;&#x201d;" PrimaryLanguageName="$ID/English" SublanguageName="$ID/USA" Id="269" HyphenationVendor="Hunspell" SpellingVendor="Hunspell"/>
  <idPkg:Graphic src="Resources/Graphic.xml"/>
  <idPkg:Fonts src="Resources/Fonts.xml"/>
  <idPkg:Styles src="Resources/Styles.xml"/>
  <idPkg:Preferences src="Resources/Preferences.xml"/>
  <idPkg:Tags src="XML/Tags.xml"/>
  <Layer Self="{LAYER_TEXT}" Name="Content" Visible="true" Locked="false" IgnoreWrap="false" ShowGuides="true" LockGuides="false" UI="true" Expendable="true" Printable="true">
    <Properties><LayerColor type="enumeration">LightBlue</LayerColor></Properties>
  </Layer>
  <Layer Self="{LAYER_REF}" Name="Reference (original PDF)" Visible="false" Locked="true" IgnoreWrap="true" ShowGuides="true" LockGuides="false" UI="true" Expendable="true" Printable="false">
    <Properties><LayerColor type="enumeration">Gray</LayerColor></Properties>
  </Layer>
  <idPkg:MasterSpread src="MasterSpreads/MasterSpread_u_master.xml"/>
{spreads}
  <Section Self="u_section" Length="{count}" Name="" ContinueNumbering="false" IncludeSectionPrefix="false" Marker="" PageStart="{first_page}" SectionPrefix="" PageNumberStart="1">
    <Properties><PageNumberStyle type="enumeration">Arabic</PageNumberStyle></Properties>
  </Section>
  <idPkg:BackingStory src="XML/BackingStory.xml"/>
{stories}
</Document>
"""


_FONTS = f"""{HDR}<idPkg:Fonts {NS} DOMVersion="{DOM}">
</idPkg:Fonts>
"""

_TAGS = f"""{HDR}<idPkg:Tags {NS} DOMVersion="{DOM}">
  <XMLTag Self="XMLTag/Root" Name="Root">
    <Properties><TagColor type="enumeration">LightBlue</TagColor></Properties>
  </XMLTag>
</idPkg:Tags>
"""

_BACKING = f"""{HDR}<idPkg:BackingStory {NS} DOMVersion="{DOM}">
  <XmlStory Self="u_backing_story" AppliedTOCStyle="n" UserText="true" IsEndnoteStory="false" TrackChanges="false" StoryTitle="$ID/" AppliedNamedGrid="n">
    <StoryPreference OpticalMarginAlignment="false" OpticalMarginSize="12" FrameType="TextFrameType" StoryOrientation="Horizontal" StoryDirection="LeftToRightDirection"/>
    <InCopyExportOption IncludeGraphicProxies="true" IncludeAllResources="false"/>
    <XMLElement Self="di2" MarkupTag="XMLTag/Root"/>
    <ParagraphStyleRange AppliedParagraphStyle="ParagraphStyle/$ID/NormalParagraphStyle">
      <CharacterStyleRange AppliedCharacterStyle="CharacterStyle/$ID/[No character style]"/>
    </ParagraphStyleRange>
  </XmlStory>
</idPkg:BackingStory>
"""

_CONTAINER = f"""{HDR}<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="designmap.xml" media-type="text/xml"/>
  </rootfiles>
</container>
"""


# ------------------------------------------------------------------ build

def build_idml(doc: Document, sheet: Stylesheet, opts: IDMLOptions | None = None) -> BuiltIDML:
    opts = opts or IDMLOptions()
    if not doc.pages:
        raise ValueError("No pages to convert.")
    ids = _Ids()
    sw = _Swatches()
    # register every colour first so Graphic.xml lists them
    for ps in sheet.paragraph:
        sw.ref(ps.color)

    # stories: one per chain of linked frames
    fmap, story_first, chain_paras = {}, {}, {}
    for ch in chains(doc):
        story_id = f"u_st_{ch[0].frame_id}"
        story_first[story_id] = f"u_tf_{ch[0].frame_id}"
        chain_paras[story_id] = story_paragraphs(ch) if len(ch) > 1 else ch[0].paragraphs
        for k, fr in enumerate(ch):
            fmap[fr.frame_id] = (story_id, f"u_tf_{fr.frame_id}",
                                 f"u_tf_{ch[k - 1].frame_id}" if k else "n",
                                 f"u_tf_{ch[k + 1].frame_id}" if k + 1 < len(ch) else "n",
                                 k + 1 == len(ch))
    stories: list[tuple[str, str]] = []      # (story id, xml)
    spread_xml: list[tuple[str, str]] = []   # (file name, xml)
    page_ids = []
    n_images = 0
    for sp_i, spread in enumerate(_page_positions(doc.pages, opts.facing_pages)):
        sid = f"u_sp{sp_i + 1}"
        parts = []
        for p, tx, ty in spread:
            pid = f"u_pg{p.number}"
            page_ids.append(pid)
            parts.append(_page_xml(pid, p, tx, ty, str(len(page_ids)), "u_master"))
        items_ref, items_art, items_text = [], [], []
        for p, tx, ty in spread:
            if p.reference_jpg:
                ref = PlacedImage(image_id=f"p{p.number}_reference", bbox=(0, 0, p.width, p.height),
                                  transform=(p.width, 0, 0, p.height, 0, 0), data=p.reference_jpg, ext="jpg",
                                  px_w=0, px_h=0, native_w=p.width, native_h=p.height)
                im = Image.open(io.BytesIO(p.reference_jpg))
                ref.native_w, ref.native_h = native_size(p.reference_jpg, im.width, im.height)
                items_ref.append(_image_xml(ref, ids, tx, ty, LAYER_REF, locked=True))
            art = [(s.z, "s", s) for s in p.shapes] + [(im.z, "i", im) for im in p.images]
            art.sort(key=lambda x: x[0])
            for _, kind, obj in art:
                if kind == "s":
                    items_art.append(_shape_xml(obj, ids, sw, tx, ty))
                else:
                    items_art.append(_image_xml(obj, ids, tx, ty, LAYER_ART))
                    n_images += 1
            for fr in p.frames:
                story_id, self_id, prev_id, next_id, last = fmap[fr.frame_id]
                if self_id == story_first[story_id]:
                    stories.append((story_id, _story_xml(story_id, chain_paras[story_id], sheet, sw)))
                items_text.append(_frame_xml(fr, story_id, self_id, tx, ty, opts.auto_grow_frames and last,
                                             prev_id, next_id))
            for tb in p.tables:
                story_id = f"u_st_{tb.table_id}"
                stories.append((story_id, _story_xml(story_id, [], sheet, sw, _table_story_body(tb, sheet, sw))))
                tf = TextFrame(frame_id=tb.table_id, x0=tb.x0, y0=tb.y0, x1=tb.x1, y1=tb.y1, first_baseline_offset=0)
                items_text.append(_frame_xml(tf, story_id, f"u_tf_{tb.table_id}", tx, ty, opts.auto_grow_frames,
                                             baseline="AscentOffset"))
        binding = 1 if (opts.facing_pages and len(spread) == 2) else 0
        body = "\n".join(parts + items_ref + items_art + items_text)
        spread_xml.append((f"Spreads/Spread_{sid}.xml", f"""{HDR}<idPkg:Spread {NS} DOMVersion="{DOM}">
  <Spread Self="{sid}" PageTransitionType="None" PageTransitionDirection="NotApplicable" PageTransitionDuration="Medium" ShowMasterItems="true" PageCount="{len(spread)}" BindingLocation="{binding}" AllowPageShuffle="true" ItemTransform="1 0 0 1 0 0" FlattenerOverride="Default">
    <FlattenerPreference LineArtAndTextResolution="300" GradientAndMeshResolution="150" ClipComplexRegions="false" ConvertAllStrokesToOutlines="false" ConvertAllTextToOutlines="false">
      <Properties><RasterVectorBalance type="double">50</RasterVectorBalance></Properties>
    </FlattenerPreference>
{body}
  </Spread>
</idPkg:Spread>
"""))

    story_files = [f"Stories/Story_{sid}.xml" for sid, _ in stories]
    entries = []
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), MIMETYPE, compress_type=zipfile.ZIP_STORED)
        entries.append("mimetype")

        def put(name, text):
            z.writestr(name, text.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
            entries.append(name)

        put("META-INF/container.xml", _CONTAINER)
        put("designmap.xml", _designmap_xml(doc, opts, [s for s, _ in stories],
                                            [n for n, _ in spread_xml], story_files,
                                            (page_ids[0], len(page_ids))))
        put("Resources/Graphic.xml", _graphic_xml(sw))
        put("Resources/Fonts.xml", _FONTS)
        put("Resources/Styles.xml", _styles_xml(sheet, sw))
        put("Resources/Preferences.xml", _preferences_xml(doc, opts))
        put("MasterSpreads/MasterSpread_u_master.xml", _master_xml(doc, opts))
        for name, xml in spread_xml:
            put(name, xml)
        for (sid, xml), name in zip(stories, story_files):
            put(name, xml)
        put("XML/BackingStory.xml", _BACKING)
        put("XML/Tags.xml", _TAGS)
    return BuiltIDML(data=buf.getvalue(), entries=entries, stories=len(stories),
                     spreads=len(spread_xml), images=n_images)
