#!/bin/sh
# steering-key-enhance: steering OK key -> CarLife media daemon (v3.1 logic,
# verified on a real car: 10/10 confirmed, no duplicate on jitter / long press):
#   release re-arm (one trigger per physical press), 1s cooldown, async playback
#   confirmation, baiduCarlife media-focus gate.
# No input / HMI / viewhandler / QNX change is made; only local HMI REST
# endpoints are read and posted to.
#
# v3.1 fix: keyEvent UUIDs are allocated per service boot and are NOT stable.
# Resolve the current play / playPause UUID from the keyEvents catalog at
# action time instead of posting to hardcoded (stale, 404) UUIDs.
#
# RSI channel:
#   POST /smartphoneintegration/keyEvents/<id>  body {"state":"pressed"|"released"}  (no trailing slash)
#   playPause event: playing -> paused
#   play event: paused  -> playing
D=${SWK_DATA_DIR:-/tmp/steering-key-enhance}
TMPD=${SWK_TMP_DIR:-/tmp/steering-key-enhance}
KEYS_URL='http://[::1]:49611/input/keyStates/'
SESS_URL='http://[::1]:49533/smartphoneintegration/smartphoneIntegrationSessions/'
EVENTS_URL='http://[::1]:49533/smartphoneintegration/keyEvents/'
BASE='http://[::1]:49533/smartphoneintegration/keyEvents'
LOG="$D/logs/ok-media-daemon.log"
HB="$TMPD/hb.ok-media"

mkdir -p "$D/logs" "$TMPD" 2>/dev/null
if [ -f "$LOG" ]; then
  sz=$(wc -c < "$LOG" 2>/dev/null | tr -d ' ')
  case "$sz" in ''|*[!0-9]*) sz=0 ;; esac
  if [ "$sz" -gt 524288 ]; then mv -f "$LOG" "$LOG.old" 2>/dev/null; fi
fi
log() { echo "$(date +%s) $*" >> "$LOG"; }
log "==== DAEMON_START pid=$$ poll=0.3s cooldown=1s release-rearm=2samples ===="

post_key() {
  kid="$1"; eid="$2"; st="$3"
  code=$(curl -s --max-time 4 -o "$TMPD/okmedia_post.resp" -w '%{http_code}' \
    -X POST -H 'Content-Type: application/json' \
    -d "{\"state\":\"$st\"}" "$BASE/$eid" 2>/dev/null)
  log "POST key=$kid state=$st http=$code resp=$(head -c 180 "$TMPD/okmedia_post.resp" 2>/dev/null)"
}

# Resolve the current event UUID for a keyId (play / playPause / ...).
# Echoes the UUID, or an empty line when the catalog does not list it.
event_uuid() {
  _kid="$1"
  _list=$(curl -s --max-time 4 "$EVENTS_URL" 2>/dev/null)
  echo "$_list" \
    | grep -oE "\{[^{}]*\"keyId\":\"$_kid\"[^{}]*\}" \
    | head -1 | grep -oE '"id":"[^"]*"' | head -1 | cut -d'"' -f4
}

# returns 0 if an action was sent; 1 if skipped (no focus / unsupported state)
do_action() {
  S=$(curl -s --max-time 4 "$SESS_URL" 2>/dev/null)
  if ! echo "$S" | grep -q '"technology":"baiduCarlife"'; then
    log "SKIP no-baiduCarlife-session"; return 1
  fi
  if ! echo "$S" | grep -q '"currentPlayback":{"id"'; then
    log "SKIP no-currentPlayback-item"; return 1
  fi
  PS=$(echo "$S" | grep -oE '"playbackState":"[a-zA-Z]+"' | head -1 | cut -d'"' -f4)
  case "$PS" in
    playing)
      PP=$(event_uuid playPause)
      if [ -z "$PP" ]; then
        log "SKIP playPause-event-not-found"; return 1
      fi
      log "ACTION playing -> playPause id=$PP"
      post_key playPause "$PP" pressed; sleep 0.2
      post_key playPause "$PP" released
      PENDING_EXPECT=paused; PENDING_AT=$(( $(date +%s) + 3 ))
      return 0 ;;
    paused)
      PL=$(event_uuid play)
      if [ -z "$PL" ]; then
        log "SKIP play-event-not-found"; return 1
      fi
      log "ACTION paused -> play id=$PL"
      post_key play "$PL" pressed; sleep 0.2
      post_key play "$PL" released
      PENDING_EXPECT=playing; PENDING_AT=$(( $(date +%s) + 3 ))
      return 0 ;;
    *)
      log "SKIP playbackState=$PS"; return 1 ;;
  esac
}

confirm_pending() {
  [ -z "$PENDING_EXPECT" ] && return 0
  now=$(date +%s)
  [ "$now" -lt "$PENDING_AT" ] && return 0
  S=$(curl -s --max-time 4 "$SESS_URL" 2>/dev/null)
  actual=$(echo "$S" | grep -oE '"playbackState":"[a-zA-Z]+"' | head -1 | cut -d'"' -f4)
  if [ "$actual" = "$PENDING_EXPECT" ]; then
    log "CONFIRMED expect=$PENDING_EXPECT actual=$actual"
  else
    log "WARN_MISMATCH expect=$PENDING_EXPECT actual=$actual (no auto-resend)"
  fi
  PENDING_EXPECT=""
}

trap 'log "DAEMON_STOP"; exit 0' TERM INT

prev=""; armed=1; last_trig=0; release_streak=0; tick=0
PENDING_EXPECT=""; PENDING_AT=0

while true; do
  tick=$((tick+1))
  now=$(date +%s)
  KS=$(curl -s --max-time 2 "$KEYS_URL" 2>/dev/null)
  cur=$(echo "$KS" \
    | grep -oE '\{[^{}]*"name":"mflOkKeyState"[^{}]*\}' | head -1 \
    | grep -oE '"advancedState":"[^"]*"' | head -1 | cut -d'"' -f4)
  [ -z "$cur" ] && cur="UNKNOWN"

  # release re-arm: need 2 consecutive noState samples (~0.6s) after a trigger
  if [ "$cur" = "noState" ]; then
    release_streak=$((release_streak+1))
    if [ "$armed" -eq 0 ] && [ "$release_streak" -ge 2 ]; then
      armed=1; log "REARMED after release"
    fi
  else
    release_streak=0
  fi

  if [ "$cur" = "pressedNormal" ] && [ "$prev" != "pressedNormal" ] \
     && [ "$armed" -eq 1 ] && [ $((now - last_trig)) -ge 1 ]; then
    log "EDGE pressedNormal prev=$prev armed=$armed"
    if do_action; then
      armed=0; last_trig=$now; release_streak=0
    fi
  fi

  confirm_pending

  if [ "$cur" != "$prev" ]; then log "STATE $prev -> $cur"; fi
  prev="$cur"
  echo "$tick" > "$HB" 2>/dev/null
  sleep 0.3
done
