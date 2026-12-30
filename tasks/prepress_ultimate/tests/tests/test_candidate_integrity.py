"""Isolated acceptance and rejection checks for original deliverable integrity."""

import copy
import errno
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from copy_integrity import associate_copy, superseded_copy
from grade_catalogue import candidate_file, inspect_native_images, native_links_complete, visible_copy
from glyph_visibility import expected_glyph_ink, glyph_owners, readable_glyph, readable_identities
from test_copy_spans import catalogue, make_line, run


ROW = {'sku': 'HH-7186', 'name': 'Rosewell bowl chandelier', 'price': '£410',
       'description': 'A glass bowl with brass arms.',
       'superseded': ['Rosewell shaded chandelier', '£399', 'An old description sentence.']}


class SupersededCopyTests(unittest.TestCase):
    def fixture(self, text, baseline=600, auxiliary=False):
        raw = catalogue(row=ROW)
        raw['blocks'].append({'lines': [make_line([run(text)], baseline)]})
        regions = [{'bbox': (20, 20, 600, 140), 'sku': ROW['sku'], 'single_story': True, 'story': 'main'},
                   {'bbox': (20, baseline - 25, 600, baseline + 25), 'single_story': True,
                    'story': 'aux', 'auxiliary': auxiliary}]
        return raw, regions

    def test_obsolete_copy_outside_association(self):
        for text, role in ((ROW['superseded'][0], 'name_price_code'), ('£399', 'name_price_code'),
                           (ROW['superseded'][2], 'description_complete')):
            for baseline in (180, 600, 800):
                for explicit_auxiliary in (False, True):
                    with self.subTest(text=text, baseline=baseline, explicit=explicit_auxiliary):
                        raw, regions = self.fixture(text, baseline, explicit_auxiliary)
                        result = associate_copy(raw, [ROW], regions)[ROW['sku']]
                        self.assertFalse(result[role])

    def test_legal_furniture_and_complete_token_boundaries(self):
        for text in ('Harbour & Hearth', '8', 'AUTUMN / WINTER', 'Rosewell shaded chandeliers',
                     '£3990', '£399.50', 'Rosewell favourites'):
            with self.subTest(text=text):
                raw, regions = self.fixture(text, auxiliary=True)
                result = associate_copy(raw, [ROW], regions)[ROW['sku']]
                self.assertTrue(result['name_price_code'])
                self.assertTrue(result['description_complete'])

    def test_story_order_and_word_spans(self):
        raw, regions = self.fixture('Rosewell')
        raw['blocks'].append({'lines': [make_line([run('shaded '), run('chandelier')], 680)]})
        regions[1]['order'] = 0
        regions.append({**regions[1], 'bbox': (20, 655, 600, 705), 'order': 1})
        raw['blocks'] = [raw['blocks'][2], raw['blocks'][0], raw['blocks'][1]]
        self.assertTrue(superseded_copy(raw, [ROW], regions)[ROW['sku']]['header'])

    def test_approved_other_product_price_is_not_prohibited(self):
        other = {**ROW, 'sku': 'HH-1041', 'name': 'Harbour lantern', 'price': '£399', 'superseded': []}
        raw, regions = self.fixture('£399')
        self.assertFalse(superseded_copy(raw, [ROW, other], regions)[ROW['sku']]['header'])
        wrong = catalogue(header=[run('£399 HH-7186')], row=ROW)
        self.assertFalse(associate_copy(wrong, [ROW, other])[ROW['sku']]['name_price_code'])


class ReadableShapeTests(unittest.TestCase):
    def setUp(self):
        self.ink = np.zeros((40, 30), bool)
        self.ink[5:35, 4:9] = True
        self.ink[5:10, 4:25] = True
        self.ink[18:23, 4:22] = True
        self.ink[30:35, 4:25] = True

    def test_normal_antialiasing_translation(self):
        self.assertTrue(readable_glyph(self.ink, self.ink.copy()))
        for row_offset, column_offset in ((1, 0), (0, 1), (-1, -1)):
            self.assertTrue(readable_glyph(self.ink, np.roll(self.ink, (row_offset, column_offset), (0, 1))))

    def test_partial_strokes_and_clipping(self):
        for fraction in (.03, .15, .5):
            printed = self.ink.copy()
            printed[:, int(30 * fraction):] = False
            self.assertFalse(readable_glyph(self.ink, printed))
        printed = np.zeros_like(self.ink)
        printed[6, 5] = True
        self.assertFalse(readable_glyph(self.ink, printed))
        ink = np.zeros((40, 15), bool)
        ink[5:35, 5:9] = True
        thin_stroke = np.zeros_like(ink)
        thin_stroke[5:35, 6] = True
        self.assertFalse(readable_glyph(ink, thin_stroke))

    def test_missing_small_component(self):
        ink = np.zeros((45, 30), bool)
        ink[10:40, 10:15] = True
        ink[2:5, 11:14] = True
        printed = ink.copy()
        printed[:7] = False
        self.assertFalse(readable_glyph(ink, printed))

    def test_ownership_cannot_shrink_expected_shape(self):
        owner = np.zeros(self.ink.shape, np.int32)
        owner[:, 10:] = 1
        self.assertNotIn(0, readable_identities([{'origin': (0, 0), 'ink': self.ink}], self.ink, owner))

    def test_neighbouring_cells_do_not_erase_real_overhangs(self):
        first = np.zeros((20, 20), bool)
        first[2:18, 2:5] = True
        first[2:5, 2:18] = True
        second = np.zeros_like(first)
        second[8:18, 14:17] = True
        expected = [{'origin': (0, 0), 'ink': first}, {'origin': (0, 0), 'ink': second}]
        owners = glyph_owners(expected, [(0, (0, 0, 20, 20)), (1, (0, 0, 20, 20))], first.shape)
        self.assertEqual(readable_identities(expected, first | second, owners), {0, 1})

    def test_authenticated_one_pixel_is_not_complete_copy(self):
        from check_visible_spans import document_for, ROW as printed_row
        document = document_for('following-spaces')
        page = document[0]
        scale = 300 / 72
        printed = np.zeros((int(np.ceil(page.rect.height * scale)), int(np.ceil(page.rect.width * scale)), 3), np.uint8)
        for span in page.get_texttrace():
            for code, glyph, origin, bbox in span['chars']:
                if not chr(code).isspace():
                    printed[int((bbox[1] + bbox[3]) * scale / 2), int((bbox[0] + bbox[2]) * scale / 2)] = 255
        with patch('grade_catalogue.printed_text_raster', side_effect=[printed, np.zeros_like(printed)]):
            raw, text = visible_copy(page, document.tobytes())
        result = associate_copy(raw, [printed_row])[printed_row['sku']]
        self.assertFalse(result['name_price_code'])
        self.assertFalse(result['description_complete'])
        document.close()


class NativeLinksTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='native-links-')
        self.addCleanup(self.temporary.cleanup)
        self.output = Path(self.temporary.name)
        (self.output / 'assets').mkdir()
        Image.new('RGBA', (8, 8), (100, 120, 140, 255)).save(self.output / 'assets/valid.png')
        self.pages = {0: ET.Element('PAGE', PAGEXPOS='0', PAGEYPOS='0')}
        self.root = ET.Element('DOCUMENT')
        self.valid = ET.SubElement(self.root, 'PAGEOBJECT', PTYPE='2', PFILE='assets/valid.png', OwnPage='0',
                                  XPOS='1', YPOS='1', WIDTH='10', HEIGHT='10',
                                  LOCALSCX='1', LOCALSCY='1', LOCALX='0', LOCALY='0')

    def inspect(self):
        return inspect_native_images(self.root, self.output, self.pages, 12)

    def test_relative_and_empty_frames(self):
        ET.SubElement(self.root, 'PAGEOBJECT', PTYPE='2', PFILE='', OwnPage='0')
        ET.SubElement(self.root, 'PAGEOBJECT', PTYPE='2', OwnPage='0')
        links, images, referenced, problems = self.inspect()
        self.assertEqual(links, {'assets/valid.png'})
        self.assertEqual(len(images), 1)
        self.assertEqual(referenced, links)
        self.assertEqual(problems, [])

    def test_extra_nonempty_bad_links_are_scoped(self):
        (self.output / 'assets/broken.png').write_bytes(b'not an image')
        Image.new('RGB', (8, 8)).save(self.output / 'assets/noncontract.jpg')
        (self.output / 'assets/symlink.png').symlink_to(self.output / 'assets/valid.png')
        for path in ('assets/missing.png', '/etc/passwd', '../outside.png', 'valid.png',
                     'assets/broken.png', 'assets/noncontract.jpg', 'assets/symlink.png'):
            with self.subTest(path=path):
                extra = copy.deepcopy(self.valid)
                extra.set('PFILE', path)
                self.root.append(extra)
                links, images, referenced, problems = self.inspect()
                self.assertEqual(len(problems), 1)
                self.assertFalse(native_links_complete('HH-7186', 0, {}, problems))
                self.assertTrue(native_links_complete('HH-7186', 1, {}, problems))
                self.assertIn('assets/valid.png', links)
                self.root.remove(extra)

    def test_missing_product_only_loses_its_own_credit(self):
        handoff = {'HH-7186': {'asset': 'assets/missing.png'}, 'HH-1041': {'asset': 'assets/valid.png'}}
        problems = [{'asset': 'assets/missing.png', 'page': 0}]
        self.assertFalse(native_links_complete('HH-7186', 0, handoff, problems))
        self.assertTrue(native_links_complete('HH-1041', 0, handoff, problems))
        problems = [{'asset': 'assets/extra.png', 'page': None}]
        self.assertFalse(native_links_complete('HH-1041', 8, handoff, problems))

    def test_master_and_inline_links_are_not_skipped(self):
        for tag in ('MASTEROBJECT', 'FRAMEOBJECT'):
            extra = ET.SubElement(self.root, tag, PTYPE='2', PFILE='assets/missing.png')
            self.assertEqual(len(self.inspect()[3]), 1)
            extra.set('PFILE', 'assets/valid.png')
            self.assertEqual(self.inspect()[3], [])
            self.root.remove(extra)

    def test_read_faults_propagate(self):
        for error in (PermissionError(errno.EACCES, 'denied'), OSError(errno.EIO, 'storage fault')):
            with patch('grade_catalogue.load_asset', side_effect=error):
                with self.assertRaises(type(error)):
                    self.inspect()
            with patch.object(Path, 'lstat', side_effect=error):
                with self.assertRaises(type(error)):
                    candidate_file(self.output, 'assets/valid.png')


if __name__ == '__main__':
    unittest.main()
