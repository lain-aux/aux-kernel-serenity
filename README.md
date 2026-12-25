# Patched GKI kernel for the phone

`.github/workflows/kernel-patched.yml` builds a GKI kernel with the options
Droidspaces needs, checks that the kernel ABI is still intact, and repacks the
phone's own stock boot image with it.

The kernel source is pinned to one commit, and the stock boot image, vendor_boot
and vendor_dlkm come out of the official firmware package for the phone's own
build. Nothing about the phone is guessed: the release string, the vermagic and
the module list the kernel has to satisfy are all read from the phone's own files.

## What it does, in order

1. **Checks the inputs.** No boot image and no firmware package, or an empty pin,
   ends the run immediately.
2. **Fetches the pinned commit** (`f8ee977e062b` by default). googlesource will
   not serve an arbitrary commit as a ref, so the tree comes from Gitiles' own
   archive of that commit: the API is asked what the pin resolves to, the archive
   is that exact SHA, and a pin that resolves to anything else fails the run.
3. **Applies the kABI patch** `patches/001.GKI-6.12-or-above-fix_sysvipc_kabi.patch`
   with `patch -p1`, which tolerates the line drift between branches.
   Step 1 of the Droidspaces guide: without it, enabling `CONFIG_SYSVIPC` moves
   `struct task_struct` and the phone bootloops when the vendor modules refuse to
   load. Both halves of the patch are verified in the tree.
4. **Downloads the firmware package** and pulls out `boot.img`,
   `vendor_boot.img` and `super.img`. The package is the one Xiaomi publishes for
   A17.0.5.0.XGWMIXM; `boot_image_url` overrides the boot image if a copy is
   already to hand.
5. **Reads the release string from the stock kernel** and sets
   `CONFIG_LOCALVERSION` so the built kernel's release string is byte-identical to
   the stock one. Vendor modules are checked against vermagic exactly, so a
   different suffix means none of them load. If the pinned commit and the phone
   disagree, the run stops and says so.
6. **Configures** `arch/arm64/configs/gki_defconfig` in place with
   `gki-fragment.conf`, as the guide requires, then re-checks the built `.config`
   and fails if kconfig dropped anything that was asked for, or if the build is not
   a 4K-page kernel like the phone's (page size changes struct layouts).
7. **Builds** `Image` with clang and lld, plus modules: `Module.symvers`, the crc
   table the KMI check compares against, is only written when modules are built.
8. **Checks the KMI** twice: against the branch's own `gki/aarch64/abi.stg`, and
   against the phone's own modules, whose `__versions` and vermagic are compared
   with the build. The second check is the one that decides whether it boots.
   A symbol that is exported but that genksyms could not version is reported and
   not gated on: it has a `__ksymtab_` entry in `System.map`, so the kernel still
   exports it.
9. **Repacks** the stock boot image with magiskboot, then unpacks its own output
   and compares the kernel byte for byte with the build before uploading it.
10. **Uploads** the kernel, the boot image and every report, and puts the sha256s,
    the config diff and the KMI verdict in the run summary.

## Where the phone's modules come from

`vendor_boot.img` unpacks to a ramdisk with the first-stage modules. The rest are
in `vendor_dlkm`, which is a logical partition inside `super.img`:
`lpunpack.py` reads the LP metadata, copies the partition's extents out, refuses
to hand back anything that is not an ext4 or f2fs image, and `debugfs` extracts
`/lib/modules` from it without mounting. A sparse super image is converted with
`simg2img` first.

If the super image cannot be read, that is reported and the check falls back to
the vendor_boot modules rather than failing the run.

## What is in the config

`gki-fragment.conf` is the Droidspaces GKI option list (Documentation/
Kernel-Configuration.md, "GKI kernels", Step 2, commit `9a06ba9`), plus
`CONFIG_NTSYNC`, which the user asked for. In the phone's own words, the gaps it
closes are: devtmpfs, `CONFIG_MACVLAN`, IPv6 NAT and `CONFIG_USER_NS`. The last one
is what makes bwrap work at all, and its absence is why the phosh desktop aborts on
signal 6 today.

`CONFIG_IPC_NS` and `CONFIG_PID_NS` are there for parity: the phone's current
kernel already passes those probes, and a kernel that dropped them would turn a
passing check into a failing one.

Two options are deliberately absent: `CONFIG_CFS_BANDWIDTH` and
`CONFIG_CGROUP_PIDS`. The guide says they break the kABI and no patch covers it.
`CONFIG_CFS_BANDWIDTH` is already on in Google's defconfig, so `--cpus` keeps
working.

The build also turns off Rust, KASAN and debug info by default. Those are
build-only knobs: they change no exported symbol, and they keep a run inside the
runner's time and disk. `debug_info: true` keeps DWARF and BTF.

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

From the Actions tab, or:

```sh
gh workflow run kernel-patched.yml
```

A kernel and a KMI result with no firmware download:

```sh
gh workflow run kernel-patched.yml -f kernel_only=true
```

## Where this repository comes from

Copied from `auroxion/ZygOS-Droidspaces` at commit `105481b`, which holds the whole ZygOS
integration on Droidspaces. Only the kernel material is here: the workflow is at
`.github/workflows/kernel-patched.yml` and the scripts, the config fragment and the patch sit
at the repository root, so the workflow's `KERNEL_REPO` is the checkout itself. The file
history carried over from that repository.
