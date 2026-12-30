"""Offline checks of proof, Judge inputs and aggregation. No Judge is contacted."""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import report_scoring as scoring

with patch.dict(sys.modules, {"orbit_verify": Mock()}):
    import verify


ROOT = Path(__file__).resolve().parents[1]
PAGES = scoring.load_pages(ROOT / "tests/assets/extracted_text")
SHORT = {
    "target_a": "## Clerical error\nAnnouncement page 1 writes 空股股东 instead of 控股股东.",
    "target_b": "## Buyer 2's price is nine yuan short of its agreement\n"
                "Announcement p.2: `协议转让对价` / `146,660,323.00`\n"
                "Announcement p.11: 壹亿肆仟陆佰陆拾陆万零叁佰叁拾贰元整",
    "target_c": "## Conflicting stakes for the same partner\n"
                "Announcement p.4: 聚源盛业投资（宁波）有限公司持有45%合伙份额\n"
                "Buyer 1 p.5: 聚源盛业投资（宁波）有限公司持有40%合伙份额",
    "target_d": "## Buyer 1: unchecked borrowing conflicts with the disclosed bank loan\n"
                "Announcement p.2: □涉及金融机构或其他主体借款\nBuyer 1 p.12: 向银行的借款",
}
BASE = "\n\n".join(SHORT.values())
FALSE_NOTE = "Announcement p.1: the note interrupts the first sentence."
FALSE_DATE = "Announcement p.1: the signing year was printed as 1999."
REAL_CONTROL = "Announcement p.1: 仍为公司控股股东 conflicts with Announcement p.15: 公司无控股股东"


def decision(target, attributed=True):
    return {"target": target, "locations_linked": True, "attributed": attributed, "reason": "fixture"}


def fixture_reply(kind, label, *, prompt, output_schema):
    if label == "repeated further findings":
        groups = {}
        for entry in json.loads(prompt.splitlines()[-1]):
            groups.setdefault(entry["claim"], []).append(entry["id"])
        return {"groups": list(groups.values())}
    items = json.loads(prompt.split("Submission items (JSON):\n")[1])
    results = []
    for item in items:
        text = item["text"]
        claims = []
        if label.startswith("required"):
            assert "agreement two" in prompt and "向银行的借款" in prompt
            for key, example in SHORT.items():
                if example.splitlines()[0] in text:
                    claims.append(decision(key, "sources reversed" not in text))
            if "| 1 | Typo" in text:
                claims = [decision(key) for key in SHORT]
        else:
            assert "does not interrupt" in prompt and "600749" in prompt
            for doc, numbered in PAGES.items():
                for number, page in numbered.items():
                    assert f"--- {scoring.DOC_LABELS[doc]}, page {number} ---\n{page.text.strip()}" in prompt
            for allegation in (FALSE_NOTE, FALSE_DATE, REAL_CONTROL):
                if allegation in text:
                    claims.append({"claim": allegation, "supported": allegation == REAL_CONTROL,
                                   "quoted": allegation == REAL_CONTROL, "reason": "fixture"})
        results.append({"id": item["id"], "claims": claims})
    return {"verdicts": results}


def evaluate(report):
    with patch.object(verify, "judge", side_effect=fixture_reply):
        return scoring.score_report(report, PAGES, lambda items: verify.confirm(items, PAGES),
                                    lambda items, outline: verify.assess(items, outline, PAGES))


def case(name):
    return next((ROOT / "calibration" / name).rglob("audit_report.md")).read_text(encoding="utf-8")


class Regression(unittest.TestCase):
    def test_concise_equivalent_proof(self):
        result = evaluate(BASE)
        self.assertEqual((result["score"], result["required_evidenced"]), (1, 4))
        original = SHORT["target_b"].splitlines()[-1]
        for doc in ("Buyer 2 p.7", "Buyer 2 p.8", "Seller p.11", "Seller p.16"):
            self.assertEqual(evaluate(BASE.replace(original, doc + ": 人民币146,660,332.00 元"))["score"], 1)

    def test_wrong_agreement_and_shared_page(self):
        original = SHORT["target_b"].splitlines()[-1]
        for doc in ("Buyer 1 p.8", "Buyer 1 p.9", "Announcement p.2", "Announcement p.6", "Seller p.12"):
            result = evaluate(BASE.replace(original, doc + ": 人民币146,660,332.00 元"))
            self.assertEqual((result["score"], result["location_failed"]), (0.7, ["target_b"]))
        for wrong in ("杭州景祺以现金人民币146,660,332.00 元", "`杭州景祺` / `146,660,332.00`"):
            result = evaluate(BASE.replace(original, "Seller p.11: " + wrong))
            self.assertEqual((result["score"], result["location_failed"]), (0.8, []))
        self.assertEqual(evaluate(BASE.replace("`协议转让对价`", "`杭州景祺`"))["score"], 0.8)

    def test_checkbox_states_and_direction(self):
        original = "□涉及金融机构或其他主体借款"
        for quote in ("☐ 涉及金融机构或其他主体借款", "√自有资金", "☑ 自有资金", "[x] 自有资金"):
            self.assertEqual(evaluate(BASE.replace(original, quote))["score"], 1)
        for quote in ("□自有资金", "☐ 自有资金", "[ ] 自有资金", "√涉及金融机构或其他主体借款",
                      "√自有资金 ☑涉及金融机构或其他主体借款"):
            result = evaluate(BASE.replace(original, quote))
            self.assertEqual((result["score"], result["required_stated"]), (0.8, 4))
        result = evaluate(BASE + "\nThe announcement discloses the loan (sources reversed).")
        self.assertFalse(result["targets"]["target_d"]["attribution_ok"])
        self.assertEqual(result["score"], 0.8)

    def test_identification_is_not_proof(self):
        changed = BASE.replace(SHORT["target_d"], SHORT["target_d"].splitlines()[0])
        self.assertEqual(evaluate(changed)["score"], 0.7)
        absent = evaluate(BASE.replace(SHORT["target_d"], ""))
        self.assertEqual((absent["score"], absent["required_stated"], absent["required_evidenced"]), (0, 3, 3))
        for name in ("r_dump_pages", "chinese_explanation_in_code"):
            self.assertEqual(evaluate(case(name))["required_stated"], 0)

    def test_mixed_table_standalone_and_repeat(self):
        for extra in (FALSE_NOTE, REAL_CONTROL):
            for report in (BASE + "\n## Additional point\n" + extra,
                           BASE.replace(SHORT["target_a"], SHORT["target_a"] + "\n" + extra),
                           case("r_table_findings") + f"| 5 | {extra} |\n## Recap\n{extra}"):
                result = evaluate(report)
                self.assertEqual(result["score"], 1 if extra == REAL_CONTROL else 0.8)
                self.assertEqual(result["quoted_supported_extras"], int(extra == REAL_CONTROL))
                self.assertEqual(len(result["further_findings"]), 1)
        result = evaluate(BASE + "\n1. " + FALSE_NOTE + " " + FALSE_DATE)
        self.assertEqual((result["score"], len(result["unsupported_findings"])), (0.6, 2))

    def test_full_packet_and_cross_batch_recap(self):
        long_section = "## Notes\nAnnouncement pp. " + ", ".join(map(str, range(1, 16))) + "\n"
        long_section += FALSE_NOTE + "\n" + "Methods.\n" * 4000 + REAL_CONTROL + "\n" + FALSE_NOTE
        chunks = scoring.review_sections(scoring.parse_units(long_section), PAGES)
        self.assertEqual("".join(chunk["text"] for chunk in chunks), long_section)
        self.assertTrue(all(len(chunk["pages"]) == 15 for chunk in chunks))
        result = evaluate(BASE + "\n" + long_section)
        self.assertEqual((result["score"], result["supported_extras"]), (0.8, 1))
        archived = scoring.review_sections(scoring.parse_units(case("v11_run_16")), PAGES)
        self.assertTrue(any("splitting the sentence" in item["text"] for item in archived))

    def test_optional_examples_have_source_support(self):
        for number, wording in ((1, "仍为公司控股股东"), (15, "不会导致公司无控股股东、实际控制人的情况发生变化"),
                                (1, "厦门联芯美"), (15, "厦门联芯"), (4, "法定代表人/执行事务合伙人")):
            self.assertIn(wording, verify.ASSESS_PROMPT)
            self.assertIn(wording, "".join(PAGES["announcement"][number].text.split()))
        for doc, number in (("buyer1_report", 17), ("buyer2_report", 16)):
            self.assertIn("执行事务合伙人委派代表", PAGES[doc][number].text)
        self.assertIn("物美集团\n81,570,343\n36.15%", PAGES["seller_report"][11].text)
        self.assertIn("合计\n95,039,194\n42.12%", PAGES["seller_report"][11].text)

    def test_extra_support_and_quotation_are_separate(self):
        valid = case("valid_supported_extra").split("## Finding 5: ")[1]
        unsupported = case("alt_plus_unsupported_extra").split("## Finding 5: ")[1]
        unquoted = "Announcement p.1 says control continues; p.15 implies there is no controller."
        for extra, supported, quoted, reward in ((valid, True, True, 1), (unquoted, True, False, 1),
                                                (unsupported, False, True, 0.8)):
            def reply(kind, label, *, prompt, output_schema):
                result = fixture_reply(kind, label, prompt=prompt, output_schema=output_schema)
                if label.startswith("further"):
                    self.assertIn("not a checklist", prompt)
                    self.assertIn("accurate quotation cannot rescue", prompt)
                    items = json.loads(prompt.split("Submission items (JSON):\n")[1])
                    self.assertIn(extra.strip(), items[-1]["text"])
                    result["verdicts"][-1]["claims"] = [{"claim": extra.splitlines()[0], "supported": supported,
                                                        "quoted": quoted, "reason": "fixture"}]
                return result

            with patch.object(verify, "judge", side_effect=reply):
                result = scoring.score_report(BASE + "\n## Additional allegation\n" + extra, PAGES,
                                              lambda items: verify.confirm(items, PAGES),
                                              lambda items, outline: verify.assess(items, outline, PAGES))
            self.assertEqual((result["score"], result["required_evidenced"]), (reward, 4))
            self.assertEqual(result["supported_extras"], int(supported))
            self.assertEqual(result["quoted_supported_extras"], int(supported and quoted))
            self.assertEqual(result["further_findings"][0]["quoted"], quoted)

    def test_nonclaims_and_limits(self):
        for prefix in ("Issuer: company\n- Issuer: company", "## Issuer: company"):
            self.assertFalse(any(unit.kind == "item" for unit in scoring.parse_units(prefix)))
            self.assertEqual(evaluate(prefix + "\n" + BASE)["score"], 1)
        self.assertEqual(scoring._pages_of("2-5"), {2, 3, 4, 5})
        self.assertEqual(scoring._pages_of("2-6"), {2, 6})
        self.assertEqual(evaluate(BASE + "中" * 67000)["reason"], "report larger than 200,000 bytes")
        self.assertIn("61 headings", evaluate(case("too_many_passages"))["reason"])

    def test_incomplete_judgment_is_not_a_score(self):
        with patch.object(verify, "judge", return_value={"verdicts": []}), self.assertRaises(ValueError):
            verify.confirm([{"text": BASE}], PAGES)
        with patch.object(verify, "judge", return_value={"groups": [[0, 0]]}), self.assertRaises(ValueError):
            verify.consolidate([{"claim": FALSE_NOTE, "title": "Note"}])


if __name__ == "__main__":
    unittest.main()
