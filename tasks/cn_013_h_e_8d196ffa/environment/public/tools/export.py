import argparse,json
from pathlib import Path
from common import export
p=argparse.ArgumentParser(description='Derive a valid, self-consistent atlas and statistics from your labels.')
p.add_argument('labels');p.add_argument('output');p.add_argument('--public',default=str(Path(__file__).resolve().parents[1]))
a=p.parse_args();print(json.dumps(export(a.public,a.labels,a.output),indent=2))
