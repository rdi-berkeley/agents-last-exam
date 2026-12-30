import json
import math
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import uuid

from editor_netlist import reconcile_editor_netlists
from native import documents, records


class NativeInspectionError(RuntimeError):
    pass


def layer_identifier(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return int(number) if math.isfinite(number) and number.is_integer() else None


def physical_stack_references(filename):
    boards = {}
    for identifier, rows in documents(filename).items():
        if rows[0][1].get('docType') != 'PCB':
            continue
        references = []
        for header, body in records(rows, 'LAYER_PHYS'):
            raw = header.get('id')
            try:
                key = json.loads(raw) if isinstance(raw, str) else raw
            except json.JSONDecodeError:
                key = None
            layer = layer_identifier(key[1]) if isinstance(key, list) and len(key) == 2 and key[0] == 'LAYER_PHYS' else None
            references.append({'record': str(raw)[:200], 'layer_id': layer})
        boards[identifier] = references
    return boards


def check_physical_stack(references, layers):
    if not isinstance(layers, list) or not layers:
        raise NativeInspectionError(f'Native layer inventory is unavailable: {str(layers)[:2000]}')
    identifiers = set()
    for layer in layers:
        identifier = layer_identifier(layer.get('id')) if isinstance(layer, dict) else None
        if identifier is None:
            raise NativeInspectionError(f'Native layer inventory contains an invalid identifier: {str(layer)[:2000]}')
        identifiers.add(identifier)
    errors = []
    for reference in references:
        if reference['layer_id'] is None:
            errors.append({**reference, 'reason': 'LAYER_PHYS record does not identify a numeric native layer.'})
        elif reference['layer_id'] not in identifiers:
            errors.append({**reference, 'reason': 'Physical-stack layer has no definition in the opened PCB layer inventory; its material layer type cannot be resolved.'})
    return {'name': 'physical_stack_layer_references', 'passed': not errors,
            'checked_record_count': len(references), 'editor_layer_ids': sorted(identifiers),
            'error_count': len(errors), 'errors': errors[:32], 'omitted_error_count': max(0, len(errors) - 32),
            'basis': 'Required editable native PCB and documented manufacturable stack. Physical-stack references must resolve to actual native layers; editor-provided defaults are accepted.'}


def client_value(completed, operation):
    if completed.returncode:
        raise NativeInspectionError(f'Native editor operation {operation} exited {completed.returncode}: {completed.stdout[:2000]} {completed.stderr[:2000]}')
    try:
        envelope = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise NativeInspectionError(f'Native editor operation {operation} returned invalid JSON: {completed.stdout[:2000]} {completed.stderr[:2000]}') from error
    if not isinstance(envelope, dict) or envelope.get('ok') is not True or 'value' not in envelope:
        raise NativeInspectionError(f'Native editor operation {operation} did not return a successful result: {str(envelope)[:3000]} {completed.stderr[:2000]}')
    return envelope['value']


def validate_drc_result(response, board):
    reason = None
    if not isinstance(response, dict):
        reason = 'missing detailed-check response envelope'
    elif response.get('check_error') is not None or response.get('status_error') is not None:
        reason = 'native DRC or completion-status call failed'
    elif not isinstance(response.get('drc'), list):
        reason = 'detailed DRC did not return the documented array'
    else:
        completion = response.get('completion')
        if not isinstance(completion, dict):
            reason = 'native DRC completion status is unavailable'
        elif completion.get('state') not in ('passed', 'failed'):
            reason = 'native DRC has not completed'
        elif type(completion.get('failedItems')) is not int or completion['failedItems'] != 0:
            reason = 'native DRC has failed or unaccounted rules'
        elif type(completion.get('totalCount')) is not int or completion['totalCount'] < 0:
            reason = 'native DRC violation count is invalid'
        elif not isinstance(completion.get('violations'), list) or len(completion['violations']) != completion['totalCount']:
            reason = 'native DRC violation details do not account for the completed count'
        elif any(not isinstance(violation, dict) or not isinstance(violation.get('explanation'), str) or not isinstance(violation.get('globalIndex'), str) for violation in completion['violations']):
            reason = 'native DRC violation records are malformed'
        elif (completion['state'] == 'passed') != (completion['totalCount'] == 0):
            reason = 'native DRC status does not establish a clean check or actual violations'
        elif bool(response['drc']) != bool(completion['totalCount']):
            reason = 'detailed DRC and completion status disagree on whether violations exist'
    if reason:
        diagnostics = response
        if isinstance(response, dict):
            completion = response.get('completion')
            diagnostics = {
                'check_error': json.dumps(response.get('check_error'), ensure_ascii=False)[:2000],
                'status_error': json.dumps(response.get('status_error'), ensure_ascii=False)[:2000],
                'completion': {key: completion.get(key) for key in ('state', 'totalCount', 'failedItems', 'checkedAt')} if isinstance(completion, dict) else completion,
                'drc_type': type(response.get('drc')).__name__,
                'response_excerpt': json.dumps(response, ensure_ascii=False)[:1000],
            }
        raise NativeInspectionError(f'Native DRC inspection failed for {board}: {reason}; diagnostics={json.dumps(diagnostics, ensure_ascii=False)[:6000]}')
    return completion


def select_drc_diagnostics(response, completion):
    selected = completion['violations'][:32]
    identifiers = {violation['globalIndex'] for violation in selected}
    detailed = {}
    pending = list(response['drc'])
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            identifier = node.get('globalIndex')
            if isinstance(identifier, str) and identifier in identifiers:
                detailed[identifier] = node
            for key in ('list', 'children'):
                if isinstance(node.get(key), list):
                    pending.extend(node[key])
    return [json.dumps(detailed.get(violation['globalIndex'], violation), ensure_ascii=False)[:2000] for violation in selected]


def inspect_project(invoke, readable_native, project_folder, evidence):
    stack_references = physical_stack_references(readable_native)
    code = 'const file = await eda.sys_FileSystem.readFileFromFileSystem(' + json.dumps(str(readable_native)) + "); if (!file || file.size !== " + str(readable_native.stat().st_size) + ") throw new Error('Native file read failed or returned a wrong-size payload');\n"
    code += "const project = await eda.sys_FileManager.importProjectByProjectFile(file, 'EasyEDA Pro', {}, {operation:'Offline Client Local Path', folderPath:" + json.dumps(str(project_folder)) + ", fileFormat:'eprj3'});\n"
    code += "if (!project?.uuid) throw new Error('Native import returned no project'); await eda.dmt_Project.openProject(project.uuid); if (!await eda.dmt_Project.waitForReady(project.uuid,30000)) throw new Error('Project did not become ready'); return {boards:await eda.dmt_Pcb.getAllPcbsInfo(),pages:await eda.dmt_Schematic.getAllSchematicPagesInfo()};"
    project = invoke('import', code, 120)
    if not isinstance(project, dict) or any(not isinstance(project.get(key), list) for key in ('boards', 'pages')):
        raise NativeInspectionError(f'Native project inventory is unavailable: {str(project)[:2000]}')
    for document in project['boards'] + project['pages']:
        if not isinstance(document, dict) or not isinstance(document.get('uuid'), str) or not document['uuid']:
            raise NativeInspectionError(f'Native project inventory contains an invalid document: {str(document)[:2000]}')
    for index, page in enumerate(project['pages'][:8]):
        ready = invoke(f'schematic-{index}', 'const tab = await eda.dmt_EditorControl.openDocument(' + json.dumps(page['uuid']) + "); if (!await eda.dmt_EditorControl.waitForDocumentReady(tab,30000)) throw new Error('Schematic did not become ready'); return true;", 45)
        if ready is not True:
            raise NativeInspectionError(f'Native schematic {page["uuid"]} readiness was not confirmed: {ready!r}')
    result = {'pcb_count': len(project['boards']), 'schematic_page_count': len(project['pages']), 'active_rule_results': [], 'surface_exports': []}

    def read_netlist(label, code, filename):
        netlist = invoke(label, code, 45)
        if not isinstance(netlist, str):
            raise NativeInspectionError(f'Native {label} did not return netlist text: {str(netlist)[:2000]}')
        try:
            parsed = json.loads(netlist)
        except json.JSONDecodeError as error:
            raise NativeInspectionError(f'Native {label} returned invalid netlist JSON: {netlist[:2000]}') from error
        if not isinstance(parsed, dict) or not isinstance(parsed.get('components'), dict):
            raise NativeInspectionError(f'Native {label} did not return a component inventory: {netlist[:2000]}')
        (evidence / filename).write_text(netlist)
        return netlist

    if project['pages']:
        schematic_netlist = read_netlist('schematic-netlist', 'return await eda.sch_Netlist.getNetlist();', 'editor-schematic.enet')
    for index, board in enumerate(project['boards'][:3]):
        if board['uuid'] not in stack_references:
            raise NativeInspectionError(f'Imported PCB identity is absent from the inspected archive: {board["uuid"]}')
        code = 'const tab = await eda.dmt_EditorControl.openDocument(' + json.dumps(board['uuid']) + "); if (!await eda.dmt_EditorControl.waitForDocumentReady(tab,30000)) throw new Error('PCB did not become ready');\n"
        layers = invoke(f'board-{index}-stack', code + 'return await eda.pcb_Layer.getAllLayers();', 45)
        stack_check = check_physical_stack(stack_references[board['uuid']], layers)
        stack_path = evidence / f'native-board-{index}-stack.json'
        stack_path.write_text(json.dumps({'references': stack_references[board['uuid']], 'editor_layers': layers, 'check': stack_check}, indent=2, ensure_ascii=False), encoding='utf-8')
        if not stack_check['passed']:
            result['active_rule_results'].append({
                'board': board.get('name', board['uuid']), 'execution_completed': False,
                'candidate_structure_check': stack_check, 'diagnostics_file': str(stack_path),
                'drc_not_run_reason': 'Confirmed invalid native physical stack: unresolved or malformed LAYER_PHYS references. Native DRC requires these layer definitions and cannot inspect this stack. This is an explicit candidate structural failure, not a clean check, an enumerated DRC violation, or an inferred tool failure. The submission is not repaired. Independent netlist inspection continues; judge each existing criterion on its own requirements without automatically penalizing unrelated electrical evidence.',
            })
        else:
            code = '''const failure = error => ({name: error?.name, message: String(error?.message ?? error), code: error?.code, details: error?.details, stack: error?.stack});
const result = {drc: null, completion: null, check_error: null, status_error: null};
try { result.drc = await eda.pcb_Drc.check(true,false,true); } catch (error) { result.check_error = failure(error); }
try { result.completion = await eda.pcb_Drc.getDrcResult(); } catch (error) { result.status_error = failure(error); }
'''
            # The client returns at most 8 MiB; a board with many findings exceeds it. Hand the result over as a file.
            drc_path = project_folder / f'inspected-board-{index}-drc.json'
            code += "const file = new File([JSON.stringify(result)], 'drc.json', {type:'application/json'}); if (!await eda.sys_FileSystem.saveFileToFileSystem(" + json.dumps(str(drc_path)) + ",file)) throw new Error('Native DRC result could not be saved'); return {bytes:file.size};"
            saved = invoke(f'board-{index}-drc', code, 120)
            if not isinstance(saved, dict) or saved.get('bytes') != drc_path.stat().st_size:
                raise NativeInspectionError(f'Native DRC result size was not confirmed: {saved!r}')
            response = json.loads(drc_path.read_text(encoding='utf-8'))
            diagnostic_path = evidence / f'native-board-{index}-drc.json'
            diagnostic_path.write_text(json.dumps(response, indent=2, ensure_ascii=False), encoding='utf-8')
            completion = validate_drc_result(response, board.get('name', board['uuid']))
            violations = completion['violations']
            result['active_rule_results'].append({
                'board': board.get('name', board['uuid']),
                'execution_completed': True,
                'candidate_structure_check': stack_check,
                'drc': select_drc_diagnostics(response, completion),
                'completion': {key: completion[key] for key in ('state', 'totalCount', 'failedItems', 'checkedAt') if key in completion},
                'state_semantics': 'Execution completed with zero failed rules. State passed means no rule violations; state failed means completed with the listed rule findings, not a failed invocation. Evaluate those findings with the independent netlist reconciliation; do not treat aliases alone as topology errors.',
                'diagnostics_file': str(diagnostic_path),
                'diagnostic_selection': 'First 32 completed violations matched by globalIndex to original grouped details, preserving rule names and explanations; at most 2000 characters each. Full response retained in diagnostics_file.',
                'omitted_violation_count': max(0, len(violations) - 32),
            })
        print('Independent active-rule result:', json.dumps(result['active_rule_results'][-1], ensure_ascii=False), flush=True)
        export_path = project_folder / f'inspected-board-{index}-surfaces.zip'
        code = "const file = await eda.pcb_ManufactureData.getGerberFile('inspection', false, undefined, undefined, {metallicDrillingInformation:true, nonMetallicDrillingInformation:true, drillTable:false, flyingProbeTestingFile:false}, [3,4,5,6,11].map(layerId => ({layerId, isMirror:false}))); if (!file || !file.size) throw new Error('Native surface export returned no data'); if (!await eda.sys_FileSystem.saveFileToFileSystem(" + json.dumps(str(export_path)) + ",file)) throw new Error('Native surface export could not be saved'); return {bytes:file.size};"
        exported = invoke(f'board-{index}-surfaces', code, 120)
        if not isinstance(exported, dict) or exported.get('bytes') != export_path.stat().st_size:
            raise NativeInspectionError(f'Native surface export size was not confirmed: {exported!r}')
        retained = evidence / export_path.name
        shutil.copyfile(export_path, retained)
        result['surface_exports'].append(str(retained.resolve()))
        netlist = read_netlist(f'board-{index}-netlist', 'return await eda.pcb_Net.getNetlist();', f'editor-board-{index}.enet')
        if project['pages']:
            result['active_rule_results'][-1]['editor_netlist_reconciliation'] = reconcile_editor_netlists(schematic_netlist, netlist)
    print('Independent native-editor readback:', json.dumps(result, ensure_ascii=False), flush=True)
    return result


def inspect_with_client(filename):
    account = pwd.getpwnam('user')
    working = Path('/home/user/work') / ('verify-native-' + uuid.uuid4().hex)
    working.mkdir()
    os.chown(working, account.pw_uid, account.pw_gid)
    project_folder = working / 'project'
    project_folder.mkdir()
    os.chown(project_folder, account.pw_uid, account.pw_gid)
    readable_native = working / 'B2_Revised.epro2'
    shutil.copyfile(filename, readable_native)
    os.chown(readable_native, account.pw_uid, account.pw_gid)
    readable_native.chmod(0o600)

    def command(arguments, timeout=150):
        try:
            completed = subprocess.run(['runuser', '-u', 'user', '--', 'easyeda-pro', *arguments], capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise NativeInspectionError(f'Native editor operation {arguments[:2]} could not complete: {error}; stdout={getattr(error, "stdout", None)!r}; stderr={getattr(error, "stderr", None)!r}') from error
        return client_value(completed, arguments[:2])

    opened = command(['open', '--headless'])
    if not isinstance(opened, dict) or not isinstance(opened.get('sessionId'), str) or not opened['sessionId']:
        raise NativeInspectionError(f'Native editor did not return a session identity: {str(opened)[:2000]}')
    session = opened['sessionId']

    def invoke(label, code, seconds=90):
        code_path = working / (label + '.js')
        code_path.write_text(code)
        os.chown(code_path, account.pw_uid, account.pw_gid)
        print('Native inspection step:', label, flush=True)
        try:
            return command(['invoke', '--session', session, '--ext-uuid', 'eda', '--code-file', str(code_path), '--timeout', str(seconds * 1000)], timeout=seconds + 30)
        except Exception as error:
            error.add_note(f'Native inspection step: {label}')
            raise

    failure = None
    try:
        return inspect_project(invoke, readable_native, project_folder, Path('evidence'))
    except BaseException as error:
        failure = error
        raise
    finally:
        try:
            command(['session', 'close', '--session', session, '--destroy'], timeout=40)
        except Exception as error:
            if failure is None:
                raise
            failure.add_note(f'Native session cleanup also failed: {error!r}')
