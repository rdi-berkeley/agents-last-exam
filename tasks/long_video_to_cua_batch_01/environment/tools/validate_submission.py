"""Public format validator. No ground truth, model calls, or accuracy checks."""
import argparse
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODIFIERS = ['SHIFT', 'CTRL', 'ALT', 'META']
KEYS = set('ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789') | {
    'BACKSPACE', 'TAB', 'ENTER', 'ESC', 'SPACE', 'PAGEUP', 'PAGEDOWN',
    'END', 'HOME', 'LEFT', 'UP', 'RIGHT', 'DOWN', 'DELETE'} | {
    f'F{i}' for i in range(1,25)}


def number(x):
    return type(x) in (int,float) and math.isfinite(x)


def observation_path(root, value):
    if not isinstance(value,str) or not value or len(value)>250:
        raise ValueError('observation must be a nonempty relative PNG path')
    p = Path(value)
    if p.is_absolute() or '..' in p.parts or p.suffix != '.png' or len(p.parts) < 2 or p.parts[0] != 'observations':
        raise ValueError('observation must be a relative observations/*.png path without ..')
    root = Path(root).resolve()
    candidate = root / p
    if any((root / Path(*p.parts[:i])).is_symlink() for i in range(1,len(p.parts)+1)):
        raise ValueError('observation symlinks are not allowed')
    if not candidate.resolve().is_relative_to(root):
        raise ValueError('observation escapes output directory')
    return candidate


def validate(data, root, manifest, check_images=True):
    errors = []
    if not isinstance(data,dict):
        return ['top level must be an object']
    expected = {'schema_version','task_id','video_id','instruction','steps'}
    if set(data) != expected:
        errors.append('top-level fields must be exactly '+', '.join(sorted(expected)))
    if type(data.get('schema_version')) is not int or data['schema_version'] != 1:
        errors.append('schema_version must be 1')
    for field in ['task_id','video_id']:
        if data.get(field) != manifest[field]:errors.append(f'{field} does not match manifest')
    if not isinstance(data.get('instruction'),str) or not data['instruction'].strip():
        errors.append('instruction must be nonempty text')
    steps = data.get('steps')
    if not isinstance(steps,list) or len(steps)>10000:
        return errors+['steps must be an array with at most 10000 entries']
    previous = -1
    dims = (manifest['width'],manifest['height'])
    def modifiers(m):
        return isinstance(m,list) and all(isinstance(x,str) for x in m) and m==[x for x in MODIFIERS if x in m]
    def point(p):
        return isinstance(p,list) and len(p)==2 and all(number(v) and 0<=v<dim for v,dim in zip(p,dims))
    for i,s in enumerate(steps):
        prefix = f'steps[{i}]'
        def err(msg):errors.append(f'{prefix}: {msg}')
        fields = {'timestamp','end_timestamp','action','observation','observation_frame'}
        if not isinstance(s,dict) or set(s)!=fields:
            err('fields must be exactly '+', '.join(sorted(fields)));continue
        t,end = s['timestamp'],s['end_timestamp']
        valid_time = number(t) and number(end) and 0<=t<=end<manifest['duration_seconds']
        if not valid_time:err('timestamps must be finite, ordered and inside the video')
        elif t<previous:err('steps must be ordered by timestamp')
        if valid_time:previous=t
        f=s['observation_frame']
        if type(f) is not int or not 0<=f<manifest['frame_count']:
            err('observation_frame must be an in-range integer')
        elif valid_time and f/manifest['fps']>=t:
            err('observation_frame must precede the predicted action onset')
        try:
            path=observation_path(root,s['observation'])
            if check_images:
                from PIL import Image
                with Image.open(path) as im:
                    if im.format!='PNG' or im.size!=dims:err('observation must be an original-resolution PNG')
                    im.verify()
        except (OSError,ValueError) as exc:err(f'observation: {exc}')
        a=s['action']
        if not isinstance(a,dict):err('action must be an object');continue
        typ=a.get('type')
        action_fields={
            'click':{'type','button','x','y','count','modifiers'},
            'drag':{'type','button','from','to','modifiers'},
            'type':{'type','text'},'key':{'type','keys'},
            'scroll':{'type','direction','x','y'}}
        if not isinstance(typ,str) or typ not in action_fields or set(a)!=action_fields[typ]:
            err('unknown action or incorrect type-specific fields');continue
        if typ in ('click','drag'):
            if a['button'] not in ('left','middle','right'):err('invalid mouse button')
            if not modifiers(a['modifiers']):err('modifiers must be unique and in canonical order')
        if typ in ('click','scroll') and not point([a['x'],a['y']]):err('coordinates outside image')
        if typ=='click' and (type(a['count']) is not int or a['count'] not in (1,2)):err('count must be 1 or 2')
        if typ=='drag' and not all(point(a[k]) for k in ('from','to')):err('invalid drag endpoints')
        if typ=='type' and (not isinstance(a['text'],str) or not a['text'] or not a['text'].isprintable()):
            err('type text must be nonempty printable text')
        if typ=='scroll' and a['direction'] not in ('up','down','left','right'):err('invalid scroll direction')
        if typ=='key':
            keys=a['keys']
            if not isinstance(keys,list) or not keys or not all(isinstance(x,str) for x in keys) or keys[-1] not in KEYS or not modifiers(keys[:-1]):
                err('invalid key combination')
    return errors


def load_submission(path):
    path=Path(path)
    if path.stat().st_size>20_000_000:raise ValueError('trajectory.json exceeds 20 MB')
    def pairs(items):
        d={}
        for key,value in items:
            if key in d:raise ValueError(f'duplicate JSON key: {key}')
            d[key]=value
        return d
    return json.loads(path.read_text(), object_pairs_hook=pairs,
                      parse_constant=lambda x: (_ for _ in ()).throw(ValueError(f'non-finite number: {x}')))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('submission',type=Path)
    args=p.parse_args()
    try:
        data=load_submission(args.submission)
        manifest=json.loads((ROOT/'input/manifest.json').read_text())
        errors=validate(data,args.submission.parent,manifest)
    except (OSError,ValueError) as exc:errors=[str(exc)]
    print(json.dumps({'valid_format':not errors,'errors':errors,'accuracy_checked':False},indent=2))
    raise SystemExit(1 if errors else 0)


if __name__=='__main__':main()
