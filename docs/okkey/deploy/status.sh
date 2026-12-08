#!/bin/sh
D=/data/work/okkey
P=$(pgrep -f "okkey/okkey" 2>/dev/null)
if [ -n "$P" ]; then echo "运行中 pid=$P"; else echo "未运行"; fi
echo "--- 当前键状态"
"$D/okkey" -status 2>&1 | head -5
echo "--- 日志尾"
tail -8 /tmp/okkey.log 2>/dev/null
