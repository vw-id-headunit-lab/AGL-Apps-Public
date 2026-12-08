#!/bin/sh
# 停止 okkey，原子可逆
P=$(pgrep -f "okkey/okkey" 2>/dev/null)
if [ -z "$P" ]; then
  echo "okkey 未运行"
  rm -f /tmp/okkey.pid
  exit 0
fi
kill $P 2>/dev/null
i=0
while [ $i -lt 20 ]; do
  pgrep -f "okkey/okkey" >/dev/null 2>&1 || break
  sleep 0.1
  i=$((i+1))
done
if pgrep -f "okkey/okkey" >/dev/null 2>&1; then
  kill -9 $(pgrep -f "okkey/okkey") 2>/dev/null
fi
rm -f /tmp/okkey.pid
echo "okkey stopped"
