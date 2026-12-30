import argparse
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', required=True)
    parser.add_argument('--actions', required=True)
    parser.add_argument('--output', required=True)
    arguments = parser.parse_args()
    sys.path.insert(0, '/home/user/hvac/ale_benchmark')
    import harness
    from absl import logging

    logging.set_verbosity(logging.ERROR)
    harness.run(
        mode='replay',
        gin_config=str(Path(arguments.config).resolve()),
        actions_path=str(Path(arguments.actions).resolve()),
        out_dir=str(Path(arguments.output).resolve()),
    )


if __name__ == '__main__':
    main()
