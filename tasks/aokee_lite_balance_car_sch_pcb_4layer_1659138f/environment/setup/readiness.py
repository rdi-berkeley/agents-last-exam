import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import zipfile


def command(*arguments, timeout=30):
    cache = Path.home() / '.cache'
    with tempfile.TemporaryFile(mode='w+', dir=cache) as stdout, tempfile.TemporaryFile(mode='w+', dir=cache) as stderr:
        process = subprocess.run(['easyeda-pro', *arguments], stdout=stdout, stderr=stderr, text=True, timeout=timeout)
        stdout.seek(0)
        try:
            envelope = json.load(stdout)
        except json.JSONDecodeError as error:
            raise RuntimeError('EasyEDA readiness: CLI did not return a JSON response') from error
    if process.returncode or not envelope.get('ok'):
        failure = envelope.get('error') or {}
        raise RuntimeError(f"EasyEDA readiness: {failure.get('code', 'CLI_ERROR')}: {failure.get('message', 'CLI command failed')}")
    return envelope.get('value')


def exported_edits(path, marker='READINESS'):
    found = set()
    decoder = json.JSONDecoder()
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if not name.endswith(('.epru', '.esch', '.esch2', '.esch3', '.epcb', '.epcb2', '.epcb3')):
                continue
            document_type = None
            for line in archive.read(name).decode('utf-8-sig').splitlines():
                if not line.strip():
                    continue
                outer, inner = line.split('||', 1)
                header = json.loads(outer)
                inner = inner.strip()
                value = None if inner in ('', '|', '""', '""|') else decoder.raw_decode(inner)[0]
                if header['type'] in ('DOCHEAD', 'DOCTYPE'):
                    document_type = value['docType']
                elif header['type'] == 'EDIT_HEAD':
                    document_type = None
                elif document_type in ('SCH_PAGE', 'PCB') and marker in json.dumps(value):
                    found.add(document_type)
    return found


def readiness_script(project_name, output):
    return '''
        async function openReady(open, waitForReady, timeout, label) {
            const deadline = Date.now() + timeout;
            let opened;
            while (Date.now() < deadline) {
                if (!opened) opened = await open();
                const waitBudget = deadline - Date.now();
                if (opened && waitBudget > 0 && await waitForReady(opened, Math.min(2500, waitBudget))) return opened;
                const remaining = deadline - Date.now();
                if (remaining > 0) await new Promise(resolve => setTimeout(resolve, Math.min(200, remaining)));
            }
            throw new Error(label + (opened ? ' not ready within ' : ' open failed within ') + timeout + 'ms');
        }
        const project = await eda.dmt_Project.createProject(PROJECT_NAME);
        if (!project) throw new Error('project creation failed');
        await openReady(() => eda.dmt_Project.openProject(project),
            (openedProject, timeout) => eda.dmt_Project.waitForReady(project, timeout), 30000, 'project');
        const schematic = await eda.dmt_Schematic.createSchematic();
        const sheet = await eda.dmt_Schematic.createSchematicPage(schematic);
        const pcb = await eda.dmt_Pcb.createPcb();
        if (!sheet || !pcb) throw new Error('document creation failed');
        await openReady(() => eda.dmt_EditorControl.openDocument(sheet),
            (tab, timeout) => eda.dmt_EditorControl.waitForDocumentReady(tab, timeout), 15000, 'schematic');
        if (!await eda.sch_PrimitiveWire.create([0,0,50,0], 'READINESS')) throw new Error('schematic edit failed');
        if (!await eda.sch_Document.save()) throw new Error('schematic save failed');
        await openReady(() => eda.dmt_EditorControl.openDocument(pcb),
            (tab, timeout) => eda.dmt_EditorControl.waitForDocumentReady(tab, timeout), 15000, 'PCB');
        if (!await eda.pcb_PrimitiveLine.create('READINESS', 1, 0, 0, 100, 0, 10)) throw new Error('PCB edit failed');
        if (!await eda.pcb_Document.save()) throw new Error('PCB save failed');
        const exported = await eda.sys_FileManager.getProjectFile('readiness', undefined, 'epro2');
        if (!exported || !exported.size) throw new Error('project export failed');
        if (!await eda.sys_FileSystem.saveFileToFileSystem(OUTPUT_PATH, exported)) throw new Error('export write failed');
        return {created:true, edited:true, exported:true};
    '''.replace('PROJECT_NAME', json.dumps(project_name)).replace('OUTPUT_PATH', json.dumps(str(output)))


def main():
    cache = Path.home() / '.cache'
    cache.mkdir(exist_ok=True)
    session = None
    project_name = f'ale-readiness-{time.time_ns()}'
    with tempfile.TemporaryDirectory(prefix='ale-readiness-', dir=cache) as directory:
        output = Path(directory) / 'readiness.epro2'
        try:
            opened = command('open', '--headless')
            session = str(opened['sessionId'])
            source = Path(directory) / 'check.js'
            source.write_text(readiness_script(project_name, output))
            command('invoke', '--session', session, '--code-file', str(source), '--timeout', '95000', timeout=105)
            found = exported_edits(output)
            if 'SCH_PAGE' not in found:
                raise RuntimeError('EasyEDA readiness: exported schematic edit missing')
            if 'PCB' not in found:
                raise RuntimeError('EasyEDA readiness: exported PCB edit missing')
            print('EasyEDA readiness passed as user: create, open, schematic/PCB edit, native export.')
        finally:
            if session is not None:
                command('session', 'close', '--session', session, '--destroy', timeout=10)
            command('stop', timeout=10)
            project_root = Path.home() / 'Documents/EasyEDA-Pro/projects'
            if project_root.is_dir():
                for path in project_root.glob(f'{project_name}*'):
                    if path.is_dir():
                        shutil.rmtree(path)
                    else:
                        path.unlink()


if __name__ == '__main__':
    main()
