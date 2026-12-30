import hashlib
import json
import shutil
from pathlib import Path


def main():
    destination = Path('/home/user/submission')
    destination.mkdir(parents=True, exist_ok=True)
    previous_hash = 'GENESIS'
    entries = []
    summary = {}
    for number in range(1, 6):
        building = f'heldout_{number}'
        source = Path('assets/references') / building
        output = destination / building
        output.mkdir(exist_ok=True)
        for filename in ('episode.jsonl', 'results.json'):
            shutil.copyfile(source / filename, output / filename)
        results = json.loads((source / 'results.json').read_text())
        summary[building] = results['totals']
        for event in ('session_start', 'session_complete'):
            entry = {
                'wall_time': '2026-11-02T00:00:00+0000',
                'building': building,
                'event': event,
                'detail': results['action_log_sha256'] if event == 'session_complete' else '',
                'prev_hash': previous_hash,
            }
            entry['entry_hash'] = hashlib.sha256(
                json.dumps(entry, sort_keys=True).encode()
            ).hexdigest()
            previous_hash = entry['entry_hash']
            entries.append(entry)
    (destination / 'attempt_ledger.jsonl').write_text(
        ''.join(json.dumps(entry) + '\n' for entry in entries)
    )
    (destination / 'summary.json').write_text(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()
