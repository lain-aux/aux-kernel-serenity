#!/system/bin/sh
# auxmod, uninstall: unload in reverse dependency order. ip6t_MASQUERADE needs
# ip6table_nat, so it goes first; macvlan and ntsync are independent. A module in
# use (a container holding a macvlan link) refuses to unload, which is reported and
# not forced: forcing it would leave the kernel with a dangling device.
STATE=/data/auxmod
LOG=$STATE/uninstall.log
mkdir -p "$STATE" 2>/dev/null
for m in ntsync ip6t_MASQUERADE ip6table_nat macvlan; do
  if grep -q "^$m " /proc/modules 2>/dev/null; then
    if rmmod "$m" 2>/dev/null; then
      echo "unloaded $m" | tee -a "$LOG"
    else
      echo "could not unload $m, it is in use" | tee -a "$LOG"
    fi
  else
    echo "$m was not loaded" | tee -a "$LOG"
  fi
done
exit 0
