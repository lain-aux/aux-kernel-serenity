# Patched GKI kernel for the phone

`.github/workflows/kernel-patched.yml` builds a GKI kernel with the options
Droidspaces needs, checks that its ABI still satisfies the phone's own vendor
modules, and repacks the phone's own stock boot image with it.

The kernel source is pinned to one commit. The base configuration is the config
embedded in the phone's own kernel, not Google's generic defconfig, because that is
what decides the exported symbol set and the struct layouts the phone's modules were
built against. The release string, the vermagic and the module list all come from
the phone's own files.

## What it does, in order

1. **Checks the inputs.** No boot image and no firmware package, or an empty pin,
   ends the run immediately.
2. **Installs the toolchains the kernel's own branch pins.** `bazel/constants.scl` in
   the tree names `CLANG_VERSION=r584948c` and `RUSTC_VERSION=1.91.1.p3`, so the run
   takes `clang-r584948c` from `platform/prebuilts/clang/host/linux-x86`, `1.91.1.p3`
   from `platform/prebuilts/rust-toolchain/linux-x86` and `bindgen` from
   `platform/prebuilts/clang-tools`, each from that repository's exact commit on
   `main-kernel-2026` rather than a branch head, so the pin cannot move under the
   build. All three are cached. The run stops before compiling if any of them is not
   that version, will not run, or cannot build Rust modules: kbuild builds the `core`
   crate from the toolchain's own source, and an earlier version of this workflow
   silently lost `CONFIG_RUST` because the runner's rustup had no `rust-src`. After
   the tree is fetched, kbuild's own `rustavailable` check runs against it.
3. **Fetches the pinned commit** (`f8ee977e062b` by default). googlesource will not
   serve an arbitrary commit as a ref, so the tree comes from Gitiles' own archive
   of that commit: the API is asked what the pin resolves to, the archive is that
   exact SHA, and a pin that resolves to anything else fails the run.
4. **Gets the stock images**, and caches them. The first run downloads the firmware
   package and pulls out `boot.img`, `vendor_boot.img` and the vendor modules out of
   `super.img`; those three are then cached under a key derived from the firmware
   URL, so later runs skip the 5 GB download entirely and the firmware is only a
   fallback when the cache misses. Nothing proprietary goes into a repository: the
   cache is the repository's own Actions cache.
5. **Reads two things out of the stock kernel**: its release string, and the config
   it was built with (`CONFIG_IKCONFIG=y`, so `scripts/extract-ikconfig` gets it).
   The release string must match the pinned tree's version, and `CONFIG_LOCALVERSION`
   is set so the built kernel's release is byte-identical to the phone's: vendor
   modules are checked against vermagic exactly, so a different suffix means none of
   them load.
6. **Applies the kABI patch only on the fallback path.** With the phone's config,
   `CONFIG_SYSVIPC` is already on and the patch would move `struct task_struct` away
   from the phone's layout. With a `gki_defconfig` base it is required, because
   turning SYSVIPC on unpatched moves the same struct.
7. **Configures** from that base, merging `gki-fragment.conf`, then re-checks the
   built `.config`: every requested option must be there, the kernel must be 4K-page
   like the phone's, and Rust, BTF and sched_ext must survive if the base had them,
   because dropping any of them changes the exported symbol set. A dropped one now
   fails the run instead of warning: it means part of the compile was skipped.
8. **Builds** `Image` and modules. Modules are built for one reason: `Module.symvers`,
   the crc table the ABI check compares against, is only written when modules are
   built.
9. **Checks the ABI twice.** Against Google's `gki/aarch64/abi.stg`, informational:
   that reference is Google's defconfig, which leaves SYSVIPC, IPC_NS and PID_NS off
   while the phone's kernel has them on, so divergence there is expected. Against the
   phone's own modules, which is the gate: every symbol they import must still be
   exported with a matching crc, their vermagic must match the kernel release, and
   symbols they provide for each other are not counted against the build.
10. **Checks the KernelSU module's imports** against `ksun/kernelsu-lkm.txt`, which
   lists the 227 symbols the module in his init_boot imports, extracted from that
   module with `readelf`. `ksuinit` loads it and rewrites its vermagic at load time,
   so vermagic is not what decides whether root survives a flash; every one of those
   symbols still being exported is. The module itself is not committed. The check
   fails if the manifest is missing, empty or truncated, rather than passing on
   nothing, and it reports rather than fails the build.
11. **Guards the stock boot image** before touching it: its sha256 is recorded, its
    kernel banner has to be the stock release, and an image that already carries
    KernelSU, ksuinit or an `init.real` is refused. A repack that starts from an
    already patched image produces a plausible, wrong file.
12. **Repacks** with magiskboot, which rebuilds the image from the unpacked tree and
    keeps the page size, header version, addresses, dtb and ramdisk compression it
    read. The stock image is never written to: the output is a new file.
13. **Verifies the repack** by unpacking its own output: the kernel must be byte for
    byte the build, every header field magiskboot reports must be unchanged except
    `KERNEL_SZ` and `CHECKSUM`, every other file must be identical to the stock one,
    and the input's sha256 must still match what it was.
14. **Uploads** the kernel, the boot image and every report, and puts the sha256s,
    the config diff and the ABI verdicts in the run summary.
15. **Builds the flash zip** for OrangeFox: an AnyKernel3 zip carrying that `Image`,
    which backs up `boot` and `init_boot` to `/sdcard` before it writes anything, then
    writes the running slot's boot partition only and prints the release string before
    and after. Its sha256 and size go in the summary.

## Where the phone's modules come from

`vendor_boot.img` unpacks to a ramdisk with the first-stage modules. The rest are in
`vendor_dlkm`, a logical partition inside `super.img`: `lpunpack.py` reads the LP
metadata, verifies its checksums, copies the partition's extents out, refuses to hand
back anything that is not an ext4 or f2fs image, and `debugfs` extracts `/lib/modules`
without mounting. A sparse super image is converted with `simg2img` first.

## What is in the config

`gki-fragment.conf` is the Droidspaces GKI option list (Documentation/
Kernel-Configuration.md, "GKI kernels", Step 2, commit `9a06ba9`), plus
`CONFIG_NTSYNC`, which the user asked for. In the phone's own words, the gaps it
closes are devtmpfs, `CONFIG_MACVLAN`, IPv6 NAT and `CONFIG_USER_NS`. The last one is
what makes bwrap work at all, and its absence is why the phosh desktop aborts on
signal 6 today.

`CONFIG_IPC_NS` and `CONFIG_PID_NS` are there for parity: the phone's kernel already
passes those probes, and a build that dropped them would turn a passing check into a
failing one.

Two options are deliberately absent: `CONFIG_CFS_BANDWIDTH` and `CONFIG_CGROUP_PIDS`.
The guide says they break the kABI and no patch covers it.

Nothing else is switched off. An earlier version of this workflow turned off Rust,
KASAN and debug info to save time, and that was wrong: Rust and BTF carry exported
symbols (`RUST_BINDER_LAYOUT`, the `android_vh_rust_binder` hooks, sched_ext's
symbols) and dropping them changes the ABI.

## What the kernel exports

The phone's config turns on `CONFIG_TRIM_UNUSED_KSYMS`, which drops every exported
symbol that has no user inside the tree. The phone's modules are outside the tree, so
the whitelist has to carry them: it is Google's `gki/aarch64/abi.stg` (the GKI KMI),
plus the two IPC namespace exports below, plus every symbol in `ksun/kernelsu-lkm.txt`,
plus every symbol the vendor modules from the stock images import. Google's list alone
is not enough, and the first successful build showed it: the kernel exported 9,716
symbols and still left 66 of the 227 that `kernelsu.ko` imports undefined, because
nothing inside the tree uses them.

## The patches

One change is required for GKI 6.12 and newer, and it is a tool rather than a patch
file: `tools/apply-sysvipc-kabi.py` puts the two SYSVIPC fields into three of the
Android kABI reserved slots in `struct task_struct`, which keeps the struct at the
size the phone's kernel has. It is a tool because the reserved-slot block has four
entries at 6.18.39 and eight at 6.18.21, so one context diff cannot fit both. The
other patches the Droidspaces
page names are for other kernels: the `below-kernel-6.12` variants are for 5.4 to
6.6, `002` is 5.10 and older, the two `non-GKI` patches are for 3.18 to 4.19, and the
systemd and raw-socket backports are for 4.9, 4.14, 4.19 and 5.4. None apply here.

A second patch, `002.export-ipc-ns-symbols.patch`, exports `init_ipc_ns` and
`put_ipc_ns`. `drivers/android/binder/rust_binderfs.c` compares against the first and
drops a reference with the second, but only when `CONFIG_IPC_NS` is on. Stock GKI
leaves `CONFIG_IPC_NS` off, so nothing ever needed them exported; turning it on for
Droidspaces makes the Rust binder module need both, and modpost stops the build with
`undefined`. Two `EXPORT_SYMBOL_GPL` lines fix that and change nothing else.

A third patch, `003.export-for-the-kernelsu-module.patch`, adds `kernel/ksun-exports.c`.
The KernelSU module in his init_boot imports 62 symbols that this tree does not export
but his stock kernel does - `kallsyms_lookup_name`, `init_mm`, `filp_open`, `path_mount`,
`ksys_unshare`, `__arm64_sys_close`, `__set_fixmap` and the SELinux internals - so
without them ksuinit cannot load it and root is gone. The module carries a zero-length
`__versions`, so only the names have to resolve, not crcs, which is why plain
declarations in one file are enough.

## The boot bisect

`bisect-stage` holds one number and the workflow builds that stage of the option set,
so a push that changes the file builds the next rung and nothing needs dispatching.
`stage-config.py` holds the groups.

| stage | what it adds |
| --- | --- |
| 0 | nothing: the phone's own config, built and repacked untouched |
| 1 | the namespaces: IPC_NS, PID_NS, USER_NS, NAMESPACES, UTS_NS, TIME_NS, NET_NS, CGROUPS |
| 2 | SYSVIPC and POSIX_MQUEUE, **without** the kABI patch |
| 3 | the same options plus the kABI patch, so the difference is the patch alone |
| 4 | DEVTMPFS |
| 5 | the netfilter set, MACVLAN, IP_SET |
| 6 | TMPFS_POSIX_ACL, TMPFS_XATTR, OVERLAY_FS, NTSYNC, and the KernelSU exports |

Every stage is booted with `fastboot boot boot.img`, which loads the image into RAM and
writes nothing, so a stage that does not boot costs a reboot. Stage 0 exists because a
build that fails at stage 0 is the pipeline, not an option: it is the phone's config,
unchanged, through our toolchain and our repack.

## The flash zip

The run builds `serenity-kernel-<release>.zip` with AnyKernel3, pinned to
`osm0sis/AnyKernel3@41f04bdb`, holding the `Image` it just built and
`ak3/anykernel.sh`. It is meant for OrangeFox.

It detects the running slot from `androidboot.slot_suffix` and never targets the
inactive one, dumps the boot image with `split_boot` rather than `dump_boot` because
this boot image has no ramdisk to unpack, and refuses to continue if the release
string inside the zip's `Image` is not the one the zip was built for. Then it backs up
`boot` and `init_boot` for that slot to `/sdcard/ak3-backup-<timestamp>/`, checking
each copy's size and, where `sha256sum` exists, its hash against the partition, and
aborting before anything is written if a backup fails or `/sdcard` has no room for
both. `init_boot` is copied because it is what carries KernelSU and it is worth having
a copy while this is being tried. Only then does it repack and flash, and afterwards
it reads the partition back and prints the release string it now carries next to the
one it had before.

The backup goes to the first of `/sdcard`, `/tmp` and `/cache` that is writable and has
room, because a phone with file-based encryption often has `/sdcard` unreadable in
recovery and that is not a reason to refuse to flash when another location will take
it. Only when none of the three can does the zip stop, and then nothing has been
written. It says which location it used and prints each file's size and sha256; when it
lands in `/tmp` it says plainly that the backup is in RAM and will not survive a reboot.

`BLOCK=boot`, never `auto`: AK3's auto list tries `init_boot` first on devices that
have one, and on this phone `init_boot` holds the ramdisk and KernelSU. `vendor_boot`
is not backed up and not written, because the zip never touches it, and the zip
contains no `vendor_dlkm`, `system_dlkm` or `dtbo` file, so AK3's generic flash path
has nothing to act on.

## Provenance

- Droidspaces kernel guide and kABI patch: `ravindu644/Droidspaces-OSS`,
  commit `9a06ba91eb90ba228bd0bcae6ca62844318f0792`,
  `Documentation/Kernel-Configuration.md` and
  `Documentation/resources/kernel-patches/GKI/kernel-6.12/`. The patch file is
  copied verbatim; the option list is GPL-2.0, Copyright (C) 2026 ravindu644.
- `lpunpack.py` follows the LP metadata layout in AOSP
  `system/core/fs_mgr/liblp/include/liblp/metadata_format.h`.
- Firmware package: Xiaomi's own build for `serenity`, A17.0.5.0.XGWMIXM,
  published on `cdnorg.d.miui.com`.

## Running it

```sh
gh workflow run kernel-patched.yml
```

A kernel and an ABI result with no firmware download:

```sh
gh workflow run kernel-patched.yml -f kernel_only=true
```
