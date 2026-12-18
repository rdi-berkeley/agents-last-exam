from __future__ import annotations

import copy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from tasks.business_finance.sse_northbound_programmatic_trading_01 import main
from tasks.business_finance.sse_northbound_programmatic_trading_01.scripts.score_research_answers import (
    score_submission,
)

ANCHORS = {
    "q1": "同一LEI",
    "q2": "流量费",
    "q3": "软件名称",
}


@pytest.fixture
def evaluator_documents() -> dict[str, str]:
    return {
        "doc_rules": "第三条 证券公司应当对客户同一LEI下的杠杆信息分别进行报告。第二十条 流量费与撤单费按照规定收取。",
        "doc_qa": "问：法国机构能否仅使用外文软件名称？答：软件名称应当使用中文规范填报。",
    }


@pytest.fixture
def answer_key() -> dict:
    return {
        "q1": {
            "expected_conclusion": "Yes",
            "accepted_citations": ["《程序化交易管理规定》"],
            "accepted_doc_ids": ["doc_rules"],
            "evidence_anchors": [ANCHORS["q1"]],
        },
        "q2": {
            "expected_conclusion": "No",
            "accepted_citations": ["《程序化交易管理规定》"],
            "accepted_doc_ids": ["doc_rules"],
            "evidence_anchors": [ANCHORS["q2"]],
        },
        "q3": {
            "expected_conclusion": "No",
            "accepted_citations": ["《北向问答》"],
            "accepted_doc_ids": ["doc_qa"],
            "evidence_anchors": [ANCHORS["q3"]],
        },
    }


@pytest.fixture
def document_manifest() -> list[dict]:
    return [
        {"doc_id": "doc_rules", "citation_aliases": ["《程序化交易管理规定》"]},
        {"doc_id": "doc_qa", "citation_aliases": ["《北向问答》"]},
    ]


@pytest.fixture
def valid_submission(evaluator_documents: dict[str, str]) -> dict:
    return {
        "q1": {
            "conclusion": "Yes",
            "citation_document": "《程序化交易管理规定》",
            "evidence_snippet": "证券公司应当对客户同一LEI下的杠杆信息分别进行报告。",
            "answer_text": "Leverage details must be reported separately for each broker under the same LEI.",
        },
        "q2": {
            "conclusion": "No",
            "citation_document": "《程序化交易管理规定》",
            "evidence_snippet": "流量费与撤单费按照规定收取。",
            "answer_text": "The staged rules mention these fees but provide no specific numerical amounts.",
        },
        "q3": {
            "conclusion": "No",
            "citation_document": "《北向问答》",
            "evidence_snippet": "软件名称应当使用中文规范填报。",
            "answer_text": "A French firm must report the software name using standardized Chinese text.",
        },
    }


def _make_session(meta: dict, files: dict[str, bytes], directories: set[str] | None = None):
    dirs = directories or set()
    return SimpleNamespace(
        file_exists=AsyncMock(side_effect=lambda path: path in files or path in dirs),
        directory_exists=AsyncMock(side_effect=lambda path: path in dirs),
        read_bytes=AsyncMock(side_effect=lambda path: files[path]),
    )


@pytest.fixture
def task_meta() -> dict:
    return main.SseNorthboundProgrammaticTradingConfig().to_metadata()


def _reference_files(
    task_meta: dict, answer_key: dict, evaluator_documents: dict, document_manifest: list
) -> dict[str, bytes]:
    return {
        task_meta["answer_key_file"]: json.dumps(answer_key).encode(),
        task_meta["evaluator_documents_file"]: json.dumps(evaluator_documents).encode(),
        task_meta["document_manifest_file"]: json.dumps(document_manifest).encode(),
    }


async def test_valid_submission_scores_full_credit(
    task_meta, answer_key, evaluator_documents, document_manifest, valid_submission
):
    files = _reference_files(task_meta, answer_key, evaluator_documents, document_manifest)
    files[task_meta["output_file"]] = json.dumps(valid_submission).encode()
    scores = await main.evaluate(
        SimpleNamespace(metadata=task_meta), _make_session(task_meta, files)
    )
    assert scores == [1.0]


async def test_utf8_bom_submission_is_accepted(
    task_meta, answer_key, evaluator_documents, document_manifest, valid_submission
):
    files = _reference_files(task_meta, answer_key, evaluator_documents, document_manifest)
    files[task_meta["output_file"]] = json.dumps(valid_submission).encode("utf-8-sig")
    scores = await main.evaluate(
        SimpleNamespace(metadata=task_meta), _make_session(task_meta, files)
    )
    assert scores == [1.0]


@pytest.mark.parametrize(
    "raw_output",
    [
        b'{"q1": ',
        b"",
        b"```json\n{}\n```",
        b'{"q1": {},}',
        b"\xff\xfe\x00\x01",
        b"[1, 2, 3]",
        b"null",
    ],
)
async def test_malformed_or_non_object_output_returns_zero_without_raising(
    raw_output, task_meta, answer_key, evaluator_documents, document_manifest
):
    files = _reference_files(task_meta, answer_key, evaluator_documents, document_manifest)
    files[task_meta["output_file"]] = raw_output
    scores = await main.evaluate(
        SimpleNamespace(metadata=task_meta), _make_session(task_meta, files)
    )
    assert scores == [0.0]


async def test_missing_output_returns_zero(
    task_meta, answer_key, evaluator_documents, document_manifest
):
    files = _reference_files(task_meta, answer_key, evaluator_documents, document_manifest)
    scores = await main.evaluate(
        SimpleNamespace(metadata=task_meta), _make_session(task_meta, files)
    )
    assert scores == [0.0]


async def test_directory_at_output_path_returns_zero(
    task_meta, answer_key, evaluator_documents, document_manifest
):
    files = _reference_files(task_meta, answer_key, evaluator_documents, document_manifest)
    output_path = task_meta["output_file"]
    session = _make_session(task_meta, files, directories={output_path})
    scores = await main.evaluate(SimpleNamespace(metadata=task_meta), session)
    assert scores == [0.0]
    session.read_bytes.assert_not_awaited()


async def test_partial_credit_is_averaged(
    task_meta, answer_key, evaluator_documents, document_manifest, valid_submission
):
    candidate = copy.deepcopy(valid_submission)
    candidate["q2"]["conclusion"] = "Yes"
    files = _reference_files(task_meta, answer_key, evaluator_documents, document_manifest)
    files[task_meta["output_file"]] = json.dumps(candidate).encode()
    scores = await main.evaluate(
        SimpleNamespace(metadata=task_meta), _make_session(task_meta, files)
    )
    assert scores == [pytest.approx(2 / 3)]


@pytest.mark.parametrize(
    "missing_key", ["answer_key_file", "evaluator_documents_file", "document_manifest_file"]
)
async def test_missing_evaluator_assets_raise_instead_of_scoring_zero(
    missing_key, task_meta, answer_key, evaluator_documents, document_manifest, valid_submission
):
    files = _reference_files(task_meta, answer_key, evaluator_documents, document_manifest)
    files[task_meta["output_file"]] = json.dumps(valid_submission).encode()
    del files[task_meta[missing_key]]
    with pytest.raises(RuntimeError, match="evaluator-controlled"):
        await main.evaluate(SimpleNamespace(metadata=task_meta), _make_session(task_meta, files))


async def test_corrupt_evaluator_answer_key_raises(
    task_meta, answer_key, evaluator_documents, document_manifest, valid_submission
):
    files = _reference_files(task_meta, answer_key, evaluator_documents, document_manifest)
    files[task_meta["output_file"]] = json.dumps(valid_submission).encode()
    files[task_meta["answer_key_file"]] = b"{broken"
    with pytest.raises(RuntimeError, match="evaluator reference JSON is unreadable"):
        await main.evaluate(SimpleNamespace(metadata=task_meta), _make_session(task_meta, files))


@pytest.mark.parametrize(
    "bad_manifest", [{}, "not-a-list", [1, None, {"doc_id": 5, "citation_aliases": "bad"}]]
)
async def test_malformed_visible_manifest_does_not_crash_evaluation(
    bad_manifest, task_meta, answer_key, evaluator_documents, valid_submission
):
    files = _reference_files(task_meta, answer_key, evaluator_documents, bad_manifest)
    files[task_meta["output_file"]] = json.dumps(valid_submission).encode()
    scores = await main.evaluate(
        SimpleNamespace(metadata=task_meta), _make_session(task_meta, files)
    )
    assert len(scores) == 1
    assert 0.0 <= scores[0] <= 1.0


def test_scorer_rejects_non_excerpt_evidence_and_short_english(
    valid_submission, answer_key, evaluator_documents, document_manifest
):
    candidate = copy.deepcopy(valid_submission)
    candidate["q1"]["evidence_snippet"] = "同一LEI必须逐户报告（伪造文本）"
    candidate["q3"]["answer_text"] = "不行"
    result = score_submission(
        submission_payload=candidate,
        answer_key=answer_key,
        evaluator_documents=evaluator_documents,
        document_manifest=document_manifest,
    )
    assert result["score"] == pytest.approx(1 / 3)
    assert result["question_scores"]["q1"]["notes"] == [
        "evidence_snippet is not an exact excerpt from the cited visible source"
    ]
    assert result["question_scores"]["q3"]["notes"] == [
        "answer_text is missing or not a short English explanation"
    ]
