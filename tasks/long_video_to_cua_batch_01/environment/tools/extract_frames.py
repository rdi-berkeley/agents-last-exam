"""Decode exact zero-based CFR frames; no event labels or model dependencies."""
import argparse
import json
import math
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def extract(video, frames, out):
    frames = sorted(set(frames))
    if not frames:
        return {}
    if any(type(f) is not int or f < 0 for f in frames):
        raise ValueError('Frame indices must be non-negative integers')
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    # Decode sequentially once so seeks never return a nearby keyframe instead.
    with tempfile.TemporaryDirectory(prefix='cua-frames-') as tmp:
        filt = Path(tmp) / 'select.txt'
        # Balanced expression avoids FFmpeg's parser depth limit on long lists.
        def expression(items):
            if len(items)==1:return f'eq(n\\,{items[0]})'
            mid=len(items)//2
            return '('+expression(items[:mid])+'+'+expression(items[mid:])+')'
        filt.write_text('select=' + expression(frames))
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin', '-threads', '2', '-i', str(video),
            '-filter_threads', '1',
            '-filter_script:v', str(filt), '-fps_mode', 'vfr',
            '-frames:v', str(len(frames)), '-pix_fmt', 'rgb24', '-threads', '1',
            str(Path(tmp) / '%08d.png')], check=True)
        decoded = sorted(Path(tmp).glob('*.png'))
        if len(decoded) != len(frames):
            raise ValueError(f'Requested {len(frames)} frames, decoded {len(decoded)}')
        result = {}
        for frame, file in zip(frames, decoded):
            target = out / f'frame_{frame:06d}.png'
            file.replace(target)
            result[frame] = target
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--video', type=Path, default=ROOT / 'input/tutorial.mp4')
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--frames', help='Comma-separated zero-based frame indices')
    group.add_argument('--frames-json', type=Path, help='JSON list of frame indices')
    group.add_argument('--every-seconds', type=float)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    manifest = json.loads((ROOT / 'input/manifest.json').read_text())
    if args.frames is not None:
        frames = [int(f) for f in args.frames.split(',')]
    elif args.frames_json:
        frames = json.loads(args.frames_json.read_text())
    else:
        if not math.isfinite(args.every_seconds) or args.every_seconds <= 0:
            parser.error('--every-seconds must be positive and finite')
        stride = max(1, round(args.every_seconds * manifest['fps']))
        frames = list(range(0, manifest['frame_count'], stride))
    if any(type(f) is not int or not 0 <= f < manifest['frame_count'] for f in frames):
        parser.error('Frame outside the supplied recording')
    result = extract(args.video, frames, args.out)
    print(f'Exported {len(result)} original-resolution frames to {args.out}')


if __name__ == '__main__':
    main()
