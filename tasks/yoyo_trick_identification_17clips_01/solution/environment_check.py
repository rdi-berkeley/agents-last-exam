import hashlib
import json
import subprocess
import sys
from pathlib import Path


def main():
    assert sys.version_info[:3] == (3, 12, 14)
    video = Path('/home/user/input/clips.mp4')
    assert hashlib.sha256(video.read_bytes()).hexdigest() == '1bd64c953f21ef6adfe4765939b39322de26c2e8fc8a1ff58b3d79d179c07bef'
    version = subprocess.check_output(['ffmpeg', '-version'], text=True)
    assert version.startswith('ffmpeg version 6.1.1 ')
    probe = json.loads(subprocess.check_output([
        'ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(video)
    ], text=True))
    assert len(probe['streams']) == 1
    stream = probe['streams'][0]
    assert (stream['width'], stream['height'], stream['nb_frames']) == (1080, 2016, '4045')
    frame = subprocess.check_output([
        'ffmpeg', '-v', 'error', '-threads', '1', '-ss', '1', '-i', str(video),
        '-frames:v', '1', '-threads', '1', '-f', 'image2pipe', '-c:v', 'png', '-'
    ])
    assert frame.startswith(b'\x89PNG\r\n\x1a\n')
    print(json.dumps({'python': sys.version.split()[0], 'ffmpeg': version.splitlines()[0],
                      'video_frames': stream['nb_frames'], 'decoded_png_bytes': len(frame)}))


if __name__ == '__main__':
    main()
