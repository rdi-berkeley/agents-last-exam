import json
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path


def main():
    session_id = "pseudo_afw_davis_besse_afw_system_reliab"
    session = Path("/home/user/software/sessions") / session_id
    output = Path("/home/user/output")
    assert not list(output.iterdir()), "Output must initially be empty"
    for suffix, field in [("symbols", "masks_info"), ("classification", "symbols"), ("lines", "solid"), ("connections", "nodes")]:
        document = json.loads(next(session.glob(f"*_{suffix}.json")).read_text())
        assert not document[field], f"Initial {suffix} must be empty"
    assert json.loads(next(session.glob("*_text.json")).read_text()) == []
    address = f"http://localhost:5001/workspace/{session_id}"
    with urllib.request.urlopen(address, timeout=10) as response:
        page = response.read().decode()
        for tab in ["Symbols", "Classification", "Text", "Lines", "Graph"]:
            assert tab in page, tab
    with tempfile.TemporaryDirectory(prefix="pnid-browser-") as profile:
        try:
            browser = subprocess.run(
                ["google-chrome", "--headless", "--no-sandbox", "--disable-dev-shm-usage",
                 "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                 "--disable-background-networking", "--disable-component-update",
                 "--password-store=basic", f"--user-data-dir={profile}",
                 "--timeout=15000", "--virtual-time-budget=5000", "--dump-dom", address],
                capture_output=True, text=True, timeout=60, check=True,
            )
        except subprocess.TimeoutExpired as error:
            diagnostic = (error.stderr or b"").decode(errors="replace")
            partial = (error.stdout or b"").decode(errors="replace")
            log = Path("/home/user/software/annotator.log").read_text()[-6000:]
            raise RuntimeError(
                f"Chrome inspection timed out; stderr: {diagnostic[-6000:]} "
                f"stdout: {partial[-3000:]} server: {log}"
            ) from error
    assert "Symbols" in browser.stdout and "upper-canvas" in browser.stdout, browser.stdout[-3000:]
    for source in sorted(Path("assets/annotator_output").glob("*.json")):
        shutil.copyfile(source, session / source.name)
    request = urllib.request.Request(
        f"http://localhost:5001/api/session/{session_id}/export/save", data=b"", method="POST"
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        result = json.load(response)
    assert result["success"] and len(result["files"]) == 5, result
    assert len(list(output.glob("*.json"))) == 5
    print("Clean manual session, Chrome rendering, five tabs and native Save to Output verified.")


if __name__ == "__main__":
    main()
