import hashlib,json
from pathlib import Path
p=Path(__file__).resolve().parents[1]
manifest=json.loads((p/'input_manifest.json').read_text())
errors=[]
for rel,info in manifest['files'].items():
    f=p/rel
    if not f.is_file() or hashlib.sha256(f.read_bytes()).hexdigest()!=info['sha256']:errors.append(rel)
print(json.dumps({'checked':len(manifest['files']),'errors':errors,'valid':not errors},indent=2))
raise SystemExit(bool(errors))
