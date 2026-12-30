"""Reopen candidate source with the installed Scribus in an isolated native home."""

import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import xml.etree.ElementTree as ET

from process_runtime import run_process_tree
from native_locations import prepare_locations, read_locations


class NativeInfrastructureError(Exception):
    pass


def native_runtime_failure(returncode, diagnostics):
    return returncode in (-9, 137, 126, 127) or any(
        message in diagnostics.casefold() for message in
        ('cannot allocate memory', 'std::bad_alloc', 'error while loading shared libraries'))


def native_result(process, scratch, removed_images):
    (scratch / 'native_stdout.log').write_text(process.stdout)
    (scratch / 'native_stderr.log').write_text(process.stderr)
    if process.returncode != 0 or native_runtime_failure(process.returncode, process.stdout + process.stderr):
        raise NativeInfrastructureError('Scribus execution failed: ' + process.stderr[-3000:])
    if not process.process_cleanup['cleanup_complete']:
        raise NativeInfrastructureError('Scribus owned-process cleanup did not complete')
    state_path = scratch / 'native_state.json'
    try:
        status = json.loads(state_path.read_text())
    except FileNotFoundError as error:
        raise NativeInfrastructureError('Scribus produced no completion state: ' + process.stderr[-3000:]) from error
    status['process_cleanup'] = process.process_cleanup
    status['unreadable_image_objects_omitted_from_validation_copy'] = removed_images
    if status.get('status') != 'EXPORTED':
        raise NativeInfrastructureError('Scribus did not complete native validation: ' + json.dumps(status))
    exported = scratch / 'native_export.pdf'
    if not exported.is_file():
        raise NativeInfrastructureError('Scribus completed without an exported PDF')
    return status, exported


def native_timeout(error):
    cleanup = getattr(error, 'process_cleanup', {})
    diagnostics = str(error.stderr or error.output or '')[-3000:]
    raise NativeInfrastructureError('Scribus native export timed out; cleanup=' + json.dumps(cleanup)
                                    + '; diagnostics=' + diagnostics) from error


def export_native(output, public, tools, scratch, valid_assets):
    executable = shutil.which('scribus')
    if not executable:
        raise NativeInfrastructureError('Scribus 1.6.4 unavailable')
    account = pwd.getpwnam('prepress-native')
    scratch = scratch.resolve()
    for folder in ('home/.config', 'home/.cache/fontconfig', 'home/.local/share/color/icc',
                   'tmp', 'candidate/assets', 'public'):
        (scratch / folder).mkdir(parents=True, exist_ok=True)
    for profile in (public / 'profiles').iterdir():
        if profile.is_file():
            shutil.copyfile(profile, scratch / 'home/.local/share/color/icc' / profile.name)
    for font in ('NotoSans-Regular.ttf', 'NotoSans-Bold.ttf'):
        shutil.copyfile(public / font, scratch / 'public' / font)
    for relative in sorted(valid_assets):
        destination = scratch / 'candidate' / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(output / relative, destination)
    tree = ET.parse(output / 'catalogue.sla')
    removed_images = 0
    for parent in tree.getroot().iter():
        for obj in list(parent):
            if obj.tag not in ('PAGEOBJECT', 'MASTEROBJECT', 'FRAMEOBJECT') or obj.get('PTYPE') != '2':
                continue
            link = obj.get('PFILE', '')
            if not link:
                continue
            relative = str(Path(link))
            if relative not in valid_assets:
                parent.remove(obj)
                removed_images += 1
            else:
                obj.set('PFILE', str(scratch / 'candidate' / relative))
    source = scratch / 'validation.sla'
    tree.write(source, encoding='utf-8', xml_declaration=True)
    identifiers = prepare_locations(tree, scratch)
    fontconfig = scratch / 'fonts.conf'
    fontconfig.write_text(
        '<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "fonts.dtd"><fontconfig>'
        f'<dir>{scratch / "public"}</dir><dir>/usr/share/fonts</dir>'
        f'<cachedir>{scratch / "home/.cache/fontconfig"}</cachedir></fontconfig>')
    script = scratch / 'export.py'
    guard = scratch / 'native_guard.py'
    shutil.copyfile(tools / 'native_guard.py', guard)
    script.write_text('''import json
from pathlib import Path
import scribus
scratch = Path(SCRATCH_DIRECTORY)
result = {'status': 'OPENING_CANDIDATE'}
state = scratch / 'native_state.json'
state.write_text(json.dumps(result))
try:
    result['status'] = 'EXPORTING_CANDIDATE'
    state.write_text(json.dumps(result))
    for source_name, output_name in (('validation.sla', 'native_export.pdf'), ('locations.sla', 'native_locations.pdf')):
        scribus.openDoc(str(scratch / source_name))
        result['page_count'] = scribus.pageCount()
        pdf = scribus.PDFfile()
        pdf.file = str(scratch / output_name)
        pdf.version = 10
        pdf.outdst = 1
        pdf.printprofc = 'ISO Coated v2 300% (basICColor)'
        pdf.intents = 1
        pdf.intenti = 1
        pdf.useDocBleeds = 1
        pdf.info = 'Native source verification'
        pdf.resolution = 300
        pdf.downsample = 0
        pdf.fontEmbedding = 0
        pdf.save()
        scribus.closeDoc()
    result['status'] = 'EXPORTED'
except Exception as error:
    result['status'] = 'NATIVE_EXECUTION_FAILED'
    result['error'] = type(error).__name__ + ': ' + str(error)
state.write_text(json.dumps(result))
'''.replace('SCRATCH_DIRECTORY', repr(str(scratch))))
    for directory, folders, files in os.walk(scratch):
        os.chown(directory, account.pw_uid, account.pw_gid)
        for name in files:
            os.chown(Path(directory) / name, account.pw_uid, account.pw_gid)
    environment = {
        'PATH': '/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin', 'LANG': 'C.UTF-8',
        'HOME': str(scratch / 'home'), 'XDG_CONFIG_HOME': str(scratch / 'home/.config'),
        'XDG_CACHE_HOME': str(scratch / 'home/.cache'),
        'XDG_DATA_HOME': str(scratch / 'home/.local/share'),
        'TMPDIR': str(scratch / 'tmp'), 'PREPRESS_HOST_FONTCONFIG': str(fontconfig),
        'OMP_NUM_THREADS': '1', 'OPENBLAS_NUM_THREADS': '1',
    }
    command = ['runuser', '-u', 'prepress-native', '--', 'env']
    command += [f'{key}={value}' for key, value in environment.items()]
    command += ['python3', str(guard), 'xvfb-run', '-a', executable, '-g', '-ns', '-py', str(script)]
    try:
        process = run_process_tree(command, env=environment, timeout=240)
        status, exported = native_result(process, scratch, removed_images)
        status['image_locations'] = read_locations(scratch, identifiers)
        return status, exported
    except subprocess.TimeoutExpired as error:
        native_timeout(error)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as error:
        raise NativeInfrastructureError('Scribus runtime failed: ' + str(error)) from error
