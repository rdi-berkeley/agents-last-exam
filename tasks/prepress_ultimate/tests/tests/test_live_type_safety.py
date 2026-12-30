"""Bounded geometry checks for the page-wide live-type safe area."""

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

import fitz
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from glyph_visibility import printed_glyph_bounds
from grade_catalogue import MM, copy_exclusion_mask, live_type_safety
from copy_integrity import associate_copy
from test_copy_spans import ROW, catalogue, make_line, run


class AuxiliaryStoryTests(unittest.TestCase):
    def test_independent_auxiliary_heading_has_no_hidden_distance_requirement(self):
        for text in ('AUTUMN / WINTER', 'Collection highlights', 'Harbour & Hearth', 'AUTUMN'):
            with self.subTest(text=text):
                raw = catalogue()
                raw['blocks'].append({'lines': [make_line([run(text, size=9)], 30)]})
                regions = [{'bbox': (20, 40, 600, 135), 'sku': ROW['sku'],
                            'story': 'product', 'single_story': True},
                           {'bbox': (20, 18, 600, 36), 'story': 'auxiliary', 'single_story': True}]
                result = associate_copy(raw, [ROW], regions)[ROW['sku']]
                self.assertTrue(result['name_price_code'])
                self.assertTrue(result['description_complete'])

    def test_separate_approved_one_word_tail_is_not_auxiliary(self):
        prefix, tail = ROW['description'].rsplit(' ', 1)
        raw = catalogue(description=[run(prefix)])
        raw['blocks'].append({'lines': [make_line([run(tail)], 128)]})
        regions = [{'bbox': (20, 40, 600, 114), 'sku': ROW['sku'],
                    'story': 'product', 'single_story': True},
                   {'bbox': (20, 119, 200, 134), 'story': 'tail', 'single_story': True}]
        result = associate_copy(raw, [ROW], regions)[ROW['sku']]
        self.assertTrue(result['description_complete'])

    def test_distant_single_word_furniture_keeps_existing_freedom(self):
        raw = catalogue()
        raw['blocks'].append({'lines': [make_line([run('Harbour')], 250)]})
        regions = [{'bbox': (20, 40, 600, 135), 'sku': ROW['sku'],
                    'story': 'product', 'single_story': True},
                   {'bbox': (20, 238, 200, 258), 'story': 'auxiliary', 'single_story': True}]
        result = associate_copy(raw, [ROW], regions)[ROW['sku']]
        self.assertTrue(result['name_price_code'])
        self.assertTrue(result['description_complete'])


class LiveTypeSafetyTests(unittest.TestCase):
    def setUp(self):
        self.page = SimpleNamespace(trimbox=fitz.Rect(3 * MM, 3 * MM, 213 * MM, 300 * MM))
        self.safe = self.page.trimbox + (8 * MM, 8 * MM, -8 * MM, -8 * MM)

    def check_glyphs(self, glyphs):
        return live_type_safety({'printed_glyphs': glyphs}, self.page)

    def test_safe_number_heading_punctuation_and_exact_boundary(self):
        for text in ('1', 'AUTUMN / WINTER', '-', '…', 'é'):
            with self.subTest(text=text):
                passed, detail = self.check_glyphs([{'text': text, 'bbox': tuple(self.safe)}])
                self.assertTrue(passed)
                self.assertEqual(detail['violating_glyphs'], 0)
                self.assertEqual(detail['checked_glyphs'], 1)

    def test_every_edge_and_corner(self):
        for offsets in ((-.01, 0, 0, 0), (0, -.01, 0, 0), (0, 0, .01, 0),
                        (0, 0, 0, .01), (-.01, -.01, .01, .01)):
            with self.subTest(offsets=offsets):
                passed, detail = self.check_glyphs([{'text': '1', 'bbox': tuple(self.safe + offsets)}])
                self.assertFalse(passed)
                self.assertEqual(detail['violating_glyphs'], 1)
                self.assertLess(detail['violations'][0]['minimum_trim_clearance_mm'], 8)

    def test_outside_trim_and_in_bleed(self):
        passed, detail = self.check_glyphs([{'text': '1', 'bbox': (0, 0, MM, MM)}])
        self.assertFalse(passed)
        self.assertLess(detail['violations'][0]['minimum_trim_clearance_mm'], 0)

    def test_empty_or_nonprinting_page_has_no_live_type_violation(self):
        passed, detail = self.check_glyphs([])
        self.assertTrue(passed)
        self.assertEqual(detail['checked_glyphs'], 0)

    def test_diagnostics_bounded_without_sampling_decision(self):
        good = {'text': '1', 'bbox': tuple(self.safe)}
        bad = {'text': 'X' * 200, 'bbox': (0, 0, 3, 3)}
        passed, detail = self.check_glyphs([good] * 500 + [bad] * 100)
        self.assertFalse(passed)
        self.assertEqual(detail['checked_glyphs'], 600)
        self.assertEqual(detail['violating_glyphs'], 100)
        self.assertEqual(len(detail['violations']), 8)
        self.assertEqual(detail['violations_omitted'], 92)
        self.assertLessEqual(len(detail['violations'][0]['text']), 32)


class PrintedGlyphBoundsTests(unittest.TestCase):
    def test_uses_only_visible_ink_not_cell_or_whitespace_advances(self):
        changed = np.zeros((80, 80), bool)
        changed[30:35, 40:45] = True
        owner = np.full(changed.shape, -1, np.int32)
        owner[30:35, 40:45] = 0
        glyphs = [({}, [(ord('1'), 1, (0, 0), (0, 0, 18, 18))])]
        result = printed_glyph_bounds(glyphs, [(0, fitz.Rect(0, 0, 18, 18))], changed, owner)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['text'], '1')
        self.assertEqual(result[0]['bbox'], [40 * 72 / 300, 30 * 72 / 300,
                                           45 * 72 / 300, 35 * 72 / 300])
        self.assertEqual(result[0]['ink_origin_px'], (40, 30))
        np.testing.assert_array_equal(result[0]['ink_mask'], np.ones((5, 5), bool))
        self.assertIsNone(result[0]['ink_mask'].base)

    def test_obscured_and_unowned_changes_are_not_live_glyphs(self):
        changed = np.ones((80, 80), bool)
        owner = np.full(changed.shape, -1, np.int32)
        glyphs = [({}, [(ord('H'), 1, (0, 0), (0, 0, 18, 18))])]
        boxes = [(0, fitz.Rect(0, 0, 18, 18))]
        self.assertEqual(printed_glyph_bounds(glyphs, boxes, changed, owner), [])
        owner[:] = 0
        changed[:] = False
        self.assertEqual(printed_glyph_bounds(glyphs, boxes, changed, owner), [])

    def test_partial_ink_is_checked_without_approved_copy_readability_gate(self):
        changed = np.zeros((80, 80), bool)
        changed[20, 20] = True
        owner = np.zeros(changed.shape, np.int32)
        glyphs = [({}, [(ord('-'), 1, (0, 0), (0, 0, 18, 18))])]
        result = printed_glyph_bounds(glyphs, [(0, fitz.Rect(0, 0, 18, 18))], changed, owner)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['text'], '-')


class ProductLiveInkTests(unittest.TestCase):
    def setUp(self):
        self.page = SimpleNamespace(trimbox=fitz.Rect(0, 0, 210 * MM, 297 * MM))
        self.product = np.zeros((600, 600), bool)
        self.product[200:400, 200:400] = True
        self.product[220:380, 220:380] = False
        self.occupied = copy_exclusion_mask(self.product)

    def raw_ink(self, ink, origin=(280, 280), text='1'):
        left, top = origin
        changed = np.zeros_like(self.product)
        changed[top:top + ink.shape[0], left:left + ink.shape[1]] = ink
        owner = np.zeros_like(changed, dtype=np.int32)
        bounds = fitz.Rect(left, top, left + ink.shape[1], top + ink.shape[0]) * (72 / 300)
        glyphs = [({}, [(ord(text), 1, (bounds.x0, bounds.y1), tuple(bounds))])]
        return {'printed_glyphs': printed_glyph_bounds(glyphs, [(0, bounds)], changed, owner)}

    def test_auxiliary_ink_inside_hole_is_not_product_coverage_but_is_forbidden(self):
        for text in ('1', 'H', '-', 'é'):
            with self.subTest(text=text):
                raw = self.raw_ink(np.ones((20, 10), bool), text=text)
                self.assertTrue(live_type_safety(raw, self.page, self.product)[0])
                passed, detail = live_type_safety(raw, self.page, self.occupied)
                self.assertFalse(passed)
                self.assertEqual(detail['product_overlap_pixels'], 200)
                self.assertEqual(detail['product_overlapping_glyphs'], 1)
                self.assertEqual(detail['trim_violating_glyphs'], 0)

    def test_safe_auxiliary_outside_every_outline(self):
        raw = self.raw_ink(np.ones((20, 10), bool), origin=(420, 280))
        self.assertTrue(live_type_safety(raw, self.page, self.occupied)[0])

    def test_actual_solid_product_overlap_also_fails(self):
        raw = self.raw_ink(np.ones((10, 10), bool), origin=(205, 280))
        self.assertFalse(live_type_safety(raw, self.page, self.occupied)[0])

    def test_one_surviving_pixel_counts_without_readability_gate(self):
        raw = self.raw_ink(np.ones((1, 1), bool))
        passed, detail = live_type_safety(raw, self.page, self.occupied)
        self.assertFalse(passed)
        self.assertEqual(detail['product_overlap_pixels'], 1)

    def test_nonprinting_ink_is_not_a_violation(self):
        raw = self.raw_ink(np.zeros((20, 10), bool))
        self.assertTrue(live_type_safety(raw, self.page, self.occupied)[0])

    def test_bounding_box_intersection_without_ink_intersection_is_accepted(self):
        ink = np.zeros((30, 30), bool)
        ink[:, :3] = True
        ink[-3:, :] = True
        raw = self.raw_ink(ink)
        occupied = np.zeros_like(self.occupied)
        occupied[285:290, 295:300] = True
        passed, detail = live_type_safety(raw, self.page, occupied)
        self.assertTrue(passed)
        self.assertEqual(detail['checked_glyphs'], 1)
        self.assertEqual(detail['product_overlap_pixels'], 0)

    def test_second_product_and_last_glyph_cannot_escape_by_sampling(self):
        safe = self.raw_ink(np.ones((10, 10), bool), origin=(450, 280))
        bad = self.raw_ink(np.ones((10, 10), bool))
        raw = {'printed_glyphs': safe['printed_glyphs'] * 500 + bad['printed_glyphs'] * 100}
        passed, detail = live_type_safety(raw, self.page, self.occupied)
        self.assertFalse(passed)
        self.assertEqual(detail['checked_glyphs'], 600)
        self.assertEqual(detail['product_overlapping_glyphs'], 100)
        self.assertEqual(len(detail['violations']), 8)
        self.assertEqual(detail['violations_omitted'], 92)

    def test_nonconvex_open_space_is_not_filled(self):
        product = self.product.copy()
        product[:300, 280:320] = False
        raw = self.raw_ink(np.ones((10, 10), bool))
        self.assertTrue(live_type_safety(raw, self.page, copy_exclusion_mask(product))[0])

    def test_occupancy_edge_clipping_and_simultaneous_trim_violation(self):
        ink = np.ones((20, 20), bool)
        raw = self.raw_ink(ink, origin=(5, 5))
        occupied = np.ones((10, 10), bool)
        passed, detail = live_type_safety(raw, self.page, occupied)
        self.assertFalse(passed)
        self.assertEqual(detail['violating_glyphs'], 1)
        self.assertEqual(detail['trim_violating_glyphs'], 1)
        self.assertEqual(detail['product_overlapping_glyphs'], 1)
        self.assertEqual(detail['product_overlap_pixels'], 25)


if __name__ == '__main__':
    unittest.main()
