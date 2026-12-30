import json
import base64
import io
import os
import shutil
import subprocess
import time
from pathlib import Path
from xml.etree import ElementTree

import nibabel as nib
import numpy as np


def main():
    os.environ['DISPLAY'] = os.environ.get('DISPLAY') or ':1'
    output = Path('/home/user/output')
    source = Path('assets/reference')
    for path in source.iterdir():
        shutil.copyfile(path, output / path.name)
    labels = nib.load(output / 'final_labels.nii.gz')
    header = labels.header.copy()
    header.set_data_dtype(np.int64)
    native = nib.Nifti1Image(np.asarray(labels.dataobj, dtype=np.int64), labels.affine, header)
    native.set_sform(labels.get_sform(), int(labels.header['sform_code']))
    native.set_qform(labels.get_qform(), int(labels.header['qform_code']))
    nib.save(native, output / 'final_labels.nii.gz')
    tree = ElementTree.parse(output / 'final.itksnap')
    for entry in tree.iter('entry'):
        if entry.get('key') == 'SaveLocation':
            entry.set('value', str(output))
        if entry.get('key') == 'AbsolutePath':
            entry.set('value', str(output / entry.get('value').replace('\\', '/').split('/')[-1]))
    tree.write(output / 'final.itksnap', encoding='UTF-8', xml_declaration=True)
    subprocess.run(['itksnap-wt', '-i', str(output / 'final.itksnap'), '-o', str(output / 'final.itksnap')], check=True, timeout=60)
    subprocess.run(['c3d', str(output / 'final_labels.nii.gz'), '-type', 'double', '-o', str(output / 'final_labels.nrrd')],
                   check=True, timeout=60)
    provenance = json.loads((output / 'provenance.json').read_text())
    provenance['method'] = ('Imported the supplied protected reader segmentation on the unchanged native MRI grid; '
                            'saved the editable workspace with native Linux ITK-SNAP tools, reopened a relocated copy, '
                            'exported embedded NRRD with Convert3D and retained the supplied quantitative audit.')
    (output / 'provenance.json').write_text(json.dumps(provenance, indent=2) + '\n')
    relocated = Path('/home/user/work/oracle-relocation')
    relocated.mkdir(exist_ok=True)
    for name in ('final.itksnap', 'mri.nii.gz', 'final_labels.nii.gz'):
        shutil.copyfile(output / name, relocated / name)
    subprocess.run(['itksnap-wt', '-i', str(relocated / 'final.itksnap'), '-layers-list'], check=True, timeout=60)
    with (Path('/home/user/work') / 'native-gui.log').open('wb') as log:
        process = subprocess.Popen(['itksnap', '-w', str(relocated / 'final.itksnap')], stdout=log, stderr=log,
                                   env={**os.environ, 'DISPLAY': os.environ.get('DISPLAY', ':1'), 'LIBGL_ALWAYS_SOFTWARE': '1'})
        try:
            time.sleep(12)
            if process.poll() is not None:
                raise RuntimeError('ITK-SNAP GUI exited before the native workspace opened: '
                                   + Path('/home/user/work/native-gui.log').read_text(errors='replace'))
            windows = subprocess.run(['xdotool', 'search', '--onlyvisible', '--pid', str(process.pid)],
                                     capture_output=True, text=True, timeout=10)
            if not windows.stdout.strip():
                raise RuntimeError('ITK-SNAP has no visible window')
            visible = []
            for window in windows.stdout.splitlines()[:10]:
                title = subprocess.run(['xdotool', 'getwindowname', window], capture_output=True,
                                       text=True, check=True, timeout=10).stdout.strip()
                visible.append((window, title))
            print('NATIVE_GUI_WINDOWS=' + json.dumps(visible), flush=True)
            for prompt, title in visible:
                if title == 'Allow Automatic Update Checks?':
                    subprocess.run(['xdotool', 'key', '--window', prompt, 'Escape'], check=True, timeout=10)
                    time.sleep(2)
            matching = [window for window, title in visible if 'itk-snap' in title.lower()]
            if not matching:
                raise RuntimeError('No ITK-SNAP application window among visible process windows')
            window = matching[-1]
            subprocess.run(['xdotool', 'windowactivate', window, 'windowraise', window], check=True, timeout=15)
            subprocess.run(['xdotool', 'windowmove', window, '40', '40', 'windowsize', window, '920', '680'],
                           check=True, timeout=15)
            time.sleep(4)
            socket = os.environ.get('ALE_CUA_DRIVER_SOCKET', '/tmp/ale-cua-driver.sock')
            subprocess.run(['cua-driver', 'call', 'set_agent_cursor_enabled', '{"enabled":false}', '--socket', socket],
                           capture_output=True, check=True, timeout=60)
            overlays = subprocess.run(['xdotool', 'search', '--onlyvisible', '--name', '^Cua\\.AgentCursorOverlay'],
                                      capture_output=True, text=True, timeout=10)
            if overlays.returncode not in (0, 1):
                raise RuntimeError('Could not inspect desktop cursor overlay')
            for overlay in overlays.stdout.splitlines():
                subprocess.run(['xdotool', 'windowunmap', overlay], check=True, timeout=10)
            time.sleep(2)
            desktop = subprocess.run(['cua-driver', 'call', 'get_desktop_state', '{}', '--socket', socket], capture_output=True,
                                     text=True, check=True, timeout=60)
            payload = json.loads(desktop.stdout)
            from PIL import Image
            screenshot = Image.open(io.BytesIO(base64.b64decode(payload['screenshot_png_b64'], validate=True)))
            screenshot.thumbnail((512, 384))
            screenshot.convert('RGB').save('/home/user/work/native-gui.jpg', quality=45, optimize=True)
            print('NATIVE_GUI_JPEG_BASE64=' + base64.b64encode(Path('/home/user/work/native-gui.jpg').read_bytes()).decode(), flush=True)
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == '__main__':
    main()
