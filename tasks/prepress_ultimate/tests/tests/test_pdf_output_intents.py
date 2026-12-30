"""Equivalent PDF object serialization must preserve the actual press condition."""

import io
from pathlib import Path
import sys
import unittest

import fitz
from pypdf import PdfWriter
from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, NameObject, NumberObject

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import grade_catalogue as grade

PROFILE = grade.PACKAGE_ROOT / 'workspace/input/profiles/ISOcoated_v2_300_bas.icc'


def serialize_intent(profile, indirect_array=False, indirect_dictionary=True, mode='correct', source=None):
    writer = PdfWriter(clone_from=io.BytesIO(source)) if source else PdfWriter()
    if source is None:
        writer.add_blank_page(612, 864)
    stream = DecodedStreamObject()
    stream.set_data(profile if mode != 'wrong' else b'not the required ICC profile')
    stream[NameObject('/N')] = NumberObject(4)
    intent = DictionaryObject({NameObject('/Type'): NameObject('/OutputIntent'),
                               NameObject('/S'): NameObject('/GTS_PDFX'),
                               NameObject('/DestOutputProfile'): writer._add_object(stream)})
    if mode == 'missing-profile':
        del intent['/DestOutputProfile']
    if mode == 'nonstream-profile':
        intent[NameObject('/DestOutputProfile')] = writer._add_object(DictionaryObject())
    entry = writer._add_object(intent) if indirect_dictionary else intent
    entries = ArrayObject([entry])
    if mode == 'empty':
        entries.clear()
    if mode == 'wrong-shape':
        entries = intent
    if mode == 'cycle':
        entry = writer._add_object(DictionaryObject())
        entry.get_object()[NameObject('/DestOutputProfile')] = entry
        entries = ArrayObject([entry])
    writer._root_object[NameObject('/OutputIntents')] = writer._add_object(entries) if indirect_array else entries
    if mode == 'missing-intent':
        del writer._root_object['/OutputIntents']
    target = io.BytesIO()
    writer.write(target)
    return target.getvalue()


class OutputIntentTests(unittest.TestCase):
    def test_equivalent_array_and_dictionary_storage(self):
        profile = PROFILE.read_bytes()
        for array in (False, True):
            for dictionary in (False, True):
                with self.subTest(array=array, dictionary=dictionary):
                    content = serialize_intent(profile, array, dictionary)
                    self.assertTrue(grade.pdf_output_intent(content, profile))

    def test_profile_metadata_freedom_and_defects(self):
        profile = PROFILE.read_bytes()
        modified = bytearray(profile)
        modified[84:100] = bytes(range(16))
        self.assertTrue(grade.pdf_output_intent(serialize_intent(bytes(modified), True, False), profile))
        for mode in ('wrong', 'missing-profile', 'missing-intent', 'nonstream-profile', 'empty', 'wrong-shape', 'cycle'):
            for array in (False, True):
                with self.subTest(mode=mode, array=array):
                    self.assertFalse(grade.pdf_output_intent(serialize_intent(profile, array, mode=mode), profile))
        self.assertFalse(grade.pdf_output_intent(b'not a PDF', profile))

    def test_real_catalogue_pages_and_profile_are_unchanged(self):
        source = (grade.PACKAGE_ROOT / 'reference/output/catalogue_press.pdf').read_bytes()
        profile = PROFILE.read_bytes()
        original = fitz.open(stream=source, filetype='pdf')
        for array, dictionary in ((True, True), (True, False), (False, False)):
            content = serialize_intent(profile, array, dictionary, source=source)
            with fitz.open(stream=content, filetype='pdf') as changed:
                self.assertEqual(len(original), len(changed))
                for index in (0, 5, 11):
                    self.assertEqual(original[index].get_pixmap(dpi=36).samples,
                                     changed[index].get_pixmap(dpi=36).samples)
            self.assertTrue(grade.pdf_output_intent(content, profile))
        original.close()


if __name__ == '__main__':
    unittest.main()
