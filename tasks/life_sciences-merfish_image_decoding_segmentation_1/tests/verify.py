"""Score the four MERFISH deliverables with score_merfish.py (v1.1's scorer with this rebuild's
changes, listed in its docstring) against this verifier's own reference data in assets/.

A missing deliverable scores 0, as in v1.1. A deliverable that cannot be parsed fails its hard
gate or component with the reason (score_merfish.py never raises on agent files). An unusable
reference is a verifier error: it raises and no reward is written.
"""

import json
from pathlib import Path

import numpy as np
import pandas as pd
from orbit_verify import write
from score_merfish import read_segmentation, real_gene_list, score

OUTPUT = Path("/media/user/data/agenthle/life_sciences/merfish_image_decoding_segmentation_1/base/output")
FILES = ["decoded_transcripts.csv", "segmentation.tiff", "cell_by_gene.csv", "quality_metrics.json"]

codebook = json.loads(Path("assets/codebook.json").read_text(encoding="utf-8"))
real_genes = real_gene_list(codebook)
blank_genes = [entry['target'] for entry in codebook['mappings'] if entry['target'].startswith('Blank-')]
reference = pd.read_csv("assets/benchmark_results.csv")
reference_mask = read_segmentation(Path("assets/reference_nuclei_mask.tiff").read_bytes())
if (len(real_genes) != 130 or len(blank_genes) != 10 or len(reference) != 43738
        or int(reference_mask.max()) != 28
        or not np.isfinite(reference[['area', 'total_magnitude']]).all().all()
        or not (reference['area'] > 0).all()):
    raise RuntimeError("unusable reference data in assets/")

missing = [name for name in FILES if not (OUTPUT / name).is_file()]
if missing:
    write({"reward": 0.0, "error": f"missing output files: {missing}"})
else:
    payload = {name: (OUTPUT / name).read_bytes() for name in FILES}
    result = score(
        decoded_csv_bytes=payload["decoded_transcripts.csv"],
        segmentation_tiff_bytes=payload["segmentation.tiff"],
        cell_by_gene_csv_bytes=payload["cell_by_gene.csv"],
        quality_metrics_json_bytes=payload["quality_metrics.json"],
        reference=reference,
        real_genes=real_genes,
        blank_genes=blank_genes,
        reference_mask=reference_mask,
    )
    if result.hard_failed:
        write({"reward": 0.0, "error": f"hard gate: {result.hard_fail_reason}"})
    else:
        write({"reward": result.score, "report": result.report()})
