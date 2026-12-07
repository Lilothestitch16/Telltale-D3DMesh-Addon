"""Little-endian binary reader/writer helpers for Telltale MSV5 files."""
import struct


def encode_name(s):
    """Game strings are Latin-1; anything else (e.g. a Japanese file name) falls back to
    UTF-8 instead of failing."""
    try:
        return s.encode('latin-1')
    except UnicodeEncodeError:
        return s.encode('utf-8')


class Reader:
    def __init__(self, data, pos=0):
        self.d = data
        self.p = pos

    def u8(self):
        v = self.d[self.p]
        self.p += 1
        return v

    def u32(self):
        v = struct.unpack_from('<I', self.d, self.p)[0]
        self.p += 4
        return v

    def i32(self):
        v = struct.unpack_from('<i', self.d, self.p)[0]
        self.p += 4
        return v

    def u64(self):
        v = struct.unpack_from('<Q', self.d, self.p)[0]
        self.p += 8
        return v

    def f32(self):
        v = struct.unpack_from('<f', self.d, self.p)[0]
        self.p += 4
        return v

    def fs(self, n):
        v = struct.unpack_from('<%df' % n, self.d, self.p)
        self.p += 4 * n
        return list(v)

    def raw(self, n):
        v = self.d[self.p:self.p + n]
        if len(v) != n:
            raise ValueError('Unexpected end of file at 0x%X' % self.p)
        self.p += n
        return bytes(v)

    def peek_u32(self, off=0):
        return struct.unpack_from('<I', self.d, self.p + off)[0]

    def string(self):
        n = self.u32()
        return self.raw(n).decode('latin-1')

    def block(self):
        """Read a size-prefixed block (size includes the 4 size bytes). Returns payload bytes."""
        n = self.u32()
        if n < 4 or self.p + n - 4 > len(self.d):
            raise ValueError('Bad block size %d at 0x%X' % (n, self.p - 4))
        return self.raw(n - 4)


class Writer:
    def __init__(self):
        self.b = bytearray()

    def u8(self, v):
        self.b.append(v & 0xFF)

    def u32(self, v):
        self.b += struct.pack('<I', v & 0xFFFFFFFF)

    def i32(self, v):
        self.b += struct.pack('<i', v)

    def u64(self, v):
        self.b += struct.pack('<Q', v & 0xFFFFFFFFFFFFFFFF)

    def f32(self, v):
        self.b += struct.pack('<f', v)

    def fs(self, vs):
        self.b += struct.pack('<%df' % len(vs), *vs)

    def raw(self, data):
        self.b += data

    def string(self, s):
        e = encode_name(s)
        self.u32(len(e))
        self.b += e

    def block(self, payload):
        self.u32(len(payload) + 4)
        self.b += payload

    def begin_block(self):
        pos = len(self.b)
        self.u32(0)
        return pos

    def end_block(self, pos):
        struct.pack_into('<I', self.b, pos, len(self.b) - pos)

    def bytes(self):
        return bytes(self.b)


def read_msv5_header(data):
    """Returns (header_bytes, data_start, default_size, debug_size, async_size)."""
    if data[:4] != b'5VSM':
        raise ValueError('Not a Telltale MSV5 file (magic %r). Only The Walking Dead: '
                         'Season Two style "5VSM" files are supported.' % data[:4])
    ds, dbg, asz, nc = struct.unpack_from('<IIII', data, 4)
    start = 20 + nc * 12
    return bytes(data[:start]), start, ds, dbg, asz


def read_msv_header(data):
    """Like read_msv5_header but also accepts Definitive Series "6VSM" files.
    Returns (header_bytes, data_start, default_size, debug_size, async_size, version)."""
    if data[:4] not in (b'5VSM', b'6VSM'):
        raise ValueError('Not a Telltale MSV5 / MSV6 file (magic %r).' % data[:4])
    ds, dbg, asz, nc = struct.unpack_from('<IIII', data, 4)
    start = 20 + nc * 12
    return bytes(data[:start]), start, ds, dbg, asz, (5 if data[:4] == b'5VSM' else 6)


def build_msv5_header(old_header, default_size, async_size=0):
    h = bytearray(old_header)
    struct.pack_into('<III', h, 4, default_size, 0, async_size)
    return bytes(h)
