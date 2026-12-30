"""Small scorer regressions independent of the private datasets and Orbit."""

import unittest

from score_outputs import constant_guess_scores, evaluate_submission_json


MEDIATION = {
    "dataset_id": "example",
    "scenario": "observed_mediator",
    "identification_strategy": "direct",
    "identifiable_effect": True,
    "variable_roles": {"T": "treatment", "M": "mediator", "Y": "outcome"},
    "directed_edges": [["T", "M"], ["M", "Y"]],
    "latent_confounders": [],
}
FRONTDOOR = {
    **MEDIATION,
    "scenario": "frontdoor_criterion",
    "identification_strategy": "frontdoor",
    "variable_roles": {**MEDIATION["variable_roles"], "Z": "covariate"},
    "directed_edges": [["Z", "T"], *MEDIATION["directed_edges"]],
    "latent_confounders": [["T", "Y"]],
}
HIDDEN = {
    **FRONTDOOR,
    "scenario": "unobserved_confounder", "identification_strategy": "none",
    "identifiable_effect": False, "variable_roles": {"T": "treatment", "Y": "outcome"},
    "directed_edges": [["T", "Y"]],
}
OVERLAP = {
    **HIDDEN,
    "variable_roles": {**HIDDEN["variable_roles"], "Z": "covariate"},
    "directed_edges": [["T", "Y"], ["Z", "T"]],
}
IV = {
    **OVERLAP, "scenario": "instrumental_variable", "identification_strategy": "iv",
    "identifiable_effect": True, "variable_roles": {**OVERLAP["variable_roles"], "Z": "instrument"},
}


def envelope(entry):
    return {"benchmark_name": "example", "predictions": [entry]}


def score(truth, **changes):
    return evaluate_submission_json(envelope(truth | changes), envelope(truth))["per_dataset"][0]


class ScorerTests(unittest.TestCase):
    def test_empty_and_unreadable_latent(self):
        self.assertEqual(score(MEDIATION)["latent_confounder_f1"], 1)
        for malformed in (None, False, "[]", {}, ["T", "Y"], [[]], [["T", 3]]):
            with self.subTest(malformed=malformed):
                result = score(MEDIATION, latent_confounders=malformed)
                self.assertFalse(result["latent_field_readable"])
                self.assertEqual(result["latent_confounder_f1"], 0)
                self.assertAlmostEqual(result["combined_score"], 0.9)
        omitted = MEDIATION.copy()
        del omitted["latent_confounders"]
        report = evaluate_submission_json(envelope(omitted), envelope(MEDIATION))
        self.assertEqual(report["aggregate"]["latent_confounder_f1_macro"], 0)

    def test_unordered_pairs_and_extra_pairs(self):
        pairs = [["Y", "T"], ["T", "Y"]]
        self.assertEqual(score(FRONTDOOR, latent_confounders=pairs)["latent_confounder_f1"], 1)
        self.assertEqual(score(FRONTDOOR, latent_confounders=[])["latent_confounder_f1"], 0)
        self.assertEqual(score(FRONTDOOR, latent_confounders=pairs + [None])["latent_confounder_f1"], 0)
        extra = score(FRONTDOOR, latent_confounders=pairs + [["Z", "T"]])
        self.assertAlmostEqual(extra["latent_confounder_f1"], 2 / 3)

    def test_conflict_is_local(self):
        edges = MEDIATION["directed_edges"]
        self.assertEqual(score(MEDIATION, directed_edges=edges * 2)["edge_f1"], 1)
        reverse = [edge[::-1] for edge in edges]
        self.assertEqual(score(MEDIATION, directed_edges=reverse)["edge_f1"], 0)
        conflict = score(MEDIATION, directed_edges=edges + reverse[:1])
        self.assertAlmostEqual(conflict["edge_f1"], 2 / 5)
        self.assertAlmostEqual(conflict["combined_score"], 0.88)
        self.assertTrue(conflict["has_directed_cycle"])
        both = score(MEDIATION, directed_edges=edges + reverse)
        self.assertEqual((both["edge_f1"], both["adjacency_f1"]), (0, 1))
        longer = score(MEDIATION, directed_edges=edges + [["Y", "T"]])
        self.assertTrue(longer["has_directed_cycle"])
        self.assertAlmostEqual(longer["edge_f1"], 4 / 5)

    def test_strategy_conventions(self):
        self.assertEqual(score(MEDIATION)["strategy_correct"], 1)
        self.assertEqual(score(MEDIATION, identification_strategy="backdoor")["strategy_correct"], 0)
        self.assertEqual(score(FRONTDOOR)["strategy_correct"], 1)
        alternative = score(FRONTDOOR, identification_strategy="iv",
                            variable_roles=FRONTDOOR["variable_roles"] | {"Z": "instrument"})
        self.assertFalse(alternative["either_family_accepted"])
        self.assertEqual((alternative["strategy_correct"], alternative["role_accuracy"]), (0, 0.75))

    def test_submission_cannot_exclude_an_identification_check(self):
        self.assertEqual(score(HIDDEN)["identifiable_correct"], 1)
        no_parent = score(HIDDEN, **IV)
        self.assertFalse(no_parent["either_family_accepted"])
        self.assertEqual((no_parent["strategy_correct"], no_parent["identifiable_correct"]), (0, 0))
        self.assertEqual(no_parent["available_weight"], 1)
        self.assertEqual(score(FRONTDOOR, **IV)["available_weight"], 1)

    def test_opposite_claims_receive_no_identification_points(self):
        for truth in (OVERLAP, IV):
            for prediction in (OVERLAP, IV, IV | {"identifiable_effect": False}):
                result = score(truth, **prediction)
                self.assertIsNone(result["strategy_correct"])
                self.assertIsNone(result["identifiable_correct"])
                self.assertEqual(result["role_accuracy"], 1)
                self.assertAlmostEqual(result["available_weight"], 0.7)
                self.assertEqual(result["combined_score"], 1)
            self.assertAlmostEqual(score(truth, scenario="common_effect")["combined_score"], 4 / 7)
            self.assertAlmostEqual(score(truth, directed_edges=[])["combined_score"], 5 / 7)
            only_claim = {field: truth[field] for field in
                          ("dataset_id", "identification_strategy", "identifiable_effect")}
            result = evaluate_submission_json(envelope(only_claim), envelope(truth))["aggregate"]
            self.assertEqual(result["overall_score"], 0)
            self.assertEqual(result["identification_scored_datasets"], 0)
            self.assertIsNone(result["identifiable_accuracy"])

    def test_mixed_denominators_and_equal_table_weight(self):
        reference = envelope(OVERLAP)
        reference["predictions"].append(MEDIATION | {"dataset_id": "unconfounded"})
        submission = envelope(IV | {"directed_edges": []})
        submission["predictions"].append(reference["predictions"][1] | {"identifiable_effect": False})
        result = evaluate_submission_json(submission, reference)["aggregate"]
        self.assertEqual(result["identification_scored_datasets"], 1)
        self.assertEqual(result["strategy_accuracy"], 1)
        self.assertEqual(result["identifiable_accuracy"], 0)
        self.assertAlmostEqual(result["overall_score"], (5 / 7 + 0.9) / 2)

    def test_constant_guess_uses_no_structure(self):
        baseline = constant_guess_scores(envelope(MEDIATION))
        self.assertEqual(baseline["edge_f1_macro"], 0)
        self.assertAlmostEqual(baseline["role_accuracy_macro"], 2 / 3)
        self.assertAlmostEqual(baseline["overall_score"], 0.2 + 0.1 * 2 / 3)
