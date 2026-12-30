import hashlib
from contextlib import contextmanager
import json
from pathlib import Path
import re
import shutil

import pytest
import yaml

from documentation import assess_documentation, document_pages, grouped_ledgers
from starter import FUNCTIONS, completion_gates, integrity, scores
from starter_probe import raw_case


VERIFY = Path(__file__).resolve().parents[1]
INITIAL = VERIFY.parent / 'image/assets/input'


def test_raw_fixture_uses_native_vector_grammar(tmp_path):
    config = yaml.safe_load((INITIAL / 'configs/benchmark.yaml').read_text())
    raw_case(tmp_path, config)
    rows = (tmp_path / 'postProcessing/forces/0/forces.dat').read_text().splitlines()
    assert rows[2] == '# Time forces(pressure viscous) moments(pressure viscous)'
    vectors = re.findall(r'\(([^()]*)\)', rows[3])
    assert len(vectors) == 4
    assert [list(map(float, vector.split())) for vector in vectors] == [
        [30, -4, 0], [2, 1, 0], [0, 0, -3], [0, 0, -.75]]
    assert '# Time ' in (tmp_path / 'postProcessing/surfacePressure/0/p').read_text()


def test_protected_initial_and_equivalent_yaml(tmp_path):
    starter = tmp_path / 'input'
    shutil.copytree(INITIAL, starter)
    manifest = json.loads((VERIFY / 'starter-manifest.json').read_text())
    assert integrity(starter, manifest) == []
    config = starter / 'configs/benchmark.yaml'
    config.write_text(yaml.safe_dump(yaml.safe_load(config.read_text()), sort_keys=True))
    cache = starter / 'src/cwbench/control/__pycache__/worker.pyc'
    cache.parent.mkdir()
    cache.write_bytes(b'cache')
    build = starter / 'src/foam/cwbControl/Make/linux64GccDPInt32Opt/worker.o'
    build.parent.mkdir()
    build.write_bytes(b'object')
    include = starter / 'src/foam/cwbControl/lnInclude/cwbControlInterface.H'
    include.parent.mkdir()
    include.symlink_to('../cwbControlInterface.H')
    assert integrity(starter, manifest) == []


@pytest.mark.parametrize('mutation', ['physics', 'geometry', 'mesh.levels', 'stage2', 'stage3', 'control',
                                    'source', 'data', 'missing', 'new_source'])
def test_protected_mutations(tmp_path, mutation):
    starter = tmp_path / 'input'
    shutil.copytree(INITIAL, starter)
    manifest = json.loads((VERIFY / 'starter-manifest.json').read_text())
    if mutation in manifest['config']:
        path = starter / 'configs/benchmark.yaml'
        config = yaml.safe_load(path.read_text())
        parent = config
        parts = mutation.split('.')
        for part in parts[:-1]:
            parent = parent[part]
        parent[parts[-1]] = {'changed': True}
        path.write_text(yaml.safe_dump(config))
    else:
        if mutation == 'data':
            relative = next(name for name in manifest['files'] if name.startswith('public_data/'))
        else:
            relative = 'src/cwbench/control/worker.py'
        path = starter / relative
        if mutation == 'missing':
            path.unlink()
        elif mutation == 'new_source':
            (path.parent / 'helper.py').write_text('changed')
        else:
            path.write_text('changed')
    assert integrity(starter, manifest)


def test_function_scores_same_output_pairs():
    completed = {name: {'ok': True} for names in FUNCTIONS.values() for name in names}
    untouched = {name: {'ok': False} for name in completed}
    assert set(scores(completed, []).values()) == {1}
    assert set(scores(untouched, []).values()) == {0}
    delivery = dict.fromkeys(['overall', 'stage1', 'stage2', 'stage3'], 1.0)
    assert set(completion_gates(delivery, 1.0, scores(completed, [])).values()) == {1}
    assert set(completion_gates(delivery, 1.0, scores(untouched, [])).values()) == {0}
    assert set(scores(completed, ['protected file changed']).values()) == {0}
    completed['case.u_file']['ok'] = False
    assert scores(completed, []) == {'stage1': 1, 'stage2': 0, 'stage3': 1}


@pytest.mark.parametrize('offset', [0, 17000, 33000, 49000, 66000, 79000])
def test_full_text_coverage_and_identity(tmp_path, offset):
    payload = 'x' * offset + 'MATERIAL_METHOD_OR_CONTRADICTION' + 'y' * (80000 - offset)
    (tmp_path / 'report.md').write_text(payload)
    (tmp_path / 'results.json').write_text(json.dumps({'long': payload}))
    (tmp_path / 'stage1').mkdir()
    (tmp_path / 'stage1/metrics.json').write_text(json.dumps({'basis': payload}))
    (tmp_path / 'stage2').mkdir()
    (tmp_path / 'stage2/estimated_parameters.json').write_text(json.dumps({'method': payload}))
    pages = list(document_pages(tmp_path))
    for relative in ('report.md', 'results.json', 'stage1/metrics.json', 'stage2/estimated_parameters.json'):
        selected = [(identity, text) for identity, text in pages if identity['source'] == relative]
        original = (tmp_path / relative).read_text()
        covered = [False] * len(original)
        assert any('MATERIAL_METHOD_OR_CONTRADICTION' in text for _, text in selected)
        for identity, text in selected:
            assert identity['sha256'] == hashlib.sha256(original.encode()).hexdigest()
            assert text == original[identity['start']:identity['end']]
            covered[identity['start']:identity['end']] = [True] * len(text)
        assert all(covered)


def test_synthesis_keeps_every_ledger():
    ledgers = [f'source-{index}\n' + 'z' * 90 for index in range(13)]
    groups = list(grouped_ledgers(ledgers, 256))
    assert all(len(group) <= 256 for group in groups)
    assert '\n\n'.join(groups) == '\n\n'.join(ledgers)


def test_all_pages_reviewed_after_early_positive(monkeypatch, tmp_path):
    (tmp_path / 'report.md').write_text('EARLY_CLAIM\n' + '\n' * 90000 + 'LATE_CONTRADICTION')
    (tmp_path / 'results.json').write_text('{}')
    work = tmp_path / 'work'
    work.mkdir()
    observations = []

    class Inspection:
        def __init__(self, record):
            self.record = record

        def judge(self, kind, name, **kwargs):
            text = Path(kwargs['files'][0]).read_text()
            observations.append(name)
            claims = [claim for claim in ('EARLY_CLAIM', 'LATE_CONTRADICTION') if claim in text]
            self.record.write_text(json.dumps({'criteria': [{'reasoning': ' '.join(claims)}]}))
            return 1

        def write(self):
            pass

    @contextmanager
    def inspection(record, verdict):
        yield Inspection(record)

    class Final:
        def judge(self, kind, name, **kwargs):
            text = Path(kwargs['files'][0]).read_text()
            assert 'EARLY_CLAIM' in text and 'LATE_CONTRADICTION' in text
            return .5

    monkeypatch.setattr('documentation.inspection_record', inspection)
    assert assess_documentation(Final(), tmp_path, work, 'fixture context') == .5
    manifest = json.loads((work / 'documentation-inspection/coverage.json').read_text())
    assert len(observations) == len(list(document_pages(tmp_path)))
    assert manifest['stop_reason'] == 'all_documents_fully_reviewed'


def test_truncated_ledger_reopens_smaller_full_content_pages(monkeypatch, tmp_path):
    (tmp_path / 'report.md').write_text('EARLY_CLAIM' + '\n' * 70000 + 'LATE_CONTRADICTION')
    work = tmp_path / 'work'
    work.mkdir()
    truncated = []

    class Inspection:
        def __init__(self, record):
            self.record = record

        def judge(self, kind, name, **kwargs):
            text = Path(kwargs['files'][0]).read_text()
            if len(text) > 20000:
                truncated.append(name)
                reasoning = 'x' * 2000
            else:
                reasoning = ','.join(claim for claim in ('EARLY_CLAIM', 'LATE_CONTRADICTION') if claim in text)
            self.record.write_text(json.dumps({'criteria': [{'reasoning': reasoning}]}))
            return 1

        def write(self):
            pass

    @contextmanager
    def inspection(record, verdict):
        yield Inspection(record)

    class Final:
        def judge(self, kind, name, **kwargs):
            text = Path(kwargs['files'][0]).read_text()
            assert 'EARLY_CLAIM' in text and 'LATE_CONTRADICTION' in text
            assert 'x' * 2000 not in text
            return .5

    monkeypatch.setattr('documentation.inspection_record', inspection)
    assert assess_documentation(Final(), tmp_path, work, 'context') == .5
    assert truncated
    manifest = json.loads((work / 'documentation-inspection/coverage.json').read_text())
    report_pages = [page for page in manifest['pages'] if page['source'] == 'report.md']
    covered = [False] * len((tmp_path / 'report.md').read_text())
    for page in report_pages:
        covered[page['start']:page['end']] = [True] * (page['end'] - page['start'])
    assert all(covered)
