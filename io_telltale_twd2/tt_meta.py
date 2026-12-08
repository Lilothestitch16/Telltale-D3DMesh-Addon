"""Small helpers for Telltale meta-serialized files (MSV5 / MSV6): a reader for the default
section, file-name CRC lookup in a folder, and the block conventions they share.

In these files intrinsic values (int, float, Symbol / u64, bool as '0' / '1') are written as
they are, and most class values inside a structure are wrapped in a block: u32 size (counting
itself) + data. Strings are blocks too: u32 block size, u32 length, characters."""

import os
import struct

from .hashdb import crc64


class R:
    def __init__(self, data, p=0, end=None):
        self.d = data
        self.p = p
        self.end = len(data) if end is None else end

    def u8(self):
        v = self.d[self.p]
        self.p += 1
        return v

    def bool(self):
        return self.u8() == 0x31

    def u16(self):
        v = struct.unpack_from('<H', self.d, self.p)[0]
        self.p += 2
        return v

    def u32(self):
        v = struct.unpack_from('<I', self.d, self.p)[0]
        self.p += 4
        return v

    def i32(self):
        v = struct.unpack_from('<i', self.d, self.p)[0]
        self.p += 4
        return v

    def f32(self):
        v = struct.unpack_from('<f', self.d, self.p)[0]
        self.p += 4
        return v

    def u64(self):
        v = struct.unpack_from('<Q', self.d, self.p)[0]
        self.p += 8
        return v

    def fs(self, n):
        v = struct.unpack_from('<%df' % n, self.d, self.p)
        self.p += 4 * n
        return list(v)

    def peek_u32(self):
        return struct.unpack_from('<I', self.d, self.p)[0]

    def block(self):
        """Returns (start of data, end) of a block and moves past it."""
        start = self.p
        size = self.u32()
        if size < 4 or start + size > self.end:
            raise ValueError('Bad block size %d at 0x%X' % (size, start))
        self.p = start + size
        return start + 4, start + size

    def string_block(self):
        start, end = self.block()
        n = struct.unpack_from('<I', self.d, start)[0]
        return self.d[start + 4:start + 4 + n].decode('latin-1')

    def string(self):
        n = self.u32()
        s = self.d[self.p:self.p + n].decode('latin-1')
        self.p += n
        return s

    def sub(self, start, end):
        return R(self.d, start, end)


def default_section(data):
    """(start, end) of the default section after an MSV5 / MSV6 header."""
    if data[:4] not in (b'6VSM', b'5VSM'):
        raise ValueError('Not a Telltale MSV5 / MSV6 file')
    ds = struct.unpack_from('<I', data, 4)[0]
    start = 20 + 12 * struct.unpack_from('<I', data, 16)[0]
    return start, start + ds


def folder_names(folder, exts=None):
    """{crc64(file name): file name} for the files in a folder (and the same for names
    without extension), to name the handles a file refers to."""
    out = {}
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for n in names:
        if exts and not n.lower().endswith(tuple(exts)):
            continue
        out[crc64(n)] = n
    return out


def name_of(h, *tables, resolver=None, kind=None):
    """A readable name for a CRC: from the given tables, then the HashDB resolver."""
    if not h:
        return ''
    for t in tables:
        if t and h in t:
            return t[h]
    if resolver is not None:
        n = resolver.bone(h) if kind != 'texture' else resolver.texture(h)
        if n and not n.startswith('0x'):
            return n
    return '0x%016x' % h
