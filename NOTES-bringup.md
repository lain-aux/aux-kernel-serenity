# Bring-up state, 26 December 2026

Where the kernel work stands, what is published, and what the next step is. Written
so that whoever picks this up does not have to read a transcript.

## What has been proven

- The kernel builds. Run 51862790505 (commit 983add0) built the full option set from
  the phone's own config with the pinned toolchain: 154 vendor modules pass the ABI
  check, 227 of 227 KernelSU symbols are exported, Image sha256 `998acc53...`.
- The repack is byte-faithful to stock except for the kernel: same size, header
  differs only in `kernel_size`, both kernels raw at 0x1000 page-aligned, AVB footer
  consistent. Stock carries two extra alg=2 vbmeta structs after the kernel that
  magiskboot drops.
- Stage 0 (the phone's config, nothing added, no patches) builds clean: run
  51871732097, Image sha256 `80ef6f1f...`, boot.img sha256 `0ae322c6...`. Its config
  differs from the stock config in `CONFIG_LOCALVERSION` and the ksymbol whitelist
  path only; every UBSAN, KASAN and KFENCE setting is identical.
- The UBSAN array-index panic Alfred sees in OrangeFox is stock behaviour, not ours:
  his kernel ships `CONFIG_UBSAN=y`, `CONFIG_UBSAN_TRAP=y`, `CONFIG_UBSAN_BOUNDS`,
  `CONFIG_UBSAN_ARRAY_BOUNDS`, `CONFIG_UBSAN_LOCAL_BOUNDS`, KASAN with HW tags,
  KFENCE and `CONFIG_PANIC_ON_OOPS=y`. Any out-of-bounds index traps and panics on
  stock too.
- Struct layouts are identical between stock and our build. `tools/btf-structs.py`
  reads BTF out of two images: 11652 structs in both, all identical, including
  `module`, `net_device`, `task_struct`. Against the full patched build exactly one
  differs, `task_struct`, by two members and not by size, which is the kABI patch.
- Symbol crcs differ between the two builds for every struct-taking symbol and match
  for every scalar-only one, because this kernel computes them from DWARF with
  `CONFIG_GENDWARFKSYMS`. `stock-exports.txt` is the stock kernel's export table
  rebuilt from the image (9165 symbols with crcs) and the run checks the committed
  copy against the image it downloads.

## What has not been proven

**That a kernel we built boots.** *Settled on the 26th: stage 6 flashes and boots, see
the third session below.* Before that, two attempts, both ending in a black screen:

1. The full build flashed on the 25th: Android did not come up, he restored stock.
2. Stage 0 through `fastboot boot` on the 26th: crash, black screen, restored stock.
   He says it was not the usual OrangeFox UBSAN panic.

The published stage 0 test image is wrapped on the **init_boot header** (OS_VERSION
17.0.0, RAMDISK_SZ 2,921,396) with our kernel in it. init_boot never carries a kernel,
so that shape was the first suspect. It was not the answer: the third session below
shows the black screens were the module crcs.

## The three candidates, in order

1. The wrapper or `fastboot boot` itself. Untested header shape, a .5 ramdisk on a
   phone whose init_boot is .4, no vbmeta of its own because magiskboot rebuilds the
   footer, and no evidence that this bootloader supports `fastboot boot` at all.
2. AVB. If this bootloader verifies a booted image, a repack with a rebuilt footer and
   no stock signature cannot pass. That would explain a black screen with no log.
3. Our kernel. Stage 0 is the phone's exact config, so this is the least likely of the
   three, and the control below settles it.

## The decisive next test

`control-stock-kernel-20261226` is the stock kernel in the same wrapper: same header,
same ramdisk, same everything, differing from the failed image in the kernel alone.

    fastboot boot control-stock-kernel-20261226-boot.img

- black screen: our kernel is innocent, stop bisecting, fix the wrapper or move to
  flashing.
- Android boots: our kernel is the difference, and `bisect-stage` is the right tool.

## The ladder, if it comes to that

`bisect-stage` holds one number and `stage-config.py` holds the groups: 0 nothing,
1 namespaces, 2 SYSVIPC without the kABI patch, 3 the same with it, 4 DEVTMPFS,
5 the netfilter set and MACVLAN, 6 the rest plus the KernelSU exports. A push that
changes the file builds that stage. Only a stage that changes config or patches needs
a compile; anything else repacks from the Image of the last good build.

If `fastboot boot` is unusable, each stage becomes: back up the live boot partition,
flash the inactive slot with the kernel-only image, `fastboot --set-active` to it,
reboot, and switch back on failure. Rollback is always the stock image.

## Published artifacts

| release | what it is |
| --- | --- |
| `stage0-test-20261226` | stage 0 kernel + init_boot ramdisk, for `fastboot boot` (41c1d7cb) |
| `control-stock-kernel-20261226` | stock kernel + the same ramdisk, the control (7414b0dc) |
| `stage0-flash-20261226` | stage 0 kernel only, for `fastboot flash` (0ae322c6) |
| `stage6-flash-20261226` | stage 6, the Droidspaces set, booted on the phone (90abd18f) |
| `stock-boot-a17.0.5.0` | the stock boot.img, the way back (bef66515) |
| `auxmod-ksu-20261226` | KSU module: ntsync + pstore/dmesg capture + bootloop guard |

## The one thing worth doing regardless

Install `auxmod-ksu-20261226`. It captures `/sys/fs/pstore` and dmesg into
`/data/auxmod/boots/<timestamp>/` on every boot, five kept. Every panic after that
leaves its log on the phone without anyone having to ask for it, which is what has
cost the most time here.

## 26 December, second session: the kernel boots

**Proven.** A kernel we built runs Android on the phone. Stage 0 in the stock wrapper,
booted with `fastboot boot`, printed its own banner (`#1 SMP PREEMPT Sat Dec 26
00:53:55 UTC 2026`), reached first-stage init and came up to a root shell. Nothing was
flashed at any point: `fastboot boot` supplies init_boot's ramdisk (the log shows
80,592K of initrd), so the whole ladder can run on reboots alone.

**What was blocking it.** First-stage init loads `/lib/modules/sprd_ssmh.ko` and
treats a module it cannot load as fatal, so one refused module killed PID 1:

    sprd_ssmh: disagrees about version of symbol module_layout
    init: Failed to insmod '/lib/modules/sprd_ssmh.ko' with args '': Exec format error

That is the modversions symbol-crc comparison in `kernel/module/version.c`
(`check_version()`), not vermagic and not signing. The vermagic string is byte-identical
to stock's, both Images have `CONFIG_MODULE_SIG_FORCE` off, and a mismatch prints
"disagrees about version of symbol" and returns -ENOEXEC, which insmod reports as
Exec format error.

**Why the crcs differ.** `CONFIG_GENDWARFKSYMS` hashes each build's own DWARF, so the
numbers are per-build even with the phone's exact config and identical layouts. Read
back from the two Images: ours exports 9231 symbols, stock 9165, 9114 in common, 3113
with the same crc (every scalar-only symbol) and 6001 different (every struct-taking
one), `module_layout` 1714f435 against stock's 60801db3.

**The fix, now in the build.** `tools/crc-from-stock.py` rewrites the built Image's
kcrctab to the values in `stock-exports.txt`, which is what the vendor modules were
built against. `tools/btf-kabi.py` is the gate that makes that honest: for every struct
in both Images, each member that exists in both has to keep its bit offset and the
struct its size, and members may be added only in `task_struct` (the SYSVIPC kABI
patch). Size alone would not be enough, because a struct can keep its size while every
member after an insertion point moves. On stage 0 it reports 11652 shared structs, every
member where stock has it.

The repack step no longer uses `magiskboot repack`. `tools/splice-kernel.py` writes the
Image into the stock image and changes nothing else: the stock image keeps two
OEM-signed vbmeta structs after the kernel and an AVB footer pointing at a third, and
magiskboot rebuilds that tail, drops both structs and leaves the footer pointing at a
region it zeroed. Splicing is the shape that booted.

**Still open.** 51 symbols stock exports are missing from ours under the same name, all
of them Rust kernel symbols whose mangled names embed a crate hash that changes between
builds. Vendor modules do not reference Rust symbols, so it is not a blocker, but it is
a real KMI difference. And nothing above stage 0 has been built or booted yet: stages 1
to 6 are still unproven, and each one now needs a push that changes `bisect-stage`
(which is finally in the workflow's trigger paths).

**The release string is ours.** `uname -r` reads `6.18.21-android17-5-aux`:
`CONFIG_LOCALVERSION` carries the whole suffix, `CONFIG_LOCALVERSION_AUTO` is off so
`scripts/setlocalversion` contributes nothing, and the build passes `LOCALVERSION=` so
that script does not append its own "+" either. Nothing that loads modules cares.
`same_magic()` skips the release part of the vermagic whenever a module carries symbol
crcs, which every vendor module does, so only the flags after it are compared; the
workflow asserts those flags against the phone's kernel instead of asserting the
release. First-stage init picks the module directory by major.minor when no directory
matches the release exactly, so the stock directory in the ramdisk still serves.

**Three things the CI needed that the patch alone did not carry.** `stage-config.py` emits
only the options its stage lists, so `CONFIG_LOCALVERSION` from `gki-fragment.conf` never
reached the build; and the step that reproduces the stock release wrote
`CONFIG_LOCALVERSION` into `boot-version.conf` after the fragment, which wins because
`apply-config.py` applies fragments in order. The workflow now takes the release name
from the fragment and keeps the stock suffix only as the fallback.
`crc-from-stock.py` needs `vmlinux-to-elf`, which the runner does not ship, so a step
installs it before the crc rewrite. And the vermagic comparison read `$WORK/Image`,
which the same step only creates a few lines below it, so it read a file that was not
there yet; it reads `arch/arm64/boot/Image` now.

## 26 December, third session: stage 6 boots on the phone

**Proven, on the device.** He flashed stage 6 and reports: `uname -r` reads
`6.18.21-android17-5-aux`, `/dev/ntsync` exists with no module loaded, and the
Droidspaces requirements check is all green, macvlan, IPv6 NAT and user namespaces
included. That is the first kernel we built that runs Android on this phone, and the
first time the whole option set has been on it at once.

**What the black screens were.** The module crcs, not the wrapper and not AVB. Stage 0
with the crc rewrite reached a root shell through `fastboot boot`, and stage 6 boots
Android from the boot partition, both in the stock wrapper with its OEM vbmeta structs
intact. The two failures before the rewrite were the phone's vendor modules refusing
`sprd_ssmh` over `module_layout`, which first-stage init treats as fatal.

**What it took.** The crc rewrite is what makes the phone's own modules load: they
compare symbol crcs, our build computes them from its own DWARF, and writing the stock
values into the kcrctab is what stopped `sprd_ssmh` from killing PID 1. The kABI gate
is what keeps that honest, and on stage 6 it reports 11652 structs compared with every
shared member where the stock kernel has it; `task_struct` is 4736 bytes in both, all
239 stock members keep their bit offsets, and the two sysv fields sit in the 24-byte
hole between `rt_priority` and `se` that stock already had. The repack splices the
Image into the stock boot image instead of letting magiskboot rebuild the tail, so
both OEM vbmeta structs and the AVB footer stay byte-identical to stock.

**The image.** `stage6-flash-20261226`, boot.img sha256
`90abd18f33db3a06d883416526357e13e9c8bdc68c27300e81a15b76268173fd`, 67,108,864 bytes,
kernel Image sha256 `073e4fe25260e9350f300f822bb34c02736aee1b4fc7f0d4146391d6549ce7ed`,
built from commit `5a72fcd`, run 51969093895. The AnyKernel3 zip of the same build is
`serenity-kernel-6.18.21-android17-5-aux.zip`, sha256
`3c486715b43a056f2986378cd2c106047b6182b70e231c18d4ccafcf16535ac9`. Flash it; a
kernel-only image has no ramdisk for `fastboot boot` to init from.

**Still unproven.** Stages 1 to 5 were never built or booted. Stage 6 is the one that
shipped, so the ladder never did the bisecting it exists for: nothing above stage 0
has been shown to be a necessary step, only that the whole set together boots. If a
future option needs isolating, the ladder still works.

## 31 December: how a module's crcs are made to match the phone

**Why any of this is needed.** The phone's kernel has `CONFIG_GENDWARFKSYMS=y`, so a
symbol's crc is a hash of the *build's own* DWARF, not a function of the config. Two
builds of the same source with the same config compute different numbers, and the
phone's vendor modules carry the numbers its own kernel was built with. A module built
here therefore has to have its crcs replaced with the phone's before the loader will
take it, whatever config it was built from. A config-identical rebuild does not help.

**Both tables, not one.** The phone also has `CONFIG_EXTENDED_MODVERSIONS=y`, and
`check_version()` in `kernel/module/version.c` reads a module's
`__version_ext_crcs`/`__version_ext_names` sections and never looks at `__versions`
whenever they exist. Every module we build has both. Patching `__versions` alone
succeeds, reports "0 still differ", and changes nothing the loader reads. That is what
refused vgem on 31 December:

    vgem: disagrees about version of symbol module_layout

`check_modstruct_version()` returns 0 on that, and `kernel/module/main.c` turns it into
`-ENOEXEC`, which `insmod` prints as "Exec format error". `module_layout` was
`0x60801db3` in `__versions` (patched) and `0x798c51c3` in `__version_ext_crcs`
(untouched) in the same file.

**How big the problem is.** In the build that produced vgem: 106 modules, all 106 needed
at least one crc rewritten, 2,818 rewrites in total, `bluetooth.ko` alone 120 of its
251. Separately, 67 of the 106 imported at least one symbol the phone does not export;
no crc patch can fix those, so check exports first and crcs second.

**Reading the phone's crcs out of an Image.** `vmlinux-to-elf` reconstructs kallsyms
into an ELF. The `__ksymtab_<name>` entries must sit exactly 12 bytes apart in address
order and number `(__stop___ksymtab - __start___ksymtab) / 12`; the crc for entry *i*
is the u32 at `__start___kcrctab - _text + 4*i` in the raw Image. `tools/exports-from-image.py`
and `tools/crc-from-stock.py` do exactly this and exit rather than guess when a stride
or a count is off. So the method is: reconstruct, assert the table's shape, index the
kcrctab.

**How far to trust the result.** It needs kallsyms; with `CONFIG_KALLSYMS` off there is
nothing to reconstruct and the vendor modules' own `__versions`/extended tables become
the fallback, which covers only the symbols they import. Beyond that the shape checks
are strict, and there are three independent confirmations: `module_layout` reads
`0x60801db3` from the stage-6 Image, which is what `stock-exports.txt` says from the
stock boot image; all 49 of vgem's imports agreed with the Image after patching; and
the phone boots, which means init loaded 154 vendor modules, each of which compares
every symbol it imports against that same table — a wrong entry anywhere it touches
would have killed PID 1.

**Which Image to read.** The one actually running, and identify it by `/proc/version`,
not by `uname -r`: every build of this tree carries the same release string
(`6.18.21-android17-5-aux`), so the version line's build user and date are what tell
two builds apart. A `/proc/config.gz` that matches an Image's embedded config shows
the same *config*, not the same build.

**The rule that follows.** For any module meant to load on this phone: patch
`__versions` *and* `__version_ext_crcs` from the running Image's kcrctab, verify both
tables against that Image rather than against a stock list, and check the exports first
because a symbol the phone does not export cannot be patched around.

## 1 January: shipping vgem with the kernel

Alfred's ask: "merge that working module with kernel". vgem stays a module - built in it
registers card0 at device_initcall time, before init loads the vendor's `sprd_drm.ko`,
and the display stack then finds a card0 with no modesetting, which is the logo hang.

**Where the modules go.** `do.modules` stays 0. This boot image has no ramdisk (the
AnyKernel3 script uses `split_boot` for exactly that reason) and the ramdisk lives in
`init_boot` with KernelSU, so AK3's module install has nothing to write into. The 105
modules the build makes are byproducts: the only module paths on this phone are
`vendor_dlkm` (the vendor's partition, inside `super`) and `vendor_boot` (never
touched), and installing all of them is not wanted. Tonight's build happens to collide
with none of the 154 vendor module names, but that is an accident of the config, so the
set to ship is named in a file, `ship-modules.conf`, not taken from whatever the build
produced. vgem has an empty `depends=`, so it needs no depmod and is insmodded by
absolute path.

**Who loads it.** The kernel zip itself: after the kernel write and read-back,
`ak3/anykernel.sh` drops `module.prop`, `post-fs-data.sh` and `vgem.ko` into
`/data/adb/modules_update/vgem-render/`, which is where KernelSU expects a pending
module and promotes on the next boot. One artifact carries both; no partition surgery,
no AVB change, no SELinux work, and the guards that were proven on the phone stay.

**The trigger is the safety property, not a timer.** The script must not insmod until
surfaceflinger is running, because surfaceflinger cannot run before `sprd_drm` has
registered card0. That ordering is a proof, not a hope, and it is what makes the logo
hang unreachable this way. It has to fail closed: if surfaceflinger is not confirmed
running, do nothing. The wait lives in one function so the compositor's requirements
(env vars, a later moment) drop into a single place.

**Recovery is out of scope by his choice.** His words: "I don't care about recovery, I
can just reflash stock boot.img and everything back to be fine" - KSUN lives on
`init_boot_a`, so a stock boot image restores the kernel and leaves root alone. So the
A/B slot switch and the `/sdcard/ak3-backup` restore are not offered as steps. The
backup stays because the zip already makes it and it costs nothing, and the module can
still be disabled from the KSU app. What that leaves is the trigger above as the only
guard, which is why it has to fail closed.

**Not the whole story.** The container's desktop script sets `GSK_RENDERER=cairo`, which
forces GTK4 onto its cairo renderer whatever Mesa does. That hides any acceleration
from GTK apps and it belongs to the Distros agent's file, not here - but on a
software-rendered node cairo is usually the faster choice anyway, so removing it is not
automatically a win. mutter is unaffected: it composites with its own EGL/GL, not GSK.

**Open, waiting on the phone:** `ls /dev/block/by-name` (is there a `system_dlkm`, the
GKI-designed home for kernel-matching modules), `ls /vendor/lib/modules` (the names we
must never collide with), and `dmesg | grep -E 'vgem|drm'` plus `ls -l /dev/dri` after a
first auto-loaded boot, which proves the ordering and that card0 is still sprd's.
