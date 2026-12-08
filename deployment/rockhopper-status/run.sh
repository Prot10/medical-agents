#!/bin/bash
# The NeuroAgent live page on rockhopper, from cron: * * * * * $HOME/projects/na-status/deployment/rockhopper-status/run.sh
# Starts the server if it is not running (after a reboot too) and again if it stops answering. One copy at a time.
# Port 8771 (8770 is the Long Context Reuse page). CERN network and eduVPN only.
cd "$(dirname "$0")" || exit 1
export KRB5CCNAME=FILE:/tmp/krb5cc_$(id -u)_persist PATH=$HOME/.local/bin:/usr/bin:/bin
P=$HOME/projects/medical-agents/.venv/bin/python
if ! flock -n server.lock true; then
  curl -s -o /dev/null -m 20 http://127.0.0.1:8771/ && exit 0
  [ -n "$(find server.pid -mmin +3 2>/dev/null)" ] || exit 0
  echo "$(date '+%F %T') no answer, restarting" >> server.log; p=$(cat server.pid); grep -q live.py /proc/$p/cmdline && { kill $p; sleep 3; kill -9 $p 2>/dev/null; }; sleep 2
fi
tail -c 200000 server.log > server.log.tmp 2>/dev/null && mv server.log.tmp server.log
exec 9> server.lock; flock -n 9 || exit 0
(umask 077; echo "$(date '+%F %T') start" >> server.log; exec nice -n 10 setsid "$P" live.py serve 8771 --public >> server.log 2>&1) & echo $! > server.pid
