"""Real press-render checks; execute in the managed Task Sandbox only."""

import json
from pathlib import Path
import re
import sys

import fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import check_visible_spans as spans
from copy_integrity import associate_copy
from grade_catalogue import PACKAGE_ROOT, visible_copy


def glyph_box(page, character):
    return next(fitz.Rect(glyph['bbox']) for block in page.get_text('rawdict')['blocks']
                for line in block.get('lines', []) for span in line['spans'] for glyph in span['chars']
                if glyph['c'] == character)


def main(destination):
    destination.mkdir(parents=True, exist_ok=True)
    records = []

    def check(case, document, expected, row=spans.ROW, regions=()):
        content = document.tobytes()
        (destination / (case + '.pdf')).write_bytes(content)
        raw, text = visible_copy(document[0], content)
        result = associate_copy(raw, [row], regions)[row['sku']]
        passed = all(result[key] == value for key, value in expected.items())
        record = {'case': case, 'passed': passed, 'expected': expected,
                  'actual': {key: value for key, value in result.items() if key != 'raw'}, 'text': text}
        records.append(record)
        (destination / 'results.json').write_text(json.dumps(records, indent=2) + '\n')
        print(json.dumps(record), flush=True)
        document.close()

    for field, character in (('price', '2'), ('name', 'H')):
        for kind in ('clip', 'overlay', 'print-annotation'):
            for fraction in (.5, .15, .03):
                document = spans.document_for('following-spaces')
                page = document[0]
                box = glyph_box(page, character)
                box.x0 += box.width * fraction
                if kind == 'overlay':
                    page.draw_rect(box, color=None, fill=(1, 1, 1), overlay=True)
                elif kind == 'print-annotation':
                    annotation = page.add_rect_annot(box)
                    annotation.set_colors(stroke=None, fill=(1, 1, 1))
                    annotation.set_border(width=0)
                    annotation.set_flags(fitz.PDF_ANNOT_IS_PRINT)
                    annotation.update()
                else:
                    clip = (f'q 0 0 {page.rect.width} {page.rect.height} re '
                            f'{box.x0} {page.rect.height - box.y1} {box.width} {box.height} re W* n\n').encode()
                    for xref in page.get_contents():
                        document.update_stream(xref, clip + document.xref_stream(xref) + b'\nQ')
                check(f'{field}-{kind}-{fraction}', document, {'name_price_code': False})

    for case in ('following-spaces', 'ligature', 'tracked-header', 'mixed-header-roles'):
        check('positive-' + case, spans.document_for(case),
              {'name_price_code': True, 'description_complete': True})

    for size in (9, 9.5, 10, 10.5, 11):
        for reversed_type in (False, True):
            document = spans.document_for('following-spaces')
            page = document[0]
            for xref in page.get_contents():
                content = document.xref_stream(xref)
                content = re.sub(rb'(/regular\s+)10(\s+Tf)',
                                 lambda match: match[1] + str(size).encode() + match[2], content)
                if reversed_type:
                    content = content.replace(b'0 0 0 rg', b'1 1 1 rg')
                document.update_stream(xref, b'q 1 0 0 1 .31 .19 cm\n' + content + b'\nQ')
            if reversed_type:
                page.draw_rect(page.rect, color=None, fill=(.18, .28, .34), overlay=False)
            check(f'antialias-size-{size}-reversed-{reversed_type}', document,
                  {'name_price_code': True, 'description_complete': True})

    row = {**spans.ROW, 'name': 'Rosewell bowl chandelier', 'sku': 'HH-7186',
           'superseded': ['Rosewell shaded chandelier', 'The chimney lifts off for cleaning.']}
    original_row = spans.ROW
    spans.ROW = row
    for index, text in enumerate(('Rosewell shaded chandelier', 'The chimney lifts off for cleaning.',
                                  'Harbour & Hearth', '12', 'Autumn lighting', 'Rosewell shaded chandeliers')):
        for position in ((30, 175), (170, 150)):
            document = spans.document_for('following-spaces')
            page = document[0]
            page.insert_text(position, text, fontname='regular', fontsize=9)
            regions = [{'bbox': (20, 15, 350, 125), 'sku': row['sku'], 'story': 'main', 'single_story': True},
                       {'bbox': (20, 126, 360, 190), 'story': 'decoration', 'single_story': True}]
            check(f'auxiliary-{index}-{position[0]}', document,
                  {'name_price_code': index != 0, 'description_complete': index != 1}, row, regions)
    spans.ROW = original_row
    assert all(record['passed'] for record in records), [record['case'] for record in records if not record['passed']]


if __name__ == '__main__':
    main(Path(sys.argv[1]))
