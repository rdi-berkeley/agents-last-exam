"""Composed-print acceptance and rejection for linked one-word tail frames."""

import json
from pathlib import Path
import sys

import fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from copy_integrity import associate_copy, line_text, raw_text
from grade_catalogue import PACKAGE_ROOT, visible_copy
from test_linked_copy import BODY, linked_fixture


def main(destination):
    destination.mkdir(parents=True, exist_ok=True)
    cases = []
    for spacing in (25, 70, 180):
        for reverse in (False, True):
            cases.append((f'linked-tail-{spacing}-{reverse}', BODY, spacing, reverse, 'correct'))
    cases.append(('every-word-linked', ' '.join(BODY).split(), 25, False, 'correct'))
    for defect in ('missing', 'extra', 'duplicate', 'reorder', 'wrong', 'invisible', 'transparent',
                   'white-on-white', 'occluded', 'clipped', 'superseded'):
        cases.append(('tail-' + defect, BODY, 70, True, defect))
    records = []
    for name, parts, spacing, reverse, defect in cases:
        raw, row, regions = linked_fixture(parts, spacing, reverse)
        if defect == 'extra':
            raw, row, regions = linked_fixture(parts + ['WRONG.'], spacing, reverse)
            row['description'] = ' '.join(parts)
        if defect == 'duplicate':
            raw, row, regions = linked_fixture(parts + [parts[-1]], spacing, reverse)
            row['description'] = ' '.join(parts)
        if defect == 'reorder':
            row['description'] = ' '.join(parts[::-1])
        if defect == 'superseded':
            row['superseded'] = ['For indoor use only.']
        document = fitz.open()
        page = document.new_page(width=820, height=920)
        for face in ('Regular', 'Bold'):
            page.insert_font(fontname=face, fontfile=str(PACKAGE_ROOT / f'workspace/input/NotoSans-{face}.ttf'))
        tail_box = None
        for block in raw['blocks']:
            for line in block['lines']:
                text = line_text(line).rstrip()
                is_tail = text == parts[-1]
                if is_tail and defect == 'missing':
                    continue
                if is_tail and defect == 'wrong':
                    text = 'outdoors.'
                title = line['spans'][0]['size'] == 16
                start = len(page.get_contents())
                page.insert_text(line['spans'][0]['chars'][0]['origin'], text,
                    fontname='Bold' if title else 'Regular', fontsize=16 if title else 10,
                    render_mode=3 if is_tail and defect == 'invisible' else 0,
                    fill_opacity=0 if is_tail and defect == 'transparent' else 1,
                    color=(1, 1, 1) if is_tail and defect == 'white-on-white' else (0, 0, 0))
                if is_tail:
                    tail_box = fitz.Rect(line['bbox']) + (-2, -2, 2, 2)
                    if defect == 'clipped':
                        for xref in page.get_contents()[start:]:
                            document.update_stream(xref, b'q 0 0 0 0 re W n\n' + document.xref_stream(xref) + b'\nQ')
        if defect == 'occluded':
            page.draw_rect(tail_box, color=None, fill=(1, 1, 1), overlay=True)
        content = document.tobytes()
        (destination / (name + '.pdf')).write_bytes(content)
        printed_raw, text = visible_copy(page, content)
        result = associate_copy(printed_raw, [row], regions)[row['sku']]
        expected = defect == 'correct'
        passed = result['name_price_code'] and result['description_complete'] == expected
        records.append({'case': name, 'expected_description': expected, 'passed': passed,
                        'visible_text': text, 'associated_text': raw_text(result['raw']),
                        'result': {key: value for key, value in result.items() if key != 'raw'}})
        (destination / 'results.json').write_text(json.dumps(records, indent=2))
        print(json.dumps({'case': name, 'passed': passed}), flush=True)
        document.close()
    assert all(record['passed'] for record in records), [record['case'] for record in records if not record['passed']]


if __name__ == '__main__':
    main(Path(sys.argv[1]))
