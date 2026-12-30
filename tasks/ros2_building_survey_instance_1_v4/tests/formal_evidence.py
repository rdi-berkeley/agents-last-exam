import base64
import gzip
import hashlib
import json
from pathlib import Path
import stat
import tempfile


PREFIX = 'FORMAL_EVIDENCE_V1 '
BLOCK_BYTES = 48 * 1024
MAX_RAW_BYTES = 1024 * 1024 * 1024
MAX_COMPRESSED_BYTES = 128 * 1024 * 1024
FILES = (
    'case-report.json',
    'parsed/agent-inventory.json',
    'native-episode/episode.json',
    'native-episode/pause.log',
    'native-episode/private/transport-summary.json',
    'native-episode/private/scenario/wifi_observations.jsonl',
    'native-episode/private/events.jsonl',
    *(f'native-episode/agent/{name}' for name in (
        'manifest.json', 'occupancy.yaml', 'occupancy.pgm', 'occupancy.png',
        'geometry.pcd', 'rssi.csv', 'observations.csv', 'mission.json', 'trajectory.csv',
    )),
)


def _file_status(root, relative):
    path = root
    components = Path(relative).parts
    for index, component in enumerate(components):
        path = path / component
        try:
            metadata = path.lstat()
        except FileNotFoundError:
            return None, 'absent'
        expected = stat.S_ISREG if index == len(components) - 1 else stat.S_ISDIR
        if not expected(metadata.st_mode):
            return None, 'not_regular'
    return metadata, None


def _selected_files(stage):
    selected = list(FILES)
    relative = 'native-episode/agent/manifest.json'
    metadata, _ = _file_status(stage, relative)
    if metadata is None or metadata.st_size > 65536:
        return selected
    try:
        manifest = json.loads((stage / relative).read_bytes())
    except (ValueError, UnicodeDecodeError, RecursionError):
        return selected
    diagnostics = manifest.get('localization_diagnostics') if isinstance(manifest, dict) else None
    if isinstance(diagnostics, dict):
        for key in ('raw_radio_file', 'unlocalized_radio_file', 'association_file'):
            name = diagnostics.get(key)
            if (isinstance(name, str) and name not in ('', '.', '..')
                    and '/' not in name and '\\' not in name and '\x00' not in name
                    and not any(0xD800 <= ord(character) <= 0xDFFF for character in name)
                    and len(name.encode('utf-8', errors='surrogatepass')) <= 255):
                relative = 'native-episode/agent/' + name
                if relative not in selected:
                    selected.append(relative)
    return selected


def retain_formal_evidence(stage, stream, episode_id, *,
                           raw_budget=MAX_RAW_BYTES, compressed_budget=MAX_COMPRESSED_BYTES):
    stage = Path(stage)
    scratch = stage / 'evidence-scratch'
    scratch.mkdir(exist_ok=True, mode=0o700)
    index = []
    raw_remaining, compressed_remaining = raw_budget, compressed_budget

    def emit(record):
        stream.write(PREFIX + json.dumps(record, sort_keys=True, allow_nan=False) + '\n')

    emit({'kind': 'begin', 'episode_id': episode_id, 'encoding': 'gzip+base64',
          'raw_budget': raw_budget, 'compressed_budget': compressed_budget})
    for relative in _selected_files(stage):
        metadata, status = _file_status(stage, relative)
        entry = {'path': relative, 'status': status}
        if metadata is None:
            index.append(entry)
            continue
        entry['bytes'] = metadata.st_size
        if metadata.st_size > raw_remaining:
            entry['status'] = 'not_retained_raw_budget'
            index.append(entry)
            continue
        raw_remaining -= metadata.st_size
        digest = hashlib.sha256()
        with tempfile.TemporaryFile(dir=scratch) as compressed:
            with gzip.GzipFile(fileobj=compressed, mode='wb', compresslevel=1, mtime=0) as encoder:
                with (stage / relative).open('rb') as source:
                    while block := source.read(BLOCK_BYTES):
                        digest.update(block)
                        if compressed.tell() <= compressed_remaining:
                            encoder.write(block)
            entry['sha256'] = digest.hexdigest()
            compressed_size = compressed.tell()
            if compressed_size > compressed_remaining:
                entry['status'] = 'hash_only_compressed_budget'
                index.append(entry)
                continue
            compressed_remaining -= compressed_size
            entry.update(status='retained', compressed_bytes=compressed_size,
                         chunks=(compressed_size + BLOCK_BYTES - 1) // BLOCK_BYTES)
            emit({'kind': 'file', **entry})
            compressed.seek(0)
            sequence = 0
            while block := compressed.read(BLOCK_BYTES):
                emit({'kind': 'chunk', 'path': relative, 'sequence': sequence,
                      'data': base64.b64encode(block).decode('ascii')})
                sequence += 1
        index.append(entry)
    canonical = json.dumps(index, sort_keys=True, allow_nan=False).encode()
    summary = {'kind': 'end', 'episode_id': episode_id, 'files': index,
               'index_sha256': hashlib.sha256(canonical).hexdigest(),
               'raw_bytes': raw_budget - raw_remaining,
               'compressed_bytes': compressed_budget - compressed_remaining,
               'complete_for_present_files': all(entry['status'] in ('retained', 'absent') for entry in index)}
    emit(summary)
    stream.flush()
    return summary
