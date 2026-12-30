"""Linked body stories retain every printed token before auxiliary filtering."""

from pathlib import Path
import sys
import unittest
import xml.etree.ElementTree as ET

import fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from copy_integrity import associate_copy, native_copy_regions, raw_text
from test_copy_spans import ROW, catalogue, make_line, run


BODY = ['A quiet lamp brings', 'warm light to the room.', 'For indoor use', 'only.']


def linked_fixture(parts=BODY, spacing=35, reverse_geometry=False, backwards_only=False):
    row = {**ROW, 'description': ' '.join(parts)}
    lines = catalogue(row=row)['blocks'][0]['lines'][:2]
    root = ET.Element('SCRIBUSUTF8NEW')
    header = ET.SubElement(root, 'PAGEOBJECT', PTYPE='4', ItemID='header', OwnPage='0',
                           XPOS='20', YPOS='30', WIDTH='780', HEIGHT='65')
    ET.SubElement(header, 'ITEXT', CH=row['name'] + ' ' + row['price'] + ' ' + row['sku'])
    frames = []
    for index, part in enumerate(parts):
        offset = len(parts) - index - 1 if reverse_geometry else index
        baseline = 125 + offset * spacing
        line = make_line([run(part + '   ')], baseline)
        lines.append(line)
        attributes = dict(PTYPE='4', ItemID=f'body-{index}', OwnPage='0', XPOS='35',
                          YPOS=str(baseline - 12), WIDTH='745', HEIGHT='20')
        if index:
            attributes['BACKITEM'] = f'body-{index - 1}'
        if index + 1 < len(parts) and not backwards_only:
            attributes['NEXTITEM'] = f'body-{index + 1}'
        frame = ET.Element('PAGEOBJECT', **attributes)
        if not index:
            ET.SubElement(frame, 'ITEXT', CH=row['description'])
        frames.append(frame)
    root.extend(reversed(frames))
    regions = native_copy_regions(root, {0: (0, 0)}, {0: (0, 0)})[0]
    raw = {'blocks': [{'lines': [line]} for line in reversed(lines)]}
    return raw, row, regions


class LinkedCopyTests(unittest.TestCase):
    def assert_result(self, raw, row, regions, complete):
        result = associate_copy(raw, [row], regions)[row['sku']]
        self.assertTrue(result['name_price_code'])
        self.assertEqual(result['description_complete'], complete)
        return result

    def test_single_word_tails_across_splits_distances_and_native_chain_order(self):
        for tail in ('only.', 'gently.', 'recommended.', 'outside.'):
            description = BODY[:-1] + [tail]
            for parts in (description, ' '.join(description).split()):
                for spacing in (25, 70, 180):
                    for reverse in (False, True):
                        for backwards in (False, True):
                            with self.subTest(tail=tail, words=len(parts), spacing=spacing,
                                              reverse=reverse, backwards=backwards):
                                raw, row, regions = linked_fixture(parts, spacing, reverse, backwards)
                                result = self.assert_result(raw, row, regions, True)
                                self.assertIn(tail, raw_text(result['raw']))

    def test_missing_word_at_every_position_is_not_repaired(self):
        parts = ' '.join(BODY).split()
        for position in range(len(parts)):
            with self.subTest(position=position):
                raw, row, regions = linked_fixture(parts)
                del raw['blocks'][len(parts) - position - 1]
                self.assert_result(raw, row, regions, False)

    def test_foreign_and_duplicate_words_in_linked_frames_are_not_auxiliary(self):
        for position in (0, 2, 4):
            for addition in ('WRONG.', 'only.', 'A superseded sentence.'):
                with self.subTest(position=position, addition=addition):
                    parts = BODY.copy()
                    parts.insert(position, addition)
                    raw, row, regions = linked_fixture(parts, 90)
                    row['description'] = ' '.join(BODY)
                    self.assert_result(raw, row, regions, False)

    def test_incorrect_order_and_replaced_tail_are_rejected(self):
        for parts in (BODY[::-1], BODY[:-2] + BODY[-2:][::-1], BODY[:-1] + ['outdoors.']):
            with self.subTest(parts=parts):
                raw, row, regions = linked_fixture(parts, reverse_geometry=True)
                row['description'] = ' '.join(BODY)
                self.assert_result(raw, row, regions, False)

    def test_superseded_text_remains_a_veto_across_linked_frames(self):
        raw, row, regions = linked_fixture()
        row['superseded'] = ['For indoor use only.']
        result = self.assert_result(raw, row, regions, False)
        self.assertEqual(result['superseded_visible_copy']['description'], row['superseded'])

    def test_unlinked_auxiliary_story_is_still_excluded(self):
        for explicit_identity in (False, True):
            with self.subTest(explicit_identity=explicit_identity):
                raw, row, regions = linked_fixture()
                raw['blocks'].append({'lines': [make_line([run('AUTUMN EDITION')], 700)]})
                region = {'bbox': (35, 685, 780, 710), 'single_story': True}
                if explicit_identity:
                    region.update(story='furniture', frame='footer')
                regions.append(region)
                result = self.assert_result(raw, row, regions, True)
                self.assertNotIn('AUTUMN', raw_text(result['raw']))

    def test_two_body_stories_are_not_merged(self):
        raw, row, regions = linked_fixture()
        other_raw, other, other_regions = linked_fixture(BODY[:-1] + ['gently.'])
        other.update(sku='HH-2203', name='Forest lantern', price='£67')
        other_raw['blocks'][-1]['lines'][0] = make_line([run(other['name'], 'NotoSans-Bold', 16)])
        other_raw['blocks'][-2]['lines'][0] = make_line([run(other['price'] + ' ' + other['sku'])], 85)
        matrix = fitz.Matrix(1, 0, 0, 1, 900, 0)
        for block in other_raw['blocks']:
            for line in block['lines']:
                line['bbox'] = tuple(fitz.Rect(line['bbox']) * matrix)
                for span in line['spans']:
                    span['bbox'] = tuple(fitz.Rect(span['bbox']) * matrix)
                    for char in span['chars']:
                        char['bbox'] = tuple(fitz.Rect(char['bbox']) * matrix)
                        char['origin'] = tuple(fitz.Point(char['origin']) * matrix)
        for region in other_regions:
            region['bbox'] = fitz.Rect(region['bbox']) * matrix
            region['story'] = 'other-' + region['story']
            region['frame'] = 'other-' + region['frame']
            if region.get('sku'):
                region['sku'] = other['sku']
        combined = {'blocks': raw['blocks'] + other_raw['blocks']}
        results = associate_copy(combined, [row, other], regions + other_regions)
        for code, result in results.items():
            with self.subTest(code=code):
                self.assertTrue(result['name_price_code'])
                self.assertTrue(result['description_complete'])


if __name__ == '__main__':
    unittest.main()
