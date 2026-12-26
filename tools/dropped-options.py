#!/usr/bin/env python3
"""List the options a config had that another config no longer has.

    dropped-options.py <before.config> <after.config>

Prints one option per line, empty output when nothing was lost. Used to prove that
adding module options did not quietly switch anything else off.
"""
import sys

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

before, after = load(sys.argv[1]), load(sys.argv[2])
for key in sorted(before):
    if before[key] != "n" and after.get(key, "n") == "n":
        print(key)
