#!/usr/bin/env bash
# Run the relay and start it again if it exits with an error (its watchdog stops a frozen process with exit 1).
# Ctrl-C stops it for good. It resumes the open session each time.
cd "$(dirname "$0")/.."
trap 'exit 0' INT TERM
while true; do
  python3 -u -m operator_agent relay 2>&1 | tee -a var/relay.log
  code=${PIPESTATUS[0]}
  [ "$code" -eq 0 ] && exit 0
  echo "[relay.sh] relay exited with code $code; starting it again in 2 s" | tee -a var/relay.log
  sleep 2
done
