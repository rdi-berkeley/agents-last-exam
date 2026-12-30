"""Real print checks for auxiliary type; run only in the managed Task image."""

import json
from pathlib import Path
import sys

import fitz
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from grade_catalogue import MM, PACKAGE_ROOT, copy_exclusion_mask, live_type_safety, visible_copy


def main(destination):
    destination.mkdir(parents=True, exist_ok=True)
    records = []
    cases = [('safe-number', '1', (100, 280), True, {}),
             ('safe-heading', 'AUTUMN / WINTER', (70, 12), True, {}),
             ('left', '1', (4, 100), False, {}),
             ('right', '1', (208, 100), False, {}),
             ('top', 'AUTUMN / WINTER', (70, 5), False, {}),
             ('bottom', '1', (100, 294), False, {}),
             ('punctuation', '-', (4, 100), False, {}),
             ('accent', 'é', (4, 100), False, {}),
             ('rotated-safe', 'AUTUMN', (100, 100), True, {'rotate': 90}),
             ('rotated-unsafe', 'AUTUMN', (4, 100), False, {'rotate': 90}),
             ('leading-whitespace', '          1', (4, 100), True, {}),
             ('trailing-whitespace', '1' + ' ' * 40, (195, 100), True, {}),
             ('invisible', '1', (4, 100), True, {'render_mode': 3}),
             ('transparent', '1', (4, 100), True, {'fill_opacity': 0}),
             ('background-colour', '1', (4, 100), True, {'color': (1, 1, 1)}),
             ('occluded', 'H', (4, 100), True, {}),
             ('partial', 'H', (4, 100), False, {}),
             ('unembedded-auxiliary', '1', (4, 100), False, {'fontname': 'helv'})]
    for name, text, position, expected, options in cases:
        with fitz.open() as document:
            page = document.new_page(width=216 * MM, height=303 * MM)
            page.set_trimbox(fitz.Rect(3 * MM, 3 * MM, 213 * MM, 300 * MM))
            page.insert_font(fontname='regular', fontfile=str(PACKAGE_ROOT / 'workspace/input/NotoSans-Regular.ttf'))
            page.insert_text(tuple((value + 3) * MM for value in position), text,
                             fontsize=9, **{'fontname': 'regular', **options})
            if name in ('occluded', 'partial'):
                box = next(fitz.Rect(char['bbox']) for block in page.get_text('rawdict')['blocks']
                           for line in block.get('lines', []) for span in line['spans'] for char in span['chars'])
                if name == 'partial':
                    box.x0 += box.width * .25
                page.draw_rect(box, color=None, fill=(1, 1, 1), overlay=True)
            content = document.tobytes()
            (destination / (name + '.pdf')).write_bytes(content)
            raw, approved_text = visible_copy(page, content)
            actual, detail = live_type_safety(raw, page)
            record = {'case': name, 'expected_safe': expected, 'actual_safe': actual,
                      'passed': expected == actual, 'approved_text': approved_text, 'detail': detail}
            records.append(record)
            (destination / 'results.json').write_text(json.dumps(records, indent=2))
            print(json.dumps(record), flush=True)
    cases = [('hole-number', '1', (90, 105), False, {}),
             ('hole-heading', 'AUTUMN', (90, 105), False, {}),
             ('outside-outline-number', '1', (130, 105), True, {}),
             ('outside-outline-heading', 'AUTUMN', (130, 105), True, {}),
             ('solid-outline', '1', (82, 105), False, {}),
             ('hole-rotated', '1', (90, 105), False, {'rotate': 90}),
             ('hole-invisible', '1', (90, 105), True, {'render_mode': 3}),
             ('hole-transparent', '1', (90, 105), True, {'fill_opacity': 0}),
             ('hole-occluded', 'H', (90, 105), True, {}),
             ('hole-partial', 'H', (90, 105), False, {}),
             ('hole-unembedded', '1', (90, 105), False, {'fontname': 'helv'}),
             ('counter-clear', 'O', (90, 105), True, {'fontsize': 60})]
    for name, text, position, expected, options in cases:
        with fitz.open() as document:
            page = document.new_page(width=216 * MM, height=303 * MM)
            page.set_trimbox(fitz.Rect(3 * MM, 3 * MM, 213 * MM, 300 * MM))
            page.insert_font(fontname='regular', fontfile=str(PACKAGE_ROOT / 'workspace/input/NotoSans-Regular.ttf'))
            occupied = np.zeros((int(page.rect.height * 300 / 72) + 1,
                                 int(page.rect.width * 300 / 72) + 1), bool)
            if name != 'counter-clear':
                for coordinates, fill in (((80, 90, 120, 125), True), ((87, 97, 113, 118), False)):
                    rectangle = fitz.Rect(tuple((value + 3) * MM for value in coordinates))
                    page.draw_rect(rectangle, color=None, fill=(0, 0, 0) if fill else (1, 1, 1))
                    left, top, right, bottom = (int(round(value * 300 / 72)) for value in rectangle)
                    occupied[top:bottom, left:right] = fill
            page.insert_text(tuple((value + 3) * MM for value in position), text,
                             **{'fontname': 'regular', 'fontsize': 9, 'color': (.6, .1, .1), **options})
            if name in ('hole-occluded', 'hole-partial', 'counter-clear'):
                box = next(fitz.Rect(char['bbox']) for block in page.get_text('rawdict')['blocks']
                           for line in block.get('lines', []) for span in line['spans'] for char in span['chars'])
                if name == 'hole-partial':
                    box.x0 += box.width * .25
                if name == 'counter-clear':
                    center = box.tl + (box.br - box.tl) * .5
                    box = fitz.Rect(center.x - 1, center.y - 1, center.x + 1, center.y + 1)
                    left, top, right, bottom = (int(round(value * 300 / 72)) for value in box)
                    occupied[top:bottom, left:right] = True
                page.draw_rect(box, color=None, fill=(0, 0, 0) if name == 'counter-clear' else (1, 1, 1))
            content = document.tobytes()
            (destination / (name + '.pdf')).write_bytes(content)
            raw, approved_text = visible_copy(page, content)
            actual, detail = live_type_safety(raw, page, copy_exclusion_mask(occupied))
            record = {'case': name, 'expected_safe': expected, 'actual_safe': actual,
                      'passed': expected == actual, 'approved_text': approved_text, 'detail': detail}
            records.append(record)
            (destination / 'results.json').write_text(json.dumps(records, indent=2))
            print(json.dumps(record), flush=True)
    assert all(record['passed'] for record in records), [record['case'] for record in records if not record['passed']]


if __name__ == '__main__':
    main(Path(sys.argv[1]))
