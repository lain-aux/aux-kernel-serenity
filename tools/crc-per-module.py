#!/usr/bin/env python3
"""Compare the crcs the phone's vendor modules carry against the ones this build computed.

    crc-per-module.py <Module.symvers> <modules-dir> [<report-path>]

The loader compares, for every symbol a module imports, the crc the module was
built with against the kernel's own __crc_<sym>. Rewriting the built Image's
kcrctab to the stock values (tools/crc-from-stock.py) makes that comparison pass
by construction, which is why the kABI gate exists: the rewrite is only honest
while the layouts are.

But the layout gate is a proxy. It refuses when any shared struct differs, and
most structs no vendor module touches. This asks the loader's own question, one
symbol at a time: for each symbol a vendor module imports, is the crc this build
computed equal to the one the module carries? Equal means the type graph behind
that symbol is the same in both kernels, so the module would pass without any
rewrite. Different means the type changed and the rewrite would be hiding it.

Reads the module's crcs straight out of its ELF sections, both layouts: the
classic __versions (unsigned long crc; char name[56]) and the extended one the
phone's modules actually use, __version_ext_crcs plus __version_ext_names.

This measures; it does not gate. Exit status is 0 even when symbols differ, so a
run still produces its artifact and its numbers.
"""
import os
import struct
import sys

MODULE_NAME_LEN = 56
VERSIONS_RECORD = 8 + MODULE_NAME_LEN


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
            # a vmlinux export wins over a module exporting the same name
            if name not in symvers or module == "vmlinux":
                symvers[name] = value & 0xFFFFFFFF
    return symvers


def elf_sections(path):
    """Every section of a 64-bit little-endian ELF: name -> (type, addr, offset, size)."""
    with open(path, "rb") as fh:
        data = fh.read()
    if data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
        return data, {}
    shoff, = struct.unpack_from("<Q", data, 0x28)
    shentsize, shnum, shstrndx = struct.unpack_from("<HHH", data, 0x3A)
    if not shoff or not shnum or shstrndx >= shnum:
        return data, {}
    raw = []
    for index in range(shnum):
        at = shoff + index * shentsize
        name, kind, _flags, addr, offset, size = struct.unpack_from("<IIQQQQ", data, at)
        raw.append((name, kind, addr, offset, size))
    strtab = raw[shstrndx][3]
    sections = {}
    for name_off, kind, addr, offset, size in raw:
        end = data.find(b"\0", strtab + name_off)
        sections[data[strtab + name_off:end].decode("utf-8", "replace")] = (kind, addr, offset, size)
    return data, sections


def module_crcs(path):
    """(name, absolute crc, relative crc) for every crc the module carries."""
    data, sections = elf_sections(path)
    out = []

    if "__versions" in sections:
        kind, addr, offset, size = sections["__versions"]
        if kind != 8:  # not SHT_NOBITS
            for at in range(0, size - VERSIONS_RECORD + 1, VERSIONS_RECORD):
                raw_crc, raw_name = struct.unpack_from("<Q56s", data, offset + at)
                name = raw_name.split(b"\0", 1)[0].decode("utf-8", "replace").strip()
                if not name:
                    continue
                absolute = raw_crc & 0xFFFFFFFF
                # CONFIG_MODULE_REL_CRCS stores the crc as an offset from the field
                signed, = struct.unpack("<q", struct.pack("<Q", raw_crc))
                relative = (addr + at + signed) & 0xFFFFFFFF
                out.append((name, absolute, relative))

    if "__version_ext_crcs" in sections and "__version_ext_names" in sections:
        _k1, _a1, crcs_off, crcs_size = sections["__version_ext_crcs"]
        _k2, _a2, names_off, names_size = sections["__version_ext_names"]
        names = data[names_off:names_off + names_size].split(b"\0")
        for index in range(min(crcs_size // 4, len(names))):
            name = names[index].decode("utf-8", "replace").strip()
            if not name:
                continue
            crc, = struct.unpack_from("<I", data, crcs_off + index * 4)
            out.append((name, crc, crc))
    return out


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    symvers_path, ko_dir = sys.argv[1], sys.argv[2]
    report_path = sys.argv[3] if len(sys.argv) > 3 else None
    built = parse_symvers(symvers_path)

    kos = []
    for root, _dirs, files in os.walk(ko_dir):
        for name in sorted(files):
            if name.endswith(".ko"):
                kos.append(os.path.join(root, name))

    lines = []

    def out(text=""):
        lines.append(text)

    out("crcs this build computed: %d exported symbols" % len(built))
    out("vendor modules under %s: %d" % (ko_dir, len(kos)))
    if not kos:
        out("no .ko files: nothing to compare")
        emit(lines, report_path)
        return

    identical = {}
    different = {}
    no_crc = []
    with_crcs = 0
    for ko in kos:
        name = os.path.basename(ko)
        # A module built with extended modversions carries both layouts, so the same
        # symbol arrives twice; count it once.
        entries = []
        seen = set()
        for entry in module_crcs(ko):
            if entry[0] in seen:
                continue
            seen.add(entry[0])
            entries.append(entry)
        if not entries:
            no_crc.append(name)
            continue
        with_crcs += 1
        same = diff = absent = 0
        for symbol, absolute, relative in entries:
            if symbol not in built:
                absent += 1
                continue
            ours = built[symbol]
            if ours in (absolute, relative):
                same += 1
                identical.setdefault(symbol, []).append(name)
            else:
                diff += 1
                different.setdefault(symbol, []).append((name, absolute, relative, ours))
        out("  %-42s %4d crcs: %4d identical, %4d different, %3d not exported here"
            % (name, len(entries), same, diff, absent))

    out("")
    out("modules carrying crcs: %d of %d" % (with_crcs, len(kos)))
    if no_crc:
        out("modules with no crc table at all: %d (%s%s)"
            % (len(no_crc), ", ".join(no_crc[:6]), ", ..." if len(no_crc) > 6 else ""))
    total = len(identical) + len(different)
    out("")
    out("distinct symbols imported by a module and exported by this build: %d" % total)
    out("  identical crc, so the same type graph and no rewrite needed: %d" % len(identical))
    out("  different crc, so the type changed and the rewrite would hide it: %d" % len(different))
    if different:
        out("")
        out("SYMBOLS WHOSE TYPE CHANGED (modules importing them, worst first):")
        ranked = sorted(different.items(), key=lambda kv: -len(kv[1]))
        for symbol, uses in ranked[:200]:
            first = uses[0]
            out("  %-46s %3d module(s)  module %08x  this build %08x"
                % (symbol, len(uses), first[1] & 0xFFFFFFFF, first[3] & 0xFFFFFFFF))
        if len(ranked) > 200:
            out("  ... and %d more" % (len(ranked) - 200))
        out("")
        out("modules affected: %d of %d"
            % (len({u[0] for uses in different.values() for u in uses}), with_crcs))
    emit(lines, report_path)


def emit(lines, report_path):
    text = "\n".join(lines)
    print(text)
    if report_path:
        with open(report_path, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")


if __name__ == "__main__":
    main()
