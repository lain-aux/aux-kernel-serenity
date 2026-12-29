#!/usr/bin/env python3
"""Put the SYSVIPC task_struct fields in the Android kABI reserved slots.

struct task_struct carries sysvsem and sysvshm only when CONFIG_SYSVIPC is on.
Leaving them where mainline has them grows the struct, and a module built against
the stock kernel then walks off the end of it. Three of the Android kABI reserved
slots in task_struct are 24 contiguous bytes, exactly what the two fields need, and
they are there for this: spending them keeps the struct at the size the phone's
kernel has, with every other member where it was.

This edits include/linux/sched.h in place. It is a tool rather than a patch file
because the reserved-slot block has four entries at 6.18.39 and eight at 6.18.21,
and a context diff that removes three of them cannot match both shapes.

    apply-sysvipc-kabi.py <path to include/linux/sched.h>
"""
import re
import sys

UNION = """\t/*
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
    path = sys.argv[1] if len(sys.argv) > 1 else "include/linux/sched.h"
    src = open(path, encoding="utf-8").read()

    start = src.find("struct task_struct {")
    if start < 0:
        sys.exit("no struct task_struct in " + path)
    end = src.find("\n};", start)
    if end < 0:
        sys.exit("struct task_struct is not closed in " + path)
    body = src[start:end]

    if "__kabi_reserved2" in body:
        sys.exit("task_struct already carries __kabi_reserved2; refusing to edit twice")
    if body.count(SLOTS) != 1:
        sys.exit("task_struct does not have ANDROID_KABI_RESERVE(2), (3) and (4) in a row; "
                 "a sublevel may have taken one of them")
    if src.count(OLD_FIELDS) != 1:
        sys.exit("the mainline sysvsem/sysvshm block is not where it is expected")

    body = body.replace(SLOTS, UNION)
    src = src[:start] + body + src[end:]
    src = src.replace(OLD_FIELDS, NEW_FIELDS)

    open(path, "w", encoding="utf-8").write(src)
    print("task_struct: sysvsem and sysvshm moved into kABI reserved slots 2, 3 and 4")
    print("the mainline fields are commented out, so SYSVIPC does not grow the struct")


if __name__ == "__main__":
    main()
