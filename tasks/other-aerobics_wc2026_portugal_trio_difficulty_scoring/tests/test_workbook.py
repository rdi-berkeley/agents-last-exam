"""Offline workbook regressions using the documented target, not the gated assets."""

import json
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import ZipFile

from openpyxl import Workbook
from openpyxl.comments import Comment
from verify_outputs import score_output

ROWS = [
    ("Off-axis jump with 1½ twists to PU", "B469", 0.9),
    ("Straddle planche → lifted Wenson → back", "A270", 1),
    ("Heli, full turn and full airborne twist", "A340", 1),
    ("Straddle cut, 180° twist", "A148", 0.8),
    ("Flare, half turn and full twist", "A309", 0.9),
    ("Full-turn pike jump, ½ twist", "B589", 0.9),
    ("Explosive high V", "A157", 0.7),
    ("Straddle jump 1/1 turn to push-up", "B5118", 0.8),
]


def store_results(path, results):
    with ZipFile(BytesIO(path.read_bytes())) as original, ZipFile(path, "w") as cached:
        for entry in original.infolist():
            data = original.read(entry)
            if entry.filename == "xl/worksheets/sheet1.xml":
                sheet = ElementTree.fromstring(data)
                for address, result in results.items():
                    cell = sheet.find(f".//{{*}}c[@r='{address}']")
                    assert cell.find("{*}f") is not None
                    cell.set("t", "str" if isinstance(result, str) else "n")
                    cell.find("{*}v").text = str(result)
                data = ElementTree.tostring(sheet)
            cached.writestr(entry, data)


class WorkbookTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.output = Path(folder.name) / "log.xlsx"
        self.key = Path(folder.name) / "reference.json"
        elements = [{"codes": [code], "value": credit} for _, code, credit in ROWS]
        elements[4]["codes"].append("A319")
        self.key.write_text(json.dumps({"elements": elements}), encoding="utf-8")
        self.book = Workbook()
        self.sheet = self.book.active
        self.sheet.append(["element_name", "FIG_code", "credited_value", "meets_minimum_standard"])
        for row in ROWS:
            self.sheet.append([*row, "Y"])

    def check(self, score, matches, caches=None):
        self.book.save(self.output)
        if caches:
            store_results(self.output, caches)
        report = score_output(self.output, self.key)
        self.assertEqual((report["score"], report["ordered_pair_matches"]), (score, matches), report)
        return report

    def test_sheet_boundary(self):
        self.sheet["A2"].comment = Comment("Checked on replay", "Judge")
        self.book.create_sheet("Notes").append(["Total", 7])
        self.book.active = 1
        self.check(1, 8)
        self.sheet["A12"] = "Total: 7"
        self.assertEqual(self.check(0, 8)["actual_rows"], 9)
        self.sheet.delete_rows(12)
        self.sheet.append([*ROWS[0], "Y"])
        self.assertEqual(self.check(0, 8)["reason"], "row_count_mismatch")

    def test_formula_results(self):
        self.sheet["C2"] = "=9/10"
        self.sheet["D2"] = '=IF(C2>0,"Y","N")'
        self.check(1, 8, {"C2": 0.9, "D2": "Y"})
        self.assertEqual(self.check(0, 7, {"D2": "Y"})["cell"], "C2")
        self.assertEqual(self.check(0, 8, {"C2": 0.9})["cell"], "D2")
        self.check(0, 7, {"C2": 1, "D2": "Y"})
        self.sheet["C14"] = "=SUM(C2:C9)"
        self.assertEqual(self.check(0, 8, {"C2": 0.9, "D2": "Y"})["actual_rows"], 9)

    def test_precision_and_units(self):
        self.sheet["C2"].number_format = '0.0" pts"'
        for credit in (0.9, 0.8999999999999999, "0.90"):
            self.sheet["C2"] = credit
            self.check(1, 8)
        for credit in ("0.9 pts", "0,9", 0.89, 0.91, True):
            self.sheet["C2"] = credit
            self.check(0, 7)
        self.sheet["C2"], self.sheet["C3"] = 0.91, 0.99
        self.check(0, 6)

    def test_names(self):
        self.check(1, 8)
        self.sheet["A2"], self.sheet["A6"] = ROWS[4][0], ROWS[0][0]
        self.check(0, 8)
        self.sheet["A6"] = ROWS[4][0]
        for name in ("Element 1", "B469", "Jump", "Off axis jump 2/1 twist to PU"):
            self.sheet["A2"] = name
            self.check(0, 8)
        self.sheet["A2"] = "Off axis 540° twist"
        self.sheet["A6"] = "Flair + air flair"
        self.check(0, 8)
        self.sheet["B6"] = "a\u00a0319"
        self.check(1, 8)
        self.sheet["A8"] = "High V-support"
        self.check(0, 8)
        self.sheet["A8"] = "Explosive high-V support, half twist to PU"
        self.check(1, 8)
        self.sheet["A7"] = "Half turn pike jump half twist to PU"
        self.check(0, 8)
        self.sheet["A7"] = "Full turn pike jump to split"
        self.check(0, 8)

    def test_position_counts_are_not_partial_credit(self):
        self.sheet["B2"] = "B439"
        result = self.check(0, 7)
        self.assertEqual(result["mismatch_index"], 1)
        self.assertNotIn("reference_row", result)
        self.sheet.delete_rows(9)
        self.assertEqual(self.check(0, 6)["actual_rows"], 7)

    def test_disputed_hold(self):
        self.sheet["C3"] = 0
        self.check(0, 8)
        self.sheet["D3"] = "N"
        self.assertEqual(self.check(1, 8)["credited_total"], 6)
        self.sheet["B3"] = "A280"
        self.check(0, 7)
        self.sheet.delete_rows(3)
        self.assertEqual(self.check(0, 1)["actual_rows"], 7)

    def test_rotation_downgrades(self):
        for row, name, code, value in [(7, "Half turn pike jump ½ twist to PU", "B588", 0.8),
                                       (9, "Half-turn straddle jump to PU", "B5117", 0.7)]:
            with self.subTest(code=code):
                original_name, original_code, full = ROWS[row - 2]
                self.sheet[f"C{row}"] = value
                self.assertEqual(self.check(1, 8)["credited_total"], 6.9)
                self.sheet[f"B{row}"] = code
                self.check(0, 8)
                self.sheet[f"A{row}"] = name
                self.assertEqual(self.check(1, 8)["credited_total"], 6.9)
                self.sheet[f"C{row}"] = full
                self.check(0, 7)
                self.sheet[f"A{row}"], self.sheet[f"B{row}"] = original_name, original_code

    def test_reductions_do_not_excuse_other_errors(self):
        self.sheet["C3"], self.sheet["D3"] = 0, "N"
        self.sheet["C7"], self.sheet["C9"] = 0.8, 0.7
        self.assertEqual(self.check(1, 8)["credited_total"], 5.8)
        self.sheet["C8"] = 0.8
        self.check(0, 7)
        self.sheet["C8"] = 0
        self.sheet["D8"] = "N"
        self.check(0, 7)
        self.sheet["C8"], self.sheet["D8"] = 0.7, "Y"
        self.sheet["B9"] = "B557"
        self.check(0, 7)
        self.sheet["B9"] = "B5118"
        self.sheet["C7"] = 0.7
        self.check(0, 7)


if __name__ == "__main__":
    unittest.main()
