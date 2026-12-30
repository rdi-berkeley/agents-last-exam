import importlib.metadata
import json
import shutil
import sys
from pathlib import Path

from generate import PARAMETERS, check_files, identity, output_files


def validate_record(record, manifest, workspace, stage, environment):
    if record.get('mode') != 'full_generation' or record.get('returncode') != 0:
        raise ValueError('Cache was not produced by a successful full generation')
    if record['parameters'] != PARAMETERS:
        raise ValueError('Generation parameters differ from the full reproducer')
    if not 0 < record['elapsed_seconds'] <= 14400:
        raise ValueError('Generation exceeded the solver time budget')
    before = record['resources_before']
    if before['/sys/fs/cgroup/memory.max'].strip() != '2147483648':
        raise ValueError('Generation did not have the declared memory limit')
    quota, period = map(int, before['/sys/fs/cgroup/cpu.max'].split())
    if quota != 4 * period or period <= 0:
        raise ValueError('Generation did not have the declared CPU quota')
    if record['manifest'] != identity(stage / 'provenance.json'):
        raise ValueError('Source provenance manifest changed')
    public = check_files(workspace, manifest['public_inputs'])
    solution = check_files(stage / 'assets/solution', manifest['solution'])
    if public != record['public_inputs'] or public != record['public_inputs_after']:
        raise ValueError('Public inputs differ from the generated capsule')
    if solution != record['solution']:
        raise ValueError('Supplied solution differs from the generated capsule')
    if identity(stage / 'generate.py') != record['driver']['generate.py']:
        raise ValueError('Full reproducer changed since generation')
    if environment['executable'] != record['environment']['executable']:
        raise ValueError('Python executable differs from generation')
    if environment['packages'] != record['environment']['packages']:
        raise ValueError('Dependency versions differ from generation')


def replay(workspace, stage):
    capsule = stage / 'assets/generated'
    publication = json.loads((stage / 'cache-manifest.json').read_text())
    if identity(capsule / 'generation.json') != publication['generation_record']:
        raise ValueError('Generated capsule record changed')
    record = json.loads((capsule / 'generation.json').read_text())
    manifest = json.loads((stage / 'provenance.json').read_text())
    environment = {
        'executable': identity(Path(sys.executable).resolve()),
        'packages': {name: importlib.metadata.version(name) for name in record['environment']['packages']},
    }
    validate_record(record, manifest, workspace, stage, environment)
    files = output_files(capsule / 'results')
    if files != record['outputs']:
        raise ValueError('Generated capsule output hashes or file set changed')
    destination = workspace / 'results'
    if destination.is_symlink() or (destination.exists() and any(destination.iterdir())):
        raise ValueError('Replay requires an empty results directory')
    shutil.copytree(capsule / 'results', destination, dirs_exist_ok=True)
    if output_files(destination) != record['outputs']:
        raise ValueError('Replayed output differs from its generation record')
    print('ORACLE_VERIFIED_REPLAY ' + json.dumps({
        'generation_record': publication['generation_record'],
        'generation_episode': publication['generation_episode'],
        'original_elapsed_seconds': record['elapsed_seconds'],
        'output_files': len(files), 'output_bytes': sum(entry['bytes'] for entry in files.values()),
        'mode': 'replay_of_independently_generated_results',
    }, sort_keys=True), flush=True)


def main():
    replay(Path('/home/user'), Path(__file__).resolve().parent)


if __name__ == '__main__':
    main()
