"""Real press raster regressions for hinting, whitespace and glyph identity."""

import io
import json
from pathlib import Path
import sys

import fitz
from fontTools.ttLib import TTFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from copy_integrity import associate_copy, line_glyph_bounds, normalize_copy, raw_text
from grade_catalogue import PACKAGE_ROOT, visible_copy
from check_visible_spans import ROW, document_for


def main(destination):
    destination.mkdir(parents=True, exist_ok=True)
    records = []

    def record(case, document, check):
        content = document.tobytes()
        (destination / (case + '.pdf')).write_bytes(content)
        raw, text = visible_copy(document[0], content)
        expected_text = raw_text(document[0].get_text('rawdict', flags=fitz.TEXTFLAGS_TEXT))
        passed, details = check(raw, text, expected_text)
        records.append({'case': case, 'passed': passed, 'details': details,
                        'expected_text': expected_text, 'visible_text': text})
        (destination / 'results.json').write_text(json.dumps(records, indent=2))
        print(json.dumps({'case': case, 'passed': passed}), flush=True)
        document.close()

    def intact(raw, text, expected_text):
        return normalize_copy(text) == normalize_copy(expected_text), {'expected': 'all printed text retained'}

    for size in (9, 10, 11):
        for reversed_type in (False, True):
            document = fitz.open()
            page = document.new_page(width=560, height=850)
            page.insert_font(fontname='regular', fontfile=str(PACKAGE_ROOT / 'workspace/input/NotoSans-Regular.ttf'))
            if reversed_type:
                page.draw_rect(page.rect, color=None, fill=(.18, .28, .34))
            for row_index, (horizontal, vertical) in enumerate((horizontal, vertical)
                    for horizontal in (0, .06, .12, .18) for vertical in (0, .06, .12, .18)):
                page.insert_text((35 + horizontal, 40 + 48 * row_index + vertical),
                    'A fine office lamp lights the quiet hallway; irl fj 0123456789.',
                    fontname='regular', fontsize=size, color=(1, 1, 1) if reversed_type else (0, 0, 0))
            record(f'hinting-{size}-reversed-{reversed_type}', document, intact)

    for reversed_order in (False, True):
        document = document_for('following-spaces')
        page = document[0]
        raw = page.get_text('rawdict', flags=fitz.TEXTFLAGS_TEXT)
        lines = [line for block in raw['blocks'] for line in block.get('lines', [])]
        regions = [{'bbox': (25, 20, 355, 72), 'sku': ROW['sku'], 'story': 'header', 'single_story': True},
                   {'bbox': (25, 78, max(line_glyph_bounds(line).x1 for line in lines[2:]), 125),
                    'story': 'description', 'single_story': True}]
        def associated(raw, text, expected_text):
            if reversed_order:
                raw = {'blocks': list(reversed(raw['blocks']))}
            result = associate_copy(raw, [ROW], regions)[ROW['sku']]
            return result['name_price_code'] and result['description_complete'], {
                key: value for key, value in result.items() if key != 'raw'}
        record(f'story-block-order-{reversed_order}', document, associated)

    for mode in ('overlay', 'clip', 'print-annotation'):
        for fraction in (.5, .15, .03):
            document = document_for('following-spaces')
            page = document[0]
            glyph = next(character for block in page.get_text('rawdict')['blocks']
                         for line in block.get('lines', []) for span in line['spans']
                         for character in span['chars'] if character['c'] == 'l' and character['origin'][1] > 80)
            box = fitz.Rect(glyph['bbox'])
            box.y0 += box.height * fraction
            if mode == 'overlay':
                page.draw_rect(box, color=None, fill=(1, 1, 1), overlay=True)
            elif mode == 'print-annotation':
                annotation = page.add_rect_annot(box)
                annotation.set_colors(stroke=None, fill=(1, 1, 1))
                annotation.set_border(width=0)
                annotation.set_flags(fitz.PDF_ANNOT_IS_PRINT)
                annotation.update()
            else:
                clipping = (f'q 0 0 {page.rect.width} {page.rect.height} re '
                            f'{box.x0} {page.rect.height - box.y1} {box.width} {box.height} re W* n\n').encode()
                for xref in page.get_contents():
                    document.update_stream(xref, clipping + document.xref_stream(xref) + b'\nQ')
            def partial_stem(raw, text, expected_text):
                result = associate_copy(raw, [ROW])[ROW['sku']]
                return result['name_price_code'] and not result['description_complete'], {
                    key: value for key, value in result.items() if key != 'raw'}
            record(f'partial-description-stem-{mode}-{fraction}', document, partial_stem)

    for role, glyph, replacement in (('header', 'H', 'X'), ('description', 'l', 'X')):
        regular = PACKAGE_ROOT / 'workspace/input/NotoSans-Regular.ttf'
        with TTFont(regular) as font:
            font['glyf'][glyph] = font['glyf'][replacement]
            buffer = io.BytesIO()
            font.save(buffer)
        document = fitz.open()
        page = document.new_page(width=360, height=190)
        page.insert_font(fontname='modified', fontbuffer=buffer.getvalue())
        page.insert_font(fontname='bold', fontfile=str(PACKAGE_ROOT / 'workspace/input/NotoSans-Bold.ttf'))
        page.insert_text((30, 40), ROW['name'], fontname='bold', fontsize=16)
        page.insert_text((30, 65), ROW['price'] + '  ' + ROW['sku'], fontname='modified', fontsize=10)
        page.insert_text((30, 95), 'A fine lantern with a smoked glass globe.', fontname='modified', fontsize=10)
        page.insert_text((30, 110), 'Carry it by the swing handle.', fontname='modified', fontsize=10)
        def forged(raw, text, expected_text):
            result = associate_copy(raw, [ROW])[ROW['sku']]
            field = 'name_price_code' if role == 'header' else 'description_complete'
            return not result[field], {'field': field, 'actual': result[field], 'expected': False}
        record('forged-' + role, document, forged)

    assert all(record['passed'] for record in records), [record['case'] for record in records if not record['passed']]


if __name__ == '__main__':
    main(Path(sys.argv[1]))
