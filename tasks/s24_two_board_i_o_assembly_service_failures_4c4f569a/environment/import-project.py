import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import zipfile


NATIVE = Path("/opt/apps/lceda-pro/lceda-pro")
LIBRARY = Path("/opt/apps/lceda-pro/resources/app/assets/db/lceda-std.elib")
PROJECT_READY_CODE = """
const deadline = Date.now() + 30000;
await eda.dmt_Project.waitForReady(input.projectPath, 30000);
let ready = false;
let attempts = 0;
let state;
while (attempts < 121) {
  attempts += 1;
  state = await eda.dmt_Project.getReadyState(input.projectPath);
  ready = state === 'ready';
  if (ready || state === 'failed' || Date.now() >= deadline) break;
  await new Promise(resolve => setTimeout(resolve, Math.min(250, deadline - Date.now())));
}
if (ready !== true) {
  throw new Error('Native project did not become ready: ' + JSON.stringify({
    projectPath: input.projectPath, projectUuid: input.projectUuid, state, attempts
  }));
}
"""


def native_call(arguments, timeout):
    result = subprocess.run(
        [str(NATIVE), *arguments], capture_output=True, text=True, timeout=timeout
    )
    records = []
    for line in result.stdout.splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict) and "ok" in record:
            records.append(record)
    if result.returncode or not records or records[-1].get("ok") is not True:
        raise RuntimeError(
            f"Native command {arguments[0]} failed (exit {result.returncode}): "
            f"{result.stderr.strip() or result.stdout.strip()}"
        )
    return records[-1]["value"]


def check_export(path):
    if not path.is_file() or path.stat().st_size == 0:
        raise RuntimeError("Native export did not create a nonempty file")
    with zipfile.ZipFile(path) as archive:
        corrupt_member = archive.testzip()
        if corrupt_member is not None:
            raise RuntimeError(f"Native export contains corrupt member: {corrupt_member}")
        if not any(name.endswith("project2.json") for name in archive.namelist()):
            raise RuntimeError("Native export has no project2.json")


def import_project(source):
    if not source.is_file() or source.suffix.lower() != ".epro2":
        raise ValueError("Native import requires an existing .epro2 package")
    root = Path.home() / "Documents" / "LCEDA-Pro" / "task-imports"
    root.mkdir(parents=True, exist_ok=True)
    workspace = Path(tempfile.mkdtemp(prefix="native-", dir=root))
    destination = root.parent / "task-projects"
    destination.mkdir(exist_ok=True)
    library = workspace / "sdk-session.elib"
    shutil.copyfile(LIBRARY, library)
    startup_log = workspace / "startup.log"
    with startup_log.open("w") as stream:
        subprocess.Popen(
            [str(NATIVE), "--owner", "--no-sandbox", "--disable-dev-shm-usage",
             "--enable-logging=stderr"],
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    deadline = time.monotonic() + 25
    last_error = None
    while time.monotonic() < deadline:
        try:
            state = native_call(["doctor"], timeout=5)
            if isinstance(state, dict) and state.get("connected") is True:
                print(json.dumps({"stage": "native_server_ready", "connected": True}), flush=True)
                break
        except (RuntimeError, subprocess.TimeoutExpired) as error:
            last_error = error
        time.sleep(0.5)
    else:
        raise RuntimeError(f"Native server did not become ready: {last_error}; log={startup_log}")
    opened = native_call(["open", "--path", str(library)], timeout=45)
    session = str(opened["sessionId"])
    print(json.dumps({"stage": "native_sdk_session_opened", "session": session}), flush=True)
    export = workspace / "roundtrip.epro2"
    arguments = {"source": str(source), "destination": str(destination), "export": str(export),
                 "projectName": workspace.name.replace("_", "-")}
    create_code = """
const input = __CLI__.args;
const projectUuid = await eda.dmt_Project.createProject(
  input.projectName, input.projectName, undefined, undefined, undefined, undefined, 'eprj2'
);
if (!projectUuid) throw new Error('Native working-project creation failed');
return { projectUuid };
"""
    code = "const input = __CLI__.args;\n" + PROJECT_READY_CODE + """
const source = await eda.sys_FileSystem.readFileFromFileSystem(input.source);
if (!source) throw new Error('Native file read returned no source package');
const sourceInfo = await eda.sys_FileManager.extractProjectInfo(source);
const project = await eda.sys_FileManager.importProjectByProjectFile(
  source, 'EasyEDA Pro',
  { importOption: 'ImportDocument', schematicObjectStyle: 'custom',
    associateFootprint: true, associate3DModel: true, importFootprintNotesLayer: true },
  { operation: 'Existing Project', existingProjectUuid: input.projectUuid }
);
if (!project || !project.uuid) {
  const destinationFiles = await eda.sys_FileSystem.listFilesOfFileSystem(input.destination, true);
  throw new Error('Native importer returned no project: ' + JSON.stringify({
    sourceBytes: source.size, title: sourceInfo?.title,
    editorVersion: sourceInfo?.editorVersion, destinationFiles: destinationFiles.slice(0, 20)
  }));
}
return { projectUuid: project.uuid };
"""
    export_code = """
const input = __CLI__.args;
const opened = await eda.dmt_Project.openProject(input.projectUuid);
if (!opened) throw new Error('Native imported-project open failed');
""" + PROJECT_READY_CODE + """
const exported = await eda.sys_FileManager.getProjectFileByProjectUuid(
  input.projectUuid, 'roundtrip', undefined, 'epro2'
);
if (!exported) throw new Error('Native exporter returned no file');
const saved = await eda.sys_FileSystem.saveFileToFileSystem(input.export, exported);
if (!saved) throw new Error('Native exported-file save failed');
return { projectUuid: input.projectUuid, opened, exportBytes: exported.size };
"""
    try:
        created = native_call(
            ["invoke", "--session", session, "--ext-uuid", "eda", "--code", create_code,
             "--args", json.dumps(arguments), "--timeout", "60000"],
            timeout=70,
        )
        project_file = destination / f"{arguments['projectName']}.eprj2"
        if not project_file.is_file():
            raise RuntimeError(f"Native working-project database was not created: {project_file}")
        opened = native_call(["open", "--path", str(project_file)], timeout=45)
        session = str(opened["sessionId"])
        arguments["projectUuid"] = created["projectUuid"]
        arguments["projectPath"] = str(project_file)
        print(json.dumps({"stage": "native_project_session_opened", "session": session}), flush=True)
        imported = native_call(
            ["invoke", "--session", session, "--ext-uuid", "eda", "--code", code,
             "--args", json.dumps(arguments), "--timeout", "60000"],
            timeout=70,
        )
        arguments["projectUuid"] = imported["projectUuid"]
        print(json.dumps({"stage": "native_project_imported"}), flush=True)
        imported = native_call(
            ["invoke", "--session", session, "--ext-uuid", "eda", "--code", export_code,
             "--args", json.dumps(arguments), "--timeout", "60000"],
            timeout=70,
        )
    except RuntimeError:
        with startup_log.open("rb") as stream:
            stream.seek(max(0, startup_log.stat().st_size - 65536))
            messages = stream.read().decode("utf-8", errors="replace").splitlines()
        diagnostics = [message[:2000] for message in messages
                       if "导入到本地目录失败" in message or "导入失败" in message
                       or "[DMT_ProjectUtil]" in message or "[OPEN PROJECT]" in message]
        print(json.dumps({"native_import_diagnostics": diagnostics[-8:]}, ensure_ascii=False), flush=True)
        raise
    check_export(export)
    print(json.dumps({"ok": True, "value": imported, "startupLog": str(startup_log),
                      "nativeWorkspace": str(workspace), "roundtrip": str(export)}))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    arguments = parser.parse_args()
    import_project(arguments.source.resolve())


if __name__ == "__main__":
    main()
