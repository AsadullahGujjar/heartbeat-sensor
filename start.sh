#!/bin/sh
# Start the Heartbeat Sensor (used by the desktop icon and at login).
# Does nothing if it is already running, so double clicks are harmless.
cd "$(dirname "$0")" || exit 1
pgrep -f '^python3 -m src.main' > /dev/null && exit 0
exec python3 -m src.main > /tmp/heartbeat.log 2>&1
