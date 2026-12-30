#!/usr/bin/env bash
set -euo pipefail
for name in itksnap itksnap-wt c3d c3d_affine_tool; do
    printf '#!/bin/sh\nexec /opt/itksnap/bin/%s "$@"\n' "$name" > "/usr/local/bin/$name"
    chmod 755 "/usr/local/bin/$name"
done
