#!/bin/sh
# BetterMEB cleanup entrypoint: stop the collector, remove the floating card
# and unregister the "系统监控" entry from the app grid.
set -eu
: "${PLUGIN_DIR:?}"
: "${PLUGIN_TMP_DIR:?}"
LOAD="$PLUGIN_DIR/hmi/load.sh"
mkdir -p "$PLUGIN_TMP_DIR"

if [ -s /tmp/sysmon-collector.pid ]; then
    collector=$(cat /tmp/sysmon-collector.pid 2>/dev/null || true)
    [ -n "$collector" ] && kill "$collector" 2>/dev/null || true
    rm -f /tmp/sysmon-collector.pid
fi
rm -f /tmp/sysmon-stats /tmp/sysmon-stats.tmp /tmp/sysmon-cpu.prev /tmp/sysmon-cpu.prev.tmp

status='CLEAN'
out=$(sh "$LOAD" cleanup 2>&1 | tail -n 1 || true)
case "$out" in
    *CLEAN*) ;;
    *) status="FAILED: $out" ;;
esac

rm -f "$PLUGIN_TMP_DIR/ready" /tmp/bench-sysmon.log
printf '%s\n' "$status" > "$PLUGIN_TMP_DIR/cleanup.status"
[ "$status" = "CLEAN" ]
