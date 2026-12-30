import csv
import io
import unittest
from fractions import Fraction

from evaluate_submission import EXPECTED_FIELDS, REFERENCE_DATE, evaluate_bytes, expected_target_end_date


class ForecastContractTest(unittest.TestCase):
    def setUp(self):
        self.truth = {}
        self.rows = []
        for location in ["US"] + [f"{code:02}" for code in range(1, 53)]:
            for horizon in range(1, 5):
                date = expected_target_end_date(horizon)
                self.truth[location, date] = {"location_name": location, "observed_final": 10}
                self.rows.append([REFERENCE_DATE, location, location, horizon, date, 10, 10, 10])

    def evaluate(self):
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(EXPECTED_FIELDS)
        writer.writerows(self.rows)
        return evaluate_bytes(output.getvalue().encode(), self.truth)

    def test_national_accuracy_changes_only_diagnostics(self):
        self.rows[4][5:] = [6, 4, 8]
        self.rows[5][5:] = [14, 12, 16]
        self.rows[6][5:] = [10, 8, 10]
        original = self.evaluate()
        self.assertEqual(original["mean_wis"], Fraction(2 * (20 * 4 + 4 + 40 * 2) + 2, 60 * 208))
        for row in self.rows[:4]:
            row[5:] = [0, 0, 0]
        changed = self.evaluate()
        self.assertEqual(changed["mean_wis"], original["mean_wis"])
        self.assertEqual(changed["secondary_metric_coverage_95_excluding_us"], 206 / 208)
        diagnostics = changed["diagnostics"]
        self.assertEqual(diagnostics["observations_below_95_excluding_us"], 1)
        self.assertEqual(diagnostics["observations_above_95_excluding_us"], 1)
        self.assertEqual(diagnostics["mean_interval_width_95_excluding_us"], 10 / 208)
        self.assertEqual(original["diagnostics"]["mean_wis_95_us_only"], 0)
        self.assertEqual(diagnostics["mean_wis_95_us_only"], 10)
        self.assertGreater(
            diagnostics["mean_wis_95_all_locations"], original["diagnostics"]["mean_wis_95_all_locations"]
        )

    def test_national_rows_still_gate_the_file(self):
        self.rows[0][5:] = [10, 11, 12]
        self.assertFalse(self.evaluate()["ok"])
        self.rows.pop(0)
        self.assertFalse(self.evaluate()["ok"])

    def test_extra_cells_invalidate_any_row(self):
        for row_index, extra in ((0, "note"), (4, "")):
            with self.subTest(row_index=row_index):
                self.rows[row_index].append(extra)
                result = self.evaluate()
                self.assertFalse(result["ok"])
                self.assertIn(f"Data row {row_index + 1}", result["error"])
                self.rows[row_index].pop()
                self.assertEqual(self.evaluate()["mean_wis"], 0)


if __name__ == "__main__":
    unittest.main()
