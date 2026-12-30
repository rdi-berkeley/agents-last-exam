from dataclasses import replace
from pathlib import Path

from ale_verify import Verification

from provenance import audit_provenance
from scoring import load_reference, score_answer


def verify_submission(answer_path, reference_path, image_path=Path("/home/user/input/OSINT_map.png")):
    reference = load_reference(reference_path)
    evidence, derivation = audit_provenance(reference_path, image_path)
    verification = Verification()
    for name, result in score_answer(answer_path, reference).items():
        verification.check(name, replace(result, evidence=evidence))
    verification.stat("reference_point_pixel_x", derivation["point_source_pixel"][0])
    verification.stat("reference_point_pixel_y", derivation["point_source_pixel"][1])
    verification.stat("reference_check_rms_pixels", derivation["check_rms_export_pixels"])
    verification.aggregate("overall")
    verification.write()


if __name__ == "__main__":
    verify_submission(
        Path("/tmp/approx_coordinates.json"),
        Path(__file__).parent / "assets" / "approx_coordinates.json",
    )
