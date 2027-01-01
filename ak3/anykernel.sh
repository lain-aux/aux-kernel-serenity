### AnyKernel3 Ramdisk Mod Script
## for the serenity kernel built by .github/workflows/kernel-patched.yml
##
## Flashes the kernel into the running slot's boot partition and nothing else.
## Before writing, it backs up that boot partition and init_boot (the ramdisk, which
## carries KernelSU) to /sdcard and verifies both copies. vendor_boot is never read
## and never written, so it is not backed up either.

### AnyKernel setup
# global properties
properties() { '
kernel.string=GKI 6.18 with the Droidspaces options, for serenity
do.devicecheck=1
do.modules=0
do.systemless=0
do.cleanup=1
do.cleanuponabort=0
device.name1=serenity
device.name2=missi
device.name3=
device.name4=
device.name5=
supported.versions=
supported.patchlevels=
supported.vendorpatchlevels=
'; } # end properties


### AnyKernel install
## boot files attributes
boot_attributes() {
set_perm_recursive 0 0 755 644 $RAMDISK/*;
set_perm_recursive 0 0 750 750 $RAMDISK/init* $RAMDISK/sbin;
} # end attributes

# boot shell variables
# BLOCK=boot and never auto: auto lists init_boot first on devices that have one,
# and on this phone init_boot holds the ramdisk and KernelSU, not the kernel.
BLOCK=boot;
IS_SLOT_DEVICE=1;
SLOT_SELECT=active; # the slot that is running, never the inactive OTA target
RAMDISK_COMPRESSION=auto;
PATCH_VBMETA_FLAG=auto; # leave the boot header's own flags alone

# import functions/variables and setup patching - see for reference (DO NOT REMOVE)
. tools/ak3-core.sh;

byname=/dev/block/bootdevice/by-name;
[ -d "$byname" ] || byname=/dev/block/by-name;
backup_root=/sdcard/ak3-backup-$(date +%Y%m%d-%H%M%S);
expected_release=$(cat "$AKHOME/kernel-release.txt" 2>/dev/null);

partition_bytes() { # <device>
  blockdev --getsize64 "$1" 2>/dev/null && return 0;
  local sz;
  sz=$(blockdev --getsz "$1" 2>/dev/null) || return 1;
  echo $((sz * 512));
}

release_of() { # <file>
  {
    strings "$1" 2>/dev/null || "$BIN/busybox" strings "$1" 2>/dev/null || cat "$1";
  } | grep -a -m1 -o 'Linux version [^ ]*' | sed 's/^Linux version //';
}

# choose_backup_location <need_kb>
# /sdcard first, then /tmp, then /cache. A phone with file-based encryption often has
# /sdcard unreadable in recovery, and a backup that cannot be written is not a reason
# to refuse to flash when another location has room. Only when none of the three can
# take it does this give up, and then nothing has been written yet.
choose_backup_location() {
  local need=$1 base avail_kb;
  for base in /sdcard /tmp /cache; do
    [ -d "$base" ] || { ui_print " " "$base: not present"; continue; }
    if ! ( : > "$base/.ak3-write-test" ) 2>/dev/null; then
      if [ "$base" = /sdcard ]; then
        ui_print " " "/sdcard is not writable, trying to mount /data";
        mount /data 2>/dev/null || mount -o rw /data 2>/dev/null;
      fi;
      if ! ( : > "$base/.ak3-write-test" ) 2>/dev/null; then
        ui_print " " "$base: not writable";
        continue;
      fi;
    fi;
    rm -f "$base/.ak3-write-test";
    avail_kb=$(df -k "$base" 2>/dev/null | awk 'NR==2 {print $4}');
    if [ -z "$avail_kb" ]; then
      ui_print " " "$base: cannot read free space";
      continue;
    fi;
    ui_print " " "$base: $((avail_kb / 1024)) MB free, backup needs $((need / 1024)) MB";
    if [ "$avail_kb" -lt "$need" ]; then
      ui_print " " "$base: not enough room";
      continue;
    fi;
    backup_place=$base;
    backup_root="$base/ak3-backup-$(date +%Y%m%d-%H%M%S)";
    return 0;
  done;
  return 1;
}

backup_partition() { # <partition name> <label>
  local dev size out got sum osum;
  dev=$byname/$1$SLOT;
  [ -e "$dev" ] || abort " " "cannot find $1$SLOT at $dev. Nothing has been flashed.";
  size=$(partition_bytes "$dev") || abort " " "cannot read the size of $dev. Nothing has been flashed.";
  out=$backup_root/$2$SLOT.img;
  ui_print " " "backing up $1$SLOT ($((size / 1048576)) MB) -> $out";
  dd if="$dev" of="$out" bs=1048576 2>/dev/null \
    || abort " " "the backup of $1$SLOT failed. Nothing has been flashed.";
  got=$(wc -c < "$out" | tr -d ' ');
  [ "$got" = "$size" ] \
    || abort " " "the backup of $1$SLOT is $got bytes and the partition is $size. Nothing has been flashed.";
  sum=""; osum="";
  if command -v sha256sum >/dev/null 2>&1; then
    sum=$(sha256sum "$dev" | cut -d' ' -f1);
    osum=$(sha256sum "$out" | cut -d' ' -f1);
    [ "$sum" = "$osum" ] \
      || abort " " "the backup of $1$SLOT does not hash to the partition. Nothing has been flashed.";
  fi;
  echo "$1$SLOT $dev $size sha256=$sum $out" >> "$backup_root/MANIFEST.txt";
  ui_print " " "  $out: $size bytes sha256 ${sum:-unavailable}";
  sync;
}

# boot install
# split_boot, not dump_boot: this boot image has no ramdisk to unpack or repack, the
# ramdisk lives in init_boot, and dump_boot aborts when it finds none.
split_boot;

image_release=$(release_of "$AKHOME/Image");
ui_print " " "kernel in this zip: ${image_release:-unknown}";
if [ "$expected_release" ]; then
  ui_print " " "zip built for:     $expected_release";
  [ "$image_release" = "$expected_release" ] \
    || abort " " "the Image in this zip is ${image_release:-unreadable} but the zip says $expected_release. Nothing has been flashed.";
fi;

# work out the space before writing anything
need=0;
for part in boot init_boot; do
  dev=$byname/$part$SLOT;
  [ -e "$dev" ] || abort " " "cannot find $part$SLOT at $dev. Nothing has been flashed.";
  size=$(partition_bytes "$dev") || abort " " "cannot read the size of $dev. Nothing has been flashed.";
  need=$((need + size));
done;
need_kb=$((need / 1024 + 65536));

choose_backup_location "$need_kb" \
  || abort " " "no writable location with room for the backup: tried /sdcard, /tmp and /cache. Nothing has been flashed.";
ui_print " " "backing up to $backup_place";
case "$backup_place" in
  /tmp) ui_print " " "NOTE: /tmp is RAM. This backup will NOT survive a reboot. Copy it off the phone before you reboot.";;
esac;

mkdir -p "$backup_root" || abort " " "cannot create $backup_root. Nothing has been flashed.";
echo "# backup taken $(date -u +%Y-%m-%dT%H:%M:%SZ) from slot $SLOT" > "$backup_root/MANIFEST.txt";
echo "# location: $backup_place" >> "$backup_root/MANIFEST.txt";
echo "# kernel being flashed: ${image_release:-unknown}" >> "$backup_root/MANIFEST.txt";

backup_partition boot boot;
backup_partition init_boot init_boot;
ui_print " " "backup complete: $backup_root";

before_release=$(release_of "$SPLITIMG/kernel");
ui_print " " "boot$SLOT before: ${before_release:-unknown}";

flash_boot;

after_release="";
if dd if="$BLOCK" of="$AKHOME/readback.img" bs=1048576 2>/dev/null; then
  mkdir -p "$AKHOME/verify";
  if ( cd "$AKHOME/verify" && "$BIN/magiskboot" unpack -h "$AKHOME/readback.img" >/dev/null 2>&1 ); then
    after_release=$(release_of "$AKHOME/verify/kernel");
  fi;
fi;
rm -rf "$AKHOME/readback.img" "$AKHOME/verify";

ui_print " " "---- summary";
ui_print " " "slot:      $SLOT";
ui_print " " "written:   $BLOCK";
ui_print " " "before:    ${before_release:-unknown}";
ui_print " " "after:     ${after_release:-unknown}";
ui_print " " "backup:    $backup_root (on $backup_place)";
if [ "$backup_place" = /tmp ]; then
  ui_print " " "NOTE: that backup is in RAM and is lost on reboot. Copy it off the phone first.";
fi;
ui_print " " "init_boot was backed up and not written";
ui_print " " "vendor_boot was not backed up and not written: this zip never touches it";
if [ "$after_release" ] && [ "$image_release" ] && [ "$after_release" != "$image_release" ]; then
  ui_print " " "WARNING: boot$SLOT now reports $after_release, not $image_release. Restore from $backup_root.";
fi;
## vgem ships with this kernel
## The module directory in this zip is installed to /data/adb/modules_update/vgem-render,
## which KernelSU promotes on the next boot, and its post-fs-data.sh loads vgem.ko once
## surfaceflinger is up. A zip with no module directory turns an installed one off, so
## flashing the plain kernel undoes it. See ship-modules.conf for why only vgem is here.
install_vgem_module() {
  local src="$AKHOME/module" dst=/data/adb/modules_update/vgem-render live=/data/adb/modules/vgem-render d;
  if [ -f "$src/vgem.ko" ]; then
    if [ ! -d /data/adb ] && ! mkdir -p /data/adb 2>/dev/null; then
      mount /data 2>/dev/null || mount -o rw /data 2>/dev/null;
    fi;
    if [ ! -d /data/adb ]; then
      ui_print " " "vgem: /data is not available, so the module was not installed. The kernel is flashed; install the module from the zip by hand.";
      return 0;
    fi;
    rm -rf "$dst";
    mkdir -p "$dst" || { ui_print " " "vgem: could not create $dst, so the module was not installed"; return 0; };
    cp -af "$src/module.prop" "$src/post-fs-data.sh" "$src/vgem.ko" "$dst/" \
      || { ui_print " " "vgem: copying the module failed, so it was not installed"; rm -rf "$dst"; return 0; };
    chmod 0755 "$dst/post-fs-data.sh";
    chmod 0644 "$dst/module.prop" "$dst/vgem.ko";
    ui_print " " "vgem: staged in $dst, loads on the next boot once surfaceflinger is up";
    ui_print " " "vgem: log and switch in /data/adb/vgem-render (touch stop to disable)";
  else
    for d in "$live" "$dst"; do
      if [ -d "$d" ]; then
        : > "$d/disable";
        ui_print " " "vgem: this zip carries no module, so $d is disabled";
      fi;
    done;
  fi;
  return 0;
}

install_vgem_module;

## end boot install
