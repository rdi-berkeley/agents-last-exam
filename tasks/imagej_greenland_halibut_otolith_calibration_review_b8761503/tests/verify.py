import json
from pathlib import Path
import time

from ale_verify import CheckResult, Verification
from scoring import evaluate


def main():
    started = time.monotonic()
    result = evaluate(Path('/home/user/output'), Path('assets/reference.json'),
                      Path('/home/user/otolith_inputs/tools/ij.jar'), Path('NativePoints.java').resolve())
    Path('inspection.json').write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    verification = Verification()
    for name, weight in [('landmark_f1', 70), ('age_agreement', 20), ('native_rois', 10)]:
        verification.check(name, CheckResult(
            score=result['rewards'][name],
            diagnostic='Native ImageJ decoding and the unchanged four-reader reference; see inspection.json.',
            raw_value=result), weight=weight)
    verification.stat('inspection_seconds', time.monotonic() - started)
    verification.stat('true_positive', result['tp'])
    verification.stat('false_positive', result['fp'])
    verification.stat('false_negative', result['fn'])
    verification.aggregate('overall')
    verification.write()


if __name__ == '__main__':
    main()
