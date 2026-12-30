#!/usr/bin/env bash
set -euo pipefail
printf '%s  %s\n' \
    c00e0798321f915a4bea7bb77d976ada465f12a47f38c915734d5c8c84aaff5a \
    assets/validated-output.tar.gz | sha256sum --check --status
tar --extract --gzip --file=assets/validated-output.tar.gz \
    --directory=/home/user/earthquake/output --no-same-owner
python3 clarify_diagnostics.py /home/user/earthquake/output
