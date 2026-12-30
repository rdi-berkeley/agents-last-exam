#!/usr/bin/env bash
set -euo pipefail
bash /opt/cwb/check-python.sh
install -d -o user -g user /home/user/output /home/user/work
install -d -m 700 /var/lib/cwb-timing
setsid /usr/bin/python3.12 timer.py /var/lib/cwb-timing </dev/null >/var/lib/cwb-timing/service.log 2>&1 &
for attempt in {1..100}; do
    test -s /var/lib/cwb-timing/clock.json && exit 0
    sleep 0.05
done
exit 1
