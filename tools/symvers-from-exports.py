#!/usr/bin/env python3
"""Write a Module.symvers from the stock kernel's exported symbols.

modpost reads Module.symvers to learn the crc of every symbol a module imports, and
writes those crcs into the module's __versions section. A tree that has never been
built has no Module.symvers, and building one means compiling the whole kernel. The
modules only need the crcs of the kernel they will load on, which is the stock one,
so this feeds modpost the stock kernel's own table instead.

    symvers-from-exports.py stock-exports.txt > Module.symvers
"""
import sys

if len(sys.argv) != 2:
    sys.exit(__doc__)

count = 0
with open(sys.argv[1], encoding="utf-8") as fh:
    for line in fh:
        name, _address, crc = line.rstrip("\n").split("\t")
        # crc, symbol, module, export type, namespace
        print(f"0x{crc}\t{name}\tvmlinux\tEXPORT_SYMBOL\t")
        count += 1
if count == 0:
    sys.exit("no symbols in " + sys.argv[1])
print(f"wrote {count} symbols", file=sys.stderr)
