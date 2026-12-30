import argparse
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--actions", required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    sys.path.insert(0, "/opt/hvac-engine")
    sys.path.insert(0, "/opt/hvac-engine/ale_benchmark")
    import harness
    from absl import logging

    logging.set_verbosity(logging.ERROR)
    harness.run(mode="replay", gin_config=args.config, out_dir=args.output,
                actions_path=args.actions, progress=True)


if __name__ == "__main__":
    main()
