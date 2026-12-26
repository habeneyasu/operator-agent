#!/usr/bin/env bash
# Run the relay; start it again if it exits with an error (its watchdog stops a frozen process with exit 1).
# Ctrl-C stops it for good. It resumes the open session each time.
# While it runs, the computer must not sleep: a graded run was lost when idle suspend put the relay to sleep for
# 47 minutes. systemd-inhibit blocks sleep, idle suspend and lid-close suspend until this script ends.
cd "$(dirname "$0")/.."
if [ -z "$RELAY_INHIBITED" ] && command -v systemd-inhibit >/dev/null; then
  export RELAY_INHIBITED=1
  exec systemd-inhibit --what=sleep:idle:handle-lid-switch --who=operator-agent \
       --why="Sim Hours run: the relay must stay connected" "$0" "$@"
fi
trap 'exit 0' INT TERM
while true; do
  python3 -u -m operator_agent relay 2>&1 | tee -a var/relay.log
  code=${PIPESTATUS[0]}
  [ "$code" -eq 0 ] && exit 0
  echo "[relay.sh] relay exited with code $code; starting it again in 2 s" | tee -a var/relay.log
  sleep 2
done
