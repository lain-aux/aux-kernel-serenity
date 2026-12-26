#!/usr/bin/env python3
"""List the options a config had that another config no longer has.

    dropped-options.py [--allow CONFIG_X]... <before.config> <after.config>

Prints one option per line, empty output when nothing was lost. Used to prove that
adding module options did not quietly switch anything else off.

Two kinds of option are not a loss and are never printed:

  * the ones kconfig computes from the compiler or the environment rather than from
    the config itself (CONFIG_CC_CAN_LINK, CONFIG_UAPI_HEADER_TEST, the CC_HAS_*
    family and the version strings), which a fresh olddefconfig may or may not
    record without anything having changed;
  * anything named with --allow, for a deviation that is deliberate.
"""
import re
import sys

COMPUTED = re.compile(
    r"^CONFIG_(CC_|LD_|AS_|PAHOLE_|RUSTC_|TOOLS_|GCC_VERSION|CLANG_VERSION|"
    r"BINDGEN_|LLVM_|UAPI_HEADER_TEST)")

def load(path):
    out = {}
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line.startswith("# ") and line.endswith(" is not set"):
            out[line[2:-len(" is not set")]] = "n"
        elif "=" in line and not line.startswith("#"):
            key, value = line.split("=", 1)
            out[key] = value
    return out

args = sys.argv[1:]
allow = set()
while args and args[0] == "--allow":
    allow.add(args[1])
    args = args[2:]
if len(args) != 2:
    sys.exit(__doc__)

before, after = load(args[0]), load(args[1])
for key in sorted(before):
    if before[key] == "n" or after.get(key, "n") != "n":
        continue
    if COMPUTED.match(key) or key in allow:
        continue
    print(key)
