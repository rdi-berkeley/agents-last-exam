import json
from pathlib import Path
import shutil
import socket
import ssl
import tempfile
import urllib.error
import urllib.request

from qgis.core import QgsApplication, QgsProject


def check_offline():
    probes = []
    for address, hostname in (("1.1.1.1", "one.one.one.one"), ("8.8.8.8", "dns.google")):
        try:
            with socket.create_connection((address, 443), timeout=3) as connection:
                with ssl.create_default_context().wrap_socket(connection, server_hostname=hostname):
                    raise RuntimeError("Offline admission failed: authenticated external TLS succeeded")
        except OSError as error:
            probes.append({"address": address, "external_tls_blocked": True, "cause": type(error).__name__})
            continue
    for use_proxy in (False, True):
        opener = urllib.request.build_opener() if use_proxy else urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            opener.open(urllib.request.Request("https://example.com", method="HEAD"), timeout=5)
        except urllib.error.HTTPError as error:
            raise RuntimeError("Offline admission failed: received external HTTP response") from error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            probes.append({"proxy_environment": use_proxy, "external_https_blocked": True, "cause": type(error).__name__})
        else:
            raise RuntimeError("Offline admission failed: external HTTP/proxy succeeded")
    forbidden = {"ebsd_truth.npz", "ebsd_axes.json", "ggg3_ebsd.ctf", "score.py", "verify_native.py"}
    assert not any(path.name in forbidden for path in Path("/case").rglob("*"))
    print("ADMISSION " + json.dumps({"probes": probes, "private_reference_isolation": True}), flush=True)


def main():
    check_offline()
    destination = Path("/home/user/results")
    destination.mkdir(parents=True, exist_ok=True)
    reference = Path(__file__).resolve().parent / "assets/reference"
    for source in reference.iterdir():
        if source.is_dir():
            shutil.copytree(source, destination / source.name, dirs_exist_ok=True)
        elif source.name in {"grain_fabric.gpkg", "grain_fabric.qgz"}:
            shutil.copyfile(source, destination / source.name)
    application = QgsApplication([], False)
    application.initQgis()
    project = QgsProject()
    project_path = destination / "grain_fabric.qgz"
    assert project.read(str(project_path))
    assert all(layer.isValid() for layer in project.mapLayers().values())
    assert project.write(str(project_path))
    project.clear()
    print(json.dumps({"oracle": "supplied native reference reopened and saved by installed QGIS"}), flush=True)


if __name__ == "__main__":
    main()
