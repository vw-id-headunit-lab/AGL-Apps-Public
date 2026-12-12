#!/bin/sh
# Read CPU/GPU temperatures from the QNX domain (Samsung TMU) over SSH.
#
# The AGL kernel has no thermal class at all on this head unit; the real TMU is
# owned by QNX and its SysInfo process logs the values to slog2 every 10 s:
#   TEMP:[/dev/tmu/cpucl0]55, [/dev/tmu/cpucl1]54, [/dev/tmu/g3d00]53, ...
# We only read that line; nothing is written on the QNX side.
#
# Output (nothing when QNX is unreachable / no credentials):
#   temp_c=55
#   temp_gpu=53
#   temp_src=qnx-tmu
set -u
CTRL=${SYSMON_QNX_CONTROL:-/tmp/sysmon-qnx.sock}
QNX_CONFIG_DIR=${QNX_CONFIG_DIR:-/data/screen-off/qnx}
QNX_HOST=${QNX_HOST:-}
QNX_USER=${QNX_USER:-}
QNX_PASSWORD=${QNX_PASSWORD:-}
QNX_KNOWN_HOSTS=${QNX_KNOWN_HOSTS:-}

read_file() {
    if [ -f "$1" ] && [ ! -L "$1" ]; then
        head -n 1 "$1" 2>/dev/null | tr -d '[:space:]'
    fi
    return 0
}

load_credentials() {
    dir=''
    for candidate in "$QNX_CONFIG_DIR" /data/id6x-traffic-qnx; do
        if [ -d "$candidate" ] && [ -n "$(read_file "$candidate/host")" ]; then
            dir=$candidate
            break
        fi
    done
    if [ -n "$dir" ]; then
        [ -z "$QNX_HOST" ] && QNX_HOST=$(read_file "$dir/host")
        [ -z "$QNX_USER" ] && QNX_USER=$(read_file "$dir/user")
        [ -z "$QNX_PASSWORD" ] && QNX_PASSWORD=$(read_file "$dir/password")
        [ -z "$QNX_KNOWN_HOSTS" ] && QNX_KNOWN_HOSTS=$(read_file "$dir/known_hosts")
    fi
    if [ -z "$QNX_HOST" ] && [ -r /data/qnx-splash/scripts/ivi-env.sh ]; then
        . /data/qnx-splash/scripts/ivi-env.sh 2>/dev/null || true
        [ -z "$QNX_HOST" ] && QNX_HOST=${QHOST:-}
        [ -z "$QNX_PASSWORD" ] && QNX_PASSWORD=${QPW:-}
        [ -z "$QNX_USER" ] && QNX_USER=root
    fi
    [ -n "$QNX_USER" ] || QNX_USER=root
}

ssh_base() {
    if [ -n "$QNX_KNOWN_HOSTS" ] && [ -f "$QNX_KNOWN_HOSTS" ]; then
        printf '%s' "-F /dev/null -q -o ConnectTimeout=6 -o NumberOfPasswordPrompts=1 -o StrictHostKeyChecking=yes -o UserKnownHostsFile=$QNX_KNOWN_HOSTS"
    else
        printf '%s' "-F /dev/null -q -o ConnectTimeout=6 -o NumberOfPasswordPrompts=1 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null"
    fi
}

ensure_master() {
    [ -S "$CTRL" ] || return 1
    ssh -o ControlPath="$CTRL" -o ConnectTimeout=2 "$QNX_USER@$QNX_HOST" -O check >/dev/null 2>&1
}

start_master() {
    rm -f "$CTRL"
    base=$(ssh_base)
    if [ -n "$QNX_PASSWORD" ] && command -v sshpass >/dev/null 2>&1; then
        SSHPASS=$QNX_PASSWORD sshpass -e ssh $base -M -N -f \
            -o ControlMaster=yes -o ControlPath="$CTRL" -o ControlPersist=300 \
            "$QNX_USER@$QNX_HOST" >/dev/null 2>&1 || return 1
    else
        ssh $base -M -N -f -o ControlMaster=yes -o ControlPath="$CTRL" \
            -o ControlPersist=300 "$QNX_USER@$QNX_HOST" >/dev/null 2>&1 || return 1
    fi
    i=0
    while [ "$i" -lt 40 ]; do
        [ -S "$CTRL" ] && return 0
        sleep 0.1
        i=$((i + 1))
    done
    return 1
}

query() {
    # The QNX sshd wrapper execs the command directly, so always feed a script
    # through /bin/sh -s (same convention as the screen-off plugin).
    script="slog2info -b MgrSysInfo 2>/dev/null | grep 'TEMP:' | tail -1"
    if ensure_master; then
        printf '%s\n' "$script" | ssh -o ControlPath="$CTRL" -o ConnectTimeout=2 \
            "$QNX_USER@$QNX_HOST" '/bin/sh -s' 2>/dev/null && return 0
    fi
    base=$(ssh_base)
    if [ -n "$QNX_PASSWORD" ] && command -v sshpass >/dev/null 2>&1; then
        printf '%s\n' "$script" | SSHPASS=$QNX_PASSWORD sshpass -e ssh $base -T \
            "$QNX_USER@$QNX_HOST" '/bin/sh -s' 2>/dev/null
    else
        printf '%s\n' "$script" | ssh $base -T "$QNX_USER@$QNX_HOST" '/bin/sh -s' 2>/dev/null
    fi
}

load_credentials
[ -n "$QNX_HOST" ] || exit 0

line=$(query)
[ -n "$line" ] || exit 0
line=$(printf '%s\n' "$line" | tail -1)

cpu_max=0
gpu_max=0
for name in cpucl0 cpucl1; do
    value=$(printf '%s\n' "$line" | sed -n "s/.*$name\]\([0-9][0-9]*\).*/\1/p")
    [ -n "$value" ] && [ "$value" -gt "$cpu_max" ] && cpu_max=$value
done
for name in g3d00 g3d1; do
    value=$(printf '%s\n' "$line" | sed -n "s/.*$name\]\([0-9][0-9]*\).*/\1/p")
    [ -n "$value" ] && [ "$value" -gt "$gpu_max" ] && gpu_max=$value
done

if [ "$cpu_max" -gt 0 ]; then
    printf 'temp_c=%s\n' "$cpu_max"
    printf 'temp_src=qnx-tmu\n'
fi
[ "$gpu_max" -gt 0 ] && printf 'temp_gpu=%s\n' "$gpu_max"
exit 0
