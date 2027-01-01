#!/system/bin/sh
# vgem render node. Installed by the kernel zip, not by hand.
#
# vgem is a module and not built in for one reason: built in it registers card0 at
# device_initcall time, before init loads the vendor's sprd_drm.ko, and the display
# stack then finds a card0 with no modesetting and stops at the logo. As a module it
# arrives after the display is up and takes card1 + renderD128 instead.
#
# The trigger is surfaceflinger, not a timer. surfaceflinger cannot be running unless
# sprd_drm has already registered card0, so waiting for it makes the ordering a
# property of the system rather than a guess about how long a boot takes. It fails
# closed: if surfaceflinger never appears, nothing is loaded and the boot is unchanged.
#
# State and log live in /data/adb/vgem-render. Delete /data/adb/vgem-render/stop to
# try again after a load that was not confirmed good.

MODDIR=${0%/*}
STATE=/data/adb/vgem-render
LOG=$STATE/log
MOD=vgem.ko
WAIT_SECONDS=300
POLL=2

log() { echo "$(date) vgem: $*" >> "$LOG"; }

mkdir -p "$STATE" 2>/dev/null

if [ -f "$STATE/stop" ]; then
  log "disabled after a load that was not confirmed good; delete $STATE/stop to try again"
  exit 0
fi

# Armed and still armed means the last boot never got as far as confirming the load.
if [ -f "$STATE/armed" ]; then
  mv -f "$STATE/armed" "$STATE/stop"
  log "the last attempt never confirmed; not loading again, see $LOG"
  exit 0
fi

if [ ! -f "$MODDIR/$MOD" ]; then
  log "no $MOD in $MODDIR; nothing to do"
  exit 0
fi

touch "$STATE/armed"
log "armed; waiting for surfaceflinger before loading"

(
  # wait_for_ready: the one place a compositor's requirements go. Today it is only
  # "the display stack is up", which is what surfaceflinger running means.
  waited=0
  while [ "$waited" -lt "$WAIT_SECONDS" ]; do
    pidof surfaceflinger >/dev/null 2>&1 && break
    sleep "$POLL"
    waited=$((waited + POLL))
  done

  if ! pidof surfaceflinger >/dev/null 2>&1; then
    log "surfaceflinger did not come up within ${WAIT_SECONDS}s; not loading, boot left alone"
    rm -f "$STATE/armed"
    exit 0
  fi

  # A moment for the compositor to settle before a new DRM device appears.
  sleep 5

  insmod "$MODDIR/$MOD" >> "$LOG" 2>&1
  rc=$?
  log "insmod exit $rc"
  if [ "$rc" -ne 0 ]; then
    touch "$STATE/stop"
    log "the kernel refused it; disabled so the next boot is unchanged"
    exit 0
  fi

  sleep 10
  ls -l /dev/dri >> "$LOG" 2>&1

  if pidof surfaceflinger >/dev/null 2>&1; then
    rm -f "$STATE/armed"
    log "loaded and the UI is still up; stays enabled"
  else
    touch "$STATE/stop"
    log "surfaceflinger went away after the load; disabled, see $LOG"
  fi
) &

exit 0
