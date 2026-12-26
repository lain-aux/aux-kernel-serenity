#!/usr/bin/env python3
"""Advertise the stock kernel's symbol crcs in a rebuilt kernel Image.

The module loader compares every symbol a module imports against the kernel's own
`__crc_<sym>`. A rebuilt kernel computes different crcs for every struct-taking
symbol even with the phone's exact config, because CONFIG_GENDWARFKSYMS hashes the
build's DWARF and that is per-build: on stage 0 of this phone's ladder 6001 of 9114
shared symbols differed, `module_layout` among them. The vendor modules carry the
stock numbers, so the first one init loads is refused with

    sprd_ssmh: disagrees about version of symbol module_layout
    init: Failed to insmod '/lib/modules/sprd_ssmh.ko': Exec format error

and first-stage init treats that as fatal. This rewrites the kcrctab in the built
Image to the stock values, which is what those modules were built against.

What a crc attests is a layout, so this is only honest while the layouts match:
run tools/btf-structs.py against the stock Image afterwards and refuse to ship if
any struct differs outside the reviewed kABI patch.

    crc-from-stock.py <kernel-Image> <stock-exports.txt> <out-Image>
"""
import os
import re
import struct
import subprocess
import sys
import tempfile

MIN_MATCHED = 9000  # the stock image exports 9165; a big shortfall means the inputs are wrong


def symbols(elf):
    """__ksymtab_<name> entries and the section bounds the kcrctab is indexed by."""
    out = subprocess.run(["readelf", "-sW", elf], capture_output=True, text=True)
    if out.returncode != 0:
        sys.exit("readelf failed on %s: %s" % (elf, out.stderr.strip()))
    entry = re.compile(
        r"^\s*\d+:\s+([0-9a-f]{16})\s+\d+\s+OBJECT\s+\w+\s+\w+\s+\d+\s+__ksymtab_(.+)$")
    rows = []
    base = start = stop = crcs = None
    for line in out.stdout.splitlines():
        m = entry.match(line)
        if m:
            rows.append((int(m.group(1), 16), m.group(2)))
        for name in ("__start___ksymtab", "__stop___ksymtab", "__start___kcrctab"):
            if re.search(r"\s" + name + r"$", line):
                value = int(line.split()[1], 16)
                if name == "__start___ksymtab":
                    start = value
                elif name == "__stop___ksymtab":
                    stop = value
                else:
                    crcs = value
        if re.search(r"\s_text$", line):
            base = int(line.split()[1], 16)
    if None in (base, start, stop, crcs):
        sys.exit("could not find _text, __start/__stop___ksymtab and __start___kcrctab")
    rows.sort()
    if len(rows) != (stop - start) // 12:
        sys.exit("found %d __ksymtab_ entries but the table holds %d"
                 % (len(rows), (stop - start) // 12))
    return rows, base, start, crcs


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    image, exports, out_path = sys.argv[1], sys.argv[2], sys.argv[3]

    want = {}
    for line in open(exports, encoding="utf-8"):
        parts = line.rstrip("\n").split("\t")
        if len(parts) == 3:
            want[parts[0]] = int(parts[2], 16)

    with tempfile.TemporaryDirectory() as tmp:
        elf = os.path.join(tmp, "reconstructed.elf")
        tool = os.path.expanduser("~/.local/bin/vmlinux-to-elf")
        if not os.path.exists(tool):
            tool = "vmlinux-to-elf"
        run = subprocess.run([tool, image, elf], capture_output=True, text=True)
        if run.returncode != 0 or not os.path.exists(elf):
            sys.exit("vmlinux-to-elf failed:\n" + run.stdout[-2000:] + run.stderr[-2000:])
        rows, base, start, crcs = symbols(elf)

    data = bytearray(open(image, "rb").read())
    patched = same = unmatched = 0
    for index, (address, name) in enumerate(rows):
        if address != start + 12 * index:
            sys.exit("the __ksymtab_ entries are not 12 bytes apart at " + name)
        if name not in want:
            unmatched += 1
            continue
        offset = crcs - base + 4 * index
        current, = struct.unpack_from("<I", data, offset)
        if current == want[name]:
            same += 1
            continue
        struct.pack_into("<I", data, offset, want[name])
        patched += 1

    matched = patched + same
    if matched < MIN_MATCHED:
        sys.exit("only %d of the kernel's %d exports have a stock crc; that is too few to be "
                 "the right stock-exports.txt" % (matched, len(rows)))
    open(out_path, "wb").write(data)
    print("exports %d, matched to stock %d: rewritten %d, already equal %d, no stock value %d"
          % (len(rows), matched, patched, same, unmatched))


if __name__ == "__main__":
    main()
