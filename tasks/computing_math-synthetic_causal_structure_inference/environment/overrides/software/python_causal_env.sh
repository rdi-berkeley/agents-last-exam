#!/usr/bin/env bash
# Runs the system python3, which has the packages locked in input/runtime_env/uv.lock installed.
exec python3 "$@"
