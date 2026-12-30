import unittest

from score_outputs import (
    DIMENSIONS, coverage_rows, evidence_check, gap_analysis_check, provenance, score_output,
)


CLAUSE = "created through the use of software, machine learning, artificial intelligence"
DEFINITION = "any intimate visual depiction of an identifiable individual " + CLAUSE
TEXT = DEFINITION + ". A person shall be fined. A website hosts content."
SOURCE = {"title": "TAKE IT DOWN Act", "agora_url": "https://agora.eto.tech/instrument/1293",
          "primary_url": "https://www.govinfo.gov/content/pkg/BILLS-118s4569es/html/BILLS-118s4569es.htm"}


def record(model_quote=None):
    doc = {"title": SOURCE["title"], "url": SOURCE["agora_url"], "legislative_status": {
        "label": "Hard Law", "evidence": "shall be fined", "evidence_type": "explicit"}}
    for dim, keys in DIMENSIONS:
        doc[dim] = {key: {"value": False} for key in keys}
    doc["technical_scope"]["generative_ai"] = {
        "value": True, "evidence": DEFINITION, "evidence_type": "implicit"}
    if model_quote:
        doc["technical_scope"]["ai_models"] = {
            "value": True, "evidence": model_quote, "evidence_type": "implicit"}
    return doc


def conservative_judge(doc_id, items):
    return [{"supports": item["label"] in ("Hard Law", "generative_ai"), "reason": "fixture"}
            for item in items]


def gap_verdict(text, rows, absent):
    return {"analyses_these_documents": True, "addresses_ungoverned_risks": True,
            "consistent_summary": True, "coverage_claims": [],
            "names_uncovered": {entry["key"]: True for entry in absent}}


def word_sample(count, unique):
    return " ".join(f"term{pos % unique}" for pos in range(count))


class ScoringTests(unittest.TestCase):
    def test_bill_evidence(self):
        for quote, expected in [(None, None), (CLAUSE, 1), (DEFINITION, 1),
                                ("A website hosts content", 0), (CLAUSE + " elsewhere", 0)]:
            with self.subTest(quote=quote):
                result = evidence_check("1293", record(quote), TEXT, conservative_judge)
                self.assertEqual(result["by_label"].get("ai_models"), expected)
                self.assertEqual(result["gate"], 0.5 if expected == 0 else 1)
                self.assertEqual(result["checked"], 2 if quote is None else 3)

    def test_annotations(self):
        for tag, expected in [(None, 0), ("maybe", 0), (" Implicit ", 1)]:
            doc = record(CLAUSE)
            doc["technical_scope"]["ai_models"]["evidence_type"] = tag
            result = evidence_check("1293", doc, TEXT, conservative_judge)
            self.assertEqual(result["by_label"]["ai_models"], expected)
        del doc["legislative_status"]["evidence_type"]
        self.assertEqual(evidence_check("1293", doc, TEXT, conservative_judge)["gate"], 0.5)

    def test_quote_limits(self):
        doc = record()
        text = TEXT + " " + " ".join(["term"] * 101)
        for quote, expected in [("fined", 1), ("term " * 100, 1), ("term " * 101, 0),
                                ("not in this text", 0), (" ", 0)]:
            with self.subTest(length=len(quote.split())):
                doc["legislative_status"]["evidence"] = quote
                result = evidence_check("1293", doc, text, conservative_judge)
                self.assertEqual(result["by_label"]["Hard Law"], expected)
                self.assertTrue(result["items"][0]["reason"])

    def test_source_span_limit(self):
        for count in (100, 101):
            text = TEXT + " term" * (count - len(TEXT.split()))
            for quote in (text, "".join(text.split()), text.replace("website", "web site")):
                with self.subTest(count=count, quote=quote):
                    result = evidence_check("1293", record(quote), text, conservative_judge)
                    self.assertEqual(result["by_label"]["ai_models"], int(count == 100))
                    self.assertEqual(result["gate"], 1 if count == 100 else 0.5)

                    def judge(doc_id, items):
                        # An overlength passage must never reach semantic review.
                        self.assertEqual("Hard Law" in [i["label"] for i in items], count == 100)
                        return conservative_judge(doc_id, items)

                    doc = record()
                    doc["legislative_status"]["evidence"] = quote
                    result = evidence_check("1293", doc, text, judge)
                    self.assertEqual(result["items"][0]["too_long"], count > 100)
                    self.assertEqual(result["by_label"]["Hard Law"], int(count == 100))

    def test_exact_evidence_threshold(self):
        doc = record(CLAUSE)
        for key in ("ai_systems", "task_specific_ai"):
            doc["technical_scope"][key] = dict(doc["technical_scope"]["ai_models"])
        doc["technical_scope"]["ai_systems"]["evidence"] = "A website hosts content"
        result = evidence_check("1293", doc, TEXT, conservative_judge)
        self.assertEqual(result["by_label"]["ai_systems"], 0)
        self.assertEqual((result["pass_rate"], result["gate"]), (0.8, 1))
        del doc["technical_scope"]["task_specific_ai"]["evidence_type"]
        result = evidence_check("1293", doc, TEXT, conservative_judge)
        self.assertEqual((result["pass_rate"], result["gate"]), (0.6, 0.5))

    def test_gate_is_document_local(self):
        ids = ["768", "1293", "2047"]
        docs = {doc_id: record() for doc_id in ids}
        doc = docs["1293"]
        scope = doc["technical_scope"]
        for key in ("ai_models", "ai_systems", "task_specific_ai"):
            scope[key] = {"value": True, "evidence": CLAUSE, "evidence_type": "implicit"}
        truth = {doc_id: {dim: {key: entry["value"] for key, entry in docs[doc_id][dim].items()}
                          for dim, keys in DIMENSIONS} for doc_id in ids}
        for reference in truth.values():
            reference["legislative_status"] = ["Hard Law"]
        truth["1293"]["technical_scope"]["ai_models"] = None
        agent = {"documents": docs, "cross_document_matrix": coverage_rows(docs, ids),
                 "gap_analysis": word_sample(200, 100)}
        for passed, expected_gate in [(5, 1), (4, 1), (3, 0.5)]:
            if passed == 4:
                scope["ai_systems"]["evidence"] = "A website hosts content"
            if passed == 3:
                scope["ai_models"]["evidence"] = "A website hosts content"
            result = score_output(agent, {"documents": truth}, dict.fromkeys(ids, TEXT),
                                  conservative_judge, gap_verdict, dict.fromkeys(ids, SOURCE))
            detail = result["per_doc"]["1293"]
            self.assertEqual(detail["raw_classification"], 1)
            self.assertEqual(detail["evidence"]["passed"], passed)
            self.assertEqual(detail["evidence"]["gate"], expected_gate)
            self.assertEqual(detail["contribution"], expected_gate)
            for doc_id in ("768", "2047"):
                self.assertEqual(result["per_doc"][doc_id]["contribution"], 1)
            self.assertEqual(result["score"], (2 + expected_gate) / 3)

    def test_provenance(self):
        good = {"title": "Take It Down Act (S. 4569)", "url": SOURCE["primary_url"] + "#section1"}
        wrong = {"title": "Responsible Scaling Policy", "url": "https://agora.eto.tech/instrument/768"}
        self.assertTrue(all(provenance("1293", good, SOURCE).values()))
        self.assertFalse(any(provenance("1293", wrong, SOURCE).values()))
        city = {"title": "City of San Jose Artificial Intelligence Policy 1.7.12",
                "agora_url": "https://agora.eto.tech/instrument/2047", "primary_url": "https://example.org"}
        variant = {"title": "San José — AI Policy, 1.7.12", "url": city["agora_url"] + "/"}
        self.assertTrue(all(provenance("2047", variant, city).values()))

    def test_omissions(self):
        doc = record()
        docs = {"1293": doc}
        agent = {"documents": docs, "gap_analysis": word_sample(200, 100),
                 "cross_document_matrix": coverage_rows(docs, list(docs))}
        truth = {dim: {key: entry["value"] for key, entry in doc[dim].items()}
                 for dim, keys in DIMENSIONS}
        truth["technical_scope"]["ai_models"] = None
        truth["legislative_status"] = ["Hard Law"]

        def check():
            return score_output(agent, {"documents": {"1293": truth}}, {"1293": TEXT},
                                conservative_judge, gap_verdict, {"1293": SOURCE})

        self.assertEqual(check()["score"], 1)
        del doc["technical_scope"]["ai_models"], doc["title"]
        self.assertAlmostEqual(check()["score"], 17 / 19)
        agent["cross_document_matrix"]["technical_scope"]["ai_models"]["1293"] = True
        result = check()
        self.assertAlmostEqual(result["score"], 0.5 * 17 / 19)
        self.assertEqual(result["per_doc"]["1293"]["evidence"]["by_label"]["ai_models"], 0)
        self.assertEqual(result["matrix_only_cells"], ["1293/ai_models"])
        self.assertNotIn("ai_models", result["gap_analysis"]["uncovered"])
        doc["technical_scope"]["ai_models"] = {"evidence": CLAUSE, "evidence_type": "implicit"}
        self.assertAlmostEqual(check()["score"], 17 / 19)
        del doc["technical_scope"]["compute_threshold"]
        self.assertEqual(check()["per_doc"]["1293"]["scope"]["fp"], 1)
        del agent["cross_document_matrix"]["technical_scope"]["ai_models"]["1293"]
        self.assertFalse(check()["cross_document_matrix_valid"])

    def test_synthesis(self):
        rows = coverage_rows({"1293": record()}, ["1293"])
        agent = {"gap_analysis": word_sample(200, 70)}
        self.assertTrue(gap_analysis_check(agent, rows, gap_verdict)["valid"])
        for category, covered in [("ai_models", True), ("generative_ai", False)]:
            def contradict(*args):
                claim = {"category": category, "documents": ["1293"], "covered": covered,
                         "phrase": "claim under test"}
                return {**gap_verdict(*args), "coverage_claims": [claim]}

            result = gap_analysis_check(agent, rows, contradict)
            self.assertFalse(result["valid"])
            self.assertTrue(result["addresses_ungoverned_risks"])
            self.assertEqual(result["conflicts"][0]["category"], category)
        self.assertFalse(gap_analysis_check(agent, rows, lambda *args: {
            **gap_verdict(*args), "consistent_summary": False})["valid"])
        agent["gap_analysis"] = word_sample(200, 69)
        self.assertFalse(gap_analysis_check(agent, rows, gap_verdict)["valid"])


if __name__ == "__main__":
    unittest.main()
