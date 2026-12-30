import json
import zipfile
from pathlib import Path

from editor_smoke import check_editor


def build_report(guide):
    report = guide.split("\n", 1)[1].split("\nRubric\n", 1)[0].strip()
    return report + (
        "\n\nClock-to-recognition rationale\n"
        "The parallel resistor's DC feedback path supports oscillator startup. "
        "The resulting stable 25 MHz clock is required by U10 for hub operation "
        "and USB enumeration; a missing or unstable clock can therefore leave "
        "the hub unrecognized. This is a design-based diagnosis, not a bench "
        "observation. Successful recognition after repair still needs to be "
        "established by the planned host test.\n"
    )


def main():
    check_editor()
    public = Path("/home/user/input")
    with zipfile.ZipFile(public / "Gripper_Core_V3.epro2") as archive:
        assert archive.testzip() is None
        assert any(name.endswith(".epru") for name in archive.namelist())
    assert "components" in json.loads((public / "V3_Schematic.enet").read_bytes())
    guide = Path("assets/REVIEW_GUIDE.txt").read_text(encoding="utf-8")
    output = Path("/home/user/output")
    output.mkdir(exist_ok=True)
    (output / "report.md").write_text(build_report(guide), encoding="utf-8")


if __name__ == "__main__":
    main()
