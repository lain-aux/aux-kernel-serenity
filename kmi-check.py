#!/usr/bin/env python3
"""Check a built kernel against the KMI it has to keep.

Two references, because they answer two different questions.

  stg      Compare the exported-symbol CRCs of the build against the ABI
           definition that ships in the source tree (gki/aarch64/abi.stg). This
           is Google's own KMI for the branch: a mismatch means the config and
           patches moved the ABI away from GKI, which is what makes vendor
           modules refuse to load.

  modules  Compare against the vendor modules that are already on the phone,
           taken from the stock vendor_boot or vendor_dlkm image. This is the
           check that decides whether this kernel boots: every symbol those
           modules import must still be exported, and their vermagic must match
           the release string exactly or the kernel will not load them at all.

Both modes read the build's Module.symvers and write a plain-text report.

  kmi-check.py stg --stg gki/aarch64/abi.stg --symvers Module.symvers \
                   --report kmi-report.txt --gate

  kmi-check.py modules --ko-dir stock-modules --symvers Module.symvers \
                   --release "$(cat include/config/kernel.release)" \
                   --report kmi-report.txt --gate

--gate makes a real mismatch exit non-zero. Informational differences (new
symbols the build exports that the reference does not have) never fail: adding
symbols does not break modules that were built against the old set.
"""

import argparse
import os
import re
import struct
import subprocess
import sys

MODULE_NAME_LEN = 56
VERSIONS_RECORD = 8 + MODULE_NAME_LEN  # struct modversion_info: unsigned long crc; char name[];


def parse_symvers(path):
    """Module.symvers: crc, symbol, module, namespace, export type, tab separated."""
    symvers = {}
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 2:
                continue
            crc, name = parts[0].strip(), parts[1].strip()
            if not crc.startswith("0x") or not name:
                continue
            try:
                value = int(crc, 16)
            except ValueError:
                continue
            module = parts[2] if len(parts) > 2 else ""
            # vmlinux exports win over a module exporting the same name
            if name not in symvers or module == "vmlinux":
                symvers[name] = (value & 0xFFFFFFFF, module)
    return symvers


def parse_stg(path):
    """The ABI definition is protobuf text format. Pull name and crc out of each
    elf_symbol block; brace counting keeps nested blocks out of the way."""
    symbols = {}
    name = None
    crc = None
    depth = 0
    in_symbol = False
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            stripped = line.strip()
            if not in_symbol and stripped == "elf_symbol {":
                in_symbol = True
                depth = 1
                name = None
                crc = None
                continue
            if not in_symbol:
                continue
            if stripped.endswith("{"):
                depth += 1
                continue
            if stripped == "}":
                depth -= 1
                if depth == 0:
                    in_symbol = False
                    if name and crc is not None:
                        symbols[name] = crc
                continue
            if name is None:
                m = re.match(r'name:\s*"(.*)"$', stripped)
                if m:
                    name = m.group(1)
                    continue
            if crc is None:
                m = re.match(r"crc:\s*(0x[0-9a-fA-F]+)$", stripped)
                if m:
                    crc = int(m.group(1), 16) & 0xFFFFFFFF
    return symbols


def parse_system_map(path):
    """System.map lines look like: ffff8000... T __ksymtab_foo. A symbol with a
    __ksymtab_ entry is exported even when genksyms could not version it."""
    exported = set()
    if not path:
        return exported
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) >= 3 and parts[2].startswith("__ksymtab_"):
                exported.add(parts[2][len("__ksymtab_"):])
    return exported


def compare(reference, built, label, out, exported=None, provided=None):
    """reference: name -> crc, built: name -> (crc, module)."""
    missing = [n for n in reference if n not in built]
    unversioned = []
    if exported:
        unversioned = [n for n in missing if n in exported]
        missing = [n for n in missing if n not in exported]
    from_modules = []
    if provided:
        from_modules = [n for n in missing if n in provided]
        missing = [n for n in missing if n not in provided]
    mismatched = [
        (n, reference[n], built[n][0])
        for n in reference
        if n in built and built[n][0] != reference[n]
    ]
    extra = [n for n in built if n not in reference]

    out(f"reference: {label}")
    out(f"  symbols in reference : {len(reference)}")
    out(f"  matched in this build: {len(reference) - len(missing) - len(mismatched)}")
    out(f"  missing from build   : {len(missing)}")
    if unversioned:
        out(f"  exported but no crc  : {len(unversioned)} (genksyms could not version them)")
    if from_modules:
        out(f"  exported by a module : {len(from_modules)} (another .ko on the phone provides these)")
    out(f"  crc mismatch         : {len(mismatched)}")
    out(f"  new in this build    : {len(extra)} (informational)")

    if unversioned:
        out("\nEXPORTED BUT UNVERSIONED (in __ksymtab, no crc in Module.symvers, informational):")
        for name in sorted(unversioned)[:40]:
            out(f"  {name}")
        if len(unversioned) > 40:
            out(f"  ... and {len(unversioned) - 40} more")
    if missing:
        out("\nMISSING (the build does not export these at all):")
        for name in sorted(missing)[:200]:
            out(f"  {name}")
        if len(missing) > 200:
            out(f"  ... and {len(missing) - 200} more")
    if mismatched:
        out("\nCRC MISMATCH (the ABI moved: layout or type of an exported symbol changed):")
        for name, want, got in sorted(mismatched)[:200]:
            out(f"  {name:45s} reference 0x{want:08x}  build 0x{got:08x}")
        if len(mismatched) > 200:
            out(f"  ... and {len(mismatched) - 200} more")
    if extra:
        out("\nNEW SYMBOLS exported by this build, not in the reference:")
        for name in sorted(extra)[:40]:
            out(f"  {name}")
        if len(extra) > 40:
            out(f"  ... and {len(extra) - 40} more")
    return missing, mismatched


def section_info(ko, section):
    """Return (address, size) of a section, or None when the module has none."""
    try:
        out = subprocess.run(
            ["readelf", "-S", "-W", ko], capture_output=True, text=True, check=True
        ).stdout
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        print(f"readelf failed on {ko}: {exc}", file=sys.stderr)
        return None
    for line in out.splitlines():
        if f" {section} " not in line:
            continue
        fields = line.split()
        try:
            idx = fields.index(section)
        except ValueError:
            continue
        # [Nr] Name Type Address Off Size ...
        try:
            return int(fields[idx + 2], 16), int(fields[idx + 4], 16)
        except (IndexError, ValueError):
            continue
    return None


def dump_section(ko, section, dest):
    try:
        subprocess.run(
            ["objcopy", "-O", "binary", f"--only-section={section}", ko, dest],
            capture_output=True,
            check=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        return False
    return os.path.exists(dest) and os.path.getsize(dest) > 0


def read_versions(ko, tmpdir, index):
    info = section_info(ko, "__versions")
    if not info:
        return None
    addr, size = info
    dest = os.path.join(tmpdir, f"versions-{index}.bin")
    if not dump_section(ko, "__versions", dest):
        return None
    with open(dest, "rb") as fh:
        blob = fh.read()
    entries = []
    for offset in range(0, len(blob) - VERSIONS_RECORD + 1, VERSIONS_RECORD):
        raw_crc, raw_name = struct.unpack_from("<Q56s", blob, offset)
        name = raw_name.split(b"\0", 1)[0].decode("utf-8", "replace").strip()
        if not name:
            continue
        field_addr = addr + offset
        absolute = raw_crc & 0xFFFFFFFF
        # CONFIG_MODULE_REL_CRCS stores the crc as an offset from the field
        relative = (field_addr + struct.unpack("<q", struct.pack("<Q", raw_crc))[0]) & 0xFFFFFFFF
        entries.append((name, absolute, relative))
    os.unlink(dest)
    return entries


def vermagic(ko):
    try:
        out = subprocess.run(
            ["modinfo", "-F", "vermagic", ko], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return ""
    return out


def module_exports(ko):
    """The names a module exports live in its __ksymtab_strings section."""
    try:
        out = subprocess.run(
            ["readelf", "-p", "__ksymtab_strings", ko], capture_output=True, text=True
        ).stdout
    except FileNotFoundError:
        return set()
    names = set()
    for line in out.splitlines():
        if "]" not in line:
            continue
        name = line.split("]", 1)[1].strip()
        if name:
            names.add(name)
    return names


def check_modules(ko_dir, built, release, out, exported=None):
    kos = []
    for root, _dirs, files in os.walk(ko_dir):
        for name in sorted(files):
            if name.endswith(".ko"):
                kos.append(os.path.join(root, name))
    if not kos:
        out(f"no .ko files under {ko_dir}: nothing to compare")
        return [], []

    out(f"vendor modules found: {len(kos)}")

    bad_vermagic = []
    for ko in kos:
        magic = vermagic(ko)
        if not magic:
            continue
        module_release = magic.split(" ", 1)[0]
        if release and module_release != release:
            bad_vermagic.append((os.path.basename(ko), magic, release))

    if bad_vermagic:
        out("\nVERMAGIC MISMATCH (these modules will refuse to load):")
        for name, magic, want in bad_vermagic[:40]:
            out(f"  {name:40s} module {magic}")
            out(f"  {'':40s} kernel {want}")
        if len(bad_vermagic) > 40:
            out(f"  ... and {len(bad_vermagic) - 40} more")
    else:
        out(f"\nvermagic: every module matches the kernel release {release or '(not given)'}")

    imported = {}
    provided = set()
    for index, ko in enumerate(kos):
        provided |= module_exports(ko)
        entries = read_versions(ko, "/tmp", index)
        if entries is None:
            out(f"  {os.path.basename(ko)}: no __versions section (built without MODVERSIONS?)")
            continue
        for name, absolute, relative in entries:
            imported.setdefault(name, []).append((absolute, relative))

    if not imported:
        out("\nno symbol versions to compare")
        return [], [b[0] for b in bad_vermagic]

    absolute_ref = {name: values[0][0] for name, values in imported.items()}
    relative_ref = {name: values[0][1] for name, values in imported.items()}

    out("\nsymbols imported by the vendor modules: %d" % len(imported))
    out("symbols exported by the vendor modules themselves: %d" % len(provided))
    absolute_missing, absolute_bad = compare(
        absolute_ref, built, "vendor modules, crc read as absolute", out, exported, provided
    )
    relative_missing, relative_bad = compare(
        relative_ref, built, "vendor modules, crc read as relative (CONFIG_MODULE_REL_CRCS)", out, exported, provided
    )

    if len(relative_bad) < len(absolute_bad):
        out("\nverdict: the module crcs are relative (CONFIG_MODULE_REL_CRCS), that reading is the real one")
        return relative_missing, relative_bad
    out("\nverdict: the module crcs are absolute, that reading is the real one")
    return absolute_missing, absolute_bad


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="mode", required=True)

    stg = sub.add_parser("stg", help="compare against the tree's own abi.stg")
    stg.add_argument("--stg", required=True)
    stg.add_argument("--symvers", required=True)
    stg.add_argument("--report")
    stg.add_argument("--system-map", default="")
    stg.add_argument("--gate", action="store_true")

    mods = sub.add_parser("modules", help="compare against the phone's vendor modules")
    mods.add_argument("--ko-dir", required=True)
    mods.add_argument("--symvers", required=True)
    mods.add_argument("--release", default="")
    mods.add_argument("--report")
    mods.add_argument("--system-map", default="")
    mods.add_argument("--gate", action="store_true")

    args = ap.parse_args()

    lines = []

    def out(text=""):
        print(text)
        lines.append(text)

    if not os.path.exists(args.symvers):
        sys.exit(
            f"{args.symvers} is missing. Building Image alone does not write Module.symvers; "
            "the build has to include modules for the crc table to exist."
        )
    built = parse_symvers(args.symvers)
    if not built:
        sys.exit(f"{args.symvers} has no exported symbols: the build did not produce a vmlinux")
    exported = parse_system_map(args.system_map)
    if exported:
        out(f"System.map lists {len(exported)} exported symbols")
    out(f"this build exports {len(built)} symbols")

    if args.mode == "stg":
        reference = parse_stg(args.stg)
        if not reference:
            sys.exit(f"{args.stg} has no elf_symbol entries: wrong file?")
        missing, mismatched = compare(reference, built, f"GKI ABI definition {args.stg}", out, exported)
    else:
        missing, mismatched = check_modules(args.ko_dir, built, args.release, out, exported)

    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        print(f"\nreport written to {args.report}")

    if missing or mismatched:
        out("\nRESULT: the KMI is not intact")
        if args.gate:
            return 1
        out("(not gating: --gate was not given)")
        return 0
    out("\nRESULT: the KMI is intact for every symbol in the reference")
    return 0


if __name__ == "__main__":
    sys.exit(main())
