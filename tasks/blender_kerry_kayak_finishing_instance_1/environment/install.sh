#!/usr/bin/env bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends ca-certificates curl xz-utils ffmpeg libgl1 libegl1 libxi6 libxrender1 libxxf86vm1 libxfixes3 libxkbcommon0 libsm6 libgomp1 libasound2
mkdir -p /opt/blender
curl --fail --location --retry 3 --connect-timeout 30 --max-time 600 https://download.blender.org/release/Blender5.0/blender-5.0.1-linux-x64.tar.xz -o /tmp/kerry-blender.tar.xz
echo '8019580ee1b7262e505f4196a00237ccf743c88d205b38d34201510676e60b09  /tmp/kerry-blender.tar.xz' | sha256sum -c -
tar -xJf /tmp/kerry-blender.tar.xz -C /opt/blender --strip-components=1
rm /tmp/kerry-blender.tar.xz
ln -s /opt/blender/blender /usr/local/bin/blender
python3 -m pip install --no-cache-dir av==18.1.0 numpy==2.4.6 Pillow==12.3.0 scikit-image==0.26.0 opencv-python-headless==5.0.0.93 vosk==0.3.45
echo '30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498  /tmp/kerry-vosk.zip' | sha256sum -c -
python3 -m zipfile -e /tmp/kerry-vosk.zip /opt/vosk
rm /tmp/kerry-vosk.zip
python3 -c 'from vosk import Model; Model("/opt/vosk/vosk-model-small-en-us-0.15")'
blender --factory-startup --disable-autoexec -b -t 2 --python-expr 'import bpy; assert bpy.app.version == (5, 0, 1); print("KERRY_BLENDER_OK", bpy.app.version_string)'
python3 -c 'import sys,av,cv2,numpy,PIL,skimage; assert sys.version_info >= (3,12); print("KERRY_PYTHON_OK",sys.version,av.__version__,cv2.__version__,numpy.__version__,PIL.__version__,skimage.__version__)'
