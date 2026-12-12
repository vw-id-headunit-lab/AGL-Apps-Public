#!/bin/sh
# Print every temperature / frequency source the AGL domain exposes.
# Run on the head unit:  sh <plugin>/hmi/sensors.sh
echo '== kernel =='
uname -r 2>/dev/null
echo '== thermal zones (type temp_millideg) =='
for zone in /sys/class/thermal/thermal_zone*; do
    [ -d "$zone" ] || continue
    printf '%s %s %s\n' "${zone##*/}" "$(cat "$zone/type" 2>/dev/null)" "$(cat "$zone/temp" 2>/dev/null)"
done
echo '== hwmon (name input value) =='
for hw in /sys/class/hwmon/hwmon*; do
    [ -d "$hw" ] || continue
    name=$(cat "$hw/name" 2>/dev/null || true)
    for input in "$hw"/temp*_input; do
        [ -r "$input" ] || continue
        printf '%s %s %s\n' "$name" "${input##*/}" "$(cat "$input" 2>/dev/null)"
    done
done
echo '== cpufreq (cpu cur_khz governor) =='
for cpu in /sys/devices/system/cpu/cpu[0-9]*; do
    [ -r "$cpu/cpufreq/scaling_cur_freq" ] || continue
    printf '%s %s %s\n' "${cpu##*/}" "$(cat "$cpu/cpufreq/scaling_cur_freq" 2>/dev/null)" "$(cat "$cpu/cpufreq/scaling_governor" 2>/dev/null)"
done
echo '== qnx tmu =='
sh "$(dirname "$0")/qnx_temp.sh" 2>&1
echo '== cpu count =='
grep -c '^processor' /proc/cpuinfo 2>/dev/null
echo '== sysmon stats =='
cat /tmp/sysmon-stats 2>/dev/null
echo '== collector log (tail) =='
tail -5 /tmp/sysmon-collector.log 2>/dev/null
