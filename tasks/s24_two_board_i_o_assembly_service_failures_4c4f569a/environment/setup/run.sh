#!/usr/bin/env bash
set -euo pipefail
runuser -u user -- timeout 150s lceda-pro open --path /home/user/input/Assembly.epro2
