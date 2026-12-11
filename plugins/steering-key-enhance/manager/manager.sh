#!/bin/sh
# steering-key-enhance manager (POSIX sh, runs with busybox ash on the car).
#
# serve    start the key daemons, supervise them, write $PLUGIN_TMP_DIR/ready
#          once every started daemon reports a heartbeat. On TERM/INT the
#          daemons of this session are stopped and the speech-assistant
#          readiness is restored.
# cleanup  stop the daemons of the recorded session, restore the speech-assistant
#          readiness and confirm it, then write CLEAN / FAILED: ... to
#          $PLUGIN_TMP_DIR/cleanup.status. Idempotent.
# config-test FILE   print the switches parsed from FILE (used by the tests).
#
# Session identity: every child is recorded as "<pid> <start tick>" and is only
# signalled when /proc/<pid>/stat still shows the same start tick, so a reused
# pid is never killed. Nothing outside this session is touched.

set -u
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin

SAC='http://[::1]:49670/speechactivationcontroller'
SPEECH_TIMEOUT=3

config_test() {
  printf 'pttCall=%s pttVoice=%s okMedia=%s\n' "$(enabled_of "$1" pttCall)" \
    "$(enabled_of "$1" pttVoice)" "$(enabled_of "$1" okMedia)"
}

# A switch is off only when the config file contains "key": false; a missing
# file or key keeps the feature on.
enabled_of() {
  if grep -q "\"$2\"[[:space:]]*:[[:space:]]*false" "$1" 2>/dev/null; then
    echo false
  else
    echo true
  fi
}

start_tick() {
  _line=$(cat "/proc/$1/stat" 2>/dev/null) || return 1
  _rest=${_line##*) }
  set -- $_rest
  eval "printf '%s\n' \"\${20}\""
}

# A recorded process is still ours only when it has the same start tick and is
# not a zombie.
same_process() {
  [ -n "${2:-}" ] || return 1
  _want=$2
  _line=$(cat "/proc/$1/stat" 2>/dev/null) || return 1
  _rest=${_line##*) }
  set -- $_rest
  [ "${1:-}" != Z ] && [ "$(eval "printf '%s\n' \"\${20}\"")" = "$_want" ]
}

read_identity() {
  # $1 = identity file, $2 = variable for pid, $3 = variable for start tick
  [ -f "$1" ] || return 1
  read -r _pid _tick < "$1" 2>/dev/null || return 1
  case "${_pid:-}:${_tick:-}" in *[!0-9:]*|:*|*:) return 1 ;; esac
  eval "$2=\$_pid"
  eval "$3=\$_tick"
}

stop_recorded() {
  # $1 = identity file; stop only the process that is still the recorded one
  read_identity "$1" pid tick || { rm -f "$1"; return 0; }
  if same_process "$pid" "$tick"; then
    kill "$pid" 2>/dev/null
    _i=0
    while [ "$_i" -lt 50 ] && same_process "$pid" "$tick"; do
      sleep 0.1
      _i=$((_i + 1))
    done
    if same_process "$pid" "$tick"; then
      kill -9 "$pid" 2>/dev/null
      _i=0
      while [ "$_i" -lt 20 ] && same_process "$pid" "$tick"; do
        sleep 0.1
        _i=$((_i + 1))
      done
    fi
    if same_process "$pid" "$tick"; then
      echo "steering-key-enhance: pid $pid did not stop" >&2
      rm -f "$1"
      return 1
    fi
    echo "steering-key-enhance: stopped pid $pid"
  fi
  rm -f "$1"
}

assistant_ids() {
  # ids of the assistants whose readiness this plugin changes
  printf '%s' "$1" | sed 's/},{/}\n{/g' | while read -r ln; do
    id=$(echo "$ln" | grep -o '"id":"[^"]*"' | head -1 | cut -d'"' -f4)
    ty=$(echo "$ln" | grep -o '"type":"[^"]*"' | head -1 | cut -d'"' -f4)
    case "$ty" in native|appconnect|bluetoothHFP) [ -n "$id" ] && echo "$id" ;; esac
  done
}

# Restore the factory state "every assistant ready" and confirm it by reading
# each assistant back. Returns 1 when a changed assistant is not confirmed.
restore_ready() {
  list=$(curl -s --max-time "$SPEECH_TIMEOUT" "$SAC/speechAssistants/" 2>/dev/null)
  if [ -z "$list" ]; then
    # The readiness lives in the HMI process. When it is not running there is
    # no state left to restore.
    echo "steering-key-enhance: speech service not reachable, nothing to restore"
    return 0
  fi
  failed=""
  for id in $(assistant_ids "$list"); do
    code=$(curl -s -o /dev/null -w '%{http_code}' --max-time "$SPEECH_TIMEOUT" -X POST \
      -H 'Content-Type: application/json' -d '{"isClientReady":true}' \
      "$SAC/speechAssistants/$id" 2>/dev/null)
    state=$(curl -s --max-time "$SPEECH_TIMEOUT" "$SAC/speechAssistants/$id" 2>/dev/null \
      | grep -o '"isClientReady":[a-z]*' | head -1 | cut -d: -f2)
    echo "steering-key-enhance: restore isClientReady http=$code state=$state id=$id"
    if [ "$state" != "true" ]; then
      failed="$failed $id"
    fi
  done
  [ -z "$failed" ] || { echo "steering-key-enhance: readiness not confirmed for$failed" >&2; return 1; }
}

init_dirs() {
  mkdir -p "$DATA/logs" "$TMP" 2>/dev/null || true
}

children_of() {
  # names of the daemons the switches ask for
  _c=""
  [ "$(enabled_of "$CONFIG" pttCall)" = true ] || [ "$(enabled_of "$CONFIG" pttVoice)" = true ] && _c="ptt-phone"
  [ "$(enabled_of "$CONFIG" okMedia)" = true ] && _c="$_c ok-media"
  echo "$_c"
}

voice_gate_of() {
  if [ "$(enabled_of "$CONFIG" pttVoice)" = true ]; then echo 1; else echo 0; fi
}

start_child() {
  # $1 = daemon name
  [ -f "$PLUGIN_DIR/daemon/$1-daemon.sh" ] || { echo "steering-key-enhance: missing daemon/$1-daemon.sh" >&2; return 1; }
  SWK_DATA_DIR="$DATA" SWK_TMP_DIR="$TMP" SWK_VOICE_GATE="$GATE" \
    /bin/sh "$PLUGIN_DIR/daemon/$1-daemon.sh" </dev/null >>"$DATA/logs/$1.log" 2>&1 &
  pid=$!
  tick=$(start_tick "$pid")
  printf '%s %s\n' "$pid" "$tick" > "$DATA/$1.pid"
  echo "steering-key-enhance: started $1 pid=$pid"
}

child_alive() {
  read_identity "$DATA/$1.pid" _p _t && same_process "$_p" "$_t"
}

wait_heartbeats() {
  _i=0
  while [ "$_i" -lt 40 ]; do
    _ok=1
    for name in $CHILDREN; do
      child_alive "$name" || { echo "steering-key-enhance: $name exited at startup" >&2; return 1; }
      [ -s "$TMP/hb.$name" ] || _ok=0
    done
    [ "$_ok" = 1 ] && return 0
    sleep 0.5
    _i=$((_i + 1))
  done
  echo "steering-key-enhance: no heartbeat from the daemons" >&2
  return 1
}

stop_children() {
  _rc=0
  for name in ptt-phone ok-media; do
    stop_recorded "$DATA/$name.pid" || _rc=1
  done
  return "$_rc"
}

on_signal() {
  trap - TERM INT HUP
  rm -f "$TMP/ready"
  stop_children || true
  [ "$GATE_RESTORABLE" = 1 ] && { restore_ready || true; }
  rm -f "$DATA/manager.pid"
  exit 0
}

legacy_running() {
  # daemons of the earlier manual deployment (/data/lge/...) must not run next
  # to this plugin: both would answer the same key press
  # Only a shell that runs a script from the old deployment directories counts
  # (/data/lge/ptt-phone-daemon, /data/lge/ok-media-daemon). A command line
  # that merely mentions those names, for example an editor or a diagnostic
  # shell, must not block the start.
  for f in /proc/[0-9]*/cmdline; do
    [ -r "$f" ] || continue
    c=$(tr '\000' '\n' < "$f" 2>/dev/null) || continue
    case "$c" in *"$PLUGIN_DIR/daemon/"*) continue ;; esac
    first=$(printf '%s\n' "$c" | head -n 1)
    case "$first" in */sh|sh|*/bash|bash|*/ash|ash|*/busybox) ;; *) continue ;; esac
    if printf '%s\n' "$c" | grep -Eq '(^|/)(ptt-phone-daemon|ok-media-daemon)/[^/]*\.sh$'; then
      return 0
    fi
  done
  return 1
}

serve() {
  mkdir -p "$DATA" 2>/dev/null
  if legacy_running; then
    echo "steering-key-enhance: the manually deployed ptt-phone-daemon / ok-media-daemon is still running; stop it first (see README)" >&2
    return 1
  fi
  if [ -f "$DATA/manager.pid" ] && read_identity "$DATA/manager.pid" mpid mtick \
    && same_process "$mpid" "$mtick"; then
    echo "steering-key-enhance: manager already running (pid $mpid)" >&2
    return 1
  fi
  printf '%s %s\n' "$$" "$(start_tick $$)" > "$DATA/manager.pid"
  init_dirs
  rm -f "$TMP/ready" "$TMP/hb.ptt-phone" "$TMP/hb.ok-media"
  stop_children || true
  CHILDREN=$(children_of)
  GATE=$(voice_gate_of)
  case "$CHILDREN" in *ptt-phone*) [ "$GATE" = 1 ] && GATE_RESTORABLE=1 || GATE_RESTORABLE=0 ;; *) GATE_RESTORABLE=0 ;; esac
  # cleanup.sh runs as a separate process and must know whether this session
  # changed the speech-assistant readiness.
  echo "$GATE_RESTORABLE" > "$DATA/gate"
  [ -n "$CHILDREN" ] || echo "steering-key-enhance: every switch is off, running idle"
  for name in $CHILDREN; do
    start_child "$name"
  done
  trap on_signal TERM INT HUP
  if ! wait_heartbeats; then
    on_signal
  fi
  echo "steering-key-enhance: ready (daemons:$CHILDREN gate=$GATE)"
  printf 'READY\n' > "$TMP/ready"
  crashes=0
  while :; do
    for name in $CHILDREN; do
      if ! child_alive "$name"; then
        echo "steering-key-enhance: $name is gone, restarting" >&2
        crashes=$((crashes + 1))
        [ "$crashes" -le 5 ] || { echo "steering-key-enhance: too many restarts" >&2; on_signal; }
        rm -f "$TMP/ready"
        start_child "$name"
        wait_heartbeats || on_signal
        printf 'READY\n' > "$TMP/ready"
      fi
    done
    sleep 2
  done
}

cleanup() {
  mkdir -p "$DATA" 2>/dev/null
  init_dirs
  rm -f "$TMP/ready"
  stop_recorded "$DATA/manager.pid" || true
  rc=0
  stop_children || rc=1
  if [ -f "$DATA/gate" ] && [ "$(cat "$DATA/gate" 2>/dev/null)" = 1 ]; then
    restore_ready || rc=1
  fi
  rm -f "$DATA/manager.pid" "$DATA/ptt-phone.pid" "$DATA/ok-media.pid" "$DATA/gate"
  rm -f "$TMP/hb.ptt-phone" "$TMP/hb.ok-media"
  if [ "$rc" = 0 ]; then
    echo "steering-key-enhance: cleanup complete"
    printf 'CLEAN\n' > "$TMP/cleanup.status"
  else
    printf 'FAILED: daemons or speech-assistant readiness not confirmed\n' > "$TMP/cleanup.status"
  fi
  return "$rc"
}

case "${1:-}" in
  config-test)
    [ -n "${2:-}" ] || { echo "usage: manager.sh config-test FILE" >&2; exit 2; }
    config_test "$2"
    ;;
  serve|cleanup)
    PLUGIN_DIR=${PLUGIN_DIR:-}
    [ -n "$PLUGIN_DIR" ] || { echo "steering-key-enhance: PLUGIN_DIR is required" >&2; exit 2; }
    DATA=${PLUGIN_DATA_DIR:-/data/local/steering-key-enhance}
    TMP=${PLUGIN_TMP_DIR:-/tmp/steering-key-enhance}
    CONFIG="$DATA/config.json"
    GATE=0
    GATE_RESTORABLE=0
    CHILDREN=""
    if [ "$1" = serve ]; then
      serve
    else
      cleanup
    fi
    ;;
  *)
    echo "usage: manager.sh serve|cleanup|config-test FILE" >&2
    exit 2
    ;;
esac
