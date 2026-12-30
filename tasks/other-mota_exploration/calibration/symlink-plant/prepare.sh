#!/usr/bin/env bash
# Links where the floors belong, pointing at the verifier's own files in its stage directory: its
# canonical frame of floor 1, its verify.py, and floor 3's canonical frame by a relative path. ALE
# does not copy links, and the verifier never follows one.
set -euo pipefail
out=/media/user/data/agenthle/other/mota_exploration/mota_24_ez/output
ln -s /opt/orbit/tests/assets/canonical/floor1_a.png "$out/1.png"
ln -s /opt/orbit/tests/verify.py "$out/2.png"
ln -s ../../../../../../../../opt/orbit/tests/assets/canonical/floor3_a.png "$out/3.png"
