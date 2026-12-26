#!/usr/bin/env python3
"""Rebuild the exported symbol table of a kernel image from its own kallsyms.

A stripped arm64 Image has no ELF symbol table, but the kernel carries kallsyms and,
for every exported symbol, a local `__ksymtab_<name>` entry. Those entries sit in
`__ksymtab` in the same order as the crcs in `__kcrctab`, so walking both gives the
exact set of exported symbols and the crc the module loader will compare against.

    exports-from-image.py <kernel-Image> <out.txt>

Needs `vmlinux-to-elf` (pip install vmlinux-to-elf) to turn kallsyms back into an ELF
symbol table. Output is `name<TAB>address<TAB>crc` per line, sorted by address.
"""

import os
import re
import struct
import subprocess
import sys
import tempfile


def elf_symbols(path):
    out = subprocess.run(["readelf", "-sW", path], capture_output=True, text=True)
    if out.returncode != 0:
        sys.exit(f"readelf failed on {path}: {out.stderr.strip()}")
    return out.stdout.splitlines()


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    image, out_path = sys.argv[1], sys.argv[2]

    with tempfile.TemporaryDirectory() as tmp:
        elf = os.path.join(tmp, "reconstructed.elf")
        tool = os.path.expanduser("~/.local/bin/vmlinux-to-elf")
        if not os.path.exists(tool):
            tool = "vmlinux-to-elf"
        run = subprocess.run([tool, image, elf], capture_output=True, text=True)
        if run.returncode != 0 or not os.path.exists(elf):
            sys.exit("vmlinux-to-elf failed:\n" + run.stdout[-2000:] + run.stderr[-2000:])

        rows = []
        base = start = stop = crcs = None
        entry = re.compile(
            r"^\s*\d+:\s+([0-9a-f]{16})\s+\d+\s+OBJECT\s+\w+\s+\w+\s+\d+\s+__ksymtab_(.+)$")
        for line in elf_symbols(elf):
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
    count = (stop - start) // 12
    if len(rows) != count:
        sys.exit(f"found {len(rows)} __ksymtab_ entries but the table holds {count}")

    data = open(image, "rb").read()
    lines = []
    for index, (address, name) in enumerate(rows):
        if address != start + 12 * index:
            sys.exit(f"the entries are not 12 bytes apart at {name}")
        offset = crcs - base + 4 * index
        crc = struct.unpack_from("<I", data, offset)[0]
        lines.append(f"{name}\t{address:016x}\t{crc:08x}")

    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"{out_path}: {len(lines)} exported symbols")


if __name__ == "__main__":
    main()
