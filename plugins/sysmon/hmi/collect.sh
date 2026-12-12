#!/bin/sh
# System-resource collector for the sysmon BetterMEB plugin.
#
# Runs in the plugin daemon context (root, outside the HMI JVM) and publishes a
# flat key=value snapshot atomically once per second. The HMI process only
# reads that file: its Smack label cannot reliably read /proc/stat.
#
# Usage: collect.sh [loop|once]
set -u
OUT=${SYSMON_STATS:-/tmp/sysmon-stats}
PREV=${SYSMON_CPU_PREV:-/tmp/sysmon-cpu.prev}
TMP="$OUT.tmp"
PREV_TMP="$PREV.tmp"
INTERVAL=${SYSMON_INTERVAL:-1}
LOG=${SYSMON_COLLECTOR_LOG:-/tmp/sysmon-collector.log}
DIR=$(CDPATH='' cd "$(dirname "$0")" && pwd -P)
QNX_TEMP=${SYSMON_QNX_TEMP:-/tmp/sysmon-qnx-temp}
QNX_PERIOD=${SYSMON_QNX_PERIOD:-30}
# Overridable only so the parsing can be tested outside /sys; the plugin never
# sets these on the car.
THERMAL_GLOB=${SYSMON_THERMAL:-/sys/class/thermal/thermal_zone*}
HWMON_GLOB=${SYSMON_HWMON:-/sys/class/hwmon/hwmon*}

say() {
    printf '%s %s\n' "$(date 2>/dev/null || echo -)" "$*" >> "$LOG" 2>/dev/null || true
}

# --- CPU: deltas between successive /proc/stat samples ------------------------
emit_cpu() {
    [ -r /proc/stat ] || return 0
    awk -v prev="$PREV" -v newprev="$PREV_TMP" '
        BEGIN {
            while ((getline line < prev) > 0) {
                split(line, a, " ")
                if (a[1] == "all") { pt["all"] = a[2]; pb["all"] = a[3] }
                else if (a[1] != "") { pt[a[1] + 0] = a[2]; pb[a[1] + 0] = a[3] }
            }
            close(prev)
        }
        /^cpu/ {
            key = $1
            sub(/^cpu/, "", key)
            t = 0
            for (i = 2; i <= NF; i++) t += $i
            b = t - $5 - $6
            if (key == "") { idx = "all" } else { idx = key + 0; cores++ }
            dt = t - pt[idx]
            db = b - pb[idx]
            pct[idx] = (dt > 0) ? (100.0 * db / dt) : 0
            nt[idx] = t
            nb[idx] = b
        }
        END {
            printf "cores=%d\n", cores + 0
            printf "cpu=%.1f\n", pct["all"] + 0
            s = ""
            for (i = 0; i < cores; i++) {
                if (i > 0) s = s "|"
                s = s sprintf("%.1f", pct[i] + 0)
            }
            printf "cores_pct=%s\n", s
            for (i = 0; i < cores; i++) printf "%d %d %d\n", i, nt[i], nb[i] > newprev
            if ("all" in nt) printf "all %d %d\n", nt["all"], nb["all"] > newprev
        }
    ' /proc/stat
}

emit_mem() {
    [ -r /proc/meminfo ] || return 0
    awk '
        /^MemTotal:/     { printf "mem_total_kb=%d\n", $2 }
        /^MemAvailable:/ { printf "mem_avail_kb=%d\n", $2 }
        /^MemFree:/      { printf "mem_free_kb=%d\n", $2 }
        /^Buffers:/      { printf "mem_buffers_kb=%d\n", $2 }
        /^Cached:/       { printf "mem_cached_kb=%d\n", $2 }
        /^SwapTotal:/    { printf "swap_total_kb=%d\n", $2 }
        /^SwapFree:/     { printf "swap_free_kb=%d\n", $2 }
    ' /proc/meminfo
}

emit_freq() {
    freq_sum=0
    freq_n=0
    freq_max=0
    governor=''
    for dir in /sys/devices/system/cpu/cpu[0-9]*; do
        [ -d "$dir/cpufreq" ] || continue
        value=$(cat "$dir/cpufreq/scaling_cur_freq" 2>/dev/null || true)
        case "$value" in
            ''|*[!0-9]*) ;;
            *) freq_sum=$((freq_sum + value)); freq_n=$((freq_n + 1)) ;;
        esac
        maximum=$(cat "$dir/cpufreq/scaling_max_freq" 2>/dev/null || true)
        case "$maximum" in
            ''|*[!0-9]*) ;;
            *) [ "$maximum" -gt "$freq_max" ] && freq_max=$maximum ;;
        esac
        if [ -z "$governor" ]; then
            governor=$(cat "$dir/cpufreq/scaling_governor" 2>/dev/null || true)
        fi
    done
    if [ "$freq_n" -gt 0 ]; then
        awk -v sum="$freq_sum" -v n="$freq_n" -v max="$freq_max" -v governor="$governor" '
            BEGIN {
                printf "freq_mhz=%d\n", int(sum / n / 1000)
                printf "freq_max_mhz=%d\n", int(max / 1000)
                printf "governor=%s\n", governor
            }'
    fi
}

emit_temp() {
    maximum=0
    source=''
    for zone in $THERMAL_GLOB/temp; do
        [ -r "$zone" ] || continue
        value=$(cat "$zone" 2>/dev/null || true)
        case "$value" in
            ''|*[!0-9-]*) continue ;;
        esac
        [ "$value" -ge 1000 ] && value=$((value / 1000))
        if [ "$value" -gt "$maximum" ]; then
            maximum=$value
            source=$(cat "${zone%/temp}/type" 2>/dev/null | tr ' ' '_' || true)
        fi
    done
    # Some kernels expose the SoC/CPU sensors through hwmon instead of thermal.
    if [ "$maximum" -eq 0 ]; then
        for input in $HWMON_GLOB/temp*_input; do
            [ -r "$input" ] || continue
            value=$(cat "$input" 2>/dev/null || true)
            case "$value" in
                ''|*[!0-9-]*) continue ;;
            esac
            [ "$value" -ge 1000 ] && value=$((value / 1000))
            name=$(cat "${input%/temp*_input}/name" 2>/dev/null || true)
            if [ -n "$name" ]; then
                case "$name" in
                    *cpu*|*soc*|*thermal*|*cluster*|*big*|*little*|*gpu*|*tmu*) ;;
                    *) continue ;;
                esac
            fi
            if [ "$value" -gt "$maximum" ]; then
                maximum=$value
                source=$name
            fi
        done
    fi
    [ "$maximum" -gt 0 ] && printf 'temp_c=%d\n' "$maximum"
    [ -n "$source" ] && printf 'temp_src=%s\n' "$source"
}

emit_disk() {
    df -k 2>/dev/null | awk '
        NR > 1 {
            mp = $NF
            gsub(/\\040/, " ", mp)
            if (mp == "/" || mp == "/data" || mp == "/lge/app_rw" || mp == "/nav" ||
                mp == "/vw" || mp == "/log_data" || mp == "/radio") {
                printf "disk=%s|%s|%s|%s\n", mp, $2, $3, $4
            }
        }'
}

emit_procs() {
    count=$(ls -d /proc/[0-9]* 2>/dev/null | wc -l)
    [ -n "$count" ] && printf 'procs=%s\n' "$count"
}

sample() {
    now=$(date +%s 2>/dev/null || echo 0)
    temp=$(emit_temp)
    # AGL has no thermal class on this head unit; the QNX domain reads the TMU
    # and the helper caches "temp_c=.." in /tmp/sysmon-qnx-temp every 30 s.
    if [ -z "$temp" ] && [ -s "$QNX_TEMP" ]; then
        modified=$(stat -c %Y "$QNX_TEMP" 2>/dev/null || echo 0)
        if [ "$now" -gt 0 ] && [ $((now - modified)) -le 90 ]; then
            temp=$(cat "$QNX_TEMP" 2>/dev/null || true)
        fi
    fi
    {
        printf 'ts=%s\n' "$now"
        emit_cpu
        emit_mem
        awk '{ printf "load=%s %s %s\n", $1, $2, $3 }' /proc/loadavg 2>/dev/null || true
        awk '{ printf "uptime=%d\n", int($1) }' /proc/uptime 2>/dev/null || true
        emit_freq
        [ -n "$temp" ] && printf '%s\n' "$temp"
        emit_procs
        emit_disk
    } > "$TMP" 2>/dev/null
    if [ -s "$TMP" ] && grep -q '^ts=' "$TMP" 2>/dev/null; then
        mv -f "$TMP" "$OUT" 2>/dev/null || true
    fi
    if [ -s "$PREV_TMP" ]; then
        mv -f "$PREV_TMP" "$PREV" 2>/dev/null || true
    fi
}

case "${1:-loop}" in
    once)
        sample
        ;;
    loop)
        [ -f "$PREV" ] || : > "$PREV" 2>/dev/null || true
        say "COLLECT start pid=$$ out=$OUT interval=$INTERVAL"
        QNX_PID=''
        if [ -f "$DIR/qnx_temp.sh" ]; then
            (
                while :; do
                    sh "$DIR/qnx_temp.sh" > "$QNX_TEMP.tmp" 2>/dev/null
                    if [ -s "$QNX_TEMP.tmp" ]; then
                        mv -f "$QNX_TEMP.tmp" "$QNX_TEMP" 2>/dev/null || true
                    else
                        rm -f "$QNX_TEMP.tmp"
                    fi
                    sleep "$QNX_PERIOD"
                done
            ) &
            QNX_PID=$!
            trap 'kill "$QNX_PID" 2>/dev/null; exit 0' INT TERM
        fi
        heartbeat=0
        while :; do
            sample
            heartbeat=$((heartbeat + 1))
            if [ "$heartbeat" -ge 300 ]; then
                heartbeat=0
                if [ -f "$OUT" ]; then
                    say "COLLECT alive size=$(wc -c < "$OUT" 2>/dev/null | tr -d ' ')"
                else
                    say "COLLECT no-output"
                fi
            fi
            sleep "$INTERVAL"
        done
        ;;
    *)
        echo "usage: collect.sh [loop|once]" >&2
        exit 2
        ;;
esac
