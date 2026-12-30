import math
import unittest

from cwb_eval.stage3_quality import effectiveness_credit, refinement_credit, reproduction_credit


class ContinuousQualityTests(unittest.TestCase):
    minimum = 0.02

    def test_old_refinement_jump_is_continuous(self):
        for twin in (-0.1, 0.0, 1e-12, 0.01, 0.02, 0.03, 0.04, 0.1, 0.3):
            with self.subTest(twin=twin):
                scores = [refinement_credit(value, twin, self.minimum)
                          for value in (0.02 - 1e-9, 0.02, 0.02 + 1e-9)]
                self.assertEqual(scores[0], 0)
                self.assertEqual(scores[1], 0)
                self.assertLessEqual(scores[2], 5.1e-8)

    def test_effectiveness_zero_full_and_continuity(self):
        for improvement, expected in ((-1, 0), (0, 0), (0.02, 0), (0.03, 0.5), (0.04, 1), (0.2, 1)):
            self.assertAlmostEqual(effectiveness_credit(improvement, self.minimum), expected)
        for boundary in (0, 0.02, 0.04):
            left = effectiveness_credit(boundary - 1e-9, self.minimum)
            right = effectiveness_credit(boundary + 1e-9, self.minimum)
            self.assertLess(abs(left - right), 1.1e-7)

    def test_refinement_monotone_in_refined_benefit(self):
        for twin in (0, 0.01, 0.03, 0.1, 0.3):
            scores = [refinement_credit(index / 10000, twin, self.minimum) for index in range(-1000, 5001)]
            self.assertTrue(all(0 <= score <= 1 and math.isfinite(score) for score in scores))
            self.assertTrue(all(left <= right + 1e-12 for left, right in zip(scores, scores[1:])))
        self.assertEqual(refinement_credit(0.27, 0.26, self.minimum), 1)

    def test_twin_zero_and_significance_boundaries(self):
        for refined in (0.01, 0.02, 0.03, 0.1, 0.3):
            for boundary in (0, 0.02, 0.04, refined / 0.6, refined / 0.2):
                left = refinement_credit(refined, boundary - 1e-9, self.minimum)
                right = refinement_credit(refined, boundary + 1e-9, self.minimum)
                self.assertLess(abs(left - right), 1e-6)

    def test_reproduction_errors_and_independent_success_boundary(self):
        for error, expected in ((0, 1), (0.01, 1), (0.02, .75), (0.03, .5), (0.04, .25), (0.05, 0), (1, 0)):
            self.assertAlmostEqual(reproduction_credit(error, .2, self.minimum), expected)
        for boundary in (.01, .03, .05):
            left = reproduction_credit(boundary - 1e-9, .2, self.minimum)
            right = reproduction_credit(boundary + 1e-9, .2, self.minimum)
            self.assertLess(abs(left - right), 1e-7)
        self.assertGreater(reproduction_credit(.030000001, .2, self.minimum), 0)
        for improvement in (0, .02, .03, .04, .2):
            scores = [reproduction_credit(index / 10000, improvement, self.minimum) for index in range(1001)]
            self.assertTrue(all(left >= right - 1e-12 for left, right in zip(scores, scores[1:])))

    def test_nonfinite_values_never_produce_rewards(self):
        for value in (math.inf, -math.inf, math.nan):
            self.assertEqual(effectiveness_credit(value, self.minimum), 0)
            self.assertEqual(refinement_credit(value, .1, self.minimum), 0)
            self.assertEqual(refinement_credit(.1, value, self.minimum), 0)
            self.assertEqual(reproduction_credit(value, .1, self.minimum), 0)
            self.assertEqual(reproduction_credit(.01, value, self.minimum), 0)


if __name__ == "__main__":
    unittest.main()
