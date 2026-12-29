#!/bin/sh
# ============================================================
#  doorlight -- BetterMEB 进程插件：开门联动 ID.Light 灯效（v1.0.0）
#  作者：qdlrc ｜ 原 doorlight 教程脚本（v4.1-opt）的商店受管版本。
#  请尊重成果，在此基础开发请注明出处；调试有风险，修改车机请自担。
#
#  规则（只读车门状态，只在状态变化时操作自己投出去的灯效队列项）：
#    四门全关                         -> 熄灭（撤掉自己的队列项）
#    仅左侧开（frontLeft/backLeft）    -> 左侧红 purpose 60  b71063bf-ca21-5481-a41a-a7f02c175adb
#    仅右侧开（frontRight/backRight）  -> 右侧红 purpose 62  def37efe-ef9a-5bf8-a54c-a2ccdb043e0b
#    左右两侧同时开                    -> 中间红 purpose 64  dc8c29b9-6536-54e0-93ad-fdfe888da798
#    bonnet / trunkLid 不算车门，不触发灯效；全关后出现这些状态不改变灯效。
#  设置（config.json，最多 1 秒内热生效）：
#    left-enabled  左门亮灯（仅左门开时是否亮 60）
#    right-enabled 右门亮灯（仅右门开时是否亮 62）
#    both-enabled  双门中红（左右同时开时是否亮 64；关闭后双门同时开不亮）
#    关闭某个开关会立即撤掉当前对应灯效；缺省或非 false 一律按 true 处理。
#  轮询：1 秒 1 次 GET /vehicledynamics/doorsStatus/（原版实测上限，更快会导致中控/小仪表屏闪）；
#        门开着不动时不发任何写请求，只在状态变化（或开关变化）时动灯效。
#  只增删 purpose 60/62/64 的队列项（name 与 purpose UUID 双匹配）；只读车门状态；
#  不改固件、车辆配置或任何系统文件。
#
#  子命令：serve（默认，常驻） | cleanup（幂等清理：停 serve 进程 + 清队列 + 写 cleanup.status）
#  调试变量（生产不设置）：DL_MAXTICKS=N 跑 N 轮直接退出（测试用，不走退出清理）；DL_LOG=路径 改日志位置
# ============================================================
set -u
umask 022

PATH=${PATH:-/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin}
PATH="$PATH:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
export PATH

if [ -z "${PLUGIN_DIR:-}" ]; then
  PLUGIN_DIR=$(cd "$(dirname "$0")/.." 2>/dev/null && pwd)
fi
PLUGIN_DIR=${PLUGIN_DIR:-.}
PLUGIN_DATA_DIR=${PLUGIN_DATA_DIR:-$PLUGIN_DIR/data}
PLUGIN_TMP_DIR=${PLUGIN_TMP_DIR:-$PLUGIN_DIR/tmp}
CFG=${PLUGIN_CONFIG:-$PLUGIN_DIR/config.json}
PAYLOAD=$PLUGIN_DIR/payload/doorlight.sh

HOST='http://[fd53:7cb8:383:3::73]:49520'
Q="$HOST/smartlight/queuedpurposes"
DOORS='http://[fd53:7cb8:383:3::73]:49525/vehicledynamics/doorsStatus/'

P_LEFT='b71063bf-ca21-5481-a41a-a7f02c175adb'   # 60 LGW 左红
P_RIGHT='def37efe-ef9a-5bf8-a54c-a2ccdb043e0b'  # 62 LGW 右红
P_MID='dc8c29b9-6536-54e0-93ad-fdfe888da798'    # 64 LGW 中红

LOG=${DL_LOG:-$PLUGIN_DATA_DIR/doorlight.log}
TMPQ="$PLUGIN_DATA_DIR/q.$$"

mkdir -p "$PLUGIN_DATA_DIR" "$PLUGIN_TMP_DIR" 2>/dev/null || true

log() { printf '%s %s\n' "$(date '+%H:%M:%S')" "$*" >> "$LOG" 2>/dev/null; }

rotate_log() {
  [ -f "$LOG" ] || return 0
  _sz=$(wc -c < "$LOG" 2>/dev/null || echo 0)
  [ "${_sz:-0}" -ge 262144 ] && mv -f "$LOG" "$LOG.1" 2>/dev/null
  return 0
}

write_ready() {
  printf '%s\n' "$1" > "$PLUGIN_TMP_DIR/ready.tmp" 2>/dev/null &&
    mv -f "$PLUGIN_TMP_DIR/ready.tmp" "$PLUGIN_TMP_DIR/ready" 2>/dev/null || true
}

write_cleanup_status() {
  printf '%s\n' "$1" > "$PLUGIN_TMP_DIR/cleanup.status.tmp" 2>/dev/null &&
    mv -f "$PLUGIN_TMP_DIR/cleanup.status.tmp" "$PLUGIN_TMP_DIR/cleanup.status" 2>/dev/null || true
}

# ---- 门状态解析：纯 shell 内建，不 fork 子进程 ----
# 把响应按 { ... } 逐个对象切开，只认同一个对象内 isOpen:true 且 name 为对应车门。
# 成功：LO/RO 置 0/1；读到非 JSON（无 "isOpen"）返回 1，由调用方保持上一状态。
LO=0
RO=0
parse_doors() {
  _b=$1
  case "$_b" in
    *'"isOpen"'*) ;;
    *) return 1 ;;
  esac
  _lo=0; _ro=0
  _r=$_b
  while :; do
    case "$_r" in
      *'{'*) ;;
      *) break ;;
    esac
    _r=${_r#*'{'}
    case "$_r" in
      *'}'*) ;;
      *) break ;;
    esac
    _o=${_r%%'}'*}
    _r=${_r#*'}'}
    case "$_o" in
      *'"isOpen":true'*)
        case "$_o" in
          *'"name":"frontLeft"'*|*'"name":"backLeft"'*) _lo=1 ;;
          *'"name":"frontRight"'*|*'"name":"backRight"'*) _ro=1 ;;
        esac
        ;;
    esac
  done
  LO=$_lo
  RO=$_ro
  return 0
}

# ---- 配置读取：纯 shell 内建（整份读入后按 key 取布尔，缺省按 true）----
CFG_RAW=''
_TOK=true
load_cfg() {
  CFG_RAW=''
  _line=''
  while IFS= read -r _line || [ -n "$_line" ]; do
    CFG_RAW="$CFG_RAW$_line
"
  done 2>/dev/null < "$CFG" || true
}
cfg_bool() {
  _key=$1
  _TOK=true
  _s=$CFG_RAW
  case "$_s" in
    *"\"$_key\""*) ;;
    *) return 0 ;;
  esac
  _s=${_s#*"\"$_key\""}
  _s=${_s#*:}
  while :; do
    case "$_s" in
      [[:space:]]*) _s=${_s#?} ;;
      *) break ;;
    esac
  done
  case "$_s" in
    false*) _TOK=false ;;
  esac
  return 0
}

# ---- 队列操作 ----
CUR=''          # 当前灯效：''/left/right/mid
OURID=''        # 当前自己投出去的队列项 id
CLEANED=0

deluri() {
  _code=$(curl -s -g -6 -m 3 -o /dev/null -w '%{http_code}' -X DELETE "$Q/$1" 2>/dev/null)
  log "DELETE $1 -> ${_code:-000}"
}

# 清掉本插件 purpose 60/62/64 的全部队列项（name 与 purpose UUID 双匹配，不碰别的模块）
purge_ours() {
  _raw=$(curl -s -g -6 -m 3 "$Q/" 2>/dev/null)
  case "$_raw" in
    *'"id"'*) ;;
    *) return 0 ;;
  esac
  printf '%s' "$_raw" | sed 's/},{"id"/}\n{"id"/g' > "$TMPQ" 2>/dev/null || return 0
  _n=0
  while IFS= read -r _qline; do
    case "$_qline" in
      *"\"name\":\"60\",\"purpose\":{\"id\":\"$P_LEFT\""*|\
      *"\"name\":\"62\",\"purpose\":{\"id\":\"$P_RIGHT\""*|\
      *"\"name\":\"64\",\"purpose\":{\"id\":\"$P_MID\""*)
        _rest=${_qline#*\"id\":\"}
        _iid=${_rest%%\"*}
        if [ -n "$_iid" ] && [ "$_iid" != "$_rest" ]; then
          curl -s -g -6 -m 2 -X DELETE "$Q/$_iid" >/dev/null 2>&1
          _n=$((_n + 1))
          [ "$_iid" = "$OURID" ] && OURID=''
        fi
        ;;
    esac
  done < "$TMPQ"
  rm -f "$TMPQ" 2>/dev/null || true
  [ "$_n" -gt 0 ] && log "PURGE cleared=$_n"
  return 0
}

clear_light() {
  _old=$OURID
  CUR=''
  OURID=''
  [ -n "$_old" ] && deluri "$_old"
  return 0
}

# 投新灯效；成功记录 OURID/CUR 并删掉旧队列项（先投新、后撤旧，切换不断档）
switch_to() {
  _want=$1
  case "$_want" in
    left)  _nm=60; _pu=$P_LEFT ;;
    right) _nm=62; _pu=$P_RIGHT ;;
    mid)   _nm=64; _pu=$P_MID ;;
    *) return 1 ;;
  esac
  _hdr=$(curl -s -g -6 -m 3 -i -X POST -H 'Content-Type: application/json' \
        -d "{\"name\":\"$_nm\",\"purpose\":\"/smartlight/purposes/$_pu\"}" "$Q/" 2>/dev/null)
  _loc=$(printf '%s' "$_hdr" | grep -i '^Location:' | tr -d '\r' | sed 's#.*/##')
  if [ -n "$_loc" ]; then
    _old=$OURID
    OURID=$_loc
    CUR=$_want
    log "POST $_want($_nm) -> id=$OURID"
    [ -n "$_old" ] && deluri "$_old"
    return 0
  fi
  log "POST $_want($_nm) FAILED $(printf '%s' "$_hdr" | head -1)"
  return 1
}

# ---- 清理：停掉残留 serve 进程（按完整 payload 路径匹配，不误杀别的插件/cleanup 自身）----
kill_serves() {
  for sig in TERM KILL; do
    found=0
    for p in /proc/[0-9]*; do
      [ -r "$p/cmdline" ] || continue
      _pid=${p##*/}
      [ "$_pid" = "$$" ] && continue
      _cmd=$(tr '\0' ' ' < "$p/cmdline" 2>/dev/null || true)
      case "$_cmd" in
        *"$PAYLOAD"*)
          case "$_cmd" in
            *cleanup*) continue ;;
          esac
          kill -"$sig" "$_pid" 2>/dev/null || true
          found=1
          ;;
      esac
    done
    [ "$found" = "0" ] && break
    [ "$sig" = "TERM" ] && sleep 1
  done
}

serve_exit() {
  [ "$CLEANED" = 1 ] && return 0
  CLEANED=1
  trap '' INT TERM HUP
  clear_light
  purge_ours
  rm -f "$PLUGIN_TMP_DIR/ready" 2>/dev/null || true
  write_cleanup_status "CLEAN"
  log "EXIT pid=$$"
}

serve() {
  rm -f "$PLUGIN_TMP_DIR/ready" "$PLUGIN_TMP_DIR/cleanup.status" 2>/dev/null || true
  rotate_log
  trap 'serve_exit' EXIT
  trap 'exit 0' INT TERM HUP

  B_LEFT=1; B_RIGHT=1; B_BOTH=1
  LO=0; RO=0; ERR=0; READY=0; tick=0
  MAXT=${DL_MAXTICKS:-0}
  case "$MAXT" in ''|*[!0-9]*) MAXT=0 ;; esac

  log "start v1.0.0 pid=$$ doors=$DOORS"
  purge_ours
  log "rule: left=$P_LEFT(60) right=$P_RIGHT(62) mid=$P_MID(64)"

  while :; do
    tick=$((tick + 1))
    if [ "$MAXT" -gt 0 ] && [ "$tick" -gt "$MAXT" ]; then
      CLEANED=1   # 调试档：直接退出，保留现场（生产不会走到这里）
      break
    fi

    # 1) 读门状态（1 req/s，实测上限）
    _body=$(curl -s -g -m 1 "$DOORS" 2>/dev/null)
    if parse_doors "$_body"; then
      [ "$ERR" = 1 ] && log "read recovered"
      ERR=0
      if [ "$READY" = 0 ]; then
        write_ready "READY pid=$$"
        READY=1
        log "READY doors=$LO$RO"
      fi
    else
      [ "$ERR" = 0 ] && log "read error, hold"
      ERR=1
    fi

    # 2) 读设置（实时生效）
    load_cfg
    cfg_bool left-enabled;  [ "$_TOK" = false ] && B_LEFT=0  || B_LEFT=1
    cfg_bool right-enabled; [ "$_TOK" = false ] && B_RIGHT=0 || B_RIGHT=1
    cfg_bool both-enabled;  [ "$_TOK" = false ] && B_BOTH=0  || B_BOTH=1

    # 3) 目标灯效：左右都开 > 仅左 > 仅右 > 无
    want=''
    if [ "$LO" = 1 ] && [ "$RO" = 1 ]; then
      [ "$B_BOTH" = 1 ] && want=mid
    elif [ "$LO" = 1 ]; then
      [ "$B_LEFT" = 1 ] && want=left
    elif [ "$RO" = 1 ]; then
      [ "$B_RIGHT" = 1 ] && want=right
    fi

    # 4) 执行：目标为空 -> 熄灭；目标与当前不同 -> 切换（POST 失败保持现状，下一轮重试）
    if [ -z "$want" ]; then
      if [ -n "$CUR" ]; then
        log "doors=$LO$RO want=none, clear $CUR"
        clear_light
      fi
    elif [ "$want" != "$CUR" ]; then
      log "doors=$LO$RO want=$want (cur=${CUR:-none})"
      switch_to "$want"
    fi

    # 5) 心跳（每小时一条，便于事后确认还在跑）
    if [ $((tick % 3600)) -eq 0 ]; then
      rotate_log
      log "alive tick=$tick cur=${CUR:-none} err=$ERR left=$B_LEFT right=$B_RIGHT both=$B_BOTH"
    fi

    sleep 1
  done

  log "reached DL_MAXTICKS=$MAXT"
}

cleanup_mode() {
  kill_serves
  OURID=''
  CUR=''
  purge_ours
  rm -f "$PLUGIN_TMP_DIR/ready" 2>/dev/null || true
  write_cleanup_status "CLEAN"
  log "cleanup done"
}

case "${1:-serve}" in
  serve) serve ;;
  cleanup) cleanup_mode ;;
  *) echo "usage: $0 serve|cleanup" >&2; exit 2 ;;
esac
