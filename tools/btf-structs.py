#!/usr/bin/env python3
"""Compare the struct layouts of two kernel images through their BTF.

    btf-structs.py <kernel-Image-a> <kernel-Image-b>

Every struct and union the kernel carries is in its .BTF section, with each member's
name and bit offset, so two kernels can be compared field for field without a vmlinux
or a debug package. This is the check behind the crc question: two builds can carry
different symbol crcs (this kernel computes them from DWARF with gendwarfksyms, which
hashes more than the type) while their layouts are identical, and layout is what a
module actually depends on.

Exit status is 1 if any struct common to both has a different size, a different
member list or different member offsets.
"""
import struct, sys

KIND = {0:'UNKN',1:'INT',2:'PTR',3:'ARRAY',4:'STRUCT',5:'UNION',6:'ENUM',7:'FWD',
        8:'TYPEDEF',9:'VOLATILE',10:'CONST',11:'RESTRICT',12:'FUNC',13:'FUNC_PROTO',
        14:'VAR',15:'DATASEC',16:'FLOAT',17:'DECL_TAG',18:'TYPE_TAG',19:'ENUM64'}

def find_btf(data):
    magic = b'\x9f\xeb'
    pos = 0
    while True:
        pos = data.find(magic, pos)
        if pos < 0:
            return None
        if pos + 24 <= len(data):
            ver, flags, hdr_len = data[pos+2], data[pos+3], struct.unpack_from('<I', data, pos+4)[0]
            if ver == 1 and hdr_len == 24:
                t_off, t_len, s_off, s_len = struct.unpack_from('<IIII', data, pos+8)
                if 0 < t_len < 64*1024*1024 and 0 < s_len < 64*1024*1024:
                    return pos, t_off, t_len, s_off, s_len
        pos += 1

def parse(path):
    data = open(path,'rb').read()
    found = find_btf(data)
    if not found:
        sys.exit(f'no BTF in {path}')
    pos, t_off, t_len, s_off, s_len = found
    base = pos + 24
    types = data[base+t_off: base+t_off+t_len]
    strs = data[base+s_off: base+s_off+s_len]
    def s(o):
        e = strs.find(b'\0', o)
        return strs[o:e].decode('utf-8','replace')
    out = {}
    i = 0
    tid = 1
    while i < len(types):
        name_off, info, size = struct.unpack_from('<III', types, i)
        kind = (info >> 24) & 0x1f
        vlen = info & 0xffff
        i += 12
        name = s(name_off)
        if kind in (4,5):
            members = []
            for _ in range(vlen):
                m_name, m_type, m_off = struct.unpack_from('<III', types, i)
                members.append((s(m_name), m_off))
                i += 12
            out[name] = (KIND[kind], size, tuple(members))
        elif kind == 1:
            i += 4
        elif kind == 3:
            i += 12
        elif kind == 6:
            i += 8*vlen
        elif kind == 13:
            i += 8*vlen
        elif kind == 14:
            i += 4
        elif kind == 15:
            i += 12*vlen
        elif kind == 17:
            i += 8
        elif kind == 19:
            i += 12*vlen
        tid += 1
    return out

def main():
    a = parse(sys.argv[1])
    b = parse(sys.argv[2])
    common = set(a) & set(b)
    same = [n for n in common if a[n] == b[n]]
    diff = [n for n in common if a[n] != b[n]]
    print(f'{sys.argv[1]}: {len(a)} structs/unions   {sys.argv[2]}: {len(b)}')
    print(f'common: {len(common)}   identical layout: {len(same)}   different: {len(diff)}')
    for n in sorted(diff)[:15]:
        print(f'  DIFFERS {n}: sizes {a[n][1]} vs {b[n][1]}, members {len(a[n][2])} vs {len(b[n][2])}')
    if diff:
        print(f'{len(diff)} structs differ')
        sys.exit(1)
    for n in ('net_device', 'module', 'miscdevice', 'nf_hook_ops', 'net', 'sk_buff',
              'task_struct', 'file'):
        if n in a and n in b:
            verdict = 'identical' if a[n] == b[n] else 'DIFFERS'
            print(f'  {n:14s} {verdict}, {a[n][1]} bytes')
    sys.exit(0)


if __name__ == '__main__':
    main()
