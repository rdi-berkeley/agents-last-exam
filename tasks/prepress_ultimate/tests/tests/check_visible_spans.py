"""Real font-program and composed-print checks; run only in the Task Sandbox."""

import json
from pathlib import Path
import sys

import fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from copy_integrity import associate_copy, complete_fields, raw_text
from grade_catalogue import PACKAGE_ROOT, visible_copy


ROW = {'name': 'Harbour lantern', 'price': '£42', 'sku': 'HH-1041',
       'description': 'A fine lantern with a smoked glass globe. Carry it by the swing handle.'}
DESCRIPTION_LINES = ['A fine lantern with a smoked glass globe.', 'Carry it by the swing handle.']


def document_for(case):
    document = fitz.open()
    page = document.new_page(width=360, height=190)
    fonts = {}
    for name, filename in [('regular', 'NotoSans-Regular.ttf'), ('bold', 'NotoSans-Bold.ttf')]:
        path = PACKAGE_ROOT / 'workspace/input' / filename
        fonts[name] = fitz.Font(fontfile=str(path))
        page.insert_font(fontname=name, fontfile=str(path))

    def write(text, position, face='regular', size=10, **options):
        page.insert_text(position, text, fontname=face, fontsize=size, color=(0, 0, 0), **options)
        return position[0] + fonts[face].text_length(text, fontsize=size), position[1]

    name = ROW['name'] if case != 'wrong-name' else 'Foreign lantern'
    if case == 'split-name-description':
        position = write('Har', (30, 40), 'bold', 16)
        position = write('bour ', position, 'bold', 14)
        write('lantern', position, 'bold', 16)
    else:
        write(name, (30, 40), 'bold', 16)
    price, sku = ROW['price'], ROW['sku']
    if case == 'wrong-price':
        price = '£43'
    if case == 'wrong-sku':
        sku = 'HH-9999'
    if case == 'literal-price-gap':
        price = '£4 2'
    if case == 'literal-sku-gap':
        sku = 'HH-10 41'
    if case == 'missing-price':
        price = ''
    if case == 'missing-sku':
        sku = ''
    options = {'invisible': {'render_mode': 3}, 'transparent': {'fill_opacity': 0}}.get(case, {})
    header_start = len(page.get_contents())
    if case == 'preceding-spaces':
        position = write(price + '   ', (30, 65), 'bold', 11, **options)
        write(sku, position)
    elif case in ('same-font-same-size', 'same-font-mixed-size', 'different-font-same-size'):
        face = 'bold' if case == 'different-font-same-size' else 'regular'
        size = 11 if case == 'same-font-mixed-size' else 10
        position = write(price + ' ', (30, 65), face, size)
        write('  ' + sku, position)
    elif case == 'separate-space-span':
        position = write(price, (30, 65), 'bold', 11)
        position = write('   ', position, 'bold', 8)
        write(sku, position)
    elif case == 'geometric-gap':
        position = write(price, (30, 65), 'bold', 11)
        write(sku, (position[0] + 6, position[1]))
    elif case == 'contiguous-fragments':
        position = (30, 65)
        for index, fragment in enumerate(('£', '4', '2', '   ', 'H', 'H', '-', '10', '41')):
            position = write(fragment, position, 'bold' if index % 2 else 'regular', 10 + index % 2)
    elif case == 'mixed-header-roles':
        position = write('£', (30, 65), 'bold', 14)
        position = write('42   HH-', position, 'regular', 10)
        write('1041', position, 'bold', 16)
    elif case == 'hidden-digit':
        position = write(price + '   HH-10', (30, 65), 'regular', 10)
        position = write('4', position, 'bold', 10, render_mode=3)
        write('1', position)
    elif case == 'no-word-gap':
        position = write(price, (30, 65), 'bold', 11)
        write(sku, position)
    else:
        position = write(price, (30, 65), 'bold', 11, **options)
        write('   ' + sku, position, **options)
    header_streams = page.get_contents()[header_start:]
    if case == 'duplicate-price':
        write(price, (180, 65), 'bold', 11)
    if case == 'duplicate-sku':
        write(sku, (180, 65))
    if case == 'white-on-white':
        for xref in header_streams:
            stream = document.xref_stream(xref)
            document.update_stream(xref, stream.replace(b'0 0 0 rg', b'1 1 1 rg'))
    if case == 'tracked-header':
        for xref in header_streams:
            document.update_stream(xref, document.xref_stream(xref).replace(b'Tf', b'Tf 2 Tc'))
    if case == 'clipped':
        for xref in header_streams:
            document.update_stream(xref, b'q 0 0 0 0 re W n\n' + document.xref_stream(xref) + b'\nQ')
    if case in ('occluded', 'hidden-approved-overlay'):
        page.draw_rect((25, 48, 170, 70), color=None, fill=(1, 1, 1), overlay=True)
        if case == 'hidden-approved-overlay':
            write('WRONG  HH-9999', (30, 65))
    for index, text in enumerate(DESCRIPTION_LINES):
        if case == 'wrong-description':
            text = text.replace('smoked', 'clear')
        if case == 'missing-description' and index == 1:
            continue
        if case == 'ligature':
            text = text.replace('fine', 'ﬁne')
        if case == 'split-name-description':
            position = (30, 95 + 15 * index)
            for fragment_index, fragment in enumerate((text[:4], text[4:13], text[13:])):
                position = write(fragment, position, size=9 + fragment_index)
        elif case == 'geometric-description':
            position = (30, 95 + 15 * index)
            for word in text.split():
                position = write(word, position)
                position = position[0] + 2.6, position[1]
        else:
            write(text, (30, 95 + 15 * index), render_mode=3 if case == 'hidden-description' else 0)
    if case == 'superseded-description':
        write('A superseded sentence.', (30, 130))
    return document


def main(destination):
    destination.mkdir(parents=True, exist_ok=True)
    positives = ['following-spaces', 'preceding-spaces', 'separate-space-span', 'geometric-gap',
                 'same-font-same-size', 'same-font-mixed-size', 'different-font-same-size',
                 'contiguous-fragments', 'split-name-description', 'geometric-description', 'ligature', 'tracked-header',
                 'mixed-header-roles']
    negatives = {'wrong-name': 'name', 'wrong-price': 'price', 'wrong-sku': 'sku',
                 'literal-price-gap': 'price', 'literal-sku-gap': 'sku',
                 'missing-price': 'price', 'missing-sku': 'sku', 'duplicate-price': 'price', 'duplicate-sku': 'sku',
                 'wrong-description': 'description', 'missing-description': 'description',
                 'superseded-description': 'description', 'hidden-description': 'description',
                 'invisible': 'sku', 'transparent': 'sku', 'white-on-white': 'sku',
                 'clipped': 'sku', 'occluded': 'sku', 'hidden-approved-overlay': 'sku',
                 'hidden-digit': 'sku', 'no-word-gap': 'sku'}
    records = []
    for case in positives + list(negatives):
        document = document_for(case)
        content = document.tobytes()
        (destination / (case + '.pdf')).write_bytes(content)
        raw, text = visible_copy(document[0], content)
        result = associate_copy(raw, [ROW])[ROW['sku']]
        fields = complete_fields(raw, ROW)['fields']
        passed = all(fields.values()) and result['name_price_code'] and result['description_complete'] if case in positives else not fields[negatives[case]]
        records.append({'case': case, 'expected': 'complete' if case in positives else 'reject ' + negatives[case],
                        'passed': passed, 'fields': fields, 'anchor_count': result['anchor_count'], 'text': text})
        assert raw_text(raw) == text
        document.close()
        print(json.dumps(records[-1]), flush=True)
    (destination / 'results.json').write_text(json.dumps(records, indent=2) + '\n')
    assert all(record['passed'] for record in records), [record['case'] for record in records if not record['passed']]


if __name__ == '__main__':
    main(Path(sys.argv[1]))
