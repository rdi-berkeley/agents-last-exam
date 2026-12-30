"""Offline regressions for typography-independent approved-copy extraction."""

import copy
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import fitz
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from copy_integrity import associate_copy, complete_fields, copy_tokens, line_text, raw_text
from grade_catalogue import description_fragments, glyph_words, page_brand_fill


ROW = {'sku': 'HH-1041', 'name': 'Harbour lantern', 'price': '£42',
       'description': 'A hand-finished lantern with a smoked glass globe. Carry it by the swing handle.'}


def make_line(runs, baseline=60):
    position = 40.0
    spans = []
    for text, font, size, gap in runs:
        position += gap
        chars = []
        for character in text:
            advance = size * (.26 if character.isspace() else .5)
            chars.append({'c': character, 'origin': (position, baseline),
                          'bbox': (position, baseline - .8 * size, position + advance, baseline + .2 * size)})
            position += advance
        if chars:
            spans.append({'chars': chars, 'font': font, 'size': size, 'ascender': .8, 'descender': -.2,
                          'bbox': (chars[0]['bbox'][0], baseline - .8 * size, position, baseline + .2 * size)})
    return {'dir': (1, 0), 'bbox': (40, baseline - 16, position, baseline + 4), 'spans': spans}


def run(text, font='NotoSans-Regular', size=10, gap=0):
    return text, font, size, gap


def catalogue(header=None, title=None, description=None, row=ROW):
    lines = [make_line(title or [run(row['name'], 'NotoSans-Bold', 16)])]
    lines.append(make_line(header or [run(row['price'] + ' ' + row['sku'])], 85))
    lines.append(make_line(description or [run(row['description'])], 110))
    return {'blocks': [{'lines': lines}]}


class CopySpanTests(unittest.TestCase):
    def assert_complete(self, raw, row=ROW):
        result = complete_fields(raw, row)
        self.assertEqual(result['fields'], dict.fromkeys(('name', 'price', 'sku', 'description'), True))
        associated = associate_copy(raw, [row])[row['sku']]
        self.assertEqual(associated['anchor_count'], 1)
        self.assertTrue(associated['name_price_code'])
        self.assertTrue(associated['description_complete'])

    def test_literal_whitespace_ownership_and_fonts(self):
        for font in ('NotoSans-Regular', 'NotoSans-Bold', 'DejaVuSans'):
            for size in (9, 10, 11, 14):
                for spaces in (' ', '   ', '\t', '\u00a0', '\u2002'):
                    for location in ('preceding', 'following', 'separate'):
                        with self.subTest(font=font, size=size, spaces=spaces, location=location):
                            segments = {'preceding': [run('£42' + spaces, font, size), run('HH-1041')],
                                        'following': [run('£42', font, size), run(spaces + 'HH-1041')],
                                        'separate': [run('£42', font, size), run(spaces, font, size), run('HH-1041')]}
                            raw = catalogue(header=segments[location])
                            self.assertEqual(line_text(raw['blocks'][0]['lines'][1]), '£42' + spaces + 'HH-1041')
                            self.assert_complete(raw)

    def test_header_fields_cross_typographic_roles(self):
        for field in ('price', 'sku'):
            for position in range(1, len(ROW[field])):
                for first_size, second_size in ((10, 14), (14, 10), (16, 11), (11, 16)):
                    with self.subTest(field=field, position=position, sizes=(first_size, second_size)):
                        fragments = [run(ROW[field][:position], 'NotoSans-Bold', first_size),
                                     run(ROW[field][position:], 'NotoSans-Regular', second_size)]
                        header = fragments + [run(' ' + ROW['sku'])] if field == 'price' else [run(ROW['price'] + ' ')] + fragments
                        self.assert_complete(catalogue(header=header))

    def test_geometric_gap_in_every_consumer(self):
        for font in ('NotoSans-Regular', 'NotoSans-Bold', 'DejaVuSans'):
            for size in (9, 10, 11, 14):
                with self.subTest(font=font, size=size):
                    raw = catalogue(header=[run('£42', font, size), run('HH-1041', gap=2.6)],
                                    title=[run('Harbour', 'NotoSans-Bold', 16), run('lantern', 'NotoSans-Bold', 14, 3.64)],
                                    description=[run(word, gap=2.6 if index else 0)
                                                 for index, word in enumerate(ROW['description'].split())])
                    self.assert_complete(raw)
                    self.assertIn('£42 HH-1041', raw_text(raw))
                    self.assertEqual([word for word, chars in glyph_words(raw)][2:4], ['£42', 'hh-1041'])
                    fragments = description_fragments(raw, ROW['description'], ROW['name'])
                    self.assertEqual(len(fragments), 1)
                    self.assertEqual(fragments[0][1], ROW['description'].casefold())

    def test_geometric_gap_within_one_span(self):
        raw = catalogue(header=[run('£42'), run('HH-1041', gap=2.6)])
        line = raw['blocks'][0]['lines'][1]
        line['spans'][0]['chars'].extend(line['spans'].pop()['chars'])
        self.assertEqual(line_text(line), '£42 HH-1041')
        self.assert_complete(raw)

    def test_every_midword_split_and_small_kerning(self):
        for field in ('name', 'price', 'sku', 'description'):
            text = ROW[field]
            for position in range(1, len(text)):
                for gap in (0, .2, .8):
                    with self.subTest(field=field, position=position, gap=gap):
                        font, size = ('NotoSans-Bold', 16) if field == 'name' else ('NotoSans-Regular', 10)
                        segments = [run(text[:position], font, size), run(text[position:], font, size, gap)]
                        if field == 'name':
                            raw = catalogue(title=segments)
                        elif field == 'description':
                            raw = catalogue(description=segments)
                        elif field == 'price':
                            raw = catalogue(header=segments + [run(' ' + ROW['sku'])])
                        else:
                            raw = catalogue(header=[run(ROW['price'] + ' ')] + segments)
                        self.assert_complete(raw)

    def test_no_blind_separator_or_reference_repair(self):
        raw = catalogue(header=[run('£42'), run('HH-1041')])
        self.assertEqual(line_text(raw['blocks'][0]['lines'][1]), '£42HH-1041')
        fields = complete_fields(raw, ROW)['fields']
        self.assertFalse(fields['price'])
        self.assertFalse(fields['sku'])
        self.assertFalse(associate_copy(raw, [ROW])[ROW['sku']]['name_price_code'])
        raw = catalogue(description=[run('Ahand-finished lantern with a smoked glass globe. Carry it by the swing handle.')])
        self.assertFalse(complete_fields(raw, ROW)['description_complete'])

    def test_heading_space_in_body_font(self):
        raw = catalogue(title=[run('Harbour', 'NotoSans-Bold', 16), run(' '), run('lantern', 'NotoSans-Bold', 14)])
        self.assert_complete(raw)

    def test_punctuation_ligatures_and_line_hyphenation(self):
        row = {**ROW, 'description': 'A fine office finish: hand-finished, calm and durable.'}
        raw = catalogue(row=row, description=[run('A ﬁne ofﬁce ﬁnish: hand-ﬁnished, calm and durable.')])
        self.assert_complete(raw, row)
        raw = catalogue(row=row)
        raw['blocks'][0]['lines'][2:] = [make_line([run('A fine office finish: hand-')], 110),
                                       make_line([run('finished, calm and durable.')], 123)]
        self.assert_complete(raw, row)

    def test_independent_missing_wrong_duplicate_fields(self):
        for field in ('name', 'price', 'sku', 'description'):
            for mode in ('missing', 'wrong', 'duplicate'):
                with self.subTest(field=field, mode=mode):
                    value = {'missing': '', 'wrong': {'name': 'Foreign title', 'price': '£43', 'sku': 'HH-9999',
                                                     'description': 'A foreign description.'}[field],
                             'duplicate': ROW[field] + ' ' + ROW[field]}[mode]
                    modified = {**ROW, field: value}
                    raw = catalogue(row=modified)
                    fields = complete_fields(raw, ROW)['fields']
                    self.assertFalse(fields[field])
                    if field in ('price', 'sku'):
                        self.assertTrue(fields['description'])
                    if field == 'description':
                        self.assertTrue(all(fields[key] for key in ('name', 'price', 'sku')))

    def test_description_is_ordered_and_complete(self):
        words = ROW['description'].split()
        for variant in (' '.join(words[1:]), ' '.join(words[::-1]),
                        ROW['description'] + ' Superseded sentence.',
                        ROW['description'] + ' ' + words[-1],
                        ROW['description'].replace('smoked', 'clear')):
            with self.subTest(variant=variant):
                self.assertFalse(complete_fields(catalogue(description=[run(variant)]), ROW)['description_complete'])

    def test_name_in_description_is_not_header(self):
        row = {**ROW, 'description': 'Harbour lantern is the approved product name.'}
        raw = catalogue(row=row)
        raw['blocks'][0]['lines'].pop(0)
        self.assertFalse(complete_fields(raw, row)['fields']['name'])
        self.assert_complete(catalogue(row=row), row)

    def test_two_skus_shared_story_and_duplicate_anchor(self):
        second = {'sku': 'HH-1206', 'name': 'Cloud pouf', 'price': '£56',
                  'description': 'A soft round pouf with a woven base.'}
        first_raw = catalogue(header=[run('£42', 'NotoSans-Bold', 11), run('   HH-1041')])
        second_raw = catalogue(row=second, header=[run('£56', 'NotoSans-Bold', 11), run('HH-1206', gap=2.6)])
        for line in second_raw['blocks'][0]['lines']:
            line['bbox'] = tuple(value + (100 if index % 2 else 0) for index, value in enumerate(line['bbox']))
        raw = {'blocks': first_raw['blocks'] + second_raw['blocks']}
        regions = [{'bbox': (0, 0, 900, 300), 'story': 'shared', 'single_story': False}]
        results = associate_copy(raw, [ROW, second], regions)
        self.assertTrue(all(result['name_price_code'] and result['description_complete'] for result in results.values()))
        raw = copy.deepcopy(first_raw)
        raw['blocks'][0]['lines'].append(make_line([run('HH-1041')], 140))
        result = associate_copy(raw, [ROW])[ROW['sku']]
        self.assertEqual(result['anchor_count'], 2)
        self.assertFalse(result['name_price_code'])
        self.assertTrue(result['description_complete'])

    def test_space_only_and_empty_lines_do_not_create_copy(self):
        for raw in ({'blocks': []}, {'blocks': [{'lines': [make_line([run('   ')])]}]}):
            result = associate_copy(raw, [ROW])[ROW['sku']]
            self.assertFalse(result['name_price_code'])
            self.assertFalse(result['description_complete'])
            self.assertEqual(result['anchor_count'], 0)

    def test_rotated_geometric_word_gap(self):
        for matrix, direction in ((fitz.Matrix(0, -1, 1, 0, 0, 400), (0, -1)),
                                  (fitz.Matrix(-1, 0, 0, -1, 400, 200), (-1, 0))):
            with self.subTest(direction=direction):
                line = make_line([run('£42'), run('HH-1041', gap=2.6)])
                line['dir'] = direction
                for span in line['spans']:
                    for char in span['chars']:
                        char['bbox'] = tuple(fitz.Rect(char['bbox']) * matrix)
                        char['origin'] = tuple(fitz.Point(char['origin']) * matrix)
                self.assertEqual(line_text(line), '£42 HH-1041')

    def test_uniform_tracking_does_not_split_words(self):
        for tracking in (.1, .2, .3):
            for split_spans in (False, True):
                with self.subTest(tracking=tracking, split_spans=split_spans):
                    text = '£42 HH-1041'
                    line = make_line([run(character, gap=10 * tracking if index else 0)
                                      for index, character in enumerate(text)])
                    if not split_spans:
                        span = line['spans'][0]
                        span['chars'] = [char for item in line['spans'] for char in item['chars']]
                        line['spans'] = [span]
                    self.assertEqual(line_text(line), text)
                    raw = catalogue()
                    raw['blocks'][0]['lines'][1] = line
                    self.assert_complete(raw)
                    for span in line['spans']:
                        span['chars'] = [char for char in span['chars'] if not char['c'].isspace()]
                    self.assertEqual(line_text(line), text)
                    self.assert_complete(raw)

    def test_real_pdf_tracking_and_extractor_generated_spaces(self):
        font_path = Path(__file__).resolve().parents[1] / 'assets/package/workspace/input/NotoSans-Regular.ttf'
        for tracking in (0, .5, 1, 1.5, 2, 3):
            with self.subTest(tracking=tracking):
                with fitz.open() as document:
                    page = document.new_page()
                    page.insert_font(fontname='regular', fontfile=str(font_path))
                    page.insert_text((40, 85), '£42 HH-1041', fontname='regular', fontsize=10)
                    for xref in page.get_contents():
                        stream = document.xref_stream(xref)
                        document.update_stream(xref, stream.replace(b'Tf', ('Tf %s Tc' % tracking).encode()))
                    extracted = page.get_text('rawdict', flags=fitz.TEXTFLAGS_TEXT)
                    line = extracted['blocks'][0]['lines'][0]
                    self.assertEqual(line_text(line), '£42 HH-1041')
                    raw = catalogue()
                    raw['blocks'][0]['lines'][1] = line
                    self.assert_complete(raw)

    def test_preserved_whitespace_cannot_mask_background(self):
        page = SimpleNamespace(rect=fitz.Rect(0, 0, 100, 100))
        press = SimpleNamespace(lab_from_cmyk=lambda samples: samples[..., :3].astype(float))
        whitespace = catalogue(header=[run(' ' * 20)])
        whitespace['blocks'][0]['lines'] = [whitespace['blocks'][0]['lines'][1]]
        blank = np.zeros((100, 100, 4), dtype=np.uint8)
        for foreign_patch in (False, True):
            with self.subTest(foreign_patch=foreign_patch):
                pixels = blank.copy()
                if foreign_patch:
                    pixels[80:86, 50:56, 0] = 100
                with patch('grade_catalogue.printed_cmyk', return_value=pixels):
                    accepted, metrics = page_brand_fill(b'', 0, page, whitespace,
                        np.zeros((100, 100), dtype=bool), [0, 0, 0, 0], None, None, press)
                self.assertEqual(accepted, not foreign_patch)


if __name__ == '__main__':
    unittest.main(verbosity=2)
