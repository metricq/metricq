#!/bin/sh
# Keeps the sensor value files fresh and runs the BMC simulator in the foreground.
set -eu

mkdir -p /tmp/ipmisim
rm -rf /var/ipmi_sim/fake-ipmi      # no stale persisted SDR/SEL between restarts
echo 30 > /tmp/ipmisim/fan1
echo 50 > /tmp/ipmisim/power
echo 40 > /tmp/ipmisim/cpu_temp

(
  while true; do
    # CPU Temp: sawtooth 40..59 C, +1 per second
    echo $((40 + $(date +%s) % 20)) > /tmp/ipmisim/cpu_temp.tmp
    mv /tmp/ipmisim/cpu_temp.tmp /tmp/ipmisim/cpu_temp
    sleep 1
  done
) &

exec ipmi_sim -c /etc/ipmi/lan.conf -f /etc/ipmi/fake-ipmi.emu -n
