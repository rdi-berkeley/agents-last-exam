import json
import shutil
import sys
from pathlib import Path

STAGE = Path(__file__).resolve().parent
OUTPUT = Path('/home/user/output')
ORIGINAL = STAGE / 'assets/generated-output'


def prepare():
    for name in ('source', 'runs'):
        path = OUTPUT / name
        if path.exists():
            shutil.rmtree(path)
    shutil.copytree(ORIGINAL, OUTPUT, dirs_exist_ok=True)
    shutil.rmtree(OUTPUT / 'runs')
    pristine = Path('/home/user/software/project')
    for path in pristine.rglob('*'):
        relative = path.relative_to(pristine)
        if relative.parts[:2] in (('src', 'mbot'), ('src', 'mbot_follower')) or not path.is_file():
            continue
        destination = OUTPUT / 'source' / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
    shutil.copyfile(STAGE / 'component.launch.py', OUTPUT / 'source/src/mbot/launch/fleet.launch.py')


def report():
    metrics = {}
    text = (ORIGINAL / 'report.md').read_text().split('## Results', 1)[0]
    text = text.replace('# Fleet report (reference solution)', '# Fleet report')
    text += '\nThe four installed nav2_amcl::AmclNode instances run in one single-threaded component container. '
    text += 'Each keeps its own namespace, parameters, lifecycle and exclusive map-to-odometry/pose publishers. '
    text += 'The fleet estimator and controller remain unchanged; composition changes deployment, not the localization method.\n\n## Results\n'
    for mission in ('dev_1', 'dev_2'):
        result = json.loads((OUTPUT / 'runs' / mission / 'result.json').read_text())
        metrics[mission] = {'weighted_fraction': result['weighted_fraction'], 'all_passed': result['all_passed'],
                            'checks': {item['id']: item['pass'] for item in result['checks']}}
        text += f'\n### {mission}: weighted fraction {result["weighted_fraction"]}, all passed {result["all_passed"]}\n\n'
        text += 'These are complete real-time-factor-one recordings with the final composed source and installed simulator.\n\n'
        for item in result['checks']:
            text += f'- {"PASS" if item["pass"] else "FAIL"} {item["id"]}: {item["detail"]}\n'
    text += '\nRemaining risks include scan ambiguity along aisles, sudden worker appearance, CPU contention and delayed scans. '
    text += 'The component container shares a failure boundary across the four localizers. '
    text += 'These development results do not establish performance for every possible mission or physical hardware.\n'
    (OUTPUT / 'metrics.json').write_text(json.dumps(metrics, indent=2) + '\n')
    (OUTPUT / 'report.md').write_text(text)


if __name__ == '__main__':
    {'prepare': prepare, 'report': report}[sys.argv[1]]()
