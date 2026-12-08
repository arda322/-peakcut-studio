#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
mkdir -p jobs
exec 9>jobs/launch.lock
flock 9
if [ ! -x .venv/bin/python ]; then
  bash setup.sh
fi
if [ "${1:-}" = "--restart" ] && [ -f jobs/server.pid ]; then
  oldpid="$(cat jobs/server.pid)"
  if [[ "$oldpid" =~ ^[0-9]+$ ]] && kill -0 "$oldpid" 2>/dev/null; then
    if [ "$(readlink -f /proc/"$oldpid"/cwd)" = "$PWD" ] && tr '\0' ' ' < /proc/"$oldpid"/cmdline | grep -q 'server.py'; then
      kill "$oldpid"
      for attempt in $(seq 1 20); do
        if ! curl -s --max-time 1 -o /dev/null http://127.0.0.1:8765/; then break; fi
        sleep 1
      done
    else
      echo "Existing PID is not the PeakCut server; no process stopped."
      exit 1
    fi
  fi
  rm -f jobs/server.pid
fi
if [ -f jobs/server.pid ] && kill -0 "$(cat jobs/server.pid)" 2>/dev/null && curl -s --max-time 2 -o /dev/null http://127.0.0.1:8765/; then
  head -n 2 jobs/server.log
  exit 0
fi
nohup bash start.sh >jobs/server.log 2>&1 < /dev/null 9>&- &
pid=$!
echo "$pid" >jobs/server.pid
for attempt in $(seq 1 30); do
  if curl -s --max-time 1 -o /dev/null http://127.0.0.1:8765/; then
    head -n 2 jobs/server.log
    exit 0
  fi
  if ! kill -0 "$pid" 2>/dev/null; then
    cat jobs/server.log
    exit 1
  fi
  sleep 1
done
echo "Server did not respond; inspect jobs/server.log."
exit 1
