import argparse
from datetime import datetime, timezone
from pathlib import Path
import shutil

from native_episode import CandidateError, RUNTIME, execute, own_tree


def main():
    parser = argparse.ArgumentParser(description='Run the submitted workspace on development floor D02.')
    parser.parse_args()
    name = datetime.now(timezone.utc).strftime('trial-%Y%m%dT%H%M%S-%f')
    destination = Path('/opt/survey/trials') / name
    public = Path('/home/user/trials') / name
    worlds = RUNTIME / 'src/ale_worlds'
    try:
        execute(Path('/home/user/submission'), destination, case_id='D02',
                world=worlds / 'worlds/development_floor_D02.sdf',
                scenario=worlds / 'config/D02/scenario.yaml',
                scene=worlds / 'config/D02/scene-data.json',
                resources=worlds / 'models', source_root=worlds)
    except CandidateError as error:
        print('Submission error:', error, flush=True)
        return 1
    finally:
        public.mkdir(parents=True, exist_ok=True)
        for filename in ('build.log', 'agent.log'):
            if (destination / filename).is_file():
                shutil.copyfile(destination / filename, public / filename)
        if (destination / 'agent').is_dir():
            shutil.copytree(destination / 'agent', public / 'outputs')
        own_tree(public, 'user')
        print('Development files:', public, flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
