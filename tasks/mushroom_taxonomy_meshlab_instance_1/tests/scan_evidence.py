import hashlib
import json
from pathlib import Path


class ScanEvidence:
    def __init__(self, directory, identifiers):
        self.directory = Path(directory)
        self.manifest = json.loads((self.directory / "manifest.json").read_text(encoding="utf-8"))
        if set(self.manifest["specimens"]) != set(identifiers):
            raise ValueError("Scan evidence inventory differs from the public specimen inventory")
        if self.manifest["archive_sha256"] != "830fddfcda6bb346de5cd7e3acd98c8ba4a18f59cd72c9fa9e3e6af62e194d64":
            raise ValueError("Scan evidence is not bound to the staged public input archive")
        self.diagnostics = json.loads((self.directory.parent / "diagnostics.json").read_text(encoding="utf-8"))

    def evidence(self, case):
        identifier = case["specimen_id"]
        metadata = self.manifest["specimens"][identifier]
        path = self.directory / f"{identifier}.jpg"
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 2_000_000:
            raise ValueError("Scan evidence must be a bounded regular image")
        if hashlib.sha256(path.read_bytes()).hexdigest() != metadata["plate_sha256"]:
            raise ValueError("Scan evidence image checksum differs from its manifest")
        names = [name for name in [*case["reference"]["species"], *case.get("candidate_names", [case["candidate"]])] if name.strip()]
        notes = [entry for entry in self.diagnostics if any(name.casefold().split()[0] in entry["genera"] for name in names)]
        return str(path.resolve()), {
            "specimen_id": identifier,
            "habitat": metadata["habitat"],
            "country": "China",
            "image": path.name,
            "views_left_to_right_top_then_bottom": self.manifest["views"],
            "source_sha256": metadata["source_sha256"],
            "plate_sha256": metadata["plate_sha256"],
            "limits": "Uncalibrated surface scan. No microscopy, spore print, chemistry, DNA, smell, taste, internal section, collection date, altitude or precise locality. Gray background and scan holes are not anatomy. Texture includes acquisition lighting; subtle hues are not calibrated.",
            "diagnostic_literature": notes,
        }
