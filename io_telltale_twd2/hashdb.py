"""Telltale CRC64 symbol hashing and HashDB name lookup."""
import os
import struct

_POLY = 0x42F0E1EBA9EA3693
_TABLE = []
for _i in range(256):
    _c = _i << 56
    for _ in range(8):
        _c = ((_c << 1) ^ _POLY if _c & (1 << 63) else _c << 1) & 0xFFFFFFFFFFFFFFFF
    _TABLE.append(_c)


def crc64(s):
    """Telltale symbol hash: CRC-64/ECMA-182 (non-reflected) of the lower-cased string."""
    if isinstance(s, str):
        s = s.lower()
        try:
            s = s.encode('latin-1')
        except UnicodeEncodeError:      # non-Latin file names in a folder: hash them anyway
            s = s.encode('utf-8')
    c = 0
    t = _TABLE
    for b in s:
        c = (t[((c >> 56) ^ b) & 0xFF] ^ (c << 8)) & 0xFFFFFFFFFFFFFFFF
    return c


def symbol_hash(name):
    """Hash for a name; names written as 0x<16 hex digits> are taken literally."""
    if name.startswith('0x') and len(name) == 18:
        try:
            return int(name, 16)
        except ValueError:
            pass
    return crc64(name)


def load_hashdb(path):
    """HashDB layout: u32 count, then count x (u64 hash, zero-terminated string)."""
    with open(path, 'rb') as f:
        d = f.read()
    n = struct.unpack_from('<I', d, 0)[0]
    o = 4
    out = {}
    for _ in range(n):
        h = struct.unpack_from('<Q', d, o)[0]
        o += 8
        e = d.index(b'\0', o)
        out[h] = d[o:e].decode('latin-1')
        o = e + 1
    return out


_cache = {}


def _load_cached(path):
    key = (path, os.path.getmtime(path))
    if key not in _cache:
        _cache[key] = load_hashdb(path)
    return _cache[key]


class NameResolver:
    """Resolves bone and texture hashes using any HashDB files found."""

    def __init__(self, search_dirs, extra_files=()):
        self.bones = {}
        self.textures = {}  # hash(name + '.d3dtx') -> name
        files = []
        for d in search_dirs:
            if d and os.path.isdir(d):
                for fn in sorted(os.listdir(d)):
                    if fn.lower().endswith('.hashdb'):
                        files.append(os.path.join(d, fn))
        files += [f for f in extra_files if f and os.path.isfile(f)]
        seen = set()
        for f in files:
            if f in seen:
                continue
            seen.add(f)
            try:
                db = _load_cached(f)
            except Exception as ex:  # corrupt or unrelated file
                print('Telltale: could not read HashDB %s: %s' % (f, ex))
                continue
            if 'tex' in os.path.basename(f).lower():
                self.textures.update(db)
            else:
                self.bones.update(db)
        self.files = sorted(seen)

    def bone(self, h):
        n = self.bones.get(h)
        if n is None:
            n = self.textures.get(h)
        return n if n is not None else '0x%016x' % h

    def texture(self, h):
        n = self.textures.get(h)
        if n is None:
            n = self.bones.get(h)
            if n is not None and n.lower().endswith('.d3dtx'):
                n = n[:-6]
        return n if n is not None else '0x%016x' % h


def texture_hash(name):
    if name.startswith('0x') and len(name) == 18:
        return int(name, 16)
    return crc64(name + '.d3dtx')
