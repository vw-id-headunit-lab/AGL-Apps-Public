#!/bin/sh
# Independent cleanup: only DELETE our recorded Location id. No new light requests.
set -u
umask 077
export LC_ALL=C
[ -n "${PLUGIN_ID:-}" ] && [ -n "${PLUGIN_DIR:-}" ] && [ -f "$PLUGIN_DIR/parkloop.py" ] || exit 1
command -v curl >/dev/null 2>&1 || exit 1
for runtime in python3 python2.7 python2 python; do
    if command -v "$runtime" >/dev/null 2>&1; then
        exec "$runtime" -E -S -B "$PLUGIN_DIR/parkloop.py" cleanup
    fi
done
exit 1
