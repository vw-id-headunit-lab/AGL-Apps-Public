#!/bin/sh
# doorlight 独立清理入口：幂等，可重复执行。
# 停掉残留的 serve 进程、清掉本插件 purpose 60/62/64 的队列项、写 cleanup.status。
set -u
umask 022
: "${PLUGIN_DIR:?PLUGIN_DIR is required}"
export PATH="${PATH:-/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin}"
export PATH="$PATH:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
export PLUGIN_DIR
export PLUGIN_DATA_DIR="${PLUGIN_DATA_DIR:-$PLUGIN_DIR/data}"
export PLUGIN_TMP_DIR="${PLUGIN_TMP_DIR:-$PLUGIN_DIR/tmp}"
export PLUGIN_CONFIG="${PLUGIN_CONFIG:-$PLUGIN_DIR/config.json}"
exec /bin/sh "$PLUGIN_DIR/payload/doorlight.sh" cleanup
