#!/bin/sh
# Attach / query / clean the system-monitor agent inside the running HMI JVM.
set -eu
DIR=$(CDPATH='' cd "$(dirname "$0")" && pwd -P)
OP=${1:-install}
JVM=/lge/hmi/jvm
# Per-invocation files: run.sh's 30 s status probe and a manual install/status
# can run concurrently, and a shared reply file would hand back the wrong one.
REPLY=/tmp/bench-sysmon-reply.$$.txt
ATTACH_LOG=/tmp/bench-sysmon-attach.$$.log
trap 'rm -f "$REPLY"' 0

[ -x "$JVM/bin/java" ] || { echo "MISSING_JVM"; exit 1; }
[ -r "$JVM/lib/tools.jar" ] || { echo "MISSING_TOOLS_JAR"; exit 1; }
[ -f "$DIR/agent.jar" ] || { echo "MISSING_AGENT"; exit 1; }
[ -f "$DIR/launcher.jar" ] || { echo "MISSING_LAUNCHER"; exit 1; }

pid=''
for p in /proc/[0-9]*; do
    id=${p##*/}
    [ -r "$p/cmdline" ] || continue
    if tr '\000' '\n' < "$p/cmdline" 2>/dev/null | grep -Eqx 'de\.vw\.mib\.MIBMain|bench\.platform\.BenchPlatform'; then
        pid=$id
    fi
done
[ -n "$pid" ] || { echo "NO_HMI_PID"; exit 1; }

rm -f "$REPLY"
"$JVM/bin/java" -cp "$JVM/lib/tools.jar:$DIR/launcher.jar" \
    bench.sysmon.Launcher "$pid" "$OP" "$DIR/agent.jar" "$REPLY" \
    > "$ATTACH_LOG" 2>&1 &
java_pid=$!

i=0
while [ "$i" -lt 30 ]; do
    if [ -s "$REPLY" ]; then
        cat "$REPLY"
        exit 0
    fi
    sleep 1
    i=$((i + 1))
done

wait "$java_pid" 2>/dev/null || true
if [ -s "$REPLY" ]; then
    cat "$REPLY"
    exit 0
fi
echo "NO_REPLY"
tail -3 "$ATTACH_LOG" 2>/dev/null || true
exit 1
