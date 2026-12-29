#!/usr/bin/env python3
"""Fail unless task_struct's kABI reserved slots 2, 3 and 4 are still free.

Patch 001 spends ANDROID_KABI_RESERVE(2), (3) and (4) on the SYSVIPC fields. If a
later sublevel spends one of those slots on a real field, the way 6.18.39 spent
slot 1 on user_dumpable, the patch would overlap it, and task_struct's size would
still match the stock kernel, so the ABI gate would print a reviewed exception and
say nothing. This runs before the patch is applied and fails the build instead.

    check-reserved-slots.py <path to include/linux/sched.h>
"""
import re
import sys

SLOTS = (2, 3, 4)


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "include/linux/sched.h"
    src = open(path, encoding="utf-8").read()

    start = src.find("struct task_struct {")
    if start < 0:
        sys.exit("no struct task_struct in " + path)
    end = src.find("\n};", start)
    if end < 0:
        sys.exit("struct task_struct is not closed in " + path)
    body = src[start:end]

    problems = []
    for slot in SLOTS:
        bare = re.findall(r"^[ \t]*ANDROID_KABI_RESERVE\(%d\);[ \t]*$" % slot, body, re.M)
        if len(bare) != 1:
            problems.append(
                "slot %d is not a bare ANDROID_KABI_RESERVE(%d) in task_struct (%d found): "
                "something else has taken it" % (slot, slot, len(bare)))
        if re.search(r"\b__kabi_reserved%d\b" % slot, body):
            problems.append("__kabi_reserved%d already appears in task_struct" % slot)

    if problems:
        for line in problems:
            print("FAIL " + line)
        sys.exit(1)
    print("task_struct reserved slots 2, 3 and 4 are free, patch 001 can spend them")


if __name__ == "__main__":
    main()
