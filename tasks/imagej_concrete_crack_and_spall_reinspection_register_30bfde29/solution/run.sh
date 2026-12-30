#!/usr/bin/env bash
set -euo pipefail
python3 - <<'PY'
import json
import socket
import ssl
import time
reachable = []
started = time.monotonic()
for round_index in range(3):
    for address, hostname in (("1.1.1.1", "one.one.one.one"), ("8.8.8.8", "dns.google")):
        try:
            connection = socket.create_connection((address, 443), timeout=2)
        except OSError as error:
            print(json.dumps({"address": address, "round": round_index, "connected": False, "error": str(error)}), flush=True)
            continue
        diagnostic = {"address": address, "round": round_index, "connected": True, "elapsed": time.monotonic() - started}
        try:
            with ssl.create_default_context().wrap_socket(connection, server_hostname=hostname) as secure:
                diagnostic["tls"] = secure.version()
                reachable.append(address)
        except ssl.SSLCertVerificationError as error:
            diagnostic["tls_error"] = str(error)
            reachable.append(address)
        except OSError as error:
            diagnostic["tls_error"] = str(error)
        finally:
            connection.close()
        print(json.dumps(diagnostic), flush=True)
    if not reachable:
        break
    if round_index < 2:
        time.sleep(5)
if reachable:
    raise RuntimeError("Offline prerequisite failed: external TLS peer reachable; attempt held")
print("Offline oracle preflight: external TLS unavailable under provider block policy")
PY
java -Djava.awt.headless=true -cp /case/tools/ij.jar /case/tools/ContactRois.java \
    write assets/links.csv /home/user/output /case/photos
cp assets/reinspection.md /home/user/output/reinspection.md
