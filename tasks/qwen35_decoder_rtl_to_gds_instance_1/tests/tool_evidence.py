import json
import re
from pathlib import Path


ENVIRONMENT_ERROR = re.compile(
    r'Traceback \(most recent call last\)|ModuleNotFoundError:|ImportError:|'
    r'command not found|error while loading shared libraries|cannot open shared object|'
    r'Permission denied|No space left on device|Input/output error|'
    r'(?i:internal (?:compiler )?error|segmentation fault|out of memory)|'
    r'Assertion .+ failed|fatal error: .+: No such file or directory|'
    r'^make(?:\[\d+\])?: \*\*\* .* Error (?:12[67]|13[479]|24[789]|25[0-5])\s*$'
)
SOURCE_LOCATION = re.compile(r'([^\s:]+\.(?:v|sv|vh|svh)):\d+(?::\d+)?')
DESIGN_ERROR = re.compile(
    r'^%Error: Specified --top-module .+ was not found in design\.?$|'
    r'^ERROR: Module .+ (?:not found!|referenced in module .+ is not part of the design\.)$|'
    r'^ERROR: (?:Multiple edge sensitive events|Failed to detect width|'
    r'Can.t resolve function name|Unable to bind wire/reg/memory|Latch inferred)'
)
PHYSICAL_ERROR = re.compile(
    r'^\[ERROR GRT-0116\] Global routing finished with congestion\.$|'
    r'^\[ERROR (?:GPL|DPL|MPL|GRT|DRT|PPL)-\d+\].*'
    r'(?:utilization.*(?:exceeds|too (?:large|high))|'
    r'(?:not enough|insufficient).*(?:space|sites)|'
    r'(?:placement|routing).*(?:failed|infeasible)|'
    r'(?:no|cannot find).*legal.*(?:position|placement)|design contains.*unplaced)', re.I,
)


def candidate_failure(log, cwd, stage):
    candidate = None
    source_root = (cwd / 'rtl').resolve()
    with log.open(errors='replace') as stream:
        for line in stream:
            line = line.strip()
            if ENVIRONMENT_ERROR.search(line):
                raise RuntimeError(f'Evaluator dependency/tool failure: {line[:2000]}; see {log}')
            if stage in ('rtl', 'flow'):
                location = SOURCE_LOCATION.search(line)
                located_error = False
                if location and ('%Error' in line or 'ERROR:' in line):
                    source = Path(location[1])
                    if not source.is_absolute():
                        source = cwd / source
                    located_error = source.resolve().is_relative_to(source_root)
                if located_error or DESIGN_ERROR.search(line):
                    candidate = line[:2000]
            if stage == 'flow' and PHYSICAL_ERROR.search(line):
                candidate = line[:2000]
    if candidate is None:
        raise RuntimeError(f'Unclassified evaluator tool failure ({stage or "trusted tool"}); see {log}')
    return candidate


def require_files(paths, stage):
    for path in paths:
        try:
            if not path.is_file() or path.stat().st_size == 0:
                raise RuntimeError(f'{stage} succeeded without required nonempty evidence: {path}')
        except OSError as error:
            raise RuntimeError(f'Cannot inspect {stage} evidence {path}: {error}') from error


def read_json_object(path):
    require_files([path], 'Trusted tool')
    try:
        value = json.loads(path.read_text())
    except (OSError, UnicodeError, ValueError) as error:
        raise RuntimeError(f'Cannot read trusted JSON evidence {path}: {error}') from error
    if not isinstance(value, dict):
        raise RuntimeError(f'Trusted JSON evidence must be an object: {path}')
    return value
