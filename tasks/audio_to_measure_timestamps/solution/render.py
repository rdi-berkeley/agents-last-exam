import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import wave

from PIL import Image, ImageDraw, ImageFont


def make_frame(index, score_map, assets, destination, indicator=True):
    measures, systems = score_map['measures'], score_map['systems']
    measure = measures[index]
    system = systems[measure['system']]
    neighbors = [item for item in systems if item['page'] == measure['page']]
    position = neighbors.index(system)
    if position + 1 < len(neighbors):
        selected = neighbors[position:position + 2]
    else:
        selected = neighbors[max(0, position - 1):position + 1]
    page = Image.open(assets / f'page-{measure["page"]:02d}.png').convert('RGB')
    left, top = 35, max(0, selected[0]['top'] - 55)
    bottom = min(page.height, selected[-1]['bottom'] + 65)
    crop = page.crop((left, top, page.width - 25, bottom))
    scale = min(1820 / crop.width, 860 / crop.height)
    crop = crop.resize((round(crop.width * scale), round(crop.height * scale)), Image.Resampling.LANCZOS)
    frame = Image.new('RGB', (1920, 1080), 'white')
    offset_left = (frame.width - crop.width) // 2
    offset_top = (frame.height - crop.height) // 2
    frame.paste(crop, (offset_left, offset_top))
    draw = ImageDraw.Draw(frame)
    heading = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf', 30)
    caption = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf', 22)
    draw.text((55, 28), 'Schumann — Faschingsschwank aus Wien, Op.26 / I. Allegro', fill='#242424', font=heading)
    draw.text((55, 1025), 'Score: Breitkopf & Härtel, 1887 · Clara Schumann edition · IMSLP 289731 · Public Domain', fill='#444444', font=caption)
    cursor_left = offset_left + round((measure['left'] - left + 7) * scale)
    cursor_top = offset_top + round((measure['top'] - top - 12) * scale)
    cursor_bottom = offset_top + round((measure['bottom'] - top + 12) * scale)
    if indicator:
        draw.line((cursor_left, cursor_top, cursor_left, cursor_bottom), fill='#e51c23', width=6)
    frame.save(destination)


def replay_cached_video(output, assets):
    cached_video = assets / 'score_sync.mp4'
    if not cached_video.is_file():
        return False
    provenance = json.loads((assets / 'video-provenance.json').read_text())
    with cached_video.open('rb') as handle:
        video_digest = hashlib.file_digest(handle, 'sha256').hexdigest()
    reference_digest = hashlib.sha256((assets / 'reference.txt').read_bytes()).hexdigest()
    if video_digest != provenance['video_sha256'] or reference_digest != provenance['reference_sha256']:
        raise RuntimeError('Protected oracle replay provenance does not match its assets')
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(cached_video),
                    '-map', '0', '-c', 'copy', '-metadata', 'comment=IMSLP #289731',
                    '-movflags', '+faststart', '-y', str(output / 'score_sync.mp4')],
                   check=True, timeout=90)
    return True


def render(output, recording, assets):
    output, recording, assets = map(Path, [output, recording, assets])
    output.mkdir(parents=True, exist_ok=True)
    times = [float(line.split()[1]) for line in (assets / 'reference.txt').read_text().splitlines() if line.strip()]
    score_map = json.loads((assets / 'score-map.json').read_text())
    assert len(score_map['measures']) == len(times)
    (output / 'measures.txt').write_text(''.join(f'{index} {second:.3f}\n' for index, second in enumerate(times, 1)), encoding='utf-8')
    if replay_cached_video(output, assets):
        print('Oracle replayed the video produced by the Task image tools')
        return
    with wave.open(str(recording)) as audio:
        duration = audio.getnframes() / audio.getframerate()
    with tempfile.TemporaryDirectory(prefix='score-oracle-') as temporary:
        temporary = Path(temporary)
        lines = ['ffconcat version 1.0']
        intro = temporary / 'intro.png'
        make_frame(0, score_map, assets, intro, indicator=False)
        lines.extend([f"file '{intro}'", f'duration {times[0]:.6f}'])
        for index, second in enumerate(times):
            path = temporary / f'frame-{index:03d}.png'
            make_frame(index, score_map, assets, path)
            start = second
            end = times[index + 1] if index + 1 < len(times) else duration
            lines.extend([f"file '{path}'", f'duration {end - start:.6f}'])
        lines.append(f"file '{path}'")
        timeline = temporary / 'frames.ffconcat'
        timeline.write_text('\n'.join(lines) + '\n')
        subprocess.run([
            'ffmpeg', '-nostdin', '-hide_banner', '-v', 'error', '-threads', '2',
            '-f', 'concat', '-safe', '0', '-i', str(timeline), '-i', str(recording),
            '-map', '0:v:0', '-map', '1:a:0', '-vf', 'fps=30', '-c:v', 'libx264',
            '-preset', 'veryfast', '-crf', '18', '-pix_fmt', 'yuv420p', '-threads', '4',
            '-c:a', 'aac', '-b:a', '192k', '-t', f'{duration:.6f}', '-movflags', '+faststart',
            '-metadata', 'comment=IMSLP #289731',
            '-y', str(output / 'score_sync.mp4'),
        ], check=True, timeout=1200)
    print('Oracle rendered', len(times), 'measures,', duration, 'seconds at 1920x1080 / 30 fps')


if __name__ == '__main__':
    render('/home/user/output', '/home/user/input/recording.wav', Path(__file__).parent / 'assets')
