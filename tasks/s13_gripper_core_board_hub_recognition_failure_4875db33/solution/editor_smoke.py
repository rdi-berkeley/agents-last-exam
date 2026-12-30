import json
import subprocess
import tempfile
from pathlib import Path


def parse_reply(stdout):
    reply = json.loads(stdout)
    if not isinstance(reply, dict) or reply.get("ok") is not True or "value" not in reply:
        raise RuntimeError(f"EasyEDA command did not succeed: {reply}")
    return reply["value"]


def run_cli(*arguments, timeout=90):
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as stdout_file, tempfile.TemporaryFile(
        mode="w+", encoding="utf-8"
    ) as stderr_file:
        try:
            result = subprocess.run(
                ["easyeda-pro", *arguments],
                stdout=stdout_file, stderr=stderr_file, text=True, timeout=timeout,
            )
        except subprocess.TimeoutExpired as error:
            stdout_file.seek(0)
            stderr_file.seek(0)
            raise RuntimeError(
                f"EasyEDA {arguments[0]} timed out:\n"
                f"{stdout_file.read()}\n{stderr_file.read()}"
            ) from error
        stdout_file.seek(0)
        stderr_file.seek(0)
        stdout = stdout_file.read()
        stderr = stderr_file.read()
    if result.returncode != 0:
        raise RuntimeError(
            f"EasyEDA {arguments[0]} exited {result.returncode}:\n"
            f"{stdout}\n{stderr}"
        )
    return parse_reply(stdout)


def check_editor_evidence(evidence):
    if not isinstance(evidence, dict) or not evidence.get("projectUuid"):
        raise RuntimeError("Native project import did not produce a project identity")
    views = evidence.get("views")
    if not isinstance(views, list) or len(views) != 2:
        raise RuntimeError("Native project inspection did not return both design views")
    if {view.get("kind") for view in views} != {"schematic", "pcb"}:
        raise RuntimeError("Native project inspection is missing a design view")
    for view in views:
        if not view.get("documentUuid") or not view.get("tabId"):
            raise RuntimeError("Native design view was not opened")
        if type(view.get("componentCount")) is not int or view["componentCount"] <= 0:
            raise RuntimeError("Native design view has no readable components")


def check_editor():
    with tempfile.TemporaryDirectory(prefix="easyeda-native-smoke-") as folder:
        opened = run_cli("open")
        session = opened["sessionId"]
        try:
            if not session or opened.get("headless") is not False:
                raise RuntimeError(f"EasyEDA did not open a visible editor session: {opened}")
            evidence = run_cli(
                "invoke", "--session", str(session), "--ext-uuid", "eda",
                "--code-file", str(Path(__file__).with_name("inspect_project.js")),
                "--args", json.dumps({
                    "source": "/home/user/input/Gripper_Core_V3.epro2",
                    "folder": folder,
                }),
                "--timeout", "180000", timeout=210,
            )
            check_editor_evidence(evidence)
            print("Native EasyEDA project smoke: " + json.dumps(evidence), flush=True)
        finally:
            run_cli("session", "close", "--session", str(session), "--destroy")


if __name__ == "__main__":
    check_editor()
