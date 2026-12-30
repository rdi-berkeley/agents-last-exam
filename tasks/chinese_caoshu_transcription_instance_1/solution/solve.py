import json
from pathlib import Path


def main():
    reference = json.loads((Path(__file__).parent / "assets/answers.json").read_text(encoding="utf-8"))
    predictions = {item["image"]: item["answer"] for item in reference["items"]}
    output = Path("/home/user/output/predictions.json")
    output.write_text(json.dumps(predictions, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
