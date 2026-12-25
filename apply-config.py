#!/usr/bin/env python3
"""Apply the Droidspaces GKI option list to a GKI defconfig, in place.

The Droidspaces guide says to edit arch/arm64/configs/gki_defconfig directly
rather than passing a fragment to the build, because a fragment is merged after
the defconfig and the GKI build does not use one. So this edits the file.

  apply-config.py --defconfig arch/arm64/configs/gki_defconfig \
                  --fragment kernel/gki-fragment.conf [--fragment more.conf]

  apply-config.py --verify .config --fragment kernel/gki-fragment.conf

Options marked with a trailing "# optional" comment are reported but do not fail
the verify pass when the tree does not have them.
"""

import argparse
import re
import sys

OPT_RE = re.compile(r"^(CONFIG_[A-Za-z0-9_]+)=(.*)$")
NOTSET_RE = re.compile(r"^# (CONFIG_[A-Za-z0-9_]+) is not set$")


def read_fragment(paths):
    wanted = []
    for path in paths:
        with open(path, encoding="utf-8") as fh:
            for lineno, raw in enumerate(fh, 1):
                line = raw.rstrip("\n")
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                optional = "# optional" in line
                body = line.split("#", 1)[0].strip()
                m = OPT_RE.match(body)
                if not m:
                    sys.exit(f"{path}:{lineno}: not an option line: {line!r}")
                wanted.append((m.group(1), m.group(2).strip(), optional, f"{path}:{lineno}"))
    if not wanted:
        sys.exit("no options found in the fragment files")
    return wanted


def apply(defconfig, wanted):
    with open(defconfig, encoding="utf-8") as fh:
        lines = fh.read().split("\n")

    index = {}
    for i, line in enumerate(lines):
        m = OPT_RE.match(line) or NOTSET_RE.match(line)
        if m:
            index.setdefault(m.group(1), i)

    appended = []
    for name, value, _optional, _src in wanted:
        newline = f"# {name} is not set" if value == "n" else f"{name}={value}"
        if name in index:
            i = index[name]
            if lines[i] == newline:
                print(f"  {name:42s} already {value}")
            else:
                print(f"  {name:42s} {lines[i]!r} -> {newline!r}")
                lines[i] = newline
        else:
            print(f"  {name:42s} appended {value}")
            appended.append(newline)

    if appended:
        if lines and lines[-1] == "":
            lines.pop()
        lines.append("")
        lines.extend(appended)
        lines.append("")

    with open(defconfig, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    print(f"wrote {defconfig}: {len(wanted)} options, {len(appended)} appended")


def verify(config, wanted):
    values = {}
    with open(config, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            m = OPT_RE.match(line)
            if m:
                values[m.group(1)] = m.group(2).strip()
                continue
            m = NOTSET_RE.match(line)
            if m:
                values[m.group(1)] = "n"

    failures = []
    for name, value, optional, src in wanted:
        actual = values.get(name)
        if actual is None:
            if optional:
                print(f"  ABSENT   {name:42s} not in this tree (optional, {src})")
            else:
                print(f"  MISSING  {name:42s} not in this tree (required, {src})")
                failures.append(f"{name} is not in this tree")
        elif actual == value:
            print(f"  ok       {name:42s} = {actual}")
        elif optional:
            print(f"  CHANGED  {name:42s} wanted {value}, kconfig left {actual} (optional)")
        else:
            print(f"  CHANGED  {name:42s} wanted {value}, kconfig left {actual}")
            failures.append(f"{name} is {actual}, wanted {value}")

    if failures:
        print("\nFAILED: kconfig did not keep the requested options:")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("\nall requested options are in the config")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--defconfig", help="defconfig to edit in place (apply mode)")
    ap.add_argument("--verify", help="built .config to check (verify mode)")
    ap.add_argument("--fragment", action="append", required=True, help="option file, repeatable")
    args = ap.parse_args()

    wanted = read_fragment(args.fragment)

    if args.verify:
        return verify(args.verify, wanted)
    if not args.defconfig:
        ap.error("either --defconfig (apply) or --verify (check) is required")
    apply(args.defconfig, wanted)
    return 0


if __name__ == "__main__":
    sys.exit(main())
