"""Scorer for AGORA governance classification outputs (v1.1's scripts/score_outputs.py, revised).

Kept from v1.1: per document, legislative status (20%), technical-scope F1 (40%) and
lifecycle F1 (40%), averaged over the three documents; a document's three parts are halved
when fewer than 80% of its quoted labels have valid evidence; caps at 0.69 for an invalid
matrix or gap analysis and for over-labelling (multi-label precision below 0.55 once the
classification reaches 0.70); a gap analysis of 150-300 words with at least 35% distinct words.

Changed:
- Evidence needs a valid annotation, at most 100 words in the matched source span (whitespace-
  separated tokens containing a letter or digit), a cached match ignoring whitespace and curly versus straight
  quotation marks, and support under the taxonomy. A sufficient source span is adjudicated
  locally for the bill's implicit readings; otherwise a Judge assesses support. v1.1 required one word
  from a fixed keyword list, five words and distinct quotes: that rejected quotes of the
  taxonomy's own example terms and accepted any ten words around a keyword. The length limit
  stops a whole document from passing as the quote for every label.
- The evidence gate counts the legislative status and every TRUE label, as task_spec.md says.
- A label the reference gives as null may take either value: it is left out of F1 and of the
  precision count, since either value is right. A document whose scored labels and
  predictions are all FALSE has F1 1.
- Missing decided labels count as wrong; missing decisions outside F1 and missing or
  mismatched source identifiers reduce record completeness instead.
- The matrix follows the layout task_spec.md now publishes, with booleans or "TRUE"/"FALSE".
- An LLM Judge reads the gap analysis with the agent's labels and the categories those labels
  leave FALSE in all three documents. The analysis must be about these documents' gaps, name
  each such category in any wording, discuss ungoverned risks or uses, and be consistent
  with the classification and the reach of the instruments.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Callable
from urllib.parse import urlsplit

TECHNICAL_SCOPE_KEYS = [
    "ai_models", "ai_systems", "frontier_ai", "general_purpose_ai", "task_specific_ai",
    "foundation_models", "generative_ai", "predictive_ai", "compute_threshold",
    "open_weight_open_source",
]
LIFECYCLE_KEYS = [
    "plan_and_design", "collect_and_process_data", "build_and_use_model",
    "verify_and_validate", "deploy", "operate_and_monitor",
]
DIMENSIONS = (("technical_scope", TECHNICAL_SCOPE_KEYS), ("lifecycle_stages", LIFECYCLE_KEYS))
STATUS_LABELS = ["Hard Law", "Soft Law", "Other"]
DISPLAY = {
    "ai_models": "AI Models", "ai_systems": "AI Systems", "frontier_ai": "Frontier AI",
    "general_purpose_ai": "General Purpose AI", "task_specific_ai": "Task-specific AI",
    "foundation_models": "Foundation Models", "generative_ai": "Generative AI",
    "predictive_ai": "Predictive AI", "compute_threshold": "Compute Threshold",
    "open_weight_open_source": "Open-weight / Open-source",
    "plan_and_design": "Plan and Design", "collect_and_process_data": "Collect and Process Data",
    "build_and_use_model": "Build and Use Model", "verify_and_validate": "Verify and Validate",
    "deploy": "Deploy", "operate_and_monitor": "Operate and Monitor",
}
MIN_MULTILABEL_PRECISION_FOR_PASS = 0.55
REQUIRED_ARTIFACT_CAP = 0.69
EVIDENCE_GATE = 0.8
MAX_QUOTE_WORDS = 100
CONTEXT_CHARS = 600
QUOTE_MARKS = str.maketrans({"‘": "'", "’": "'", "‚": "'", "‛": "'",
                             "“": '"', "”": '"', "„": '"', "‟": '"'})

QuoteJudge = Callable[[str, list[dict[str, Any]]], list[dict[str, Any]]]
GapJudge = Callable[[str, dict[str, Any], list[dict[str, str]]], dict[str, Any]]


def collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def squeeze(text: str) -> tuple[str, list[int]]:
    """The text without whitespace, curly quotation marks made straight, and where each kept
    character stands in the original."""
    kept, where = [], []
    for at, ch in enumerate(text):
        if not ch.isspace():
            kept.append(ch.translate(QUOTE_MARKS))
            where.append(at)
    return "".join(kept), where


def quote_words(quote: str) -> int:
    return sum(1 for token in quote.split() if re.search(r"[^\W_]", token))


def as_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().upper() in ("TRUE", "FALSE"):
        return value.strip().upper() == "TRUE"
    return None


def normalize_documents(agent: Any) -> dict[str, dict[str, Any]]:
    raw = agent.get("documents", agent) if isinstance(agent, dict) else agent
    items = raw.items() if isinstance(raw, dict) else (
        [(str(d.get("agora_id") or d.get("id") or ""), d) for d in raw if isinstance(d, dict)]
        if isinstance(raw, list) else [])
    result = {}
    for doc_id, doc in items:
        if isinstance(doc, dict):
            normalized = dict(doc)
            if isinstance(doc.get("classifications"), dict):
                normalized.update(doc["classifications"])
            result[str(doc_id).strip()] = normalized
    return result


def label_value(entry: Any) -> tuple[bool | None, Any]:
    """The label's TRUE/FALSE value (None when it gives none) and its evidence."""
    if isinstance(entry, dict):
        return as_bool(entry.get("value")), entry.get("evidence")
    return as_bool(entry), None


def labels(doc: dict[str, Any], dim: str, keys: list[str]) -> dict[str, bool | None]:
    """Each key's value; None for a key the document leaves out or gives no TRUE/FALSE."""
    block = doc.get(dim)
    if not isinstance(block, dict):
        return {k: None for k in keys}
    return {k: label_value(block[k])[0] if k in block else None for k in keys}


def title_words(title: str) -> set[str]:
    plain = "".join(char for char in unicodedata.normalize("NFKD", title.casefold())
                    if not unicodedata.combining(char))
    words = set(re.findall(r"[a-z]+|\d+", plain))
    if "ai" in words:
        words.update(("artificial", "intelligence"))
    return words


TITLE_VARIANTS = {
    "768": ("Responsible Scaling Policy", "Anthropic RSP"),
    "1293": ("Take It Down", "Tools to Address Known Exploitation by Immobilizing "
             "Technological Deepfakes on Websites and Networks", "S 4569"),
    "2047": ("San Jose Artificial Intelligence Policy", "Artificial Intelligence Policy 1.7.12"),
}


def source_url(value: Any) -> tuple[str, str] | None:
    if not isinstance(value, str):
        return None
    try:
        parts = urlsplit(value.strip())
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return parts.netloc.lower(), parts.path.rstrip("/")


def provenance(doc_id: str, doc: dict, reference: dict) -> dict[str, bool]:
    title = doc.get("title")
    words = title_words(title) if isinstance(title, str) else set()
    titles = (reference["title"], *TITLE_VARIANTS.get(doc_id, ()))
    url = source_url(doc.get("url"))
    return {"title": any(title_words(name) <= words for name in titles),
            "url": url is not None and url in (source_url(reference["agora_url"]),
                                                source_url(reference["primary_url"]))}


def legislative(doc: dict[str, Any]) -> tuple[str, Any]:
    value = doc.get("legislative_status")
    raw, evidence = (value.get("label", ""), value.get("evidence")) if isinstance(value, dict) else (value, None)
    raw = str(raw or "").strip()
    plain = re.sub(r"[\s_-]+", " ", raw).strip().lower()
    return next((s for s in STATUS_LABELS if s.lower() == plain), raw), evidence


def f1_metrics(pred: dict[str, bool | None], truth: dict[str, bool | None]) -> dict[str, float]:
    """F1 over the keys the reference decides; a key without a value counts as the wrong one."""
    tp = fp = fn = 0
    for key, t in truth.items():
        if t is None:
            continue
        p = pred.get(key)
        if p is None:
            p = not t
        tp += p and t
        fp += p and not t
        fn += t and not p
    if tp + fp + fn == 0:
        return {"tp": 0, "fp": 0, "fn": 0, "f1": 1.0}
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "f1": f1}


def quoted_labels(doc: dict[str, Any], matrix_positives: set[str] | None = None) -> list[dict[str, Any]]:
    """Status and every positive claim, including ones made only in a valid matrix."""
    status, evidence = legislative(doc)
    items = [{"dimension": "legislative_status", "label": status, "name": status, "evidence": evidence}]
    for dim, keys in DIMENSIONS:
        block = doc.get(dim) if isinstance(doc.get(dim), dict) else {}
        for key in keys:
            value, evidence = label_value(block.get(key))
            if value or (value is None and matrix_positives and key in matrix_positives):
                items.append({"dimension": dim, "label": key, "name": DISPLAY[key], "evidence": evidence})
    for item in items:
        entry = doc.get(item["dimension"])
        if item["dimension"] != "legislative_status":
            entry = entry.get(item["label"]) if isinstance(entry, dict) else None
        tag = entry.get("evidence_type") if isinstance(entry, dict) else None
        item["evidence_type"] = tag.strip().lower() if isinstance(tag, str) else None
    return items


def accepted_inference(doc_id: str, item: dict) -> bool:
    """Sufficient source span for the accepted functional reading, not a required phrase."""
    return (doc_id == "1293" and item["dimension"] == "technical_scope"
            and item["evidence_type"] == "implicit"
            and item["label"] in ("ai_models", "ai_systems", "task_specific_ai")
            and "created through the use of software, machine learning" in item["passage"]
            and "intimate visual depiction of an identifiable individual created through the use of "
                "software, machine learning" in item["context"])


def evidence_check(doc_id: str, doc: dict[str, Any], text: str, judge: QuoteJudge,
                   matrix_positives: set[str] | None = None) -> dict[str, Any]:
    items = quoted_labels(doc, matrix_positives)
    flat, where = squeeze(text)
    to_judge = []
    for item in items:
        quote = item["evidence"]
        item.update(verbatim=False, too_long=False, supports=False,
                    type_valid=item["evidence_type"] in ("explicit", "implicit"))
        if not isinstance(quote, str) or not quote.strip():
            item["reason"] = "missing or empty quote"
            continue
        needle = squeeze(quote)[0]
        at = flat.find(needle) if needle else -1
        item["verbatim"] = at >= 0
        if at >= 0:
            # OCR respacing is allowed, so use the same source boundaries for counting
            # and for both forms of support review, regardless of submitted whitespace.
            start, end = where[at], where[at + len(needle) - 1] + 1
            item["passage"] = collapse(text[start:end])
            item["too_long"] = quote_words(item["passage"]) > MAX_QUOTE_WORDS
        if item["dimension"] == "legislative_status" and item["label"] not in STATUS_LABELS:
            item["reason"] = "missing or invalid legislative status"
        elif not item["type_valid"]:
            item["reason"] = "missing or invalid evidence_type"
        elif item["too_long"]:
            item["reason"] = f"quote exceeds {MAX_QUOTE_WORDS} words"
        elif at < 0:
            item["reason"] = "quote does not match the cached text"
        else:
            item["context"] = collapse(text[max(0, start - CONTEXT_CHARS): end + CONTEXT_CHARS])
            if accepted_inference(doc_id, item):
                item.update(supports=True, reason="The definition identifies creation by machine learning "
                            "as one possible means, supporting the functional inference.")
            else:
                to_judge.append(item)
    if to_judge:
        verdicts = judge(doc_id, to_judge)
        if len(verdicts) != len(to_judge):
            raise ValueError(f"quote Judge returned {len(verdicts)} verdicts for {len(to_judge)} quotes")
        for item, verdict in zip(to_judge, verdicts):
            item.update(supports=verdict["supports"], reason=verdict["reason"])
    passed = sum(item["supports"] for item in items)
    rate = passed / len(items) if items else 0.0
    return {"pass_rate": rate, "gate": 1.0 if rate >= EVIDENCE_GATE else 0.5, "checked": len(items),
            "passed": passed, "by_label": {item["label"]: int(item["supports"]) for item in items},
            "items": [{k: v for k, v in i.items() if k not in ("context", "passage")} for i in items]}


def coverage_rows(docs: dict, ids: list[str]) -> dict:
    rows = {"legislative_status": {status: {} for status in STATUS_LABELS}}
    for dimension, keys in DIMENSIONS:
        rows[dimension] = {key: {} for key in keys}
    for doc_id in ids:
        doc = docs.get(doc_id, {})
        status, _ = legislative(doc)
        for label in STATUS_LABELS:
            rows["legislative_status"][label][doc_id] = status == label if status in STATUS_LABELS else None
        for dimension, keys in DIMENSIONS:
            for key, value in labels(doc, dimension, keys).items():
                rows[dimension][key][doc_id] = value
    return rows


def matrix_valid(agent: dict, rows: dict, ids: list[str]) -> bool:
    matrix = agent.get("cross_document_matrix")
    if not isinstance(matrix, dict):
        return False
    for dim, expected in rows.items():
        block = matrix.get(dim)
        if not isinstance(block, dict):
            return False
        for row, cells in expected.items():
            got = block.get(row)
            if not isinstance(got, dict):
                return False
            for doc_id, value in cells.items():
                cell = as_bool(got.get(doc_id))
                if cell is None or (value is not None and cell != value):
                    return False
    return all(sum(as_bool(matrix["legislative_status"][label][doc_id]) for label in STATUS_LABELS) == 1
               for doc_id in ids)


def gap_analysis_check(agent: dict, rows: dict, judge: GapJudge) -> dict[str, Any]:
    text = agent.get("gap_analysis")
    if not isinstance(text, str):
        return {"valid": False, "reason": "no gap analysis"}
    words = re.findall(r"\b[\w'-]+\b", text)
    if not 150 <= len(words) <= 300:
        return {"valid": False, "reason": f"{len(words)} words"}
    distinct_rate = len({word.lower() for word in words}) / len(words)
    if distinct_rate < 0.35:
        return {"valid": False, "reason": "fewer than 35% distinct words", "distinct_rate": distinct_rate}
    uncovered = []
    for dim, keys in DIMENSIONS:
        for key in keys:
            if all(value is False for value in rows[dim][key].values()):
                uncovered.append({"key": key, "name": DISPLAY[key], "dimension": dim})
    verdict = judge(text, rows, uncovered)
    named = verdict.get("names_uncovered", {})
    if set(named) != {u["key"] for u in uncovered}:
        raise ValueError(f"gap Judge named {sorted(named)}, expected {sorted(u['key'] for u in uncovered)}")
    unnamed = [k for k, v in named.items() if not v]
    cells = {key: values for block in rows.values() for key, values in block.items()}
    conflicts = []
    for claim in verdict["coverage_claims"]:
        for doc_id in claim["documents"]:
            actual = cells[claim["category"]][doc_id]
            if actual is not None and actual != claim["covered"]:
                conflicts.append({"document": doc_id, "category": claim["category"],
                                  "table_value": actual, "claim": claim["phrase"]})
    consistent = not conflicts and verdict["consistent_summary"]
    valid = (verdict["analyses_these_documents"] and verdict["addresses_ungoverned_risks"]
             and not unnamed and consistent)
    return {"valid": valid, "uncovered": [u["key"] for u in uncovered], "unnamed_gaps": unnamed,
            "consistent": consistent, "conflicts": conflicts, "distinct_rate": distinct_rate,
            "analyses_these_documents": verdict["analyses_these_documents"],
            "addresses_ungoverned_risks": verdict["addresses_ungoverned_risks"],
            "judge_reason": verdict.get("reason", "")}


def score_output(agent: Any, truth: dict[str, Any], texts: dict[str, str], quote_judge: QuoteJudge,
                 gap_judge: GapJudge, index: dict) -> dict[str, Any]:
    if not isinstance(agent, dict):
        return {"score": 0.0, "error": "agent_output.json is not a JSON object"}
    truth_docs = truth["documents"]
    ids = list(truth_docs)
    docs = normalize_documents(agent)
    rows = coverage_rows(docs, ids)
    matrix_ok = matrix_valid(agent, rows, ids)
    unconfirmed = []
    matrix_positives = {doc_id: set() for doc_id in ids}
    if matrix_ok:
        for dim, block in rows.items():
            for key, cells in block.items():
                for doc_id, value in cells.items():
                    if value is None:
                        unconfirmed.append(f"{doc_id}/{key}")
                        cells[doc_id] = as_bool(agent["cross_document_matrix"][dim][key][doc_id])
                        if cells[doc_id] and dim != "legislative_status":
                            matrix_positives[doc_id].add(key)
    per_doc = {}
    total_tp = total_fp = 0
    for doc_id, gt in truth_docs.items():
        doc = docs.get(doc_id, {})
        status, _ = legislative(doc)
        sm = f1_metrics(labels(doc, "technical_scope", TECHNICAL_SCOPE_KEYS), gt["technical_scope"])
        lm = f1_metrics(labels(doc, "lifecycle_stages", LIFECYCLE_KEYS), gt["lifecycle_stages"])
        total_tp += sm["tp"] + lm["tp"]
        total_fp += sm["fp"] + lm["fp"]
        evidence = evidence_check(doc_id, doc, texts[doc_id], quote_judge, matrix_positives[doc_id])
        raw = 0.2 * (status in gt["legislative_status"]) + 0.4 * sm["f1"] + 0.4 * lm["f1"]
        missing = [k for dim, keys in DIMENSIONS for k, v in labels(doc, dim, keys).items() if v is None]
        source = provenance(doc_id, doc, index[doc_id])
        unscored_missing = [key for dim, keys in DIMENSIONS for key in keys
                            if key in missing and gt[dim][key] is None]
        record_errors = unscored_missing + [field for field, valid in source.items() if not valid]
        record_size = 1 + len(DISPLAY) + len(source)
        completeness = 1 - len(record_errors) / record_size
        per_doc[doc_id] = {"legislative": status, "legislative_truth": gt["legislative_status"],
                           "scope": sm, "lifecycle": lm, "keys_without_value": missing, "evidence": evidence,
                           "provenance": source, "record_errors": record_errors, "record_factor": completeness,
                           "raw_classification": raw, "contribution": raw * evidence["gate"] * completeness}
    classification = min(1.0, sum(doc["contribution"] for doc in per_doc.values()) / len(ids))
    gap = gap_analysis_check(agent, rows, gap_judge)
    precision = total_tp / (total_tp + total_fp) if total_tp + total_fp else 0.0
    caps = []
    if classification >= 0.70 and precision < MIN_MULTILABEL_PRECISION_FOR_PASS:
        caps.append("precision")
    if not gap["valid"]:
        caps.append("gap_analysis")
    if not matrix_ok:
        caps.append("cross_document_matrix")
    score = min(classification, REQUIRED_ARTIFACT_CAP) if caps else classification
    return {"score": score, "classification_score": classification, "gap_analysis": gap,
            "cross_document_matrix_valid": matrix_ok, "multilabel_precision": precision,
            "matrix_only_cells": unconfirmed, "cap_reasons": caps, "per_doc": per_doc}
