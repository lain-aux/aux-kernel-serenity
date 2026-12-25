#!/usr/bin/env python3
"""Pull one logical partition out of an Android super image.

The firmware package for this phone ships boot.img and vendor_boot.img on their
own, but the vendor modules live in vendor_dlkm, which is inside super.img as a
logical partition. This reads the LP metadata (AOSP
system/core/fs_mgr/liblp/include/liblp/metadata_format.h), copies the partition's
extents out, and refuses to hand back a file that is not an ext4 or f2fs image,
so a misread fails loudly instead of looking plausible.

  lpunpack.py --image super.img --list
  lpunpack.py --image super.img --partition vendor_dlkm --out vendor_dlkm.img

Sparse images are not handled here; run simg2img first.
"""

import argparse
import hashlib
import struct
import sys

RESERVED = 4096
GEOMETRY_MAGIC = 0x616C4467
HEADER_MAGIC = 0x414C5030
SECTOR = 512
TARGET_LINEAR = 0
TARGET_ZERO = 1


def die(message):
    sys.exit(f"lpunpack: {message}")


def read_geometry(fh):
    fh.seek(RESERVED)
    blob = fh.read(52)
    if len(blob) != 52:
        die("image is too small to hold LP geometry")
    magic, struct_size, checksum, max_size, slot_count, block_size = struct.unpack(
        "<II32sIII", blob
    )
    if magic != GEOMETRY_MAGIC:
        die(f"no LP geometry at offset {RESERVED} (magic 0x{magic:08x}); not a super image")
    check = hashlib.sha256(blob[:8] + b"\0" * 32 + blob[40:]).digest()
    if check != checksum:
        die("geometry checksum does not match")
    return max_size, slot_count, block_size


def read_header(fh, offset):
    fh.seek(offset)
    head = fh.read(256)
    if len(head) != 256:
        return None
    magic, major, minor, header_size = struct.unpack_from("<IHHI", head, 0)
    if magic != HEADER_MAGIC:
        return None
    if header_size < 128 or header_size > 4096:
        return None
    header_checksum = head[12:44]
    tables_size = struct.unpack_from("<I", head, 44)[0]
    tables_checksum = head[48:80]
    descs = [struct.unpack_from("<III", head, 80 + 12 * i) for i in range(4)]

    body = bytearray(head[:header_size])
    body[12:44] = b"\0" * 32
    if hashlib.sha256(bytes(body)).digest() != header_checksum:
        return None

    fh.seek(offset + header_size)
    tables = fh.read(tables_size)
    if len(tables) != tables_size:
        return None
    if hashlib.sha256(tables).digest() != tables_checksum:
        return None

    return {
        "major": major,
        "minor": minor,
        "header_size": header_size,
        "tables": tables,
        "partitions": descs[0],
        "extents": descs[1],
        "groups": descs[2],
        "block_devices": descs[3],
    }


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
    for slot in range(max(slot_count, 1)):
        candidate = read_header(fh, RESERVED + RESERVED + slot * max_size)
        if candidate:
            header = candidate
            break
    if header is None:
        die("no valid LP metadata slot found")
    partitions = table(header, header["partitions"], 52, parse_partition)
    extents = table(header, header["extents"], 24, parse_extent)
    return header, partitions, extents, block_size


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
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--partition")
    ap.add_argument("--out")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()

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

    kind = looks_like_filesystem(out)
    if kind is None:
        die(f"{out} is not ext4 or f2fs; the metadata read was wrong")
    print(f"{out}: {kind} image")
    return 0


if __name__ == "__main__":
    sys.exit(main())
