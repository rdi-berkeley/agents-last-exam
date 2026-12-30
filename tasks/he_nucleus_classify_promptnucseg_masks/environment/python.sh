#!/usr/bin/env bash
set -euo pipefail
BASE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export UV_PROJECT_ENVIRONMENT="${UV_PROJECT_ENVIRONMENT:-/home/user/.local/share/he-nucleus-runtime}"
export UV_OFFLINE=1
exec uv run --quiet --frozen --python /opt/python/bin/python3 --project "$BASE/input/runtime_env" python "$@"
