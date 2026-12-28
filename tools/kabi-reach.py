#!/usr/bin/env python3
"""Say whether the structs that moved between two kernels are ones the modules reach.

    kabi-reach.py <stock-Image> <built-Image> <modules-dir-or-symbol-file> [<report>]

The kABI gate refuses a build when any struct shared with the phone's kernel has
moved, which is deliberately blunt: it cannot know which of those structs a vendor
module actually touches, so it refuses on all of them. This answers the narrower
question, from the same BTF: for each symbol a vendor module imports, what structs
does its prototype reach, and is any of them one that moved?

A moved struct that no imported symbol reaches cannot break a module. One that an
imported symbol takes or returns is exactly how a module ends up reading fields at
the wrong offsets once the crcs have been rewritten to let it load.

Reads both Images' BTF directly. The third argument is either a directory of .ko
files, whose imports are read from their symbol tables, or a file of symbol names,
one per line.

It reports; it does not gate.
"""
import os
import struct
import subprocess
import sys

KINDS_STRUCT = (4, 5)


def find_btf(data):
    magic = b"\x9f\xeb"
    pos = 0
    while True:
        pos = data.find(magic, pos)
        if pos < 0:
            return None
        if pos + 24 <= len(data):
            ver, _flags, hdr_len = data[pos + 2], data[pos + 3], struct.unpack_from("<I", data, pos + 4)[0]
            if ver == 1 and hdr_len == 24:
                t_off, t_len, s_off, s_len = struct.unpack_from("<IIII", data, pos + 8)
                if 0 < t_len < 64 * 1024 * 1024 and 0 < s_len < 64 * 1024 * 1024:
                    return pos, t_off, t_len, s_off, s_len
        pos += 1


def parse(path):
    with open(path, "rb") as fh:
        data = fh.read()
    found = find_btf(data)
    if not found:
        sys.exit("no BTF in %s" % path)
    pos, t_off, t_len, s_off, s_len = found
    base = pos + 24
    types = data[base + t_off: base + t_off + t_len]
    strs = data[base + s_off: base + s_off + s_len]

    def name_of(off):
        end = strs.find(b"\0", off)
        return strs[off:end].decode("utf-8", "replace")

    out = [None]
    at = 0
    while at < len(types):
        name_off, info, size = struct.unpack_from("<III", types, at)
        kind = (info >> 24) & 0x1F
        vlen = info & 0xFFFF
        at += 12
        rec = {"kind": kind, "name": name_of(name_off), "size": size, "members": [], "params": []}
        if kind in KINDS_STRUCT:
            for _ in range(vlen):
                m_name, m_type, m_off = struct.unpack_from("<III", types, at)
                at += 12
                rec["members"].append((name_of(m_name), m_type, m_off))
        elif kind == 1:
            at += 4
        elif kind == 3:
            rec["type"], rec["index_type"], rec["nelems"] = struct.unpack_from("<III", types, at)
            at += 12
        elif kind == 6:
            at += 8 * vlen
        elif kind == 13:
            for _ in range(vlen):
                p_name, p_type = struct.unpack_from("<II", types, at)
                at += 8
                rec["params"].append((name_of(p_name), p_type))
        elif kind == 14:
            at += 4
        elif kind == 15:
            at += 12 * vlen
        elif kind == 17:
            at += 4  # struct btf_decl_tag { __s32 component_idx; }
        elif kind == 19:
            at += 12 * vlen
        out.append(rec)
    return out


def layouts(types):
    """name -> (size, ((member name, bit offset), ...)) for every named struct.

    The member's type id is deliberately not part of this: it is an index into one
    image's own type table, so it differs between any two builds whether the layout
    did or not. Name and bit offset are what a module compiled against the other
    kernel depends on.
    """
    seen = {}
    for rec in types:
        if rec and rec["kind"] in KINDS_STRUCT and rec["name"]:
            seen[rec["name"]] = (rec["size"], tuple((m[0], m[2]) for m in rec["members"]))
    return seen


def moved_structs(stock, built):
    """Structs the gate would refuse, with task_struct judged the way it judges it."""
    moved = {}
    for name in sorted(set(stock) & set(built)):
        if stock[name] == built[name]:
            continue
        size_a, members_a = stock[name]
        size_b, members_b = built[name]
        if name == "task_struct":
            # the kABI patch may add members; nothing that exists may move
            before = dict(members_a)
            after = dict(members_b)
            if size_a != size_b:
                moved[name] = (size_a, size_b)
                continue
            if any(m not in after or after[m] != before[m] for m in before):
                moved[name] = (size_a, size_b)
            continue
        moved[name] = (size_a, size_b)
    return moved


def reach(types, tid, depth, seen, found):
    if tid == 0 or tid >= len(types) or depth < 0 or tid in seen:
        return
    seen.add(tid)
    rec = types[tid]
    if rec is None:
        return
    kind = rec["kind"]
    if kind in (2, 3, 8, 9, 10, 11, 12, 18):
        reach(types, rec["type"] if kind == 3 else rec["size"], depth, seen, found)
        return
    if kind in KINDS_STRUCT:
        if rec["name"]:
            found.add(rec["name"])
        for _n, m_type, _o in rec["members"]:
            reach(types, m_type, depth - 1, seen, found)
        return
    if kind == 13:
        reach(types, rec["size"], depth, seen, found)
        for _n, p_type in rec["params"]:
            reach(types, p_type, depth, seen, found)


def imported_symbols(source):
    """{symbol: set(modules)} from a directory of .ko files or a file of names."""
    if os.path.isdir(source):
        out = {}
        for root, _dirs, files in os.walk(source):
            for name in sorted(files):
                if not name.endswith(".ko"):
                    continue
                path = os.path.join(root, name)
                try:
                    text = subprocess.run(["readelf", "-sW", path], capture_output=True, text=True, check=True).stdout
                except (subprocess.CalledProcessError, FileNotFoundError):
                    continue
                for line in text.splitlines():
                    parts = line.split()
                    if "UND" not in parts:
                        continue
                    idx = parts.index("UND")
                    if idx + 1 >= len(parts):
                        continue
                    symbol = parts[idx + 1].split("@", 1)[0]
                    if symbol:
                        out.setdefault(symbol, set()).add(name)
        return out
    out = {}
    with open(source, encoding="utf-8") as fh:
        for line in fh:
            symbol = line.strip()
            if symbol:
                out.setdefault(symbol, set()).add("<given>")
    return out


def main():
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    stock_path, built_path, source = sys.argv[1], sys.argv[2], sys.argv[3]
    report_path = sys.argv[4] if len(sys.argv) > 4 else None
    depth = 2

    stock_types = parse(stock_path)
    built_types = parse(built_path)
    moved = moved_structs(layouts(stock_types), layouts(built_types))
    imports = imported_symbols(source)

    funcs = {}
    for index, rec in enumerate(built_types):
        if rec and rec["kind"] == 12 and rec["name"]:
            funcs.setdefault(rec["name"], index)

    lines = []

    def out(text=""):
        lines.append(text)

    out("structs that moved between the two kernels: %d" % len(moved))
    out("symbols the modules import: %d" % len(imports))
    hit = {}
    no_proto = 0
    for symbol in imports:
        index = funcs.get(symbol)
        if index is None:
            no_proto += 1
            continue
        found = set()
        reach(built_types, built_types[index]["size"], depth, set(), found)
        for name in found & set(moved):
            hit.setdefault(name, []).append(symbol)
    out("imported symbols with no prototype in BTF: %d" % no_proto)
    out("")
    if not hit:
        out("NOTHING THE MODULES REACH HAS MOVED: no struct that an imported symbol")
        out("reaches differs between the two kernels, to depth %d." % depth)
    else:
        out("THE MODULES REACH %d MOVED STRUCTS, to depth %d:" % (len(hit), depth))
        for name in sorted(hit, key=lambda n: -len(hit[n])):
            size_a, size_b = moved[name]
            modules = set()
            for symbol in hit[name]:
                modules |= imports.get(symbol, set())
            out("  %-32s %6d -> %6d bytes, reached by %d symbol(s) in %d module(s)"
                % (name, size_a, size_b, len(hit[name]), len(modules)))
            out("      %s" % ", ".join(sorted(hit[name])[:8]))
    text = "\n".join(lines)
    print(text)
    if report_path:
        with open(report_path, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")


if __name__ == "__main__":
    main()
