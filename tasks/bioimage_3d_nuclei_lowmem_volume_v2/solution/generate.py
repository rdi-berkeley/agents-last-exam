import hashlib
import importlib.metadata
import json
import os
import platform
import resource
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path


PARAMETERS = {
    'TILE': '224', 'HALO': '48', 'XYD': '2', 'ZUP': '2.0',
    'SMOOTH': '1.0', 'DIAM': '12', 'CELLPROB_TH': '0.0', 'FLOW_TH': '0.4',
    'MIN_VOL': '400', 'BSIZE': '224', 'BATCH': '2', 'THREADS': '4',
    'DEVICE': 'cpu', 'COLUMNS_LIMIT': '0', 'SIG_LEVEL': '0.15', 'SIG_PIX': '50',
    'Z_PAD': '3', 'OMP_NUM_THREADS': '4', 'OPENBLAS_NUM_THREADS': '1',
    'MKL_NUM_THREADS': '4', 'NUMBA_NUM_THREADS': '4',
    'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONUNBUFFERED': '1',
}
PACKAGES = (
    'torch', 'cellpose', 'numpy', 'scipy', 'scikit-image', 'zarr', 'tifffile',
    'imagecodecs', 'pandas', 'dask', 'numba', 'opencv-python-headless',
)
RESOURCE_FILES = (
    '/proc/self/cgroup', '/proc/self/mountinfo',
    '/sys/fs/cgroup/cpu.max', '/sys/fs/cgroup/cpu.stat',
    '/sys/fs/cgroup/cpuset.cpus.effective', '/sys/fs/cgroup/pids.max',
    '/sys/fs/cgroup/pids.peak', '/sys/fs/cgroup/memory.max',
    '/sys/fs/cgroup/memory.current', '/sys/fs/cgroup/memory.peak',
    '/sys/fs/cgroup/memory.events',
    '/sys/fs/cgroup/memory/memory.limit_in_bytes',
    '/sys/fs/cgroup/memory/memory.max_usage_in_bytes',
    '/sys/fs/cgroup/cpu/cpu.cfs_quota_us',
    '/sys/fs/cgroup/cpu/cpu.cfs_period_us',
)


def identity(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'Not a regular file: {path}')
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return {'bytes': path.stat().st_size, 'sha256': digest.hexdigest()}


def check_files(root, expected):
    observed = {}
    for name, entry in sorted(expected.items()):
        path = Path(name)
        if path.is_absolute() or '..' in path.parts:
            raise ValueError(f'Unsafe manifest path: {name}')
        actual = identity(root / path)
        if any(actual[field] != entry[field] for field in ('bytes', 'sha256')):
            raise ValueError(f'Canonical identity mismatch: {name}')
        observed[name] = actual
    return observed


def output_files(root):
    observed = {}
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            raise ValueError(f'Symbolic link in generated results: {path}')
        if not path.is_dir():
            observed[str(path.relative_to(root))] = identity(path)
    if not observed:
        raise ValueError('No generated outputs')
    return observed


def resource_snapshot():
    values = {}
    for name in RESOURCE_FILES:
        try:
            values[name] = Path(name).read_text()
        except OSError as error:
            values[name] = {'unavailable': str(error)}
    values['affinity_cpus'] = sorted(os.sched_getaffinity(0))
    values['rlimit_as'] = resource.getrlimit(resource.RLIMIT_AS)
    values['rlimit_nproc'] = resource.getrlimit(resource.RLIMIT_NPROC)
    return values


def sample_memory(stop, observations):
    path = Path('/sys/fs/cgroup/memory.current')
    while not stop.is_set():
        try:
            observed = int(path.read_text().strip())
            observations['samples'] += 1
            observations['max_memory_current_bytes'] = max(
                observations['max_memory_current_bytes'], observed)
        except (OSError, ValueError) as error:
            observations['unavailable'] = str(error)
            return
        stop.wait(2)


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def generate(workspace, stage):
    manifest_path = stage / 'provenance.json'
    manifest = json.loads(manifest_path.read_text())
    public = check_files(workspace, manifest['public_inputs'])
    solution = check_files(stage / 'assets/solution', manifest['solution'])
    results = workspace / 'results'
    if results.is_symlink() or (results.exists() and any(results.iterdir())):
        raise ValueError('Full generation requires an empty results directory')
    if (workspace / 'volume.zarr').exists():
        raise ValueError('Full generation requires a clean input workspace')
    results.mkdir(exist_ok=True)
    evidence = workspace / '.oracle-generation'
    evidence.mkdir(exist_ok=False)
    command = ['bash', str(stage / 'assets/solution/run_reference.sh')]
    record = {
        'schema_version': 1, 'started_utc': timestamp(), 'mode': 'full_generation',
        'command': command, 'cwd': str(workspace), 'parameters': PARAMETERS,
        'manifest': identity(manifest_path), 'public_inputs': public, 'solution': solution,
        'driver': {name: identity(stage / name) for name in ('generate.py', 'run.sh')},
        'environment': {'python': sys.version, 'executable': identity(Path(sys.executable).resolve()),
                        'executable_path': str(Path(sys.executable).resolve()),
                        'platform': platform.platform(), 'os_release': Path('/etc/os-release').read_text(),
                        'packages': {name: importlib.metadata.version(name) for name in PACKAGES}},
        'declared_limits': {'cpus': 4, 'memory_bytes': 2147483648, 'wall_seconds': 14400},
        'resources_before': resource_snapshot(),
        'memory_sampling': {'interval_seconds': 2, 'samples': 0, 'max_memory_current_bytes': 0},
        'reference_access': 'This driver hashes only public inputs and supplied solution code. The executed algorithm does not read expert labels, annotations, scoring code or reference outputs.',
    }
    print('ORACLE_GENERATION_BEGIN ' + json.dumps(record, sort_keys=True), flush=True)
    (evidence / 'started.json').write_text(json.dumps(record, indent=2) + '\n')
    environment = os.environ.copy()
    environment.update(PARAMETERS)
    stop = threading.Event()
    monitor = threading.Thread(target=sample_memory, args=(stop, record['memory_sampling']), daemon=True)
    start = time.monotonic()
    monitor.start()
    try:
        process = subprocess.run(command, cwd=workspace, env=environment, check=False)
        record['returncode'] = process.returncode
    finally:
        stop.set()
        monitor.join()
        record['elapsed_seconds'] = time.monotonic() - start
        record['finished_utc'] = timestamp()
        usage = resource.getrusage(resource.RUSAGE_CHILDREN)
        record['children_usage'] = {'user_cpu_seconds': usage.ru_utime,
                                    'system_cpu_seconds': usage.ru_stime,
                                    'maximum_process_rss_kib': usage.ru_maxrss}
        record['resources_after'] = resource_snapshot()
        record['public_inputs_after'] = check_files(workspace, manifest['public_inputs'])
        record['outputs'] = output_files(results) if any(results.iterdir()) else {}
        (evidence / 'generation.json').write_text(json.dumps(record, indent=2) + '\n')
        print('ORACLE_GENERATION_END ' + json.dumps(record, sort_keys=True), flush=True)
    if record['returncode'] != 0:
        raise RuntimeError(f"Full solution failed with exit {record['returncode']}")
    if not record['outputs']:
        raise RuntimeError('Full solution produced no outputs')
    if record['elapsed_seconds'] > record['declared_limits']['wall_seconds']:
        raise RuntimeError('Full solution exceeded the declared time limit')
    return record


def main():
    generate(Path('/home/user'), Path(__file__).resolve().parent)


if __name__ == '__main__':
    main()
