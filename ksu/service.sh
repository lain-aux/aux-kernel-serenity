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
exit 0
