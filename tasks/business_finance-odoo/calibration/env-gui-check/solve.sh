#!/usr/bin/env bash
# Environment check on the desktop, as the agent, offline: Firefox opens Odoo's login page with
# no first-run dialog or tab, the form typed into with xdotool signs in as admin@example.com,
# and Inventory's warehouse list shows WH and My Co. Screenshots and window titles go to
# output/gui-check/. Only when every step works is the reference state put in place, so the
# reward is 1 exactly when the GUI route works.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=/media/user/data/agenthle/business_finance/odoo/odoo_compact/output
log=$out/gui-check
export DISPLAY=${DISPLAY:-:1}
mkdir -p "$log"
id > "$log/id.txt"
shot() { python3 -c "from PIL import ImageGrab; ImageGrab.grab().save('$log/$1')"; }
titles() { xdotool search --onlyvisible --name '.' getwindowname %@ 2> /dev/null | sort -u; }
wait_title() {  # wait up to $2 s for a visible window whose title matches $1
  for _ in $(seq 1 "$2"); do
    xdotool search --onlyvisible --name "$1" > /dev/null 2>&1 && return 0
    sleep 1
  done
  return 1
}
fail() { echo "$1" >> "$log/result.txt"; ok=0; }
ok=1
firefox http://localhost:8069/web/login > "$log/firefox.log" 2>&1 &
if wait_title 'Mozilla Firefox' 120; then
  sleep 15
  shot login.png
  { echo "== login page"; titles; } >> "$log/windows.txt"
  titles | grep -qiE 'Welcome|Import|Default Browser|Privacy Notice|Restore|Crash' && fail "a first-run dialog or tab"
  titles | grep -i 'Mozilla Firefox' | grep -qiE 'Log ?in|Odoo' || fail "the login page did not load"
  wid=$(xdotool search --onlyvisible --name 'Mozilla Firefox' | head -1)
  xdotool windowactivate --sync "$wid"
  # The login form focuses the email field.
  xdotool type --delay 40 'admin@example.com'
  xdotool key Tab
  xdotool type --delay 40 'admin'
  xdotool key Return
  sleep 20
  shot home.png
  { echo "== after signing in"; titles; } >> "$log/windows.txt"
  titles | grep -i 'Mozilla Firefox' | grep -qiE 'Log ?in' && fail "signing in through the form failed"
  xdotool windowactivate --sync "$wid" key ctrl+l
  xdotool type --delay 20 'http://localhost:8069/odoo/action-stock.action_warehouse_form'
  xdotool key Return
  sleep 20
  shot warehouses.png
  { echo "== warehouses"; titles; } >> "$log/windows.txt"
  titles | grep -i 'Mozilla Firefox' | grep -qi 'Warehouses' || fail "the warehouse list did not open"
else
  fail "no Firefox window"
fi
pkill -u "$(id -u)" -x firefox 2> /dev/null; sleep 3; pkill -9 -u "$(id -u)" -x firefox 2> /dev/null
tail -40 "$log/firefox.log" > "$log/firefox.tail" 2> /dev/null
if [ "$ok" = 1 ]; then
  bash "$here/restore_reference.sh" >> "$log/restore.log" 2>&1 || echo "restore failed" >> "$log/result.txt"
fi
exit 0
