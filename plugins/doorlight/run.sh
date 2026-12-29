#!/bin/sh
# doorlight -- BetterMEB 进程插件入口：前台常驻，交给宿主监督。
# 只设置路径环境并 exec 到 payload/doorlight.sh serve；灯效逻辑、ready、清理都在 payload 里。
set -u
umask 022
: "${PLUGIN_DIR:?PLUGIN_DIR is required}"
export PATH="${PATH:-/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin}"
export PATH="$PATH:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
export PLUGIN_DIR
export PLUGIN_DATA_DIR="${PLUGIN_DATA_DIR:-$PLUGIN_DIR/data}"
export PLUGIN_TMP_DIR="${PLUGIN_TMP_DIR:-$PLUGIN_DIR/tmp}"
export PLUGIN_CONFIG="${PLUGIN_CONFIG:-$PLUGIN_DIR/config.json}"
exec /bin/sh "$PLUGIN_DIR/payload/doorlight.sh" serve
