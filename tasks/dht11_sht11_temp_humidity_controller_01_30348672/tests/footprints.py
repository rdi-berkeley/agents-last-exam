import hashlib
import json
import math
from pathlib import Path
import sqlite3

from native import MIL


LIBRARY_PATH = Path('/opt/apps/lceda-pro/resources/app/assets/db/lceda-std.elib')


def library_pads(text):
    records = [json.loads(line) for line in text.splitlines() if line.strip()]
    if not records or records[0][:2] != ['DOCTYPE', 'FOOTPRINT']:
        raise ValueError('Built-in package record is not a footprint')
    pads = []
    for record in records:
        if not record or record[0] != 'PAD':
            continue
        pin = record[5]
        position = [float(record[6]) * MIL, float(record[7]) * MIL]
        if pin is None or not all(math.isfinite(value) for value in position):
            raise ValueError('Invalid pad in built-in package record')
        pads.append({'pin': str(pin), 'position_mm': position})
    if not pads:
        raise ValueError('Built-in package record has no pads')
    return pads


def load_package_library(reference, path=LIBRARY_PATH):
    packages = sorted({part['footprint_name'] for part in reference['components'].values()})
    connection = sqlite3.connect(f'{Path(path).resolve().as_uri()}?mode=ro', uri=True)
    try:
        library = {}
        for package in packages:
            rows = connection.execute(
                'SELECT uuid,dataStr FROM components WHERE docType=4 '
                'AND (title=? COLLATE NOCASE OR display_title=? COLLATE NOCASE) ORDER BY uuid',
                (package, package)).fetchall()
            library[package] = [
                {'uuid': identifier, 'sha256': hashlib.sha256(text.encode('utf-8')).hexdigest(),
                 'pads': library_pads(text)} for identifier, text in rows]
        return library
    finally:
        connection.close()


def package_basis(library):
    return {package: {'source': 'built-in library or protected reference' if records else 'reference (no library record)',
                      'records': [{key: record[key] for key in ('uuid', 'sha256')} for record in records]}
            for package, records in library.items()}
