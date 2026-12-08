#!/bin/sh
# 安装并启动 okkey；开机自启写入 /data/lge/wlan/hook-extra.sh（插到 exit 0 之前，幂等，先备份）
set -e
D=/data/work/okkey
HOOK=/data/lge/wlan/hook-extra.sh

mkdir -p "$D"
chmod 755 "$D"
[ -x "$D/okkey" ] || { echo "缺少二进制 $D/okkey"; exit 1; }
chmod 755 "$D/okkey" "$D"/*.sh 2>/dev/null || true

if grep -q "okkey/start.sh" "$HOOK" 2>/dev/null; then
  echo "开机钩子已存在，跳过"
else
  [ -f "$HOOK" ] && cp -f "$HOOK" "$HOOK.bak.okkey"
  grep -v '^exit 0$' "$HOOK" > "$HOOK.tmp" 2>/dev/null || : > "$HOOK.tmp"
  cat >> "$HOOK.tmp" <<'EOF'

# 方向盘 OK 键 = CarPlay 音乐暂停/播放（okkey，独立进程，可单独停/卸）
/bin/sh -c "sleep 40; /bin/sh /data/work/okkey/start.sh" >/dev/null 2>&1 &
EOF
  printf 'exit 0\n' >> "$HOOK.tmp"
  sh -n "$HOOK.tmp"
  mv -f "$HOOK.tmp" "$HOOK"
  chmod 755 "$HOOK"
  echo "已写入开机钩子 -> $HOOK"
fi

sh "$D/start.sh"
