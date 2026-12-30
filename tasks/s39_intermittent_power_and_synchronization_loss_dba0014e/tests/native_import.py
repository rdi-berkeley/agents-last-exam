import json
from pathlib import Path
import re
import subprocess
import time
import uuid

from playwright.sync_api import Error as PlaywrightError


PICKER_TITLE = r'^(Open Files?|打开文件|Select File|选择文件)$'
ANALYSIS = 'analysisImportManagerDialogContainer_dialog_box'
DESTINATION = 'newProjectImportManagerDialogContainer_dialog_box'
CONFIRMATION = 'lc-tips-modal-id_dialog_box'
SETTINGS = re.compile(r'编辑器新增了设置|new settings|added.*settings', re.I)
UPDATE = re.compile(r'(new version|新版本).*(download|下载)', re.I | re.S)
ERROR = re.compile(r'\b(error|failed|invalid|unsupported|unable)\b|失败|错误|损坏|无法|不支持', re.I)


class NativeImportUnavailable(RuntimeError):
    def __init__(self, message, last_state='unknown'):
        super().__init__(message)
        self.last_state = last_state


def import_state(snapshot, submitted):
    dialogs = snapshot['dialogs']
    for dialog in dialogs:
        if ERROR.search(dialog['text']) and dialog['id'] not in (ANALYSIS, DESTINATION):
            return 'error'
    if any(UPDATE.search(dialog['text']) for dialog in dialogs):
        return 'update_notice'
    if any(SETTINGS.search(dialog['text']) for dialog in dialogs) or SETTINGS.search(snapshot.get('notice', '')):
        return 'settings'
    if any(dialog['id'] == CONFIRMATION for dialog in dialogs):
        return 'confirmation'
    if any(dialog['id'] == DESTINATION for dialog in dialogs):
        return 'destination'
    if any(dialog['id'] == ANALYSIS for dialog in dialogs):
        return 'analysis'
    if submitted and snapshot.get('pcbs'):
        return 'ready' if snapshot.get('rule_name') and snapshot.get('canvas', {}).get('status') == 'opened' else 'project'
    if snapshot.get('picker'):
        return 'file_picker'
    if not submitted and snapshot.get('launcher'):
        return 'launcher'
    return 'waiting'


def visible_state(page):
    return page.evaluate('''() => {
        const visible = element => Boolean(element.getClientRects().length) && getComputedStyle(element).visibility !== 'hidden';
        const dialogs = [...document.querySelectorAll('[id$="_dialog_box"], [role="dialog"], [role="alert"]')]
            .filter(visible).map(element => ({id: element.id || element.getAttribute('role'), text: element.innerText.slice(0, 8000)}));
        return {dialogs, notice: document.body.innerText.slice(-12000)};
    }''')


def project_state(page):
    return page.evaluate('''async () => {
        const api = window._EXTAPI_ROOT_;
        const bounded = async operation => {
            let timer;
            try {
                return await Promise.race([operation(), new Promise((resolve, reject) => {
                    timer = setTimeout(() => reject(new Error('Native API not ready')), 750);
                })]);
            } finally { clearTimeout(timer); }
        };
        const result = {pcbs: [], rule_name: null, canvas: window.__aleImportCanvas || {}};
        try {
            const pcbs = await bounded(() => api.dmt_Pcb.getAllPcbsInfo());
            if (Array.isArray(pcbs)) result.pcbs = pcbs;
            else result.api_error = 'Native PCB list not ready';
        }
        catch (error) { result.api_error = String(error); }
        if (result.pcbs.length && result.canvas.status === 'opened') {
            try { result.rule_name = await bounded(() => api.pcb_Drc.getCurrentRuleConfigurationName()); }
            catch (error) { result.api_error = String(error); }
        }
        return result;
    }''')


def picker_window(environment):
    result = subprocess.run(['xdotool', 'search', '--onlyvisible', '--name', PICKER_TITLE],
                            env=environment, capture_output=True, text=True, timeout=5, check=False)
    if result.returncode not in (0, 1) or result.stderr.strip():
        raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
    return result.stdout.splitlines()[-1] if result.stdout.strip() else None


def capture_snapshot(page, work):
    page.screenshot(path=str(Path(work, 'attempt.png')), timeout=1000)


def clear_checked_boxes(dialog):
    checked = dialog.locator('input[type=checkbox]:checked')
    while checked.count():
        checked.first.uncheck(timeout=1000, no_wait_after=True)


def open_project(page, copied, environment, work, *, deadline=None):
    work = Path(work)
    events = []
    submitted = []
    started = time.monotonic()
    last_state = 'starting'
    last_snapshot = {'dialogs': []}
    actions = {}
    configured_picker = None
    project_name = 'Inspection_' + uuid.uuid4().hex[:10]
    page.set_default_timeout(1000)

    def record(state, **details):
        events.append({'state': state, 'seconds': round(time.monotonic() - started, 3), **details})
        (work / 'import-events.json').write_text(json.dumps({'last_state': last_state, 'events': events}, ensure_ascii=False, indent=2))

    def choose_file(chooser):
        chooser.set_files(str(copied))
        submitted.append(True)
        record('browser_file_submitted')

    def click(control):
        if control.is_visible() and control.is_enabled():
            control.click(no_wait_after=True, timeout=1000)

    page.on('filechooser', choose_file)
    try:
        page.evaluate('() => { window.__aleImportCanvas = {}; }')
        while True:
            if deadline is not None and time.monotonic() >= deadline:
                raise NativeImportUnavailable('Native project acquisition reached its existing wall deadline', last_state)
            try:
                snapshot = visible_state(page)
                launcher = page.get_by_text(re.compile(r'^(导入专业版|Import Professional)$')).first
                snapshot['launcher'] = launcher.is_visible()
                snapshot['picker'] = picker_window(environment)
                if submitted:
                    snapshot.update(project_state(page))
                last_snapshot = snapshot
                state = import_state(snapshot, bool(submitted))
                if state != last_state:
                    last_state = state
                    record(state, dialogs=snapshot['dialogs'], api_error=snapshot.get('api_error'))
                    (work / 'visible-dialogs.json').write_text(json.dumps(snapshot, ensure_ascii=False, indent=2))
                    capture_snapshot(page, work)
                if state == 'ready':
                    (work / 'project-pcbs.json').write_text(json.dumps(snapshot['pcbs'], ensure_ascii=False, indent=2))
                    return snapshot['rule_name']
                if state == 'error':
                    raise NativeImportUnavailable('Native import reports an error; see visible-dialogs.json', state)
                action_key = (state, snapshot.get('picker') if state == 'file_picker' else '')
                count, previous = actions.get(action_key, (0, -100))
                if count < (15 if state == 'file_picker' else 3) and time.monotonic() - previous >= (1 if state == 'file_picker' else 10):
                    actions[action_key] = (count + 1, time.monotonic())
                    if state == 'launcher':
                        click(launcher)
                    elif state == 'file_picker':
                        window = snapshot['picker']
                        if configured_picker != window:
                            subprocess.run(['xdotool', 'windowfocus', '--sync', window, 'key', '--clearmodifiers', 'ctrl+l'], env=environment, timeout=5, check=True)
                            subprocess.run(['xdotool', 'key', '--clearmodifiers', 'ctrl+a'], env=environment, timeout=5, check=True)
                            subprocess.run(['xdotool', 'type', '--clearmodifiers', '--delay', '1', '--', str(copied)], env=environment, timeout=5, check=True)
                            configured_picker = window
                        subprocess.run(['xdotool', 'windowfocus', '--sync', window, 'key', '--clearmodifiers', 'Return'], env=environment, timeout=5, check=True)
                        submitted.append(True)
                    elif state == 'analysis':
                        dialog = page.locator('#' + ANALYSIS)
                        if not submitted:
                            click(dialog.get_by_text(re.compile(r'^[·.]{3}$')))
                        else:
                            clear_checked_boxes(dialog)
                            click(dialog.get_by_role('button', name=re.compile(r'^(导入|Import)$')))
                    elif state == 'destination':
                        dialog = page.locator('#' + DESTINATION)
                        dialog.locator('input[value=eprj2]').check(timeout=1000, no_wait_after=True)
                        dialog.locator('input[type=text]').first.fill(project_name)
                        click(dialog.get_by_role('button', name=re.compile(r'^(导入|Import)$')))
                    elif state == 'confirmation':
                        dialog = page.locator('#' + CONFIRMATION)
                        clear_checked_boxes(dialog)
                        click(dialog.get_by_role('button', name=re.compile(r'^(是|Yes|确定|OK)$')))
                    elif state == 'settings':
                        click(page.get_by_role('button', name=re.compile(r'^(确认|Confirm|确定|OK)$')).last)
                    elif state == 'update_notice':
                        click(page.get_by_role('button', name=re.compile(r'^(取消|Cancel|Later|稍后)$')).last)
                    elif state == 'project' and snapshot.get('canvas', {}).get('status') not in ('pending', 'opened'):
                        page.evaluate('''uuid => {
                            window.__aleImportCanvas = {uuid, status: 'pending'};
                            Promise.resolve(_EXTAPI_ROOT_.dmt_EditorControl.openDocument(uuid)).then(
                                () => { window.__aleImportCanvas.status = 'opened'; },
                                error => { window.__aleImportCanvas = {uuid, status: 'error', error: String(error)}; });
                        }''', snapshot['pcbs'][0]['uuid'])
                    if state != 'waiting':
                        record('action', target=state, number=count + 1)
                page.wait_for_timeout(250)
            except PlaywrightError as error:
                record('action_or_observation_pending', error=str(error)[:2000])
                if page.is_closed():
                    raise NativeImportUnavailable('Native page closed during import', last_state) from error
                page.wait_for_timeout(250)
    finally:
        (work / 'visible-dialogs.json').write_text(json.dumps(last_snapshot, ensure_ascii=False, indent=2))
        record('attempt_finished', last_state=last_state)
        page.remove_listener('filechooser', choose_file)
