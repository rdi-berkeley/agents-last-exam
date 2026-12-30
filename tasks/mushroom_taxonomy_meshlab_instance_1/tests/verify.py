from pathlib import Path

from ale_verify import Verification
from scoring import evaluate, load_reference, record_results


def main():
    reference = load_reference(Path(__file__).parent / "assets/labels.json")
    result = evaluate(Path("/home/user/output/predictions.csv"), reference)
    record_results(Verification(), result)


if __name__ == "__main__":
    main()
