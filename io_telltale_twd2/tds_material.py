"""Definitive Series materials: names and identities.

A material .prop (e.g. sk54_kenny202_body.prop) and the copy a mesh embeds differ only in
two names. All names are CRC-64 symbols built by appending text to a name:

  .prop symbol (key 65e66df14691371e)  hash("<name>.prop")
  T3MaterialData name                  hash("<name>")                 (embedded: hash(P + "<name>"))
  runtime-properties name              hash(<that name's text> + 13 characters)
  runtime name of each parameter       hash("<name> - <parameter without 'Material - '>")
  mesh material hash                   hash(P' + "<name>.prop")

P / P' are prefixes the mesh adds (not recovered; not needed). CRC-64 without a final XOR is
affine, so a name can be changed without knowing the appended text: for the same appended
text of length L, hash(A + x) ^ hash(B + x) = shift(hash(A) ^ hash(B), L), and the hash state
before a known ending can be recovered by running the CRC backwards.
"""
import struct

from .hashdb import crc64, _TABLE
from . import prop as P

SOURCE_KEY = 0x65E66DF14691371E      # Symbol: hash of the material's .prop file name
RUNTIME_SUFFIX_LEN = 13

# appended text length (" - <parameter>") of the runtime names, from the game's materials
RT_LEN = {
    0x0dcb910d0f1db2c7: 18, 0x137e22d495de20fa: 23, 0x150512f988a3f2b3: 15,
    0x15376ecedcaa21d8: 18, 0x193b60d1eb95863b: 27, 0x1e3f6b9f2550389d: 21,
    0x1ec6d2c08070ad6d: 18, 0x203e45420e7d63ad: 17, 0x210c73d76fbd3533: 22,
    0x271e45c01d250dfc: 19, 0x2b3972a7e4173bc1: 18, 0x2b6c47845f607734: 16,
    0x2bfdc2eca9d5b9e1: 17, 0x2f2edb66c6c335a2: 30, 0x3040e8a917dd6277: 19,
    0x392bb01ec386098e: 27, 0x3be21a769f90f32f: 21, 0x3f380050afd9f81f: 28,
    0x4930b970a7fd511f: 17, 0x54eb798aaf284e9f: 21, 0x557ce1120161c545: 15,
    0x62c4957578189f07: 20, 0x62cea4a9a797553e: 17, 0x6326645ec14b8d89: 21,
    0x651f93cf999c5173: 27, 0x690d2307003f8f72: 17, 0x70d8ec0115159fca: 16,
    0x75d7b1c0b02a8a4d: 12, 0x7653b250bdcad6ff: 12, 0x8275174495520de7: 16,
    0x8364526d31abf663: 25, 0x8648fa82d1dbee1a: 18, 0x900e091b1ad546f5: 29,
    0x9056d6cb5010b8cc: 13, 0x94a590de74b1f5c1: 25, 0x98b01a7564880488: 34,
    0xa5df86955da90e8b: 17, 0xa7036120759995bd: 17, 0xaad008343355ec4f: 20,
    0xae1c013bfa01d4c7: 17, 0xb1867cd5f2deadeb: 13, 0xb1d2f147c78210e4: 21,
    0xb2c7ad329d71f252: 15, 0xc7cbc851bf3df67e: 24, 0xc8add5c1da054199: 30,
    0xc94c7d9abbce461c: 17, 0xd4ce9894f9b494d5: 18, 0xd5b57775db361670: 23,
    0xd85b35a8c3be18e0: 22, 0xe01f98bffd877edd: 19, 0xe72f677ef4433818: 17,
    0xec7d65b8a55e2c81: 16, 0xecece0d053ebe254: 17, 0xf609d2bba16b9cff: 23,
    0xfafdd27a86cef9af: 18, 0xfb6f2993fad3f066: 17,
}

_M = 0xFFFFFFFFFFFFFFFF
_LOW = {t & 0xFF: i for i, t in enumerate(_TABLE)}


def _upd(c, data):
    for b in data:
        c = (_TABLE[((c >> 56) ^ b) & 0xFF] ^ (c << 8)) & _M
    return c


def _back(c, data):
    """CRC state before `data` was hashed, given the state after it."""
    for b in reversed(data):
        i = _LOW[c & 0xFF]
        c = ((c ^ _TABLE[i]) >> 8) | ((i ^ b) << 56)
    return c


def _shift(delta, n):
    return _upd(delta, bytes(n))


def _text(name):
    return name.lower().encode('latin-1', 'replace')


def param_len(key):
    if key in RT_LEN:
        return RT_LEN[key]
    nm = P.KEY_BY_HASH.get(key)
    if nm and nm.startswith('Material - '):
        return len(nm) - len('Material')
    return None


def source_prop(ps):
    """Hash of the material's .prop file name (or None)."""
    for p in ps.all_props():
        if p.key == SOURCE_KEY and p.type_name == 'Symbol':
            return p.value
    return None


def name_hash(ps):
    """hash("<material name>"), recovered from the material's .prop symbol (or None)."""
    sp = source_prop(ps)
    return _back(sp, b'.prop') if sp is not None else None


def set_name(ps, embedded_hash, new_name=None):
    """Set the T3MaterialData name hash (the runtime-properties name follows it)."""
    md = ps.material_data()
    md.runtime_name ^= _shift(md.name ^ embedded_hash, RUNTIME_SUFFIX_LEN)
    md.name = embedded_hash


def embedded_name_hash(ref_hash, ref_name, new_name):
    """The name hash a mesh would give `new_name`, from one of its materials (ref)."""
    return _upd(_back(ref_hash, _text(ref_name)), _text(new_name))


def retarget(ps, new_name, ref=None, notes=None):
    """Give a material the identity of `new_name` (no extension).

    The runtime parameter names follow the new name; the T3MaterialData name takes the form
    the target mesh uses when ref = (name hash of one of its materials, that material's
    name) is given, else the .prop file form."""
    md = ps.material_data()
    if md is None:
        raise ValueError('not a material property set')
    old = name_hash(ps)
    new = crc64(new_name)
    unknown = 0
    if old is None:
        unknown = len(md.runtime)
    else:
        for e in md.runtime:
            n = param_len(e[0])
            if n is None:
                unknown += 1
                continue
            e[1] ^= _shift(old ^ new, n)
    if unknown and notes is not None:
        notes.append('%s: %d runtime parameter name(s) of an unknown kind kept as they were'
                     % (new_name, unknown))
    for p in ps.all_props():
        if p.key == SOURCE_KEY and p.type_name == 'Symbol':
            p.value = crc64(new_name + '.prop')
    set_name(ps, embedded_name_hash(ref[0], ref[1], new_name) if ref else new)
    return ps


def rename(ps, old_name, new_name, embedded=False, notes=None):
    """retarget() for a material whose current name is known."""
    ref = (ps.material_data().name, old_name) if embedded else None
    return retarget(ps, new_name, ref, notes)


def mesh_material_hash(old_hash, old_name, new_name):
    """The hash a mesh lists a material under, for a new material name."""
    state = _back(old_hash, _text(old_name + '.prop'))
    return _upd(state, _text(new_name + '.prop'))


def to_prop_file(ps, old_name, header=None):
    """A mesh's embedded material as its own .prop file: undo the mesh prefix of the name."""
    q = P.PropertySet.from_bytes(ps.to_bytes())
    md = q.material_data()
    d0 = md.name ^ crc64(old_name)
    md.name = crc64(old_name)
    md.runtime_name ^= _shift(d0, RUNTIME_SUFFIX_LEN)
    q.header = header or P.MATERIAL_HEADER
    return q
