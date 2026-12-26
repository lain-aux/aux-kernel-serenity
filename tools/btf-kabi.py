#!/usr/bin/env python3
"""Fail unless a rebuilt kernel is field-for-field ABI-compatible with the stock one.

The crc rewrite in this build advertises the stock kernel's symbol crcs, so a vendor
module loads whatever the rebuilt kernel's real layouts are. That is only safe while
the layouts really are the phone's, and a struct that keeps its size can still have
moved every member after an insertion point. This is the check that would catch it:

    btf-kabi.py <stock-kernel-Image> <rebuilt-kernel-Image>

For every struct in both, each member that exists in both has to be at the same bit
offset, the struct's size has to be unchanged, and no member may disappear. Members
may be added, and the size may change, only in the structs named in ALLOWED, which is
the reviewed kABI patch. Exit status is 1 on anything else.
"""
import importlib.util
import os
import sys

ALLOWED = {'task_struct'}  # the SYSVIPC kABI patch puts two members into its padding


def load_parser():
    here = os.path.dirname(os.path.abspath(__file__))
    spec = importlib.util.spec_from_file_location("btf_structs", os.path.join(here, "btf-structs.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.parse


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    parse = load_parser()
    stock = parse(sys.argv[1])
    built = parse(sys.argv[2])

    problems = []
    for name in sorted(set(stock) & set(built)):
        kind_a, size_a, members_a = stock[name]
        kind_b, size_b, members_b = built[name]
        if stock[name] == built[name]:
            continue
        if name not in ALLOWED:
            problems.append("%s: layout differs (size %d -> %d, members %d -> %d)"
                            % (name, size_a, size_b, len(members_a), len(members_b)))
            continue
        if size_a != size_b:
            problems.append("%s: size changed, %d -> %d" % (name, size_a, size_b))
        before = dict(members_a)
        after = dict(members_b)
        for member, offset in before.items():
            if member not in after:
                problems.append("%s: member %s disappeared" % (name, member))
            elif after[member] != offset:
                problems.append("%s: member %s moved, %d -> %d" % (name, member, offset, after[member]))
        added = [m for m in after if m not in before]
        print("%s: reviewed exception, added %s, size %d -> %d" % (name, added, size_a, size_b))

    for name in sorted(set(stock) - set(built)):
        print("note: %s is in the stock kernel and not in this build" % name)

    print("compared %d structs common to both" % len(set(stock) & set(built)))
    if problems:
        for line in problems:
            print("  FAIL " + line)
        sys.exit(1)
    print("every member of every shared struct is where the stock kernel has it")


if __name__ == "__main__":
    main()
