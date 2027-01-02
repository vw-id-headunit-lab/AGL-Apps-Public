#!/bin/sh
# ID.Light 38 automatic session 0.7.9. No parking checks. Managed foreground launch.
set -u
umask 077
export LC_ALL=C
if [ -z "${PLUGIN_ID:-}" ] || [ -z "${PLUGIN_DIR:-}" ] || [ ! -f "$PLUGIN_DIR/parkloop.py" ]; then
    printf '%s\n' '[PARKLOOP] E01 缺少受管启动环境。'
    exit 1
fi
command -v curl >/dev/null 2>&1 || {
    printf '%s\n' '[PARKLOOP] E02 缺少 curl，已拒绝运行。'
    exit 1
}
for runtime in python3 python2.7 python2 python; do
    if command -v "$runtime" >/dev/null 2>&1; then
        exec "$runtime" -E -S -B "$PLUGIN_DIR/parkloop.py" start
    fi
done
printf '%s\n' '[PARKLOOP] E02 缺少 Python，已拒绝运行。'
exit 1
