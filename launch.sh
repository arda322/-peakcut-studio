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
