import json
import os
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


class NativeRejection(RuntimeError):
    """The application responded but rejected candidate content."""


def reply_value(reply):
    if reply['ok']:
        return reply['value']
    message = str(reply.get('error'))
    # Only classify explicit document failures. CLI timeouts, missing protocols,
    # licensing, session/service errors and unexpected API results are infrastructure.
    detail = re.sub(r'[_-]', ' ', message.casefold())
    content_error = (
        r'native document did not (?:open|activate|become active)|project documents did not finish loading|'
        r'(?:invalid|unsupported|corrupt(?:ed)?|malformed|rejected) (?:project|document|eprj2)|'
        r'(?:failed to|cannot|could not|unable to) (?:open|load|activate|parse) (?:the )?(?:project|document|eprj2)|'
        r'(?:project|document) (?:open |load |activation )?(?:failed|rejected|is corrupt|is invalid)|'
        r'sqlite (?:corrupt|notadb)|database disk image is malformed|file is not a database|'
        r'(?:无法打开|无法加载|无效的)(?:工程|项目|文档)|(?:工程|项目|文档)(?:打开失败|加载失败|已损坏)'
    )
    if (re.search(content_error, detail) and
            not re.search(r'licen[cs]e|permission denied|eacces|enospc|connection refused|service unavailable|授权', detail)):
        raise NativeRejection(message)
    raise RuntimeError('Native application inspection failed: ' + message)


def native_check_code(document_uuid, checker):
    return (
        'const documentUuid = ' + json.dumps(document_uuid) + '; '
        'const tabId = await eda.dmt_EditorControl.openDocument(documentUuid); '
        'if (!tabId) throw new Error("Native document did not open"); '
        'if (!await eda.dmt_EditorControl.activateDocument(tabId)) '
        'throw new Error("Native document did not activate"); '
        'await new Promise(resolve => setTimeout(resolve, 1000)); '
        'for (let attempt = 0; attempt < 40; attempt++) { '
        'const current = await eda.dmt_SelectControl.getCurrentDocumentInfo(); '
        'if (current?.uuid === documentUuid && current?.tabId === tabId) '
        'return await eda.' + checker + '.check(true, false, true); '
        'await new Promise(resolve => setTimeout(resolve, 500)); '
        '} throw new Error("Native document did not become active");'
    )


def inspect_documents(boards, check_document):
    pcb_boards = [board for board in boards if (board.get('pcb') or {}).get('uuid')]
    if len(pcb_boards) != 1:
        return {'opened': bool(boards), 'board_count': len(boards), 'schematic_pages': 0,
                'schematic_page_uuids': [], 'pcb_count': len(pcb_boards),
                'native_drc': [], 'native_erc': [], 'erc_pages': []}
    selected = pcb_boards[0]
    drc = check_document(selected['pcb']['uuid'], 'pcb_Drc')
    if not isinstance(drc, list):
        raise RuntimeError('Native DRC did not return its documented detailed-result array')
    pages = (selected.get('schematic') or {}).get('page', [])
    if not isinstance(pages, list) or any(not isinstance(page, dict) or not isinstance(page.get('uuid'), str) or not page['uuid'] for page in pages):
        raise NativeRejection('Native project has an unreadable schematic page')
    erc, erc_pages, finding_indices = [], [], {}
    for page in sorted(pages, key=lambda item: item['uuid']):
        try:
            findings = check_document(page['uuid'], 'sch_Drc')
        except NativeRejection as error:
            error.partial_checks = {'native_drc': drc, 'native_erc': erc, 'erc_pages': erc_pages}
            raise
        if not isinstance(findings, list):
            raise RuntimeError('Native ERC did not return its documented detailed-result array')
        indices = []
        for finding in findings:
            key = json.dumps(finding, sort_keys=True)
            if key not in finding_indices:
                finding_indices[key] = len(erc)
                erc.append(finding)
            indices.append(finding_indices[key])
        erc_pages.append({'uuid': page['uuid'], 'finding_indices': indices})
    return {'opened': bool(boards), 'board_count': len(boards),
            'schematic_pages': len(pages), 'schematic_page_uuids': [page['uuid'] for page in pages],
            'pcb_count': len(pcb_boards), 'native_drc': drc, 'native_erc': erc, 'erc_pages': erc_pages}


def source_open_score(application, expected_pages):
    return float(application['opened'] and application['pcb_count'] == 1
                 and bool(application['schematic_pages'])
                 and set(application['schematic_page_uuids']) == set(expected_pages))


def open_project(path):
    account = pwd.getpwnam('user')
    root = Path(tempfile.mkdtemp(prefix='native-audit-', dir='/home/user/.cache/controller'))
    os.chown(root, account.pw_uid, account.pw_gid)
    source = root/'candidate.eprj2'
    shutil.copyfile(path, source)
    os.chown(source, account.pw_uid, account.pw_gid)
    environment = {key: value for key, value in os.environ.items() if key in {'PATH', 'DISPLAY', 'TMPDIR', 'TMP', 'TEMP', 'LANG', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'XDG_RUNTIME_DIR', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME'}}
    environment['DISPLAY'] = ':1'
    session = result = None
    document_count = 0

    def command(arguments, number):
        log = root/f'command-{number}.log'
        with log.open('w') as handle:
            process = subprocess.run(['runuser', '-u', 'user', '--', 'lceda-pro', *arguments],
                                     stdout=handle, stderr=subprocess.STDOUT, timeout=120, env=environment, cwd=root)
        replies = []
        for line in log.read_text(errors='replace').splitlines():
            if line.startswith('{"ok":'):
                replies.append(json.loads(line))
        if not replies:
            raise RuntimeError(f'Native application did not return its command protocol (exit {process.returncode})')
        return reply_value(replies[-1])

    try:
        opened = command(['open', '--path', str(source)], 1)
        session = opened['sessionId']
        code = 'for (let attempt=0; attempt<40; attempt++) { const boards=await eda.dmt_Board.getAllBoardsInfo(); if (Array.isArray(boards) && boards.length) return boards; await new Promise(resolve=>setTimeout(resolve,500)); } throw new Error("Project documents did not finish loading");'
        boards = command(['invoke', '--session', session, '--timeout', '30000', '--code', code], 2)
        def check_document(document_uuid, checker):
            nonlocal document_count
            document_count += 1
            code = native_check_code(document_uuid, checker)
            return command(['invoke', '--session', session, '--timeout', '90000', '--code', code], f'{checker}-{document_count}')
        result = inspect_documents(boards, check_document)
    finally:
        if session is not None:
            primary = sys.exc_info()[1] if result is None else None
            try:
                command(['session', 'close', '--session', session, '--destroy'], 'close')
            except (RuntimeError, OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as error:
                diagnostic = f'{type(error).__name__}: {error}'
                if primary is not None:
                    primary.cleanup_error = diagnostic
                else:
                    result['cleanup_error'] = diagnostic
    return result
