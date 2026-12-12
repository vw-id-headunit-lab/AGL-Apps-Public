#!/bin/sh
# BetterMEB daemon entrypoint: start the system-resource collector, report the
# daemon ready, then attach the HMI agent (and its floating card) whenever the
# HMI app grid becomes available. The HMI may need minutes after boot, so this
# retries forever instead of giving up.
set -u
: "${PLUGIN_DIR:?}"
: "${PLUGIN_TMP_DIR:?}"
LOAD="$PLUGIN_DIR/hmi/load.sh"
COLLECT="$PLUGIN_DIR/hmi/collect.sh"
STATS=/tmp/sysmon-stats
PIDFILE=/tmp/sysmon-collector.pid
mkdir -p "$PLUGIN_TMP_DIR"
rm -f "$PLUGIN_TMP_DIR/ready" "$PLUGIN_TMP_DIR/cleanup.status"

stop_collector() {
    if [ -s "$PIDFILE" ]; then
        old=$(cat "$PIDFILE" 2>/dev/null || true)
        case "$old" in
            ''|*[!0-9]*) ;;
            *) kill "$old" 2>/dev/null || true ;;
        esac
        rm -f "$PIDFILE"
    fi
}

start_collector() {
    stop_collector
    nohup sh "$COLLECT" loop </dev/null >> /tmp/sysmon-collector.log 2>&1 3>&- &
    printf '%s\n' "$!" > "$PIDFILE"
    echo "collector pid=$! log=/tmp/sysmon-collector.log"
}

collector_stale() {
    [ -s "$PIDFILE" ] || return 0
    pid=$(cat "$PIDFILE" 2>/dev/null || echo '')
    case "$pid" in
        ''|*[!0-9]*) return 0 ;;
    esac
    kill -0 "$pid" 2>/dev/null || return 0
    [ -s "$STATS" ] || return 0
    modified=$(stat -c %Y "$STATS" 2>/dev/null || echo '')
    [ -n "$modified" ] || return 1
    now=$(date +%s 2>/dev/null || echo 0)
    [ "$now" -gt 0 ] || return 1
    [ $((now - modified)) -gt 20 ] && return 0
    return 1
}

start_collector
# Report ready immediately: the grid entry can follow minutes later and
# BetterMEB's start timeout must not kill the attach retry loop.
printf 'COLLECT_START\n' > "$PLUGIN_TMP_DIR/ready"

attach() {
    sh "$LOAD" install 2>&1 | tail -n 1 || true
}

registered() {
    out=$(sh "$LOAD" status 2>&1 | tail -n 1 || true)
    case "$out" in
        *"owned=true grid=true"*) return 0 ;;
    esac
    return 1
}

while :; do
    reply=$(attach)
    case "$reply" in
        *MENU_REGISTERED*)
            printf '%s\n' "$reply" > "$PLUGIN_TMP_DIR/ready"
            echo "attached: $reply"
            break
            ;;
        *)
            echo "attach pending: $reply"
            ;;
    esac
    sleep 10
done

while :; do
    sleep 30
    if ! registered; then
        reply=$(attach)
        case "$reply" in
            *MENU_REGISTERED*) printf '%s\n' "$reply" > "$PLUGIN_TMP_DIR/ready" ;;
        esac
    fi
    if collector_stale; then
        echo "collector stale, restarting"
        start_collector
    fi
done
