#!/usr/bin/env python3
"""Compare the crcs the phone's vendor modules carry against the ones this build computed.

    crc-per-module.py <Module.symvers> <modules-dir> [<report-path>]

The kernel's module loader compares, for every symbol a module imports, the crc
the module was built with against the kernel's own __crc_<sym>. Rewriting the
built Image's kcrctab to the stock values (tools/crc-from-stock.py) makes that
comparison pass by construction, which is why the kABI gate exists: the rewrite
is only honest while the layouts are.

But the layout gate is a proxy. It refuses when any shared struct differs, and
most structs no vendor module touches. This answers the same question the loader
will ask, one symbol at a time: for each symbol a vendor module imports, is the
crc this build computed equal to the one the module carries? Equal means the type
graph behind that symbol is the same in both kernels, so the module would pass
the check without any rewrite. Different means the type changed and the rewrite
would be hiding it.

This measures; it does not gate. Exit status is 0 even when symbols differ, so a
run still produces its artifact and its numbers.
"""
import importlib.util
import os
import sys


def load_kmi():
    here = os.path.dirname(os.path.abspath(__file__))
    spec = importlib.util.spec_from_file_location("kmicheck", os.path.join(here, "kmi-check.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    symvers, ko_dir = sys.argv[1], sys.argv[2]
    report_path = sys.argv[3] if len(sys.argv) > 3 else None
    kmi = load_kmi()
    built = kmi.parse_symvers(symvers)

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
    modules_with_crcs = 0
    for index, ko in enumerate(kos):
        name = os.path.basename(ko)
        has_versions, entries = kmi.read_versions(ko, "/tmp", index)
        if not entries:
            no_crc.append(name)
            continue
        modules_with_crcs += 1
        same = diff = absent = 0
        for symbol, absolute, relative in entries:
            if symbol not in built:
                absent += 1
                continue
            ours = built[symbol][0]
            if ours in (absolute, relative):
                same += 1
                identical.setdefault(symbol, []).append(name)
            else:
                diff += 1
                different.setdefault(symbol, []).append((name, absolute, relative, ours))
        out("  %-40s %4d crcs: %4d identical, %4d different, %3d not exported here"
            % (name, len(entries), same, diff, absent))

    out("")
    out("modules carrying crcs: %d of %d" % (modules_with_crcs, len(kos)))
    if no_crc:
        out("modules with no crc table at all: %d (%s%s)"
            % (len(no_crc), ", ".join(no_crc[:6]), ", ..." if len(no_crc) > 6 else ""))
    total = len(identical) + len(different)
    out("")
    out("distinct symbols imported and exported by both kernels: %d" % total)
    out("  identical crc (same type graph, no rewrite needed): %d" % len(identical))
    out("  different crc (the type changed, the rewrite would hide it): %d" % len(different))
    if different:
        out("")
        out("SYMBOLS WHOSE TYPE CHANGED, worst first (modules importing them):")
        ranked = sorted(different.items(), key=lambda kv: -len(kv[1]))
        for symbol, uses in ranked[:200]:
            first = uses[0]
            out("  %-44s %3d module(s)  module %08x  this build %08x"
                % (symbol, len(uses), first[1] & 0xFFFFFFFF, first[3] & 0xFFFFFFFF))
        if len(ranked) > 200:
            out("  ... and %d more" % (len(ranked) - 200))
        out("")
        out("modules affected: %d of %d"
            % (len({u[0] for uses in different.values() for u in uses}), modules_with_crcs))
    emit(lines, report_path)


def emit(lines, report_path):
    text = "\n".join(lines)
    print(text)
    if report_path:
        with open(report_path, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")


if __name__ == "__main__":
    main()
