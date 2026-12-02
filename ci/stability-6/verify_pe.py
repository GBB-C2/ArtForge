"""Verify the shipped native editor, its version resource and every icon image."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import struct


def verify(binary, icon, filename):
    def u16(data, offset):
        return struct.unpack_from('<H', data, offset)[0]

    def u32(data, offset):
        return struct.unpack_from('<I', data, offset)[0]

    def require(condition, message):
        if not condition:
            raise ValueError(message)

    require(binary[:2] == b'MZ', 'Missing DOS signature')
    pe = u32(binary, 60)
    require(binary[pe:pe + 4] == b'PE\x00\x00', 'Missing PE signature')
    require(u16(binary, pe + 4) == 0x8664, 'Expected AMD64 machine type')
    flags = u16(binary, pe + 22)
    require(flags & 2 and not flags & 0x2000, 'Expected an executable program')
    optional = pe + 24
    require(u16(binary, optional) == 0x20b and u16(binary, optional + 68) == 2,
            'Expected a 64-bit Windows GUI application')
    resource_rva = u32(binary, optional + 112 + 8 * 2)
    require(resource_rva, 'No resource directory')
    section_table = optional + u16(binary, pe + 20)
    sections = []
    for index in range(u16(binary, pe + 6)):
        section = section_table + 40 * index
        rva, raw_size, file_offset = struct.unpack_from('<III', binary, section + 12)
        sections.append((rva, raw_size, file_offset))

    def physical(rva):
        for start, size, offset in sections:
            if start <= rva < start + size:
                return offset + rva - start
        raise ValueError('Resource outside file-backed image sections')

    base = physical(resource_rva)
    def entries(offset):
        address = base + offset
        count = u16(binary, address + 12) + u16(binary, address + 14)
        return dict(struct.unpack_from('<II', binary, address + 16 + 8 * i) for i in range(count))

    def directory(value):
        require(value & 0x80000000, 'Invalid resource subtree')
        return entries(value & 0x7fffffff)

    def payload(kind, index):
        ids = directory(entries(0)[kind])
        languages = directory(ids[index])
        entry = next(iter(languages.values()))
        require(not entry & 0x80000000, 'Invalid resource leaf')
        rva, length = struct.unpack_from('<II', binary, base + entry)
        start = physical(rva)
        require(start + length <= len(binary), 'Truncated resource')
        return binary[start:start + length]

    group = payload(14, 1)
    count = u16(icon, 4)
    require(icon[:4] == group[:4] == b'\x00\x00\x01\x00' and u16(group, 4) == count,
            'The executable must use the supplied primary icon')
    expected = []
    actual = []
    for i in range(count):
        off = 6 + 16 * i
        size, start = struct.unpack_from('<II', icon, off + 8)
        expected.append((icon[off] or 256, icon[off + 1] or 256,
                         hashlib.sha256(icon[start:start + size]).hexdigest()))
        off = 6 + 14 * i
        size, index = struct.unpack_from('<IH', group, off + 8)
        image = payload(3, index)
        require(len(image) == size, 'Truncated embedded icon')
        actual.append((group[off] or 256, group[off + 1] or 256, hashlib.sha256(image).hexdigest()))
    require(Counter(actual) == Counter(expected), 'Embedded icon pixels differ from the supplied ICO')
    version = payload(16, 1)
    require((filename + '\0').encode('utf-16le') in version, 'Incorrect OriginalFilename in version resource')
    return {'filename': filename, 'bytes': len(binary), 'sha256': hashlib.sha256(binary).hexdigest(),
            'target': 'Windows x64 GUI', 'icon_sha256': hashlib.sha256(icon).hexdigest(),
            'embedded_icon_sizes': sorted(w for w,h,_ in actual)}


if __name__ == '__main__':
    args = argparse.ArgumentParser()
    args.add_argument('exe', type=Path)
    args.add_argument('ico', type=Path)
    args.add_argument('report', type=Path)
    val = args.parse_args()
    result = verify(val.exe.read_bytes(), val.ico.read_bytes(), val.exe.name)
    val.report.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result))
