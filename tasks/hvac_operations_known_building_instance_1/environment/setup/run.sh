#!/usr/bin/env bash
set -euo pipefail
install -d -m 755 -o hvac -g hvac /home/hvac/submission /run/hvac
setsid runuser -u hvac -- /opt/hvac-venv/bin/python -I /opt/hvac-service/broker.py \
  > /home/hvac/broker.log 2>&1 < /dev/null &
for attempt in $(seq 1 100); do
  if [ -S /run/hvac/control.sock ]; then
    test ! -e /home/hvac/submission/attempt_ledger.jsonl
    exit 0
  fi
  sleep 0.1
done
cat /home/hvac/broker.log >&2
exit 1
