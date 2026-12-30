import json
from pathlib import Path

from ale_verify import CheckResult, Verification
from workbook import evaluate


def verify_workbook(path, reference):
    result = evaluate(path, reference)
    verification = Verification()
    verification.check('complete_workbook', CheckResult(
        float(result['passed']),
        'All required structure and 34 data fields must pass.',
        result,
    ))
    clip_names = []
    for clip in result['clips']:
        name = f"clip_{clip['clip_id']:02d}"
        clip_names.append(name)
        verification.check(name, CheckResult(
            float(clip['credited']),
            'Correct featured trick for this clip, with valid workbook structure.',
            clip,
        ))
    verification.stat('field_accuracy_percent', result['field_accuracy_percent'])
    verification.stat('structure_valid', float(result['structure_valid']))
    verification.aggregate('overall', inputs=clip_names)
    verification.write()
    return result


def main():
    reference = json.loads(Path('assets/reference.json').read_text(encoding='utf-8'))
    verify_workbook(Path('/home/user/output/trick_log.xlsx'), reference)


if __name__ == '__main__':
    main()
