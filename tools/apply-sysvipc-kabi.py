#!/usr/bin/env python3
"""Keep the SYSVIPC task_struct fields from growing struct task_struct.

struct task_struct carries sysvsem and sysvshm only when CONFIG_SYSVIPC is on.
Leaving them where mainline has them grows the struct, and a module built against
the stock kernel then walks off the end of it. They go somewhere that already has
the room instead, and the mainline copy is commented out:

  padding   insert them between rt_priority and sched_entity. Correct while
            thread_info is 48 bytes: the gap before the 64-byte-aligned
            sched_entity is then 24 bytes, exactly what the two fields need. This
            is the phone's own shape, 6.18.21.

  reserved  spend ANDROID_KABI_RESERVE(2), (3) and (4), 24 contiguous bytes that
            exist in both shapes. Needed from 6.18.39, where thread_info grew to
            64 bytes and the padding is down to 8.

The mode is picked from the tree: eight reserved slots means the old shape and the
padding still exists; four means it does not. --placement overrides.

This is a tool rather than a patch file because one context diff cannot fit both
shapes: the lines after the reserved slots differ, and a hunk without trailing
context is rejected outright.

    apply-sysvipc-kabi.py <path to include/linux/sched.h> [--placement padding|reserved]
"""
import sys

PADDING = """#ifdef CONFIG_SYSVIPC
\tunion {
\t\tchar __kabi_ignored_0;
\t\tstruct sysv_sem\t\t\tsysvsem;
\t}__attribute__((packed));
\tunion {
\t\tchar __kabi_ignored_1;
\t\tstruct sysv_shm\t\t\tsysvshm;
\t}__attribute__((packed));
#endif
"""

RESERVED = """\t/*
\t * SYSVIPC needs 24 bytes of task_struct. Three of the Android kABI
\t * reserved slots are exactly that, so they are spent here: no member
\t * moves and the struct keeps the size the phone's own modules were
\t * built against.
\t */
\tunion {
\t\tstruct {
\t\t\tu64 __kabi_reserved2;
\t\t\tu64 __kabi_reserved3;
\t\t\tu64 __kabi_reserved4;
\t\t};
#ifdef CONFIG_SYSVIPC
\t\tstruct {
\t\t\tstruct sysv_sem\t\tsysvsem;
\t\t\tstruct sysv_shm\t\tsysvshm;
\t\t};
#endif
\t};
"""

SLOTS = "\tANDROID_KABI_RESERVE(2);\n\tANDROID_KABI_RESERVE(3);\n\tANDROID_KABI_RESERVE(4);\n"

ANCHOR = "\tunsigned int\t\t\trt_priority;\n\n\tstruct sched_entity\t\tse;\n"

OLD_FIELDS = """#ifdef CONFIG_SYSVIPC
\tstruct sysv_sem\t\t\tsysvsem;
\tstruct sysv_shm\t\t\tsysvshm;
#endif
"""

NEW_FIELDS = """#ifdef CONFIG_SYSVIPC
\t// struct sysv_sem\t\t\tsysvsem;
\t// struct sysv_shm\t\t\tsysvshm;
#endif
"""


def main():
    args = [a for a in sys.argv[1:]]
    placement = None
    if "--placement" in args:
        i = args.index("--placement")
        placement = args[i + 1]
        del args[i:i + 2]
    path = args[0] if args else "include/linux/sched.h"

    src = open(path, encoding="utf-8").read()
    start = src.find("struct task_struct {")
    if start < 0:
        sys.exit("no struct task_struct in " + path)
    end = src.find("\n} __randomize_layout;", start)
    if end < 0:
        end = src.find("\n};", start)
    if end < 0:
        sys.exit("struct task_struct is not closed in " + path)
    body = src[start:end]

    if "__kabi_ignored_0" in body or "__kabi_reserved2" in body:
        sys.exit("task_struct already carries the SYSVIPC fields; refusing to edit twice")
    if src.count(OLD_FIELDS) != 1:
        sys.exit("the mainline sysvsem/sysvshm block is not where it is expected")

    if placement is None:
        placement = "padding" if "ANDROID_KABI_RESERVE(5)" in body else "reserved"

    if placement == "padding":
        if body.count(ANCHOR) != 1:
            sys.exit("the rt_priority / sched_entity anchor is not there; the padding "
                     "placement cannot be used on this tree")
        body = body.replace(ANCHOR, "\tunsigned int\t\t\trt_priority;\n\n"
                            + PADDING + "\n\tstruct sched_entity\t\tse;\n")
    elif placement == "reserved":
        if body.count(SLOTS) != 1:
            sys.exit("task_struct does not have ANDROID_KABI_RESERVE(2), (3) and (4) in "
                     "a row; a sublevel may have taken one of them")
        body = body.replace(SLOTS, RESERVED)
    else:
        sys.exit("unknown placement: " + placement)

    src = src[:start] + body + src[end:]
    src = src.replace(OLD_FIELDS, NEW_FIELDS)
    open(path, "w", encoding="utf-8").write(src)

    print("SYSVIPC fields placed in task_struct %s; the mainline copy is commented out"
          % ("padding before sched_entity" if placement == "padding"
             else "kABI reserved slots 2, 3 and 4"))


if __name__ == "__main__":
    main()
