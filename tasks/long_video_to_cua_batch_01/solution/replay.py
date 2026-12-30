import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import time


def main():
    for case_id in ('video_01', 'video_02', 'video_03'):
        started = time.monotonic()
        case = Path('/home/user/task/cases') / case_id
        manifest = json.loads((case / 'input/manifest.json').read_text())
        video = case / 'input/tutorial.mp4'
        with video.open('rb') as stream:
            assert hashlib.file_digest(stream, 'sha256').hexdigest() == manifest['sha256']
        supplied = Path('assets') / case_id / 'oracle_submission.json'
        data = json.loads(supplied.read_text())
        spec = importlib.util.spec_from_file_location('public_extractor', case / 'tools/extract_frames.py')
        extractor = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(extractor)
        cache = case / 'work/oracle-frames'
        frames = extractor.extract(video, [step['observation_frame'] for step in data['steps']], cache)
        output = case / 'output'
        output.mkdir(exist_ok=True)
        for step in data['steps']:
            target = output / step['observation']
            target.parent.mkdir(parents=True, exist_ok=True)
            frame = step['observation_frame']
            source = frames[frame]
            if source.parent == cache:
                source.replace(target)
                frames[frame] = target
            elif source != target:
                shutil.copyfile(source, target)
        shutil.copyfile(supplied, output / 'trajectory.json')
        minutes = (time.monotonic() - started) / 60
        (output / 'qa_report.txt').write_text(
            f'Coverage: the supplied reference trajectory covers the full {manifest["duration_seconds"]:.1f}-second '
            f'recording outside the manifest exclusions, with {len(data["steps"])} annotated interactions. '
            'It retains modeling/drawing operations, corrections, repeated inputs and view changes.\n'
            'Method: validation replay of the protected expert-provided trajectory, with each declared '
            'zero-based source frame decoded directly from the checksum-verified MP4 using the same '
            'installed CPU FFmpeg extractor available to the solver. PNGs are native-resolution, unmodified '
            'RGB frames. No secondary model or CAD application was used.\n'
            f'Approximate time spent on this replay: {minutes:.1f} minutes. '
            'No additional omissions were introduced. Physical keys and very rapid or overlapping '
            'inputs can be ambiguous in the video; labels here are the supplied reference, not new inferences.\n')
        print(f'{case_id}: {len(data["steps"])} steps; {minutes:.2f} minutes', flush=True)


if __name__ == '__main__':
    main()
