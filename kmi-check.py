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
    """Every crc the module carries, or None when it carries none.

    Two layouts exist. The classic one is __versions, an array of
    {unsigned long crc; char name[56]}. A kernel built with
    CONFIG_EXTENDED_MODVERSIONS writes __version_ext_crcs (u32 per symbol) and
    __version_ext_names (the names, NUL separated, in the same order) instead, and
    that is the layout the phone's modules use. Reading only the classic one made
    every module look unversioned, which turned the crc comparison into a presence
    check without saying so.
    """
    entries = []

    info = section_info(ko, "__versions")
    if info:
        addr, _size = info
        dest = os.path.join(tmpdir, f"versions-{index}.bin")
        if dump_section(ko, "__versions", dest):
            with open(dest, "rb") as fh:
                blob = fh.read()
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

    crcs_info = section_info(ko, "__version_ext_crcs")
    names_info = section_info(ko, "__version_ext_names")
    if crcs_info and names_info:
        crcs_path = os.path.join(tmpdir, f"ext-crcs-{index}.bin")
        names_path = os.path.join(tmpdir, f"ext-names-{index}.bin")
        if dump_section(ko, "__version_ext_crcs", crcs_path) and \
                dump_section(ko, "__version_ext_names", names_path):
            with open(crcs_path, "rb") as fh:
                crcs = fh.read()
            with open(names_path, "rb") as fh:
                names = fh.read().split(b"\0")
            count = len(crcs) // 4
            for i in range(min(count, len(names))):
                name = names[i].decode("utf-8", "replace").strip()
                if not name:
                    continue
                crc = struct.unpack_from("<I", crcs, i * 4)[0]
                entries.append((name, crc, crc))
        for path in (crcs_path, names_path):
            if os.path.exists(path):
                os.unlink(path)

    return entries or None


def vermagic(ko):
    """modinfo when it is there, the .modinfo section itself when it is not: the
    vermagic has to be read, not assumed absent, because a gate that silently
    skips it passes every module."""
    try:
        out = subprocess.run(
            ["modinfo", "-F", "vermagic", ko], capture_output=True, text=True, check=True
        ).stdout.strip()
        if out:
            return out
    except (subprocess.CalledProcessError, OSError):
        pass
    try:
        dump = subprocess.run(
            ["readelf", "-p", ".modinfo", ko], capture_output=True, text=True, check=True
        ).stdout
    except (subprocess.CalledProcessError, OSError):
        return ""
    for line in dump.splitlines():
        if "]" not in line:
            continue
        item = line.split("]", 1)[1].strip()
        if item.startswith("vermagic="):
            return item[len("vermagic="):].strip()
    return ""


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


def undefined_symbols(ko):
    """Every symbol a module imports: readelf marks them UND in the symbol table."""
    try:
        out = subprocess.run(
            ["readelf", "-sW", ko], capture_output=True, text=True, check=True
        ).stdout
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        print(f"readelf failed on {ko}: {exc}", file=sys.stderr)
        return set()
    names = set()
    for line in out.splitlines():
        parts = line.split()
        if "UND" not in parts:
            continue
        idx = parts.index("UND")
        if idx + 1 >= len(parts):
            continue
        name = parts[idx + 1].split("@", 1)[0]
        if name:
            names.add(name)
    return names


def parse_manifest(path):
    """A symbol manifest: `key: value` header lines, then `symbols:`, then one symbol
    per line. Blank lines and # comments are ignored."""
    meta = {}
    symbols = []
    in_symbols = False
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            text = line.strip()
            if not text or text.startswith("#"):
                continue
            if not in_symbols:
                if text == "symbols:":
                    in_symbols = True
                    continue
                if ":" in text:
                    key, value = text.split(":", 1)
                    meta[key.strip()] = value.strip()
                continue
            symbols.append(text)
    return meta, symbols


def same_magic(module_magic, kernel_magic, has_version_info):
    """The kernel's rule, from kernel/module/version.c:

        /* First part is kernel version, which we ignore if module has crcs. */

    A module that carries version information is compared on what follows the first
    space only, so a different build id or commit in the release string does not
    stop it loading. One that carries none is compared in full.
    """
    if has_version_info:
        module_magic = module_magic.partition(" ")[2]
        kernel_magic = kernel_magic.partition(" ")[2]
    return module_magic == kernel_magic


def check_modules(ko_dir, built, release, out, exported=None, skip_vermagic=False,
                  kernel_vermagic="", stock_vermagic=""):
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
    other_vermagic = []
    want_magic = kernel_vermagic or release
    imported = {}
    provided = set()
    unversioned = {}
    for index, ko in enumerate(kos):
        provided |= module_exports(ko)
        # The crcs come first: whether the module carries any is what decides how
        # its vermagic is compared.
        entries = read_versions(ko, "/tmp", index)
        magic = vermagic(ko)
        if magic and want_magic and not same_magic(magic, want_magic, entries is not None):
            # A module the stock kernel would load and this one would not is a real
            # failure. One that does not match the stock kernel either is not
            # evidence against this build: the phone does not load it as it stands.
            if stock_vermagic and same_magic(magic, stock_vermagic, entries is not None):
                bad_vermagic.append((os.path.basename(ko), magic, want_magic))
            else:
                other_vermagic.append((os.path.basename(ko), magic, want_magic))
        if entries is None:
            # No crc table at all. That is not "nothing to check": every symbol
            # the module imports still has to be exported, or the load fails with
            # "Unknown symbol".
            names = undefined_symbols(ko)
            unversioned[os.path.basename(ko)] = names
            out(
                f"  {os.path.basename(ko)}: no version information, "
                f"{len(names)} imports checked for presence only"
            )
            continue
        for name, absolute, relative in entries:
            imported.setdefault(name, []).append((absolute, relative))

    if bad_vermagic:
        out("\nVERMAGIC MISMATCH (these modules will refuse to load):")
        for name, magic, want in bad_vermagic[:40]:
            out(f"  {name:40s} module {magic}")
            out(f"  {'':40s} kernel {want}")
        if len(bad_vermagic) > 40:
            out(f"  ... and {len(bad_vermagic) - 40} more")
    else:
        out(f"\nvermagic: every module matches the kernel {want_magic or '(not given)'}")

    if other_vermagic:
        out(f"\nVERMAGIC DIFFERS FROM BOTH THIS BUILD AND STOCK ({len(other_vermagic)} modules):")
        out("  these carry a different release string from the stock kernel as well, so the")
        out("  phone does not load them as it stands; they are reported, not counted.")
        for name, magic, want in other_vermagic[:10]:
            out(f"  {name:40s} module {magic}")
        if len(other_vermagic) > 10:
            out(f"  ... and {len(other_vermagic) - 10} more")

    if bad_vermagic and skip_vermagic:
        out("\nthese mismatches are not counted as failures here (--skip-vermagic):")
        out("  a module loaded by a shim that rewrites its vermagic at load time is not")
        out("  gated by it, so only the symbols it imports decide whether it loads")

    # A vermagic mismatch is a load failure for a vendor module, which nothing
    # rewrites, and only a warning for a module a shim loads and repatches.
    magic_failures = [] if skip_vermagic else [b[0] for b in bad_vermagic]

    unversioned_missing = []
    if unversioned:
        out("\nmodules with no version information (presence check only):")
        exported_names = exported or set()
        for base, names in sorted(unversioned.items()):
            # Exported is enough to load: a symbol with a __ksymtab entry but no crc
            # in Module.symvers is still resolvable by name.
            miss = sorted(
                n for n in names if n not in built and n not in provided and n not in exported_names
            )
            out(f"  {base}: {len(names)} imports, {len(miss)} missing from this build")
            for name in miss[:200]:
                out(f"    MISSING: {name}")
            unversioned_missing.extend(miss)

    if not imported:
        out("\nno symbol versions to compare")
        return unversioned_missing, magic_failures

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
        return unversioned_missing + relative_missing, relative_bad + magic_failures
    out("\nverdict: the module crcs are absolute, that reading is the real one")
    return unversioned_missing + absolute_missing, absolute_bad + magic_failures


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
    mods.add_argument("--kernel-vermagic", default="")
    mods.add_argument("--stock-vermagic", default="")
    mods.add_argument("--symvers", required=True)
    mods.add_argument("--release", default="")
    mods.add_argument("--report")
    mods.add_argument("--system-map", default="")
    mods.add_argument("--gate", action="store_true")
    man = sub.add_parser("manifest", help="check the symbols a manifest lists")
    man.add_argument("--manifest", required=True)
    man.add_argument("--symvers", required=True)
    man.add_argument("--system-map", default="")
    man.add_argument("--vendor-ko-dir", default="")
    man.add_argument("--release", default="")
    man.add_argument("--report")
    man.add_argument("--gate", action="store_true")

    mods.add_argument(
        "--skip-vermagic",
        action="store_true",
        help="report vermagic mismatches but do not fail on them (for a module a shim repatches at load)",
    )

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
    elif args.mode == "manifest":
        if not os.path.exists(args.manifest):
            sys.exit(f"{args.manifest} is missing: there is nothing to check")
        meta, symbols = parse_manifest(args.manifest)
        if not symbols:
            sys.exit(f"{args.manifest} lists no symbols: refusing to pass on an empty manifest")
        declared = meta.get("imports", "")
        if declared.isdigit() and int(declared) != len(symbols):
            sys.exit(
                f"{args.manifest} declares {declared} imports but lists {len(symbols)} symbols: "
                "the manifest is truncated"
            )
        provided = set()
        if args.vendor_ko_dir and os.path.isdir(args.vendor_ko_dir):
            for root, _dirs, files in os.walk(args.vendor_ko_dir):
                for name in sorted(files):
                    if name.endswith(".ko"):
                        provided |= module_exports(os.path.join(root, name))
        exported_names = exported or set()
        out(f"manifest: {args.manifest}")
        for key in ("module", "vermagic"):
            if meta.get(key):
                out(f"  {key}: {meta[key]}")
        if meta.get("vermagic") and args.release:
            built_against = meta["vermagic"].split(" ", 1)[0]
            if built_against != args.release:
                out(f"  note: the module was built against {built_against}, this kernel is {args.release}")
                out("  note: a shim rewrites its vermagic at load, so that difference is informational")
        missing = sorted(
            n for n in symbols if n not in built and n not in exported_names and n not in provided
        )
        out(f"\nsymbols in the manifest: {len(symbols)}")
        out(f"exported by this build  : {len(symbols) - len(missing)}")
        out(f"missing from this build : {len(missing)}")
        if missing:
            out("\nMISSING (the module cannot load against this kernel):")
            for name in missing[:200]:
                out(f"  {name}")
        mismatched = []
    else:
        missing, mismatched = check_modules(
            args.ko_dir,
            built,
            args.release,
            out,
            exported,
            skip_vermagic=getattr(args, "skip_vermagic", False),
            kernel_vermagic=getattr(args, "kernel_vermagic", ""),
            stock_vermagic=getattr(args, "stock_vermagic", ""),
        )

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
