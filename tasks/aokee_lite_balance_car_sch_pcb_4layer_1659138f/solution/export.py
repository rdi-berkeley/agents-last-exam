from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import time

from PIL import Image
import fitz
from Xlib import X, display
from Xlib.ext import composite
from receiver import replace_receiver
from oscillator import correct_rtc


def command(*arguments, timeout=120):
    with tempfile.TemporaryFile(mode='w+', dir=Path.home() / '.cache') as stdout, tempfile.TemporaryFile(mode='w+', dir=Path.home() / '.cache') as stderr:
        process = subprocess.run(['easyeda-pro', *arguments], stdout=stdout, stderr=stderr, text=True, timeout=timeout)
        stdout.seek(0)
        envelope = json.load(stdout)
    if process.returncode or not envelope.get('ok'):
        raise RuntimeError(f"EasyEDA native release failed: {envelope.get('error')}")
    return envelope.get('value')


def capture_results(destination):
    connection = display.Display()
    try:
        windows = []
        pending = [connection.screen().root]
        for depth in range(3):
            children = [child for parent in pending for child in parent.query_tree().children]
            for window in children:
                classes = window.get_wm_class() or ()
                if any('easyeda' in value.lower() for value in classes):
                    geometry = window.get_geometry()
                    if geometry.width > 400 and geometry.height > 300:
                        windows.append((geometry.width * geometry.height, window))
            pending = children
        if not windows:
            raise RuntimeError('Native check result window not found')
        window = max(windows, key=lambda item: item[0])[1]
        pixmap = window.composite_name_window_pixmap()
        try:
            geometry = pixmap.get_geometry()
            data = pixmap.get_image(0, 0, geometry.width, geometry.height, X.ZPixmap, 0xffffffff)
            Image.frombytes('RGB', (geometry.width, geometry.height), data.data, 'raw', 'BGRX').save(destination)
        finally:
            pixmap.free()
    finally:
        connection.close()


PRELUDE = '''
async function waitReady(check, label) {
    const deadline = Date.now() + 30000;
    while (Date.now() < deadline) {
        if (await check(Math.min(2500, deadline - Date.now()))) return;
        await new Promise(resolve => setTimeout(resolve, 200));
    }
    throw new Error(label + ' not ready');
}
await waitReady(timeout => eda.dmt_Project.waitForReady(undefined, timeout), 'Project');
const exports = [];
async function save(file) {
    if (!file || !file.size) throw new Error('Empty native export');
    if (!await eda.sys_FileSystem.saveFileToFileSystem('/home/user/output/' + file.name, file)) throw new Error('Export write failed');
    exports.push({name:file.name, size:file.size});
}
async function openReady(uuid) {
    const tab = await eda.dmt_EditorControl.openDocument(uuid);
    if (!tab) throw new Error('Document open failed');
    await waitReady(timeout => eda.dmt_EditorControl.waitForDocumentReady(tab, timeout), 'Document');
}
'''

SCHEMATIC = PRELUDE + '''
const schematics = await eda.dmt_Schematic.getAllSchematicsInfo();
if (schematics.length !== 1) throw new Error('Unexpected reference schematic count');
await openReady(schematics[0].page[0].uuid);
await save(await eda.sch_ManufactureData.getNetlistFile(undefined, 'PADS'));
await save(await eda.sch_ManufactureData.getBomFile(undefined, 'xlsx'));
const pdf = await eda.sch_ManufactureData.getExportDocumentFile(undefined, 'PDF', undefined, 'Current Schematic', {outputMethod:'Merged sheet'});
if (!pdf || !pdf.name) throw new Error('Missing native PDF export name');
const pdfPages = [];
for (const page of schematics[0].page) {
    await openReady(page.uuid);
    const image = await eda.sch_ManufactureData.getExportDocumentFile(undefined, 'PNG',
        {size:{width:594, height:420, unit:'mm'}}, 'Current Schematic Page');
    if (!image || !image.size) throw new Error('Empty native schematic image');
    const path = RASTER_DIRECTORY + '/' + pdfPages.length + '.png';
    if (!await eda.sys_FileSystem.saveFileToFileSystem(path, image)) throw new Error('Schematic image write failed');
    pdfPages.push(path);
}
await openReady(schematics[0].page[0].uuid);
const checks = await eda.sch_Drc.check(true, true, true);
return {exports, checks, pdfName:pdf.name, pdfPages};
'''

PCB = PRELUDE + '''
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
if (pcbs.length !== 1) throw new Error('Unexpected reference PCB count');
await openReady(pcbs[0].uuid);
await eda.pcb_Document.importChanges(undefined, true);
await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
await eda.pcb_Document.save();
await save(await eda.pcb_ManufactureData.getGerberFile(undefined, false, 'mm', undefined,
    {metallicDrillingInformation:true, nonMetallicDrillingInformation:true, drillTable:true, flyingProbeTestingFile:true}));
const checks = await eda.pcb_Drc.checkDetailed();
const displayChecks = await eda.pcb_Drc.check(true, true, true);
await save(await eda.sys_FileManager.getProjectFile(undefined, undefined, 'epro2'));
return {exports, checks, displayChecks};
'''


def write_schematic_pdf(images, destination):
    if not images:
        raise RuntimeError('No native schematic images')
    with fitz.open() as document:
        for path in images:
            with Image.open(path) as image:
                image.load()
                width, height = image.size
            page = document.new_page(width=width / 2, height=height / 2)
            page.insert_image(page.rect, filename=str(path))
        document.save(destination, deflate=True)


def main():
    root = Path('/home/user/output')
    source = Path('assets/candidate-source.epro2')
    cache = Path.home() / '.cache'
    cache.mkdir(exist_ok=True)
    manifest = {'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(), 'exports': []}
    session = None
    primary_error = None
    with tempfile.TemporaryDirectory(prefix='oracle-native-', dir=cache) as temporary:
        working = Path(temporary)
        project = working / source.name
        receiver_project = working / 'receiver.epro2'
        replace_receiver(source, receiver_project, json.loads(Path('assets/silkscreen-adjustments.json').read_text()))
        correct_rtc(receiver_project, project)
        try:
            opened = command('open')
            session = str(opened['sessionId'])
            command('activate')
            imported = working / 'imported'
            imported.mkdir()
            import_code = working / 'import.js'
            import_code.write_text('''
const file = await eda.sys_FileSystem.readFileFromFileSystem(SOURCE_PATH);
if (!file || !file.size) throw new Error('Missing native candidate source');
const project = await eda.sys_FileManager.importProjectByProjectFile(file, 'EasyEDA Pro', undefined,
    {operation: 'Offline Client Local Path', folderPath: DESTINATION_PATH, fileFormat: 'EPRJ3'});
if (!project || !await eda.dmt_Project.openProject(project.uuid)) throw new Error('Native candidate import failed');
if (!await eda.dmt_Project.waitForReady(project.uuid, 30000)) throw new Error('Native candidate not ready');
return {opened: true};
'''.replace('SOURCE_PATH', json.dumps(str(project))).replace('DESTINATION_PATH', json.dumps(str(imported))))
            command('invoke', '--session', session, '--timeout', '95000', '--code-file', str(import_code))
            for label, script in [('ERC', SCHEMATIC), ('PCB-DRC', PCB)]:
                code = working / f'{label}.js'
                pages = working / 'schematic-pages'
                pages.mkdir(exist_ok=True)
                code.write_text(script.replace('RASTER_DIRECTORY', json.dumps(str(pages))))
                result = command('invoke', '--session', session, '--timeout', '180000', '--code-file', str(code), timeout=210)
                if label == 'ERC':
                    pdf = root / Path(result.pop('pdfName')).name
                    write_schematic_pdf(result.pop('pdfPages'), pdf)
                    result['exports'].append({'name': pdf.name, 'size': pdf.stat().st_size})
                    if not isinstance(result['checks'], list):
                        raise RuntimeError('Unexpected native ERC result')
                    counts = Counter(item['type'] for item in result['checks'])
                    prefix = f"Fatal errors: {counts['fatal']}\nErrors: {counts['error']}\nWarnings: {counts['warn']}\nInformation: {counts['info']}\n"
                else:
                    if result['checks']['state'] not in ('passed', 'failed'):
                        raise RuntimeError('Native PCB DRC did not finish')
                    prefix = f"State: {result['checks']['state']}\nTotal violations: {result['checks']['totalCount']}\n"
                (root / f'{label}-results.txt').write_text(prefix + json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
                time.sleep(2)
                capture_results(root / f'{label}-results.png')
                manifest['exports'].extend(result['exports'])
            for exported in manifest['exports']:
                exported['sha256'] = hashlib.sha256((root / exported['name']).read_bytes()).hexdigest()
            (root / 'native-export-manifest.json').write_text(json.dumps(manifest, indent=2))
        except Exception as error:
            primary_error = error
            raise
        finally:
            cleanup_errors = []
            if session is not None:
                try:
                    command('session', 'close', '--session', session, '--destroy', timeout=15)
                except Exception as error:
                    cleanup_errors.append(error)
            try:
                command('stop', timeout=15)
            except Exception as error:
                cleanup_errors.append(error)
            if cleanup_errors:
                if primary_error is not None:
                    primary_error.add_note('Cleanup also failed: ' + '; '.join(str(error) for error in cleanup_errors))
                else:
                    raise ExceptionGroup('Native release cleanup failed', cleanup_errors)


if __name__ == '__main__':
    main()
