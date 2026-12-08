#!/bin/sh
# okkey 启动脚本（幂等；不干扰 watch 模式进程）
D=/data/work/okkey
BIN=$D/okkey
LOG=/tmp/okkey.log
PIDF=/tmp/okkey.pid

[ -x "$BIN" ] || { echo "missing $BIN"; exit 1; }

running=0
for p in $(pgrep -f "/data/work/okkey/okkey" 2>/dev/null); do
  a=$(tr '\0' ' ' < /proc/$p/cmdline 2>/dev/null)
  case "$a" in
    *"-watch"*) ;;
    *) running=$p ;;
  esac
done
if [ "$running" != "0" ]; then
  echo "okkey already running pid=$running"
  echo "$running" > "$PIDF"
  exit 0
fi

if [ -f "$LOG" ] && [ "$(wc -c < "$LOG")" -gt 262144 ]; then
  mv -f "$LOG" "$LOG.1"
fi

cd "$D" || exit 1
nohup setsid "$BIN" "$@" >>"$LOG" 2>&1 </dev/null &
sleep 1
P=""
for p in $(pgrep -f "/data/work/okkey/okkey" 2>/dev/null); do
  a=$(tr '\0' ' ' < /proc/$p/cmdline 2>/dev/null)
  case "$a" in
    *"-watch"*) ;;
    *) P=$p ;;
  esac
done
if [ -n "$P" ]; then
  echo "$P" > "$PIDF"
  echo "okkey started pid=$P log=$LOG"
else
  echo "okkey 启动失败，看 $LOG"
  tail -5 "$LOG" 2>/dev/null
  exit 1
fi
