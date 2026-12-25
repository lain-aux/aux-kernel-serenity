#!/usr/bin/env python3
"""Pull one logical partition out of an Android super image.

The firmware package for this phone ships boot.img and vendor_boot.img on their
own, but the vendor modules live in vendor_dlkm, which is inside super.img as a
logical partition. This reads the LP metadata (AOSP
system/core/fs_mgr/liblp/include/liblp/metadata_format.h), copies the partition's
extents out, and refuses to hand back a file that is not an ext4 or f2fs image,
so a misread fails loudly instead of looking plausible.

  lpunpack.py --image super.img --list [--debug]
  lpunpack.py --image super.img --partition vendor_dlkm --out vendor_dlkm.img

Both the primary and the backup metadata copies are tried, and --debug says why
each one was rejected. Sparse images are not handled here; run simg2img first.
"""

import argparse
import hashlib
import os
import shutil
import struct
import subprocess
import sys

RESERVED = 4096
GEOMETRY_SIZE = 4096
# The geometry is written twice, at 4096 and again at 8192, so metadata starts at
# 4096 + 2 * 4096. Reading it as 4096 + 4096 reads the second geometry copy as if
# it were a metadata header, which is exactly how this went wrong once.
METADATA_START = RESERVED + 2 * GEOMETRY_SIZE
GEOMETRY_MAGIC = 0x616C4467
HEADER_MAGIC = 0x414C5030
SECTOR = 512
TARGET_LINEAR = 0
TARGET_ZERO = 1

DEBUG = False


def die(message):
    sys.exit(f"lpunpack: {message}")


def debug(message):
    if DEBUG:
        print(f"lpunpack: {message}")


def read_geometry(fh):
    fh.seek(RESERVED)
    blob = fh.read(52)
    if len(blob) != 52:
        die("image is too small to hold LP geometry")
    magic, struct_size, checksum, max_size, slot_count, block_size = struct.unpack(
        "<II32sIII", blob
    )
    debug(
        f"geometry at {RESERVED}: magic 0x{magic:08x} struct_size {struct_size} "
        f"max_size {max_size} slots {slot_count} block {block_size}"
    )
    if magic != GEOMETRY_MAGIC:
        die(f"no LP geometry at offset {RESERVED} (magic 0x{magic:08x}); not a super image")
    check = hashlib.sha256(blob[:8] + b"\0" * 32 + blob[40:]).digest()
    if check != checksum:
        die("geometry checksum does not match")
    return max_size, slot_count, block_size


def read_header(fh, offset):
    """Return (header, None) or (None, reason)."""
    fh.seek(offset)
    head = fh.read(256)
    if len(head) != 256:
        return None, "short read"
    magic, major, minor, header_size = struct.unpack_from("<IHHI", head, 0)
    if magic != HEADER_MAGIC:
        return None, f"magic 0x{magic:08x}"
    if header_size < 128 or header_size > 4096:
        return None, f"header_size {header_size}"
    header_checksum = head[12:44]
    tables_size = struct.unpack_from("<I", head, 44)[0]
    tables_checksum = head[48:80]
    descs = [struct.unpack_from("<III", head, 80 + 12 * i) for i in range(4)]

    body = bytearray(head[:header_size])
    body[12:44] = b"\0" * 32
    if hashlib.sha256(bytes(body)).digest() != header_checksum:
        return None, "header checksum"

    fh.seek(offset + header_size)
    tables = fh.read(tables_size)
    if len(tables) != tables_size:
        return None, "short tables"
    if hashlib.sha256(tables).digest() != tables_checksum:
        return None, "tables checksum"

    return {
        "major": major,
        "minor": minor,
        "header_size": header_size,
        "tables": tables,
        "partitions": descs[0],
        "extents": descs[1],
        "groups": descs[2],
        "block_devices": descs[3],
    }, None


def table(header, descriptor, entry_size, unpack):
    offset, num_entries, size = descriptor
    if size != entry_size:
        die(f"unexpected entry size {size}, expected {entry_size}")
    entries = []
    for i in range(num_entries):
        start = offset + i * entry_size
        entries.append(unpack(header["tables"][start:start + entry_size]))
    return entries


def parse_partition(blob):
    name = blob[:36].split(b"\0", 1)[0].decode("ascii", "replace")
    attributes, first_extent, num_extents, group = struct.unpack_from("<IIII", blob, 36)
    return name, first_extent, num_extents, attributes


def parse_extent(blob):
    num_sectors, target_type, target_data, target_source = struct.unpack("<QIQI", blob)
    return num_sectors, target_type, target_data, target_source


def load(fh):
    max_size, slot_count, block_size = read_geometry(fh)
    header = None
    # liblp keeps one copy per slot and then a backup of each: slots 0..n-1 are the
    # primaries, n..2n-1 the backups, all the same size.
    for slot in range(max(slot_count, 1) * 2):
        offset = METADATA_START + slot * max_size
        candidate, reason = read_header(fh, offset)
        if candidate:
            debug(f"metadata slot {slot} at {offset}: ok (v{candidate['major']}.{candidate['minor']})")
            header = candidate
            break
        debug(f"metadata slot {slot} at {offset}: {reason}")
    if header is None:
        die("no valid LP metadata slot found")
    partitions = table(header, header["partitions"], 52, parse_partition)
    extents = table(header, header["extents"], 24, parse_extent)
    return header, partitions, extents, block_size


SPARSE_MAGIC = 0xED26FF3A


def is_sparse(path):
    """Android sparse images are what the build system writes; the filesystem
    signature is not at offset 1024 until they are converted back."""
    with open(path, "rb") as fh:
        head = fh.read(4)
    return len(head) == 4 and struct.unpack("<I", head)[0] == SPARSE_MAGIC


def unsparse(path):
    if shutil.which("simg2img") is None:
        die(f"{path} is an Android sparse image and simg2img is not installed")
    raw = path + ".raw"
    if subprocess.run(["simg2img", path, raw]).returncode != 0:
        die(f"simg2img failed on {path}")
    os.replace(raw, path)


def looks_like_filesystem(path):
    with open(path, "rb") as fh:
        fh.seek(1024)
        head = fh.read(64)
    if len(head) < 64:
        return None
    if struct.unpack_from("<H", head, 56)[0] == 0xEF53:
        return "ext4"
    if struct.unpack_from("<I", head, 0)[0] == 0xF2F52010:
        return "f2fs"
    return None


def main():
    global DEBUG
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--partition")
    ap.add_argument("--out")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--debug", action="store_true")
    args = ap.parse_args()
    DEBUG = args.debug

    with open(args.image, "rb") as fh:
        header, partitions, extents, block_size = load(fh)
        print(f"LP metadata v{header['major']}.{header['minor']}, {len(partitions)} partitions, block size {block_size}")

        if args.list or not args.partition:
            for name, first, count, attributes in partitions:
                sectors = sum(extents[i][0] for i in range(first, first + count))
                print(f"  {name:24s} {sectors * SECTOR / 1048576:9.1f} MiB  attributes 0x{attributes:x}")
            return 0

        wanted = [args.partition, f"{args.partition}_a", f"{args.partition}_b"]
        match = next((p for p in partitions if p[0] in wanted), None)
        if match is None:
            die(f"no partition named {args.partition} (try --list)")
        name, first, count, _attributes = match
        total = sum(extents[i][0] for i in range(first, first + count))
        print(f"extracting {name}: {count} extents, {total * SECTOR} bytes")

        out = args.out or f"{name}.img"
        with open(out, "wb") as dest:
            for i in range(first, first + count):
                num_sectors, target_type, target_data, target_source = extents[i]
                length = num_sectors * SECTOR
                if DEBUG:
                    print(f"  extent {i}: {num_sectors} sectors, type {target_type}, "
                          f"data {target_data}, source {target_source}")
                if target_type == TARGET_LINEAR:
                    fh.seek(target_data * SECTOR)
                    remaining = length
                    while remaining:
                        chunk = fh.read(min(remaining, 8 << 20))
                        if not chunk:
                            die("image ended inside an extent")
                        dest.write(chunk)
                        remaining -= len(chunk)
                elif target_type == TARGET_ZERO:
                    remaining = length
                    while remaining:
                        chunk = min(remaining, 8 << 20)
                        dest.write(b"\0" * chunk)
                        remaining -= chunk
                else:
                    die(f"unsupported extent target type {target_type}")

    if DEBUG:
        size = os.path.getsize(out)
        with open(out, "rb") as fh:
            head = fh.read(64)
        print(f"  wrote {size} bytes, first 64: {head.hex()}")
    if is_sparse(out):
        print(f"{out}: Android sparse image, converting with simg2img")
        unsparse(out)
    kind = looks_like_filesystem(out)
    if kind is None:
        die(f"{out} is neither ext4 nor f2fs after conversion; the metadata read was wrong")
    print(f"{out}: {kind} image")
    return 0


if __name__ == "__main__":
    sys.exit(main())
