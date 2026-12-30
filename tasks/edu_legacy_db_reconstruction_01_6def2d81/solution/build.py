import csv
import hashlib
import json
from pathlib import Path
import shutil
import sys

sys.path.insert(0, '/opt/edu')
import modeltool


ROOT = Path('/home/user/output')
SOURCE = Path('assets/reference')


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + '\n', encoding='utf-8')


def main():
    runtime = ROOT / 'runtime'
    runtime.mkdir(parents=True, exist_ok=True)
    shutil.copyfile('diagnostics.py', runtime / 'diagnostics.py')
    for filename in ['candidate.py', 'bootstrap.py', 'database.py', 'business.py', 'history.py',
                     'replay.py', 'semantics.py', 'graduation_solver.py', 'relational_policy.py',
                     'support.sql', 'support_2_1.sql', 'legacy_assets.sql', 'approval_compatibility.sql',
                     'guard_triggers.sql']:
        shutil.copyfile(SOURCE / 'runtime' / filename, runtime / filename)
    path = runtime / 'database.py'
    text = path.read_text().replace('ROOT = Path(__file__).resolve().parents[2]',
                                    'ROOT = Path(__file__).resolve().parents[1]')
    text = text.replace('PUBLIC = ROOT / "02_input_materials"',
                        'PUBLIC = Path("/home/user/input/02_input_materials")')
    text = text.replace('PRIVATE = ROOT / "03_reference_solution_private"', 'PRIVATE = ROOT')
    path.write_text(text)
    shutil.copyfile('entrypoint.py', runtime / 'entrypoint.py')
    shutil.copyfile('demonstrate.py', runtime / 'demonstrate.py')
    shutil.copyfile('/opt/edu/modeltool.py', runtime / 'modeltool.py')
    dump(runtime / 'candidate_manifest.json', {'command': ['python3', 'entrypoint.py'], 'protocol': 'edu-db-v2plus-json-v1'})
    reports = ROOT / 'reports'
    reports.mkdir(exist_ok=True)
    releases = {}
    lineage = []
    with (SOURCE / 'version_lineage.csv').open() as stream:
        continuation_rows = list(csv.DictReader(stream))
    for release in ['release_2_0', 'release_2_1', 'maintenance_probe']:
        target = ROOT / release
        target.mkdir(exist_ok=True)
        for kind in ['cdm', 'pdm']:
            design = modeltool.read(SOURCE / release / ('academic.' + kind))
            if release == 'release_2_0':
                source_name = 'legacy_conceptual.cdm' if kind == 'cdm' else 'production_physical.pdm'
                baseline = Path('/home/user/input/02_input_materials') / source_name
            else:
                baseline = ROOT / ('release_2_0' if release == 'release_2_1' else 'release_2_1') / ('academic.' + kind)
            route = 'source->2.0' if release == 'release_2_0' else '2.0->2.1' if release == 'release_2_1' else 'maintenance'
            continuation = {row['targetGUID']: row['sourceGUID'] for row in continuation_rows
                            if row['path'] == route and row['modelType'] == kind and row['sourceGUID'] and row['targetGUID']}
            tree, change_log = modeltool.merge(modeltool.read(baseline), design, continuation)
            change_log.update(baseline=str(baseline), target=str(target / ('academic.' + kind)))
            dump(reports / (release + '_' + kind + '_propagation.json'), change_log)
            for model in modeltool.definitions(tree, 'Model'):
                modifier = model.find('a:Modifier', modeltool.NS)
                if modifier is not None:
                    modifier.text = 'Open XML release engineering'
            tree.write(str(target / ('academic.' + kind)), encoding='UTF-8', xml_declaration=True, pretty_print=True)
            check = modeltool.check(tree)
            if check['errors']:
                raise ValueError(check)
            dump(reports / (release + '_' + kind + '_check.json'), check)
            dump(reports / (release + '_' + kind + '_inventory.json'), modeltool.inventory(tree))
            lineage.append({'path': str(target.relative_to(ROOT)), 'format': kind,
                            'tool': 'lxml/modeltool', 'sha256': hashlib.sha256((target / ('academic.' + kind)).read_bytes()).hexdigest()})
            if kind == 'pdm' and release != 'maintenance_probe':
                version = release.removeprefix('release_')
                create = target / ('create_' + version + '.sql')
                create.write_text(modeltool.generate(tree))
                upgrade = 'upgrade_1_0_to_2_0.sql' if version == '2_0' else 'upgrade_2_0_to_2_1.sql'
                shutil.copyfile(SOURCE / release / upgrade, target / upgrade)
                releases[version] = {'cdm': f'{release}/academic.cdm', 'pdm': f'{release}/academic.pdm',
                                     'create': f'{release}/{create.name}', 'upgrade': f'{release}/{upgrade}'}
    for filename in ['three_way_diff.csv', 'model_mapping.csv', 'version_lineage.csv']:
        shutil.copyfile(SOURCE / filename, reports / filename)
    dump(reports / 'generation.json', lineage)
    maintenance = ROOT / 'maintenance_probe'
    shutil.copyfile('/home/user/input/02_input_materials/maintenance_change_contract.md', maintenance / 'change_request.md')
    for kind in ['cdm', 'pdm']:
        shutil.copyfile(ROOT / 'release_2_1' / ('academic.' + kind), maintenance / ('before.' + kind))
    delta, added = modeltool.additive_delta(modeltool.read(maintenance / 'before.pdm'), modeltool.read(maintenance / 'academic.pdm'))
    (maintenance / 'upgrade_add_delivery_note.sql').write_text(delta)
    dump(maintenance / 'regeneration_diff.json', {'entity': 'courseVersion', 'add': added,
                                              'identity': 'all pre-existing native ObjectIDs retained',
                                              'before': 'before.cdm / before.pdm', 'after': 'academic.cdm / academic.pdm'})
    (ROOT / 'README.md').write_text(Path('guide.md').read_text())
    enrollment = 'SELECT personId AS person, offeringId AS offering, selectionStatus AS state FROM courseSelection WHERE personId=%(person)s AND offeringId=%(offering)s'
    grade = ('SELECT selection.personId AS person, selection.offeringId AS offering, source.sourceId AS approval, '
             'approval.newScore AS score, approval.approvalStatus AS publication, source.effectiveFrom AS valid_from, '
             'approval.approvedAt AS approved_at, approval.recordedAt AS recorded_at FROM approvalSource source '
             'JOIN gradeApproval approval ON approval.approvalId=source.approvalId JOIN gradeBook grade ON grade.gradeId=approval.gradeId '
             'JOIN courseSelection selection ON selection.selectionId=grade.selectionId WHERE source.sourceId=%(approval)s')
    result = ('SELECT personId AS person, offeringId AS offering, selectionStatus AS state FROM courseSelection '
              "WHERE selectionId=JSON_UNQUOTE(JSON_EXTRACT(%(result)s,'$.selectionId'))")
    index = {'releases': releases, 'adapter': 'runtime', 'guide': 'README.md',
             'reports': [str(path.relative_to(ROOT)) for path in sorted(reports.iterdir())],
             'visuals': [], 'maintenance': 'maintenance_probe',
             'observations': {'enrollment': enrollment, 'grade': grade, 'result': result}}
    dump(ROOT / 'delivery.json', index)


if __name__ == '__main__':
    main()
