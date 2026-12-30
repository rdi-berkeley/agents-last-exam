"""Native placement evidence is independent of the source object container."""

from pathlib import Path
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

import fitz
import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from grade_catalogue import inspect_native_images, linked_image_candidates
from native_locations import decode_location, location_code, prepare_locations, read_locations
from copy_integrity import native_copy_regions


class NativeLocationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='native-locations-')
        self.addCleanup(self.temporary.cleanup)
        self.scratch = Path(self.temporary.name)
        self.output = self.scratch / 'candidate'
        (self.output / 'assets').mkdir(parents=True)
        self.source = self.output / 'assets/product.png'
        Image.new('RGBA', (80, 160), (20, 40, 60, 220)).save(self.source)

    def test_every_container_keeps_safe_image_declarations(self):
        for kind in ('PAGEOBJECT', 'MASTEROBJECT', 'FRAMEOBJECT'):
            with self.subTest(kind=kind):
                root = ET.Element('DOCUMENT')
                ET.SubElement(root, kind, PTYPE='2', PFILE='assets/product.png')
                links, images, referenced, problems = inspect_native_images(root, self.output, {}, 12)
                self.assertEqual(links, {'assets/product.png'})
                self.assertEqual(referenced, links)
                self.assertEqual(problems, [])
                self.assertEqual(images, [{'path': 'assets/product.png', 'size': (80, 160), 'object_kind': kind}])

    def test_marker_identity_roundtrip(self):
        document = fitz.open()
        self.addCleanup(document.close)
        page = document.new_page()
        for identity in (1, 24, 128, 65535):
            pixels = np.repeat(location_code(identity)[:, :, None] * 255, 3, axis=2)
            pixmap = fitz.Pixmap(fitz.csRGB, 8, 8, pixels.tobytes(), False)
            xref = page.insert_image(fitz.Rect(10, 20, 90, 100), pixmap=pixmap)
            self.assertEqual(decode_location(document, xref), identity)
        xref = page.insert_image(fitz.Rect(10, 20, 90, 180), filename=str(self.source))
        self.assertIsNone(decode_location(document, xref))

    def test_inline_carriers_do_not_claim_copy_but_unicode_and_story_tails_do(self):
        root = ET.Element('DOCUMENT')
        carrier = ET.SubElement(root, 'PAGEOBJECT', PTYPE='4', ItemID='carrier', OwnPage='0',
                                XPOS='10', YPOS='20', WIDTH='80', HEIGHT='160')
        ET.SubElement(carrier, 'ITEXT', Unicode='25', COBJ='1000')
        self.assertEqual(native_copy_regions(root, {0: (0, 0)}, {0: (0, 0)}), {})
        text = ET.SubElement(root, 'PAGEOBJECT', PTYPE='4', ItemID='text', OwnPage='0',
                             XPOS='10', YPOS='20', WIDTH='80', HEIGHT='160', NEXTITEM='tail')
        ET.SubElement(text, 'ITEXT', Unicode='65')
        ET.SubElement(root, 'PAGEOBJECT', PTYPE='4', ItemID='tail', OwnPage='0',
                      XPOS='100', YPOS='20', WIDTH='80', HEIGHT='160', BACKITEM='text')
        regions = native_copy_regions(root, {0: (0, 0)}, {0: (0, 0)})[0]
        self.assertEqual({region['frame'] for region in regions}, {'text', 'tail'})

    def test_only_real_exported_occurrences_are_correspondences(self):
        root = ET.Element('DOCUMENT')
        for kind in ('PAGEOBJECT', 'MASTEROBJECT', 'FRAMEOBJECT'):
            ET.SubElement(root, kind, PTYPE='2', PFILE=str(self.source))
        identifiers = prepare_locations(ET.ElementTree(root), self.scratch)
        self.assertEqual(len(identifiers), 1)
        marker = next((self.scratch / 'location-images').iterdir())
        original = fitz.open()
        marked = fitz.open()
        self.addCleanup(original.close)
        self.addCleanup(marked.close)
        for index in range(3):
            normal_page, marked_page = original.new_page(), marked.new_page()
            original_box = fitz.Rect(10, 20, 90, 180)
            normal_page.insert_image(original_box, filename=str(self.source))
            if index != 2:
                marked_page.insert_image(original_box if index == 0 else original_box + (1, 0, 1, 0),
                                         filename=str(marker))
        original.save(self.scratch / 'native_export.pdf')
        marked.save(self.scratch / 'native_locations.pdf')
        records = read_locations(self.scratch, identifiers)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['path'], 'assets/product.png')
        self.assertEqual(records[0]['page'], 0)
        self.assertEqual(records[0]['printed_bbox'], (10, 20, 90, 180))
        infos = original[0].get_image_info(xrefs=True)
        self.assertEqual(linked_image_candidates(infos, records, 'assets/product.png', 0, original[0]), infos)
        self.assertEqual(linked_image_candidates(infos, records, 'assets/wrong.png', 0, original[0]), [])
        self.assertEqual(linked_image_candidates(infos, records, 'assets/product.png', 1, original[0]), [])


if __name__ == '__main__':
    unittest.main()
