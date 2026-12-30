import json
import os
from pathlib import Path
import subprocess

from native import boards, records


def command(arguments, directory, timeout=150, plain=False):
    process = subprocess.run(['easyeda-pro', *arguments], capture_output=True, text=True,
                             timeout=timeout, env={**os.environ, 'XDG_CONFIG_HOME': str(directory / 'config')})
    log = directory / f'command-{len(list(directory.glob("command-*.txt"))):03d}.txt'
    log.write_text(process.stdout + '\nSTDERR\n' + process.stderr)
    if process.returncode:
        raise RuntimeError(f'EasyEDA command failed ({process.returncode}); {log}: {process.stdout[-2000:]} {process.stderr[-1000:]}')
    if plain:
        return process.stdout
    decoder = json.JSONDecoder()
    response = None
    for position, character in enumerate(process.stdout):
        if character != '{':
            continue
        try:
            candidate, length = decoder.raw_decode(process.stdout[position:])
        except json.JSONDecodeError:
            continue
        if isinstance(candidate, dict) and 'ok' in candidate:
            response = candidate
            break
    if response is None or not response['ok']:
        raise RuntimeError(f'EasyEDA bridge failure; {log}: {response!r}')
    return response['value']


def invoke(session, code, directory, timeout=240):
    source = directory / f'invoke-{len(list(directory.glob("invoke-*.js"))):03d}.js'
    source.write_text(code)
    return command(['invoke', '--session', str(session), '--code-file', str(source), '--timeout', str(timeout * 1000)], directory, timeout + 30)


def inspect_in_editor(project_path, project, directory):
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'imported').mkdir(exist_ok=True)
    command(['--help'], directory, plain=True)
    command(['open', '--help'], directory, plain=True)
    command(['invoke', '--help'], directory, plain=True)
    opened = command(['open', '--headless'], directory)
    session = opened.get('sessionId', opened.get('session', opened.get('id')))
    if session is None:
        raise RuntimeError(f'Unexpected native session result: {opened!r}')
    try:
        imported = invoke(session, f'''
const source = await eda.sys_FileSystem.readFileFromFileSystem({json.dumps(str(Path(project_path).resolve()))});
if (!source) throw new Error('Cannot read project');
const info = await eda.sys_FileManager.importProjectByProjectFile(source, 'EasyEDA Pro', undefined,
  {{operation: 'Offline Client Local Path', folderPath: {json.dumps(str(directory / 'imported'))}, fileFormat: 'eprj3'}});
if (!info) throw new Error('Native import returned no project');
const opened = await eda.dmt_Project.openProject(info.uuid);
if (!opened) throw new Error('Native open failed');
await eda.dmt_Project.waitForReady(info.uuid, 60000);
return {{info, boards: await eda.dmt_Board.getAllBoardsInfo()}};
''', directory)
        findings = {'import': imported, 'boards': {}, 'schematics': {}}
        relevant_boards = [document for label, document in boards(project).items() if label in {'Arm', 'Hand'}]
        if len(relevant_boards) < 2:
            relevant_boards = sorted((doc for doc in project.values() if doc['head']['docType'] == 'PCB'),
                                     key=lambda doc: doc['head']['uuid'])[:2]
        board_ids = {records(doc, 'META').get('META', {}).get('board') for doc in relevant_boards}
        relevant_schematics = sorted((doc for doc in project.values() if doc['head']['docType'] == 'SCH'
                                     and records(doc, 'META').get('META', {}).get('board') in board_ids),
                                    key=lambda doc: doc['head']['uuid'])[:2]
        for document in relevant_boards + relevant_schematics:
            identity = document['head']['uuid']
            kind = document['head']['docType']
            if kind not in {'PCB', 'SCH'}:
                continue
            if kind == 'PCB':
                code = f'''
const tab = await eda.dmt_EditorControl.openDocument({json.dumps(identity)});
if (!tab || !await eda.dmt_EditorControl.waitForDocumentReady(tab, 60000)) throw new Error('PCB did not become ready');
const netlist = await eda.pcb_Net.getNetlist();
const drc = await eda.pcb_Drc.check(true, false, true);
const components = await eda.pcb_PrimitiveComponent.getAll();
return {{netlist, drc, components: components.length}};
'''
                findings['boards'][identity] = invoke(session, code, directory)
            else:
                pages = [doc['head']['uuid'] for doc in project.values() if doc['head']['docType'] == 'SCH_PAGE'
                         and doc['records'].get(('META', 'META'), {}).get('schematic') == identity]
                if not pages:
                    findings['schematics'][identity] = {'missing_pages': True}
                    continue
                code = f'''
const tab = await eda.dmt_EditorControl.openDocument({json.dumps(pages[0])});
if (!tab || !await eda.dmt_EditorControl.waitForDocumentReady(tab, 60000)) throw new Error('Schematic did not become ready');
return {{netlist: await eda.sch_Netlist.getNetlist()}};
'''
                findings['schematics'][identity] = invoke(session, code, directory)
        (directory / 'native-inspection.json').write_text(json.dumps(findings, ensure_ascii=False, indent=2))
        return findings
    finally:
        command(['session', 'close', '--session', str(session), '--destroy'], directory)
