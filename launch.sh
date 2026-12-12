#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
mkdir -p jobs
chmod 700 jobs
exec 9>jobs/launch.lock
flock 9
[ -x .venv/bin/python ] || bash setup.sh
port=8765
build() { curl -fsS --max-time 2 "http://127.0.0.1:$port/api/build" 2>/dev/null || true; }
if [[ "$(build)" == *stable-1* ]] && [ "${1:-}" != "--restart" ] && [ -s jobs/server.log ]; then
  grep -m1 'Open private website:' jobs/server.log || head -n2 jobs/server.log
  exit 0
fi
# Stop only an existing PeakCut server in this project, never unrelated processes.
if curl -s --max-time 2 -o /dev/null "http://127.0.0.1:$port/"; then
  pids="$(ss -ltnp "sport = :$port" 2>/dev/null | grep -oE 'pid=[0-9]+' | cut -d= -f2 | sort -u || true)"
  if [ -z "$pids" ]; then echo "Cannot identify the process on port $port. Close the old PeakCut terminal and retry."; exit 1; fi
  for pid in $pids; do
    if [ "$(readlink -f "/proc/$pid/cwd")" = "$PWD" ] && [[ "$(tr '\0' ' ' < "/proc/$pid/cmdline")" == *server.py* ]]; then
      kill "$pid"
    else
      echo "Port $port is used by another process. No unrelated process was stopped."; exit 1
    fi
  done
  for attempt in $(seq 1 20); do
    if ! curl -s --max-time 1 -o /dev/null "http://127.0.0.1:$port/"; then break; fi
    sleep 1
  done
fi
nohup .venv/bin/python -u server.py --lan --port "$port" >jobs/server.log 2>&1 < /dev/null 9>&- &
pid=$!
echo "$pid" >jobs/server.pid
for attempt in $(seq 1 30); do
  if [[ "$(build)" == *stable-1* ]]; then
    echo "PEAKCUT STABLE SERVER READY"
    grep -m1 'Open private website:' jobs/server.log || head -n2 jobs/server.log
    exit 0
  fi
  if ! kill -0 "$pid" 2>/dev/null; then cat jobs/server.log; exit 1; fi
  sleep 1
done
echo "Startup failed. Check jobs/server.log."
exit 1
