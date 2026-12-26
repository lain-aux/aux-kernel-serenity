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
