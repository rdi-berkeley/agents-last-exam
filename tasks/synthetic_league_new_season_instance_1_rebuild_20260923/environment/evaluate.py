import argparse
import json
from pathlib import Path

from rules import assess, load_season


def main():
    parser = argparse.ArgumentParser(description="Check a league timetable.")
    parser.add_argument("candidate", type=Path)
    arguments = parser.parse_args()
    season = load_season(Path(__file__).with_name("season.xml"))
    print(json.dumps(assess(arguments.candidate, season), indent=2))


if __name__ == "__main__":
    main()
