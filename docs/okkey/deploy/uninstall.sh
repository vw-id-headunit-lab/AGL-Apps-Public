#!/bin/sh
# 一键回滚：停进程、摘除开机钩子、删目录
D=/data/work/okkey
HOOK=/data/lge/wlan/hook-extra.sh

sh "$D/stop.sh" 2>/dev/null || pkill -f "/data/work/okkey/okkey" 2>/dev/null

if [ -f "$HOOK" ]; then
  grep -v "okkey/start.sh" "$HOOK" | grep -v "方向盘 OK 键 = CarPlay 音乐暂停" > "$HOOK.tmp" 2>/dev/null || true
  mv -f "$HOOK.tmp" "$HOOK"
  chmod 755 "$HOOK"
  echo "已从开机钩子摘除，剩余内容："
  cat "$HOOK"
fi

rm -rf "$D"
echo "已卸载 okkey（CarPlay、方向盘其它按键均不受影响）"
