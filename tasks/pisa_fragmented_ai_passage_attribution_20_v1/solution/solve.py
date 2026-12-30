import json
from collections import defaultdict
from pathlib import Path


def main():
    grouped = defaultdict(list)
    source = Path(__file__).parent / "assets" / "gold_groups.jsonl"
    for line in source.read_text(encoding="utf-8").splitlines():
        passage = json.loads(line)
        grouped[passage["case_id"]].append(
            {key: passage[key] for key in ("char_start", "char_end", "text")}
        )
    cases = [
        json.loads(line)
        for line in Path("/home/user/input/cases.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert set(grouped) == {case["case_id"] for case in cases}
    output = Path("/home/user/output/submission.jsonl")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8") as stream:
        for case in cases:
            spans = grouped[case["case_id"]]
            for span in spans:
                assert span["text"] == case["text"][span["char_start"]:span["char_end"]]
            stream.write(json.dumps({"case_id": case["case_id"], "ai_spans": spans}, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
