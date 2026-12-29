#!/usr/bin/env python3
"""Write a built kernel Image into the phone's stock boot image, changing nothing else.

The stock boot image on this phone is header v4: a 1584-byte header, the kernel at
page offset 0x1000, ramdisk_size 0, and after the kernel two vbmeta structs signed
with the OEM key plus the AVB footer that points at a third. magiskboot repacks by
rebuilding that tail: it drops both structs and leaves the footer pointing at a
region it zeroed. Splicing keeps every byte of the wrapper exactly as the phone
ships it, so the only difference from stock is the kernel payload and kernel_size.

A kernel bigger than the stock one is allowed as long as it ends before the offset
the AVB footer names for its own vbmeta struct. The bytes in between are zeroed,
which also clears the two structs the footer does not reference, and the footer and
its vbmeta stay exactly where they are. A kernel that would reach the footer's
vbmeta is refused: that would mean moving the wrapper's signature, which this does
not do.

    splice-kernel.py <stock-boot.img> <Image> <out-boot.img>
"""
import struct
import sys

PAGE = 4096
FOOTER_BYTES = 64
# footer: magic[4] version_major[4] version_minor[4] original_image_size[8]
#         vbmeta_offset[8] vbmeta_size[8] reserved[28]
FOOTER_VBMETA_OFFSET = 20


def footer_vbmeta_offset(stock):
    footer = stock[-FOOTER_BYTES:]
    if footer[:4] != b"AVBf":
        sys.exit("no AVB footer in the last %d bytes; refusing to guess where its vbmeta is"
                 % FOOTER_BYTES)
    return struct.unpack_from(">Q", footer, FOOTER_VBMETA_OFFSET)[0]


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

    vbmeta = footer_vbmeta_offset(stock)
    if not PAGE <= vbmeta <= len(stock):
        sys.exit("the footer names a vbmeta offset outside the image: 0x%x" % vbmeta)
    if PAGE + len(kernel) > vbmeta:
        sys.exit("kernel is %d bytes and would end at 0x%x, at or past the footer's vbmeta at 0x%x"
                 % (len(kernel), PAGE + len(kernel), vbmeta))

    out = bytearray(stock)
    out[PAGE:PAGE + len(kernel)] = kernel
    # Shrinking clears the rest of the stock kernel region. Growing clears everything
    # up to the footer's vbmeta, which is the only way the payload can get the room.
    zero_to = vbmeta if len(kernel) > old_kernel else PAGE + old_kernel
    out[PAGE + len(kernel):zero_to] = b"\x00" * (zero_to - PAGE - len(kernel))
    struct.pack_into("<I", out, 8, len(kernel))

    # Prove the splice did what it says before writing anything out.
    changed = [i for i in range(len(out)) if out[i] != stock[i]]
    if not changed:
        sys.exit("nothing changed; the image already carries this kernel")
    if changed[0] < 8:
        sys.exit("bytes before kernel_size changed: %d" % changed[0])
    if changed[-1] >= vbmeta:
        sys.exit("bytes at or past the footer's vbmeta changed: %d..%d" % (changed[0], changed[-1]))
    if bytes(out[vbmeta:]) != bytes(stock[vbmeta:]):
        sys.exit("the tail from the footer's vbmeta onward changed")
    if len(out) != len(stock):
        sys.exit("the image size changed")

    open(out_path, "wb").write(out)
    print("kernel %d -> %d bytes, ends 0x%x, footer vbmeta at 0x%x untouched, %d bytes written"
          % (old_kernel, len(kernel), PAGE + len(kernel), vbmeta, len(out)))


if __name__ == "__main__":
    main()
