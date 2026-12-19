"""Check an IDML package the way InDesign would read it: structure, XML and every cross-reference."""
from __future__ import annotations

import base64
import io
import re
import zipfile
from xml.etree import ElementTree as ET

from PIL import Image

MIMETYPE = b"application/vnd.adobe.indesign-idml-package"
REQUIRED = ["META-INF/container.xml", "designmap.xml", "Resources/Graphic.xml", "Resources/Fonts.xml",
            "Resources/Styles.xml", "Resources/Preferences.xml"]
REF_ATTRS = ["AppliedParagraphStyle", "AppliedCharacterStyle", "FillColor", "StrokeColor", "ItemLayer",
             "ParentStory", "AppliedMaster", "StrokeType", "NextStyle", "AppliedObjectStyle", "PageStart"]
BUILTIN_OK = re.compile(r"^(n|Swatch/None)$")


def validate_idml(data: bytes) -> dict:
    issues: list[str] = []
    out = {"valid": False, "issues": issues, "entries": 0, "stories": 0, "spreads": 0,
           "text_frames": 0, "images": 0, "images_ok": 0, "references_checked": 0}
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        issues.append("The file is not a ZIP package.")
        return out
    infos = z.infolist()
    out["entries"] = len(infos)
    if not infos or infos[0].filename != "mimetype":
        issues.append("The first entry must be 'mimetype'.")
    elif infos[0].compress_type != zipfile.ZIP_STORED:
        issues.append("'mimetype' must be stored uncompressed.")
    elif z.read("mimetype") != MIMETYPE:
        issues.append("Wrong mimetype content.")
    names = set(z.namelist())
    for r in REQUIRED:
        if r not in names:
            issues.append(f"Missing {r}.")

    trees = {}
    for n in names:
        if n.endswith(".xml"):
            try:
                trees[n] = ET.fromstring(z.read(n))
            except ET.ParseError as e:
                issues.append(f"Invalid XML in {n}: {e}")
    if issues:
        return out

    selfs = set()
    for tree in trees.values():
        for el in tree.iter():
            s = el.get("Self")
            if s:
                selfs.add(s)

    # designmap must point at files that exist, and list every story
    dm = trees["designmap.xml"]
    for el in dm.iter():
        src = el.get("src")
        if src and src not in names:
            issues.append(f"designmap.xml points to missing file {src}.")
    story_list = (dm.get("StoryList") or "").split()
    story_selfs = {el.get("Self") for n, tr in trees.items() if n.startswith("Stories/") for el in tr.iter("Story")}
    for sid in story_list:
        if sid not in story_selfs:
            issues.append(f"StoryList names {sid}, which has no story file.")
    out["stories"] = len(story_selfs)
    out["spreads"] = sum(1 for n in names if n.startswith("Spreads/"))

    checked = 0
    parent_count: dict = {}
    for n, tree in trees.items():
        for el in tree.iter():
            for attr in REF_ATTRS:
                v = el.get(attr)
                if v is None or BUILTIN_OK.match(v):
                    continue
                checked += 1
                if v not in selfs:
                    issues.append(f"{n}: {el.tag} {attr}='{v}' refers to something that does not exist.")
            if el.tag == "TextFrame":
                out["text_frames"] += 1
                ps = el.get("ParentStory")
                parent_count[ps] = parent_count.get(ps, 0) + 1
            if el.tag == "BasedOn" and el.get("type") == "object" and el.text not in selfs:
                issues.append(f"{n}: style is based on missing '{el.text}'.")
            if el.tag == "Contents" and el.text:
                out["images"] += 1
                try:
                    Image.open(io.BytesIO(base64.b64decode(el.text))).verify()
                    out["images_ok"] += 1
                except Exception:
                    if base64.b64decode(el.text)[:4] == b"8BPS":     # Photoshop file
                        out["images_ok"] += 1
                    else:
                        issues.append(f"{n}: an embedded image could not be decoded.")
    for sid in story_selfs:
        if parent_count.get(sid, 0) != 1:
            issues.append(f"Story {sid} is placed in {parent_count.get(sid, 0)} frames (expected 1).")
    out["references_checked"] = checked
    out["valid"] = not issues
    return out
