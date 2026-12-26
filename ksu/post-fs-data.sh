#!/system/bin/sh
# auxmod, post-fs-data: /data is mounted and decrypted, zygote has not started.
#
# Two jobs, in this order, because the second can destroy the first:
#   1. copy the previous boot's crash records out of /sys/fs/pstore and take a
#      dmesg snapshot, into /data/auxmod/boots/<timestamp>/, five boots kept;
#   2. load the modules, one at a time, in dependency order, and if one fails,
#      unload the ones this run loaded and say so in /data/auxmod/last-load.log.

MODDIR=${0%/*}
STATE=/data/auxmod
LOG=$STATE/last-load.log
MODULES="macvlan.ko ip6table_nat.ko ip6t_MASQUERADE.ko ntsync.ko"

mkdir -p "$STATE/boots" 2>/dev/null
: > "$LOG" 2>/dev/null
say() { echo "$*" >> "$LOG" 2>/dev/null; echo "auxmod: $*"; }

# --- one directory per boot, five at most ------------------------------------
BOOT=$STATE/boots/$(date +%Y%m%d-%H%M%S)
mkdir -p "$BOOT" 2>/dev/null || BOOT=""
if [ -n "$BOOT" ]; then
  echo "$BOOT" > "$STATE/current-boot"
  count=$(ls -1d "$STATE"/boots/* 2>/dev/null | wc -l)
  while [ "$count" -gt 5 ]; do
    oldest=$(ls -1d "$STATE"/boots/* 2>/dev/null | sort | head -n 1)
    [ -n "$oldest" ] || break
    rm -rf "$oldest"
    count=$((count - 1))
  done

  # --- what the boot before this one left behind -----------------------------
  {
    echo "captured: $(date)"
    echo "uname: $(uname -a)"
    echo "cmdline: $(cat /proc/cmdline 2>/dev/null)"
  } > "$BOOT/info.txt" 2>/dev/null
  for f in /sys/fs/pstore/*; do
    [ -f "$f" ] || continue
    cp -f "$f" "$BOOT/pstore-$(basename "$f")" 2>/dev/null \
      && say "kept $(basename "$f") in $BOOT"
  done
  dmesg > "$BOOT/dmesg-early.txt" 2>/dev/null
fi

# --- the bootloop guard ------------------------------------------------------
# A module that panics the kernel never gets to the code below it, so a bad module
# would cost a reboot every time it is tried. The counter is raised before the
# modules are loaded and cleared by service.sh once the boot completes. Two boots in
# a row that never completed stop the next one from loading anything, and the phone
# stays usable until the marker is removed.
COUNTER=$STATE/boot-attempts
MARKER=$STATE/load-disabled
state=$(cat "$COUNTER" 2>/dev/null)
disabled=no
case "$state" in
  *disabled*) attempts=${state%% *}; disabled=yes ;;
  ''|*[!0-9]*) attempts=0 ;;
  *) attempts=$state ;;
esac
case "$attempts" in
  ''|*[!0-9]*) attempts=0 ;;
esac
attempts=$((attempts + 1))

if [ "$disabled" = yes ]; then
  if [ -f "$MARKER" ]; then
    echo "$attempts disabled" > "$COUNTER" 2>/dev/null
    say "SKIPPED: boots in a row did not complete, so no module is loaded on this one"
    say "the crash records from those boots are in $STATE/boots/"
    say "remove $MARKER and reboot to try again"
    exit 0
  fi
  say "the stop marker was removed, so the count starts again"
  attempts=1
fi

if [ "$attempts" -gt 2 ]; then
  echo "$attempts disabled" > "$COUNTER" 2>/dev/null
  {
    echo "The modules were not loaded on this boot."
    echo
    echo "The phone started several times in a row without reaching a completed"
    echo "boot after the modules were loaded, which is what a module that panics looks"
    echo "like. Nothing is loaded while this file exists."
    echo
    echo "The crash records from those boots are in $STATE/boots/."
    echo "To try again:  rm $MARKER   then reboot."
    echo "To stop for good: uninstall this module in KernelSU."
  } > "$MARKER" 2>/dev/null
  say "SKIPPED: $((attempts - 1)) boots in a row did not complete, nothing is loaded"
  exit 0
fi
echo "$attempts" > "$COUNTER" 2>/dev/null
rm -f "$MARKER" 2>/dev/null

# --- the modules -------------------------------------------------------------
is_loaded()  { grep -q "^$1 " /proc/modules 2>/dev/null; }
is_builtin() { [ -d "/sys/module/$1" ] && ! is_loaded "$1"; }

LOADED=""
rollback() {
  say "rollback: unloading what this run loaded"
  for m in $LOADED; do
    n=${m%.ko}
    if rmmod "$n" 2>/dev/null; then
      say "rollback: rmmod $n ok"
    else
      say "rollback: rmmod $n failed: $(dmesg 2>/dev/null | tail -n 1)"
    fi
  done
  LOADED=""
}

fail=0
for m in $MODULES; do
  n=${m%.ko}
  if is_builtin "$n"; then
    say "skip $n: built into this kernel"
    continue
  fi
  if is_loaded "$n"; then
    say "skip $n: already loaded"
    continue
  fi
  if [ ! -f "$MODDIR/modules/$m" ]; then
    say "FAIL $n: $MODDIR/modules/$m is missing"
    fail=1
    break
  fi
  err=$(insmod "$MODDIR/modules/$m" 2>&1)
  if [ $? -eq 0 ]; then
    LOADED="$m $LOADED"
    say "ok $n"
  else
    say "FAIL $n: insmod said: $err"
    say "FAIL $n: dmesg says: $(dmesg 2>/dev/null | tail -n 3 | tr '\n' '|')"
    fail=1
    break
  fi
done

if [ "$fail" -ne 0 ]; then
  rollback
  echo "$(date): a module did not load, nothing was left half-loaded, see $LOG" \
    > "$STATE/load-failed" 2>/dev/null
  say "load failed: nothing is left half-loaded"
  exit 1
fi
rm -f "$STATE/load-failed" 2>/dev/null
say "all loaded: $(echo "$MODULES" | tr ' ' ',')"
