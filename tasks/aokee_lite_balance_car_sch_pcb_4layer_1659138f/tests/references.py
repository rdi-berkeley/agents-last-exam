import hashlib
import json
from pathlib import Path


PUBLIC_INPUTS = ('requirement.md', 'pin_def.txt', 'Netlist_Schematic1.tel', 'BOM_Board1_Schematic1.xlsx')
REQUIRED_REFERENCES = (
    'SCH_Schematic1.pdf', 'Gerber_PCB1.zip', 'aokee_lite_balance_car_sch_pcb_4layer.eprj2',
    'Config_DRC_Custom_PCB.json', 'schDrcLog.txt', 'pcb_drc_log.txt',
    'aokee_lite_balance_car_sch_pcb_4layer DRC.png', 'aokee_lite_balance_car_sch_pcb_4layer ERC.png',
)


def digest_file(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def validate_references(directory):
    directory = Path(directory)
    hashes = json.loads((directory / 'source-hashes.json').read_text(encoding='utf-8'))
    for name in (*REQUIRED_REFERENCES, *PUBLIC_INPUTS):
        digest = hashes[name]
        if not isinstance(digest, str) or len(digest) != 64 or any(character not in '0123456789abcdef' for character in digest):
            raise ValueError(f'Invalid evaluator digest for {name}')
    for name in REQUIRED_REFERENCES:
        try:
            actual = digest_file(directory / name)
        except OSError as error:
            raise RuntimeError(f'Required protected reference unavailable: {name}') from error
        if actual != hashes[name]:
            raise RuntimeError(f'Protected reference integrity failure: {name}')
    return hashes


def inputs_unchanged(directory, hashes):
    unchanged = True
    for name in PUBLIC_INPUTS:
        try:
            actual = digest_file(Path(directory) / name)
        except FileNotFoundError:
            unchanged = False
            continue
        unchanged = unchanged and actual == hashes[name]
    return unchanged
