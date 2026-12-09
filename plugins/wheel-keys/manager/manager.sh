#!/bin/sh
# wheel-keys 受管入口：BetterMEB 监督本进程，本进程监督 bin/okkey 键位引擎。
#
#   serve   前台常驼：拉起引擎 → 写出 ready → 监督 → 收到 TERM 时回收引擎并写 cleanup.status
#   cleanup 独立兜底：只回收本插件写下的 pid，不碰外部拉起的 okkey
set -eu
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/data/work/carnet

PLUGIN_DIR="${PLUGIN_DIR:?PLUGIN_DIR is required}"
PLUGIN_TMP_DIR="${PLUGIN_TMP_DIR:?PLUGIN_TMP_DIR is required}"
DATA_DIR="${PLUGIN_DATA_DIR:-$PLUGIN_TMP_DIR/data}"

BIN="$PLUGIN_DIR/bin/okkey"
KEYMAP="$DATA_DIR/keymap.json"
TRIGGER="$DATA_DIR/trigger"
ENGINE_LOG="$DATA_DIR/engine.log"
ARGS_FILE="$DATA_DIR/engine.args"
PID_FILE="$PLUGIN_TMP_DIR/engine.pid"
LOCK_DIR="$PLUGIN_TMP_DIR/instance.lock"

ENGINE_PID=""
EXTRA=""

note() {
    printf '%s\n' "$1" >"$PLUGIN_TMP_DIR/cleanup.status" 2>/dev/null || true
}

alive() {
    if [ -z "${1:-}" ]; then
        return 1
    fi
    kill -0 "$1" 2>/dev/null
}

read_pid() {
    cat "$PID_FILE" 2>/dev/null || true
}

stop_pid() {
    pid="${1:-}"
    if [ -z "$pid" ]; then
        rm -f "$PID_FILE"
        return 0
    fi
    if alive "$pid"; then
        kill "$pid" 2>/dev/null || true
        i=0
        while [ "$i" -lt 30 ] && alive "$pid"; do
            sleep 0.2
            i=$((i + 1))
        done
        if alive "$pid"; then
            kill -9 "$pid" 2>/dev/null || true
        fi
    fi
    rm -f "$PID_FILE"
}

shutdown() {
    trap - TERM INT
    stop_pid "$ENGINE_PID"
    note CLEAN
    rm -rf "$LOCK_DIR"
    exit 0
}

start_engine() {
    # EXTRA 来自 engine.args，按空白拆成多个参数（故意的词拆分）
    # shellcheck disable=SC2086
    "$BIN" -keymap "$KEYMAP" -trigger "$TRIGGER" -log "$ENGINE_LOG" $EXTRA &
    ENGINE_PID=$!
    printf '%s\n' "$ENGINE_PID" >"$PID_FILE"
}

serve() {
    if [ ! -x "$BIN" ]; then
        note "FAILED: 缺少 $BIN"
        echo "缺少 $BIN" >&2
        exit 1
    fi
    mkdir -p "$DATA_DIR"
    chmod 700 "$DATA_DIR" 2>/dev/null || true

    if ! mkdir "$LOCK_DIR" 2>/dev/null; then
        holder=$(cat "$LOCK_DIR/pid" 2>/dev/null || true)
        if alive "$holder"; then
            echo "已有实例在运行 pid=$holder，本次不重复启动" >&2
            exit 0
        fi
        rm -rf "$LOCK_DIR"
        mkdir "$LOCK_DIR"
    fi
    printf '%s\n' "$$" >"$LOCK_DIR/pid"

    if [ ! -f "$KEYMAP" ]; then
        cp "$PLUGIN_DIR/config.json" "$KEYMAP"
    fi
    if [ ! -f "$ARGS_FILE" ] && [ -f "$PLUGIN_DIR/engine.args" ]; then
        cp "$PLUGIN_DIR/engine.args" "$ARGS_FILE"
    fi
    if [ -f "$ARGS_FILE" ]; then
        EXTRA=$(tr '\n' ' ' <"$ARGS_FILE")
    fi

    rm -f "$PLUGIN_TMP_DIR/cleanup.status" "$PLUGIN_TMP_DIR/ready"
    trap 'shutdown' TERM INT
    start_engine

    ready=0
    i=0
    while [ "$i" -lt 150 ]; do
        if ! alive "$ENGINE_PID"; then
            break
        fi
        if [ -s "$ENGINE_LOG" ] && grep -q '启动 version=' "$ENGINE_LOG" 2>/dev/null; then
            ready=1
            break
        fi
        sleep 0.2
        i=$((i + 1))
    done

    if [ "$ready" -ne 1 ]; then
        stop_pid "$ENGINE_PID"
        note "FAILED: 引擎未就绪（看 $ENGINE_LOG）"
        rm -rf "$LOCK_DIR"
        exit 1
    fi

    version=$(sed -n 's/.*启动 version=\([^ ]*\) .*/\1/p' "$ENGINE_LOG" | tail -n 1)
    printf 'pid=%s engine=%s version=%s\n' "$$" "$ENGINE_PID" "$version" >"$PLUGIN_TMP_DIR/ready"

    while alive "$ENGINE_PID"; do
        sleep 1
    done
    note "FAILED: 引擎已退出（看 $ENGINE_LOG）"
    rm -rf "$LOCK_DIR"
    exit 1
}

cleanup() {
    pid=$(read_pid)
    if alive "$pid"; then
        cmdline=""
        if [ -r "/proc/$pid/cmdline" ]; then
            cmdline=$(tr '\0' ' ' <"/proc/$pid/cmdline" 2>/dev/null || true)
        fi
        case "$cmdline" in
            *"$BIN"*) stop_pid "$pid" ;;
            *) rm -f "$PID_FILE" ;;
        esac
    else
        rm -f "$PID_FILE"
    fi
    rm -rf "$LOCK_DIR"
    note CLEAN
    echo "cleanup done"
}

case "${1:-serve}" in
    serve)
        serve
        ;;
    cleanup)
        cleanup
        ;;
    *)
        echo "usage: manager.sh serve|cleanup" >&2
        exit 2
        ;;
esac
