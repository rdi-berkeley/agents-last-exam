"""Build tool, not run during verification: writes the work order the agent receives
(environment/overrides/input/work_order.docx), with fixed ZIP times, without the template's
thumbnail and with fresh document properties.

usage: python make_work_order.py <out.docx>
"""

import io
import re
import sys
import zipfile

import docx
from docx.shared import Pt

STAMP = (2026, 4, 18, 0, 0, 0)
APP_XML = (
    "<?xml version='1.0' encoding='UTF-8' standalone='yes'?>\n"
    '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" '
    'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
    "<Application>python-docx</Application><DocSecurity>0</DocSecurity></Properties>"
)
CORE_XML = (
    "<?xml version='1.0' encoding='UTF-8' standalone='yes'?>\n"
    '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
    "<dc:title>Work order</dc:title><dc:creator>Restoration desk</dc:creator>"
    "<cp:lastModifiedBy>Restoration desk</cp:lastModifiedBy><cp:revision>1</cp:revision>"
    '<dcterms:created xsi:type="dcterms:W3CDTF">2026-04-18T00:00:00Z</dcterms:created>'
    '<dcterms:modified xsi:type="dcterms:W3CDTF">2026-04-18T00:00:00Z</dcterms:modified>'
    "</cp:coreProperties>"
)
ROWS = [
    ("Job", "Pre-restoration documentation, scan and remaster programme"),
    ("Title", "漫画 狼は狼だ (A Wolf is a Wolf), 1931, Murata Yasuji"),
    ("Element", "Access copy: Yasuji_Murata-_A_Wolf_is_a_Wolf_(1931).ogv (archive web release)"),
    ("Requested", "Shot log and continuity report of the whole element"),
    ("For", "Restoration team (picture repair and grading), intertitle reconstruction and English subtitling, QC"),
    ("Timeline", "The access copy's own timeline; its first frame is 00:00:00:00"),
    ("Timing", "Locate every clear cut and each shot and card, even within groups. Aim for frame accuracy; tenths of seconds are fine. Allow for fades or dissolves and distinguish cards from blank intervals. Use elapsed time, display frames or drop/non-drop timecode. Make the units and end convention clear; the next start may imply the out."),
    ("Content", "Identify subjects and action across cuts, give each card's wording (transcription or faithful translation; both should agree if supplied), and note continuity and condition. Put the times and descriptions in body paragraphs or tables. Images may supplement, not replace, the text."),
    ("Deliver to", "output/storyboard.docx (Word document)"),
    ("Note", "Log what is on the element; no synopsis or outside sources."),
]


def build() -> bytes:
    d = docx.Document()
    d.styles["Normal"].font.name = "Calibri"
    d.styles["Normal"].font.size = Pt(11)
    run = d.add_paragraph().add_run("WORK ORDER")
    run.bold, run.font.size = True, Pt(16)
    t = d.add_table(rows=0, cols=2)
    t.style = "Table Grid"
    for k, v in ROWS:
        cells = t.add_row().cells
        cells[0].text, cells[1].text = k, v
    raw = io.BytesIO()
    d.save(raw)
    out = io.BytesIO()
    with zipfile.ZipFile(raw) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            name, data = info.filename, src.read(info.filename)
            if name == "docProps/thumbnail.jpeg":
                continue
            if name == "_rels/.rels":
                data = re.sub(r"<Relationship [^>]*thumbnail[^>]*/>", "", data.decode()).encode()
            elif name == "[Content_Types].xml":
                data = data.decode().replace('<Default Extension="jpeg" ContentType="image/jpeg"/>', "").encode()
            elif name == "docProps/app.xml":
                data = APP_XML.encode()
            elif name == "docProps/core.xml":
                data = CORE_XML.encode()
            dst.writestr(zipfile.ZipInfo(name, STAMP), data, zipfile.ZIP_DEFLATED)
    return out.getvalue()


if __name__ == "__main__":
    data = build()
    assert docx.Document(io.BytesIO(data)).tables[0].rows[1].cells[1].text.startswith("漫画")
    open(sys.argv[1], "wb").write(data)
