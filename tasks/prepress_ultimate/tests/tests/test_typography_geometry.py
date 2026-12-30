"""Font raster and native frame association regressions independent of layout."""

import sys
from pathlib import Path
import unittest

import fitz
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from copy_integrity import associate_copy, line_glyph_bounds, raw_text, superseded_copy
from glyph_visibility import glyph_owners, readable_identities
from test_copy_spans import ROW, catalogue, make_line, run


class FrameWhitespaceTests(unittest.TestCase):
    def fixture(self, padding=' ', split=False, reverse_blocks=False):
        row = {**ROW, 'description': 'A quiet lamp. The glass shade spreads a warm glow. Clean gently.'}
        raw = catalogue(row=row)
        lines = raw['blocks'][0]['lines'][:2]
        for text, baseline in (('A quiet lamp.', 115), ('The glass shade spreads a warm glow.', 130),
                               ('Clean gently.', 145)):
            segments = [run(text), run(padding)] if split else [run(text + padding)]
            lines.append(make_line(segments, baseline))
        right = max(line_glyph_bounds(line).x1 for line in lines[2:])
        regions = [{'bbox': (20, 30, 800, 95), 'sku': row['sku'], 'story': 'header', 'single_story': True},
                   {'bbox': (35, 100, right, 160), 'story': 'description', 'single_story': True}]
        raw = {'blocks': [{'lines': [line]} for line in lines]}
        if reverse_blocks:
            raw['blocks'].reverse()
        return raw, row, regions

    def test_spacing_advances_do_not_change_story_or_reading_order(self):
        for padding in (' ', '    ', '\t', '\u00a0', '\u2002'):
            for split in (False, True):
                for reverse in (False, True):
                    with self.subTest(padding=padding, split=split, reverse=reverse):
                        raw, row, regions = self.fixture(padding, split, reverse)
                        result = associate_copy(raw, [row], regions)[row['sku']]
                        self.assertTrue(result['name_price_code'])
                        self.assertTrue(result['description_complete'])
                        self.assertIn('A quiet lamp.', raw_text(result['raw']))

    def test_empty_spacing_and_leading_advances(self):
        self.assertEqual(line_glyph_bounds(make_line([run('   ')])), fitz.Rect(make_line([run('   ')])['bbox']))
        raw, row, regions = self.fixture()
        for block in raw['blocks'][2:]:
            line = block['lines'][0]
            origin = line['spans'][0]['chars'][0]['origin']
            line['spans'][0]['chars'].insert(0, {'c': ' ', 'origin': (0, origin[1]),
                                                'bbox': (0, origin[1] - 8, 40, origin[1] + 2)})
            line['bbox'] = (0, *line['bbox'][1:])
        self.assertTrue(associate_copy(raw, [row], regions)[row['sku']]['description_complete'])

    def test_real_wrong_order_missing_and_foreign_text_still_fail(self):
        for mode in ('reorder', 'missing', 'foreign'):
            with self.subTest(mode=mode):
                raw, row, regions = self.fixture()
                if mode == 'reorder':
                    raw['blocks'][2]['lines'][0] = make_line([run('The glass shade spreads a warm glow. ')], 115)
                    raw['blocks'][3]['lines'][0] = make_line([run('A quiet lamp. ')], 130)
                elif mode == 'missing':
                    del raw['blocks'][3]
                else:
                    raw['blocks'][3]['lines'][0] = make_line([run('A completely different product. ')], 130)
                result = associate_copy(raw, [row], regions)[row['sku']]
                self.assertTrue(result['name_price_code'])
                self.assertFalse(result['description_complete'])

    def test_nonspace_outside_frame_is_not_trimmed(self):
        line = make_line([run('visible copy    X')])
        self.assertAlmostEqual(line_glyph_bounds(line).x1, line['spans'][0]['chars'][-1]['bbox'][2])

    def test_superseded_story_uses_the_same_nonspace_membership(self):
        raw, row, regions = self.fixture('   ', reverse_blocks=True)
        row['superseded'] = [row['description']]
        found = superseded_copy(raw, [row], regions)[row['sku']]
        self.assertEqual(found['description'], [row['description']])
        self.assertFalse(associate_copy(raw, [row], regions)[row['sku']]['description_complete'])

    def test_linked_frames_keep_declared_order(self):
        raw, row, regions = self.fixture('   ')
        for index, block in enumerate(raw['blocks'][2:]):
            regions.append({'bbox': (30, 100 + index * 15, 800, 120 + index * 15),
                            'story': 'description', 'single_story': True, 'order': index})
        del regions[1]
        self.assertTrue(associate_copy(raw, [row], regions)[row['sku']]['description_complete'])

    def test_columns_keep_their_reading_order(self):
        raw, row, regions = self.fixture('   ')
        regions[1].update(bbox=(35, 100, 750, 160), columns=2, column_gap=10)
        line = raw['blocks'][-1]['lines'][0]
        matrix = fitz.Matrix(1, 0, 0, 1, 400, -30)
        line['bbox'] = tuple(fitz.Rect(line['bbox']) * matrix)
        for span in line['spans']:
            span['bbox'] = tuple(fitz.Rect(span['bbox']) * matrix)
            for char in span['chars']:
                char['bbox'] = tuple(fitz.Rect(char['bbox']) * matrix)
                char['origin'] = tuple(fitz.Point(char['origin']) * matrix)
        raw['blocks'].reverse()
        self.assertTrue(associate_copy(raw, [row], regions)[row['sku']]['description_complete'])


class HintedInkOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.ink = np.zeros((42, 20), bool)
        self.ink[4:37, 6:10] = True
        self.rasters = [{'origin': (0, 0), 'ink': self.ink}]
        self.boxes = [(0, (0, 0, 5, 11))]

    def test_hinted_thin_stems_keep_their_antialias_pixels(self):
        for transpose in (False, True):
            for shift in (-1, 2):
                with self.subTest(transpose=transpose, shift=shift):
                    printed = np.zeros_like(self.ink)
                    printed[4:36, 6 + shift:9 + shift] = True
                    expected = self.ink.T if transpose else self.ink
                    printed = printed.T if transpose else printed
                    rasters = [{'origin': (0, 0), 'ink': expected}]
                    owner = glyph_owners(rasters, self.boxes, printed.shape)
                    self.assertEqual(readable_identities(rasters, printed, owner), {0})

    def test_thin_residue_and_half_height_stems_still_fail(self):
        for mode in ('one_column', 'half_height', 'missing'):
            with self.subTest(mode=mode):
                printed = np.zeros_like(self.ink)
                if mode == 'one_column':
                    printed[4:37, 9] = True
                elif mode == 'half_height':
                    printed[4:20, 6:10] = True
                owner = glyph_owners(self.rasters, self.boxes, printed.shape)
                self.assertEqual(readable_identities(self.rasters, printed, owner), set())

    def test_neighbour_exact_ink_is_never_borrowed(self):
        neighbour = np.zeros_like(self.ink)
        neighbour[4:37, 7:11] = True
        rasters = self.rasters + [{'origin': (0, 0), 'ink': neighbour}]
        owner = glyph_owners(rasters, self.boxes * 2, self.ink.shape)
        self.assertTrue((owner[neighbour] == 1).all())
        self.assertNotIn(0, readable_identities(rasters, neighbour, owner))
        reverse_owner = glyph_owners(list(reversed(rasters)), self.boxes * 2, self.ink.shape)
        self.assertTrue((reverse_owner[self.ink] == 1).all())

    def test_unauthenticated_later_cell_and_distant_ink_cannot_supply_credit(self):
        owner = glyph_owners(self.rasters + [None], self.boxes * 2, self.ink.shape)
        self.assertNotIn(0, readable_identities(self.rasters, self.ink, owner))
        distant = np.roll(self.ink, 6, axis=1)
        owner = glyph_owners(self.rasters, self.boxes, self.ink.shape)
        self.assertNotIn(0, readable_identities(self.rasters, distant, owner))


if __name__ == '__main__':
    unittest.main(verbosity=2)
