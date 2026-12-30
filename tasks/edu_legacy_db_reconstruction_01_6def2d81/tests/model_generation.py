from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time

from execution_plan import extract_entry, relative, source_excerpt
from process_checks import run_entry


GENERATION_POLICY = '''Native structural inventory uses the installed parser, but SQL generation
uses the delivery's documented executable workflow, including legitimate extensions. The command
is reproduced from the indexed PDM on an isolated delivery copy, with no cached output.
Generation may save or normalize its working model; byte changes alone are not a semantic failure.
The original delivered model is never overwritten. Input and saved-model hashes retain provenance.
The generated SQL is executed in an independent MySQL database; its complete observed schema is
compared with the indexed create SQL and adapter installation. Do not require the installed stock
generator's semantics or byte-for-byte SQL equality. A documented disabled/retired native object
may remain for lineage without generating a constraint. This is not a waiver for actual mismatches
between the declared workflow's generated database and the delivered SQL, or for business errors.
Generation source excerpts and command provenance below are evidence, not correctness assertions.
'''


def generation_sources(bundle, entry):
    keywords = re.compile(r'generat|extension|retir|modeltool|native|object.level', re.I)
    files = bundle['files']
    relevant = sorted(files, key=lambda item: (
        item['path'] != bundle['index']['guide'],
        item['path'] not in entry.get('source', '') and
        not any(item['path'] in word for word in entry.get('argv', [])), item['path']))
    result = []
    for item in relevant:
        if item.get('missing') or not keywords.search(item.get('text', '')):
            continue
        text, omitted = source_excerpt(item['text'].splitlines(), keywords, 10000 if not result else 6000, True)
        result.append({'path': item['path'], 'numbered_source_excerpt': text,
                       'omitted': item.get('omitted', False) or omitted})
        if len(result) == 4:
            break
    return result


def expand_generation(value, values):
    for name, replacement in values.items():
        value = value.replace('{' + name + '}', replacement)
    return value


def reproduce_generation(root, index, work, version, entry, source_model=None, output_key=None):
    from audit import CandidateFailure

    started = time.monotonic()
    generated = work / f'generated_{output_key or version}.sql'
    generated.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix=f'generation_{version}_', dir=work) as temporary:
        scratch = Path(temporary)
        delivery = scratch / 'delivery'
        shutil.copytree(root, delivery)
        model = relative(delivery, index['releases'][version]['pdm'])
        if source_model is not None:
            model.write_bytes(Path(source_model).read_bytes())
        original = model.read_bytes()
        output = (scratch / 'generated.sql' if entry['output'] in {'{output}', 'stdout'}
                  else relative(delivery, entry['output']))
        if output == model:
            raise CandidateFailure('Generation output would replace the indexed PDM')
        output.parent.mkdir(parents=True, exist_ok=True)
        output.unlink(missing_ok=True)
        values = {'root': str(delivery), 'adapter': str(relative(delivery, index['adapter'])),
                  'model': str(model), 'output': str(output), 'public': '/home/user/input/02_input_materials'}
        command = [expand_generation(word, values) for word in entry['argv']]
        if command[0] in {'python', 'python3'}:
            command = [sys.executable, *command[1:]]
        executed = run_entry(command, relative(delivery, entry.get('cwd', '.')), capture_output=True, timeout=180)
        saved_model = model.read_bytes()
        if entry['output'] == 'stdout':
            data = executed.stdout
        else:
            try:
                data = output.read_bytes()
            except FileNotFoundError as error:
                raise CandidateFailure('Declared generation completed without producing its SQL output') from error
        if not data.strip():
            raise CandidateFailure('Declared generation produced empty SQL')
        generated.write_bytes(data)
        return {'status': 'OBSERVED', 'model': str(source_model) if source_model is not None else index['releases'][version]['pdm'],
                'working_model_binding': index['releases'][version]['pdm'],
                'model_sha256': sha256(original).hexdigest(), 'model_unchanged': saved_model == original,
                'saved_model_sha256': sha256(saved_model).hexdigest(),
                'generated_bytes': len(data), 'generated_sha256': sha256(data).hexdigest(),
                'output_was_fresh': True, 'returncode': executed.returncode,
                'stderr': executed.stderr.decode('utf-8', 'replace')[-4000:],
                'seconds': time.monotonic() - started}


def generate_declared(root, index, work, version):
    from audit import CandidateFailure, InspectionFailure

    entry, requested, diagnostics, bundle = extract_entry(root, index, work, None, 'generation', version, None, [])
    evidence = {'plan': entry, 'source_excerpts': generation_sources(bundle, entry)}
    if entry.get('unavailable'):
        evidence.update(status='UNAVAILABLE', reason=entry['unavailable'])
    else:
        try:
            evidence.update(reproduce_generation(root, index, work, version, entry))
        except CandidateFailure as error:
            evidence.update(status='FAILED', reason=str(error))
        except InspectionFailure as error:
            # The reviewer could not execute the declared generation reliably: nothing is established either way.
            evidence.update(status='INCOMPLETE', reason='Verifier inspection did not complete: ' + str(error))
    (work / f'generation_{version}.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2))
    return evidence
