# Patched GKI kernel for the phone

The workflow in `.github/workflows/kernel-patched.yml` builds a GKI kernel with the
options Droidspaces needs, checks that the kernel ABI is still intact, and repacks
the phone's own stock boot image with it.

It is deliberately strict about two things it cannot know: which boot image to
repack, and which GKI ref the phone's kernel was built from. Both are inputs, and a
run with either missing stops before it builds anything.

## What it does, in order

1. **Refuses to guess.** BBG enabled, or no boot image and no `kernel_only`, ends
   the run immediately with the reason.
2. **Fetches the GKI tree** (`android17-6.18` by default, from
   `android.googlesource.com/kernel/common`), optionally pinned to a tag or commit.
3. **Applies the kABI patch** `patches/001.GKI-6.12-or-above-fix_sysvipc_kabi.patch`.
   Step 1 of the Droidspaces guide: without it, enabling `CONFIG_SYSVIPC` moves
   `struct task_struct` and the phone bootloops when the vendor modules refuse to
   load. The step verifies both halves of the patch landed.
4. **Reads the phone's kernel version from its own boot image** and sets
   `CONFIG_LOCALVERSION` so the built kernel's release string is byte-identical to
   the stock one. Vendor modules are checked against vermagic exactly, so a
   different suffix means none of them load. If the tree and the phone disagree on
   the version, the run stops and says to pin `gki_ref`.
5. **Configures** `arch/arm64/configs/gki_defconfig` in place with
   `gki-fragment.conf`, as the guide requires, then re-checks the built `.config`
   and fails if kconfig dropped anything that was asked for.
6. **Builds** `Image` with clang and lld.
7. **Checks the KMI** twice: against the branch's own `gki/aarch64/abi.stg`, and,
   when a `vendor_boot_url` is given, against the `__versions` and vermagic of the
   modules already on the phone. That second check is the one that decides whether
   this kernel boots.
8. **Repacks** the stock boot image with magiskboot, then unpacks its own output
   and compares the kernel byte for byte with the build before uploading it.
9. **Uploads** the kernel, the boot image and every report, and puts the sha256s,
   the config diff and the KMI verdict in the run summary.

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
build-only knobs: they change no exported symbol, and they keep a first run inside
the runner's time and disk. `debug_info: true` keeps DWARF and BTF.

## BBG is a placeholder

Two projects share the name:

- **LSM_BBG**, "Baseband-guard" ([vc-teahouse/Baseband-guard](https://github.com/vc-teahouse/Baseband-guard)):
  an in-tree LSM that blocks writes to the baseband, bootloader and other critical
  partitions. A kernel patch, so it can go into this build.
- **veez21's BBG**: a Magisk module, userspace. It cannot be merged into a kernel
  or a boot image.

Nothing is written for either. `enable_bbg: true` stops the run and asks which one
is meant.

## Provenance

- Droidspaces kernel guide and kABI patch: `ravindu644/Droidspaces-OSS`,
  commit `9a06ba91eb90ba228bd0bcae6ca62844318f0792`,
  `Documentation/Kernel-Configuration.md` and
  `Documentation/resources/kernel-patches/GKI/kernel-6.12/`. The patch file is
  copied verbatim; the option list is GPL-2.0, Copyright (C) 2026 ravindu644.
- The patch applies to `android17-6.18` with an offset of 15 lines and no rejected
  hunks (checked against the branch's `include/linux/sched.h`).

## Running it

From the Actions tab, or:

```sh
gh workflow run kernel-patched.yml \
  -f gki_branch=android17-6.18 \
  -f boot_image_url=https://github.com/auroxion/ZygOS-DroidSpaces/releases/download/<tag>/boot.img
```

For a kernel and a KMI result with no boot image yet:

```sh
gh workflow run kernel-patched.yml -f kernel_only=true
```

## Still needed from the user

- The stock `boot.img` (from his own firmware, A17.0.5.0.XGWMIXM), as a release
  asset or any direct URL.
- Confirmation of the exact GKI ref his kernel came from, if the branch head is not
  it. The run reports both version strings when they disagree.
- Which BBG he means.
- Optionally the stock `vendor_boot` or `vendor_dlkm`, which turns the KMI check
  from "matches Google's GKI" into "matches the modules on his phone".
