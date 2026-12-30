"""Re-save the four filings the same way, so that none carries the marks of v1.1's edits.

v1.1 edited announcement.pdf and buyer1_report.pdf (CNINFO's originals, exported by WPS, are
otherwise unchanged; the other two are byte for byte CNINFO's). The edit left these marks:
- ModDate and a document-level /PieceInfo (WPS_ICV, LastModified) at the edit's date,
  2026-04-18; the unedited files have ModDate = CreationDate and no /PieceInfo;
- a rewritten file layout (LF line ends, renumbered objects, upper-case /ID);
- on Buyer 1 p.12, the planted 借 set in a font of its own: SimSun, GBK-EUC-H, not embedded and
  without a ToUnicode map, the only such font in the four filings, which renders with whatever
  CJK font the machine substitutes.

This script, for all four files: sets ModDate to CreationDate, drops /PieceInfo, and writes the
file with qpdf (pikepdf) in one layout (classic xref table, /ID derived from the content). On
Buyer 1 p.12 it draws 借 with the page's own embedded SimSun subset (MLJNAR+SimSun), the way WPS
sets every other character: the subset keeps an empty glyph slot for each ideograph SimSun has,
numbered by code point (U+4E00 is glyph 980), so 借 (U+501F) goes into slot 0x05F3, the
subset's ToUnicode map gains 0x05F3 -> U+501F, the page draws <05F3> in that font, and the
separate font goes. The glyph's outline is the 借 of Noto Serif CJK SC, the font that renders
the non-embedded SimSun in this image (fontconfig's alias), converted to TrueType curves and
scaled to SimSun's 256 units per em, so the page looks as it did. It then checks that every
file has the same page count and the same pdftotext output as before and only embedded fonts.

usage: resave_pdfs.py <folder with the four PDFs>   (rewrites them in place)
"""

import io
import re
import subprocess
import sys
import zlib
from pathlib import Path

import pikepdf
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTCollection, TTFont

FILES = ("announcement.pdf", "buyer1_report.pdf", "buyer2_report.pdf", "seller_report.pdf")
NOTO_SERIF = "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc"
JIE = 0x501F  # 借
SLOT = 0x05F3  # SimSun's glyph for U+501F: 980 + (0x501F - 0x4E00)


def noto_glyph(units_per_em: int):
    face = next(f for f in TTCollection(NOTO_SERIF).fonts if f["name"].getDebugName(1) == "Noto Serif CJK SC")
    name = face.getBestCmap()[JIE]
    scale = units_per_em / face["head"].unitsPerEm
    pen = TTGlyphPen(None)
    face.getGlyphSet()[name].draw(TransformPen(Cu2QuPen(pen, max_err=0.05, reverse_direction=True),
                                               (scale, 0, 0, scale, 0, 0)))
    return pen.glyph()


def add_jie(pdf: pikepdf.Pdf) -> None:
    page = pdf.pages[11].obj
    fonts = page.Resources.Font
    planted = fonts.KSPF1
    assert planted.BaseFont == "/SimSun" and planted.Encoding == "/GBK-EUC-H", planted
    font = fonts.FT8
    assert font.BaseFont == "/MLJNAR+SimSun"
    cid = font.DescendantFonts[0]
    assert cid.CIDToGIDMap == "/Identity" and int(cid.DW) == 1000

    # the glyph, in the subset's empty slot
    stream = cid.FontDescriptor.FontFile2
    tt = TTFont(io.BytesIO(stream.read_bytes()), recalcTimestamp=False)  # keeps head.modified: same bytes every build
    slot = tt.getGlyphOrder()[SLOT]
    assert tt["glyf"][slot].numberOfContours == 0, "slot 0x05F3 is not empty"
    glyph = noto_glyph(tt["head"].unitsPerEm)
    glyph.recalcBounds(tt["glyf"])
    tt["glyf"][slot] = glyph
    tt["hmtx"][slot] = (tt["head"].unitsPerEm, glyph.xMin)
    out = io.BytesIO()
    tt.save(out)
    data = out.getvalue()
    stream.write(zlib.compress(data, 9), filter=pikepdf.Name.FlateDecode)
    stream.Length1 = len(data)

    # its text: one more entry in the subset's ToUnicode map
    cmap = font.ToUnicode.read_bytes().decode("latin-1")
    pairs = {int(a, 16): b for a, b in re.findall(r"<([0-9A-F]{4})>\s*<([0-9A-F]{4})>", cmap)}
    assert "beginbfrange" not in cmap and SLOT not in pairs
    pairs[SLOT] = f"{JIE:04X}"
    head, tail = cmap[:cmap.index("beginbfchar")], cmap[cmap.rindex("endbfchar") + len("endbfchar"):]
    head = head[:head.rstrip().rindex("\n") + 1]  # drop the first block's count line
    rows = [f"<{code:04X}> <{uni}>" for code, uni in sorted(pairs.items())]
    blocks = [f"{len(rows[i:i + 100])} beginbfchar\n" + "\n".join(rows[i:i + 100]) + "\nendbfchar"
              for i in range(0, len(rows), 100)]
    font.ToUnicode.write(zlib.compress((head + "\n".join(blocks) + tail).encode("latin-1"), 9),
                         filter=pikepdf.Name.FlateDecode)

    # the page draws it with that font
    contents = page.Contents if isinstance(page.Contents, pikepdf.Array) else [page.Contents]
    hits = 0
    for content in contents:
        text = content.read_bytes()
        new, n = re.subn(rb"/KSPF1( [\d.]+ Tf\n(?:[^\n]*\n){1,6}?\[)<bde8>(\] TJ)", rb"/FT8\1<05f3>\2", text)
        if n:
            hits += n
            content.write(zlib.compress(new, 9), filter=pikepdf.Name.FlateDecode)
    assert hits == 1, hits
    assert b"KSPF1" not in b"".join(c.read_bytes() for c in contents)
    del fonts.KSPF1


def pdftext(path: Path) -> str:
    return subprocess.run(["pdftotext", "-enc", "UTF-8", str(path), "-"], capture_output=True, text=True, check=True).stdout


def page_count(path: Path) -> int:
    info = subprocess.run(["pdfinfo", str(path)], capture_output=True, text=True, check=True).stdout
    return int(re.search(r"^Pages:\s+(\d+)", info, re.MULTILINE).group(1))


def main() -> None:
    folder = Path(sys.argv[1])
    for name in FILES:
        path = folder / name
        before = (page_count(path), pdftext(path))
        with pikepdf.open(path) as pdf:
            info = pdf.docinfo
            info.ModDate = info.CreationDate
            if "/PieceInfo" in pdf.Root:
                del pdf.Root.PieceInfo
            if name == "buyer1_report.pdf":
                add_jie(pdf)
            buffer = io.BytesIO()
            pdf.save(buffer, object_stream_mode=pikepdf.ObjectStreamMode.disable, deterministic_id=True)
        path.write_bytes(buffer.getvalue())
        assert (page_count(path), pdftext(path)) == before, f"{name}: pages or text changed"
        fonts = subprocess.run(["pdffonts", str(path)], capture_output=True, text=True, check=True).stdout
        rows = fonts.splitlines()[2:]
        assert rows and all(re.search(r"\byes\s+yes\s+yes\s+\d+\s+0$", r) for r in rows), fonts
        print(name, before[0], "pages, text unchanged;", len(rows), "fonts, all embedded")


if __name__ == "__main__":
    main()
