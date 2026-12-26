#!/usr/bin/env python3
"""Write a built kernel Image into the phone's stock boot image, changing nothing else.

The stock boot image on this phone is header v4: a 1584-byte header, the kernel at
page offset 0x1000, ramdisk_size 0, and after the kernel two vbmeta structs signed
with the OEM key plus the AVB footer that points at a third. magiskboot repacks by
rebuilding that tail: it drops both structs and leaves the footer pointing at a
region it zeroed. Splicing keeps every byte of the wrapper exactly as the phone
ships it, so the only difference from stock is the kernel payload and kernel_size.

    splice-kernel.py <stock-boot.img> <Image> <out-boot.img>
"""
import struct
import sys

PAGE = 4096


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    stock_path, image_path, out_path = sys.argv[1:]
    stock = bytearray(open(stock_path, "rb").read())
    kernel = open(image_path, "rb").read()

    if stock[:8] != b"ANDROID!":
        sys.exit("not an Android boot image: " + stock_path)
    header_version, = struct.unpack_from("<I", stock, 40)
    header_size, = struct.unpack_from("<I", stock, 20)
    old_kernel, old_ramdisk = struct.unpack_from("<II", stock, 8)
    if header_version != 4:
        sys.exit("expected a header v4 image, this one is v%d" % header_version)
    if old_ramdisk != 0:
        sys.exit("the stock image carries a ramdisk; this is not the shape expected here")
    if old_kernel + PAGE > len(stock):
        sys.exit("the stock kernel does not fit the image it claims")

    out = bytearray(stock)
    out[PAGE:PAGE + len(kernel)] = kernel
    out[PAGE + len(kernel):PAGE + old_kernel] = b"\x00" * (old_kernel - len(kernel))
    struct.pack_into("<I", out, 8, len(kernel))

    # Prove the splice did what it says before writing anything out.
    changed = [i for i in range(min(len(out), len(stock))) if out[i] != stock[i]]
    if not changed:
        sys.exit("nothing changed; the image already carries this kernel")
    if changed[0] < 9 or changed[-1] >= PAGE + old_kernel:
        sys.exit("bytes outside the kernel region changed: %d..%d" % (changed[0], changed[-1]))
    if bytes(out[PAGE + old_kernel:]) != bytes(stock[PAGE + old_kernel:]):
        sys.exit("the tail after the stock kernel changed")

    open(out_path, "wb").write(out)
    print("kernel %d -> %d bytes, header_size %d, %d bytes written"
          % (old_kernel, len(kernel), header_size, len(out)))


if __name__ == "__main__":
    main()
