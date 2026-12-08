#!/bin/sh
# 标定/排障：只记录 OK 键状态变化，不注入。
# 用法：sh watch.sh start   → 后台开始记录；按几下 OK 键；sh watch.sh show 看结果
D=/data/work/okkey
case "$1" in
  stop|"")
    pkill -f "okkey -watch" 2>/dev/null
    echo "已停止记录"
    grep -E "初始状态|状态变化" /tmp/okkey-watch.log 2>/dev/null | head -30
    ;;
  show)
    echo "--- 状态序列"
    grep -E "初始状态|状态变化" /tmp/okkey-watch.log 2>/dev/null | head -30
    echo "--- 尾"
    tail -6 /tmp/okkey-watch.log 2>/dev/null
    ;;
  start|*)
    pkill -f "okkey -watch" 2>/dev/null
    rm -f /tmp/okkey-watch.log
    nohup setsid "$D/okkey" -watch -v >>/tmp/okkey-watch.log 2>&1 </dev/null &
    sleep 1
    echo "已后台记录，请按几下方向盘 OK 键，之后执行：sh /data/work/okkey/watch.sh show"
    ;;
esac
