#!/system/bin/sh
# auxmod, late_start: the boot has finished, so dmesg now holds everything the boot
# logged. Kept next to the early snapshot so a crash later in this boot is still on
# disk when the next boot's post-fs-data runs.
STATE=/data/auxmod
BOOT=$(cat "$STATE/current-boot" 2>/dev/null)
[ -n "$BOOT" ] && [ -d "$BOOT" ] || exit 0
dmesg > "$BOOT/dmesg-late.txt" 2>/dev/null
for m in macvlan ip6table_nat ip6t_MASQUERADE ntsync; do
  grep -q "^$m " /proc/modules 2>/dev/null || echo "not loaded: $m" >> "$BOOT/modules.txt"
done
for f in /sys/fs/pstore/*; do
  [ -f "$f" ] || continue
  cp -f "$f" "$BOOT/pstore-late-$(basename "$f")" 2>/dev/null
done

# The boot completed, so the modules did not take the phone down: clear the counter
# post-fs-data raised. A boot that never reaches this line leaves it raised, and two
# of those in a row stop the modules from loading at all.
i=0
while [ "$i" -lt 60 ]; do
  if [ "$(getprop sys.boot_completed 2>/dev/null)" = "1" ]; then
    echo 0 > "$STATE/boot-attempts" 2>/dev/null
    echo "boot completed, the boot counter is cleared" >> "$BOOT/modules.txt"
    break
  fi
  sleep 2
  i=$((i + 1))
done
exit 0
