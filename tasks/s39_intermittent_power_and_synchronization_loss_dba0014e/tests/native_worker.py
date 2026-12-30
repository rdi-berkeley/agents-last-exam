import json
import argparse
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time

from playwright.sync_api import sync_playwright

from copper import compare_rebuild
from native_project import acquire_project, acquire_with_control
from watchdog import StepJournal, atomic_json


def inspect_native(board_path, work, scratch, control_only=False):
    work = Path(work).resolve()
    work.mkdir(exist_ok=True, parents=True)
    work.chmod(0o755)
    journal = StepJournal(work)
    temporary = tempfile.TemporaryDirectory(prefix='editor-', dir=scratch)
    app_temporary = Path(temporary.name)
    shutil.chown(app_temporary, user='user', group='user')
    copied = app_temporary / 'candidate.epro2'
    shutil.copyfile(board_path, copied)
    copied.chmod(0o644)
    control = app_temporary / 'issued-control.epro2'
    shutil.copyfile(Path(__file__).resolve().parent / 'assets/Interface_Board.epro2', control)
    control.chmod(0o644)
    display = ':' + str(1000 + os.getpid())
    environment = dict(os.environ, DISPLAY=display, ELECTRON_DISABLE_SANDBOX='1', TMPDIR=str(app_temporary))
    xvfb_log = (work / 'xvfb.log').open('wb')
    app_log = (work / 'native-editor.log').open('wb')
    xvfb = subprocess.Popen(['Xvfb', display, '-screen', '0', '1600x1000x24', '-nolisten', 'tcp'], stdout=xvfb_log, stderr=subprocess.STDOUT)
    app = None
    command = None

    def stop_editor():
        nonlocal app
        if app is None:
            return
        try:
            subprocess.run([*command, 'stop'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           env=environment, timeout=30, check=False)
        finally:
            try:
                os.killpg(app.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                app.wait(timeout=15)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(app.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                app.wait(timeout=5)
            app = None

    def restart_editor():
        nonlocal app, command
        stop_editor()
        if xvfb.poll() is not None:
            raise RuntimeError('Native inspection display exited before editor startup')
        launch_temporary = Path(tempfile.mkdtemp(prefix='launch-', dir=app_temporary))
        shutil.chown(launch_temporary, user='user', group='user')
        environment['TMPDIR'] = str(launch_temporary)
        command = ['runuser', '-u', 'user', '--', 'env', f'DISPLAY={display}',
                   f'TMPDIR={launch_temporary}', 'ELECTRON_DISABLE_SANDBOX=1', 'lceda-pro']
        app = subprocess.Popen([*command, '--remote-debugging-port=9227', f'--user-data-dir={launch_temporary / "profile"}'], stdout=app_log,
                               stderr=subprocess.STDOUT, env=environment, start_new_session=True)

    def interrupt_editor():
        if app is not None:
            try:
                os.killpg(app.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    start = time.monotonic()
    try:
        time.sleep(1)
        with sync_playwright() as manager:
            if control_only:
                session = journal.call('acquisition', lambda: acquire_project(manager, restart_editor, lambda: app.poll(),
                    control, environment, work, interrupt_editor=interrupt_editor, attempts=1))
                rejection = None
            else:
                session, rejection = journal.call('acquisition', lambda: acquire_with_control(manager, restart_editor,
                    lambda: app.poll(), copied, control, environment, work, interrupt_editor=interrupt_editor))
            if rejection is not None:
                result = rejection | {'engine': 'LCEDA Professional native import', 'errors': None,
                                      'regions': None, 'copper_rebuild': None, 'seconds': time.monotonic() - start}
                (work / 'native-drc.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
                journal.state.update(step='playwright_shutdown', started=time.monotonic(), status='running', method=None)
                journal.record('step_started', step='playwright_shutdown')
                return result
            browser, page, rule_name = session
            connection = journal.call('cdp_attach', lambda: page.context.new_cdp_session(page), 'Target.attachToTarget')
            for event in ('Runtime.executionContextCreated', 'Runtime.executionContextDestroyed',
                          'Runtime.exceptionThrown', 'Page.frameNavigated', 'Inspector.detached'):
                connection.on(event, lambda payload, event=event: journal.event(event))

            def send(step, method, parameters=None):
                return journal.call(step, lambda: connection.send(method, parameters or {}), method)

            def evaluate(step, expression):
                response = send(step, 'Runtime.evaluate', {'expression': '(' + expression + ')()',
                    'awaitPromise': True, 'returnByValue': True})
                if response.get('exceptionDetails'):
                    raise RuntimeError('Native ' + step + ' returned a JavaScript exception: ' + str(response['exceptionDetails']))
                return response['result'].get('value')

            send('runtime_enable', 'Runtime.enable')
            send('page_enable', 'Page.enable')
            errors = evaluate('drc', 'async()=>await _EXTAPI_ROOT_.pcb_Drc.check(true,false,true)')
            if not isinstance(errors, list):
                raise RuntimeError(f'Native full-board DRC returned {type(errors).__name__}, not a completed result')
            pours = evaluate('pour_listing', 'async()=>{const regions=await _EXTAPI_ROOT_.pcb_PrimitivePour.getAll();return regions.map(region=>({id:region.getState_PrimitiveId(),net:region.getState_Net(),layer:region.getState_Layer()}));}')
            copper = evaluate('copper_rebuild', '''async()=>{
                const regions=await _EXTAPI_ROOT_.pcb_PrimitivePour.getAll();
                const snapshot=async()=>{
                    const fills=await _EXTAPI_ROOT_.pcb_PrimitivePoured.getAll();
                    return fills.map(fill=>({pour:fill.getState_PourPrimitiveId(),
                        fills:fill.getState_PourFills().map(shape=>({path:shape.path.getSource(),lineWidth:shape.lineWidth,fill:shape.fill}))}));
                };
                const before=await snapshot();
                const rebuilt=[];
                for(const region of regions){
                    const fill=await region.rebuildCopperRegion();
                    rebuilt.push({id:region.getState_PrimitiveId(),success:Boolean(fill)});
                }
                return {before,after:await snapshot(),rebuilt};
            }''')
            (work / 'copper-rebuild.json').write_text(json.dumps(copper), encoding='utf-8')
            result = {'available': True, 'engine': 'LCEDA Professional native full-board DRC', 'strict': True, 'filtered': False,
                      'errors': errors, 'rule_name': rule_name, 'regions': pours,
                      'copper_rebuild': journal.call('copper_compare', lambda: compare_rebuild(copper)), 'seconds': time.monotonic() - start}
            (work / 'native-drc.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
            journal.call('cdp_close', connection.detach, 'Target.detachFromTarget')
            journal.state.update(step='playwright_shutdown', started=time.monotonic(), status='running', method=None)
            journal.record('step_started', step='playwright_shutdown')
            return result
    finally:
        journal.state.update(step='cleanup', started=time.monotonic(), status='running', method=None)
        journal.record('step_started', step='cleanup')
        try:
            stop_editor()
        finally:
            xvfb.terminate()
            xvfb.wait(timeout=15)
            xvfb_log.close()
            app_log.close()
            temporary.cleanup()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--board', required=True)
    parser.add_argument('--work', required=True)
    parser.add_argument('--scratch', required=True)
    parser.add_argument('--control', action='store_true')
    arguments = parser.parse_args()
    result = inspect_native(arguments.board, arguments.work, arguments.scratch, arguments.control)
    atomic_json(Path(arguments.work) / 'worker-result.json', result)


if __name__ == '__main__':
    main()
