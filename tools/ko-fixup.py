#!/usr/bin/env python3
"""Check a kernel module against the phone's stock kernel, and fix its symbol crcs.

    ko-fixup.py --exports stock-exports.txt [--vermagic "..."] [--patch] module.ko ...

Checks, for each module:

  * its vermagic, which must be the exact string the stock kernel carries;
  * every symbol it imports, which the stock kernel must export;
  * every entry in its __versions section, and every entry in its extended version
    tables, whose crc the loader compares with the kernel's own before it will load
    the module.

`--patch` rewrites each crc to the value the stock kernel has for that symbol, which
is what modpost would have written had the module been built against the stock kernel
itself. That is needed because a module built in another tree can carry a different
crc for the same symbol even when the source and the config are the same, and the
loader refuses the module on the difference alone.

Both tables matter. CONFIG_GENDWARFKSYMS makes the crcs a hash of each build's own
DWARF, and CONFIG_EXTENDED_MODVERSIONS makes the loader read __version_ext_crcs and
ignore __versions whenever the module carries it. Patching __versions alone reports
success and changes nothing the kernel reads; the symptom is

    vgem: disagrees about version of symbol module_layout

followed by "Exec format error", because check_modstruct_version() turns that into
-ENOEXEC before any other symbol is looked at.

Exit status is non-zero if anything cannot be satisfied.
"""

import argparse
import struct
import sys

SHT_SYMTAB, SHT_DYNSYM = 2, 11
STB_LOCAL = 0


class Elf:
    def __init__(self, path):
        self.path = path
        self.data = bytearray(open(path, "rb").read())
        d = self.data
        if d[:4] != b"\x7fELF":
            raise SystemExit(f"{path} is not an ELF file")
        if d[4] != 2 or d[5] != 1:
            raise SystemExit(f"{path} is not a 64-bit little-endian ELF file")
        shoff, = struct.unpack_from("<Q", d, 0x28)
        shentsize, shnum, shstrndx = struct.unpack_from("<HHH", d, 0x3A)
        self.sections = []
        for i in range(shnum):
            base = shoff + i * shentsize
            name, stype, flags, addr, off, size, link, info, align, entsize = \
                struct.unpack_from("<IIQQQQIIQQ", d, base)
            self.sections.append(dict(name_off=name, type=stype, addr=addr, offset=off,
                                      size=size, link=link, entsize=entsize))
        strtab = self.sections[shstrndx]
        names = d[strtab["offset"]:strtab["offset"] + strtab["size"]]
        for s in self.sections:
            end = names.find(b"\0", s["name_off"])
            s["name"] = names[s["name_off"]:end].decode("ascii", "replace")

    def section(self, name):
        for s in self.sections:
            if s["name"] == name:
                return s
        return None

    def cstr(self, offset):
        end = self.data.find(b"\0", offset)
        return self.data[offset:end].decode("ascii", "replace")

    def modinfo(self):
        s = self.section(".modinfo")
        if not s:
            return {}
        out = {}
        for item in bytes(self.data[s["offset"]:s["offset"] + s["size"]]).split(b"\0"):
            if b"=" in item:
                k, v = item.split(b"=", 1)
                out[k.decode()] = v.decode("ascii", "replace")
        return out

    def imports(self):
        """Symbols the module needs from the kernel: undefined and not local."""
        names = set()
        for s in self.sections:
            if s["type"] not in (SHT_SYMTAB, SHT_DYNSYM):
                continue
            strtab = self.sections[s["link"]]
            for i in range(s["size"] // 24):
                base = s["offset"] + i * 24
                st_name, st_info, _other, st_shndx = struct.unpack_from("<IBBH", self.data, base)
                if st_shndx != 0 or st_name == 0:
                    continue
                if (st_info >> 4) == STB_LOCAL:
                    continue
                names.add(self.cstr(strtab["offset"] + st_name))
        return names

    def versions(self):
        """[(index, crc, name, crc_file_offset)] from __versions, entry size detected."""
        s = self.section("__versions")
        if not s or s["size"] == 0:
            return []
        for entry in (72, 68, 64, 32):
            if s["size"] % entry:
                continue
            ok = True
            out = []
            for i in range(s["size"] // entry):
                base = s["offset"] + i * entry
                crc, = struct.unpack_from("<Q", self.data, base)
                raw = bytes(self.data[base + 8:base + entry])
                name = raw.split(b"\0", 1)[0]
                if not name or not all(32 <= c < 127 for c in name):
                    ok = False
                    break
                out.append((i, crc, name.decode(), base))
            if ok:
                return out
        raise SystemExit(f"{self.path}: cannot work out the __versions entry size")

    def versions_ext(self):
        """[(index, crc, name, crc_file_offset)] from the extended tables.

        With CONFIG_EXTENDED_MODVERSIONS the loader reads __version_ext_crcs and
        __version_ext_names and never looks at __versions, so a module whose
        __versions is correct can still be refused on module_layout. Both tables
        have to carry the phone's crcs.
        """
        crcs = self.section("__version_ext_crcs")
        names = self.section("__version_ext_names")
        if not crcs or not names or crcs["size"] == 0:
            return []
        count = crcs["size"] // 4
        blob = bytes(self.data[names["offset"]:names["offset"] + names["size"]])
        out = []
        pos = 0
        for i in range(count):
            end = blob.find(b"\0", pos)
            if end < 0:
                raise SystemExit(f"{self.path}: __version_ext_names runs out at entry {i}")
            name = blob[pos:end].decode("ascii", "replace")
            if not name:
                raise SystemExit(f"{self.path}: empty name in __version_ext_names at entry {i}")
            out.append((i, struct.unpack_from("<I", self.data, crcs["offset"] + 4 * i)[0],
                        name, crcs["offset"] + 4 * i))
            pos = end + 1
        return out

    def write_crc(self, offset, crc):
        struct.pack_into("<Q", self.data, offset, crc)

    def write_crc32(self, offset, crc):
        struct.pack_into("<I", self.data, offset, crc)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exports", required=True)
    ap.add_argument("--vermagic")
    ap.add_argument("--patch", action="store_true")
    ap.add_argument("modules", nargs="+")
    args = ap.parse_args()

    exports = {}
    for line in open(args.exports, encoding="utf-8"):
        name, _addr, crc = line.rstrip("\n").split("\t")
        exports[name] = int(crc, 16)

    failures = 0
    for path in args.modules:
        elf = Elf(path)
        info = elf.modinfo()
        vermagic = info.get("vermagic", "")
        print(f"== {path}")
        print(f"   vermagic: {vermagic or 'MISSING'}")
        if args.vermagic:
            if vermagic == args.vermagic:
                print("   vermagic matches the stock kernel exactly")
            else:
                print(f"   FAIL vermagic is not the stock one: wanted {args.vermagic}")
                failures += 1

        imports = sorted(elf.imports())
        unknown = [n for n in imports if n not in exports]
        print(f"   imports: {len(imports)}, exported by the stock kernel: "
              f"{len(imports) - len(unknown)}")
        if unknown:
            print("   FAIL these symbols are not exported by the stock kernel: "
                  + ", ".join(unknown))
            failures += 1

        versions = elf.versions()
        if not versions:
            print("   __versions: empty or absent, so the loader checks no crcs")
        tables = [("__versions", versions, elf.write_crc)]
        ext = elf.versions_ext()
        if ext:
            tables.append(("__version_ext_crcs", ext, elf.write_crc32))
        for label, entries, write in tables:
            differing = [(i, crc, name, off) for i, crc, name, off in entries
                         if exports.get(name) is not None and exports[name] != crc]
            missing = [name for _i, _c, name, _o in entries if name not in exports]
            print(f"   {label}: {len(entries)} entries, "
                  f"{len(differing)} crc differ from the stock kernel, "
                  f"{len(missing)} not exported by it")
            if missing:
                print("   FAIL the stock kernel has no version for: " + ", ".join(sorted(missing)))
                failures += 1
            if differing:
                print("   differing: " + ", ".join(sorted(n for _i, _c, n, _o in differing)[:8])
                      + (" ..." if len(differing) > 8 else ""))
                if args.patch:
                    for _i, _crc, name, off in differing:
                        write(off, exports[name])
                    open(path, "wb").write(elf.data)
                    again = Elf(path)
                    now = again.versions_ext() if label == "__version_ext_crcs" else again.versions()
                    left = [n for _i, c, n, _o in now
                            if exports.get(n) is not None and exports[n] != c]
                    print(f"   patched {len(differing)} crcs in {label} to the stock kernel's values; "
                          f"{len(left)} still differ")
                    if left:
                        failures += 1
                else:
                    print("   (rerun with --patch to write the stock crcs in)")
                    failures += 1

    if failures:
        print(f"\n{failures} check(s) failed")
        return 1
    print("\nall checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
