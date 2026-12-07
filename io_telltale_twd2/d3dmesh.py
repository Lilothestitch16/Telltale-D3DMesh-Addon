"""Reader/writer for Telltale .d3dmesh files as used by The Walking Dead: Season Two (MSV5).

Layout (all little-endian), reverse-engineered from TWD S2 character meshes:

  MSV5 header ('5VSM', section sizes, class table)
  block  String   mName
  u32             mVersion (14)
  u32             mesh flags (unknown meaning, preserved)
  6 f32           bounding box (min xyz, max xyz)
  block  Sphere   (center xyz, radius)
  block  DCArray<TriangleSet>
         TriangleSet: u32 flags, u32 bonePaletteIndex, i32, i32,
                      u32 minVertex, u32 maxVertex, u32 startIndex, u32 numTriangles,
                      6 f32 bbox, block Sphere, block int[numTextureTypes] texture indices,
                      block (local transforms, preserved), u32 numIndices,
                      140 bytes material parameters (preserved)
  ...    (unknown blocks, preserved)
  block  bone palettes: u32 n, n x (u32 count, count x PaletteEntry)
         PaletteEntry: u64 boneHash, 6 f32 bbox, block Sphere, u32 count
  ...    (unknown, preserved)
  block  textures: per texture type: u32 count, count x TextureEntry
         TextureEntry: block u64 hash(name.d3dtx), u32 flags, u64 hash(name),
                       6 f32 bbox, block Sphere, f32
  8 f32  UV scale per channel (u, v) x 4
  ...    (two empty blocks, preserved)
  T3IndexBuffer: u8 '0', u32 format (101 = 16-bit), u32 numIndices, 8 bytes, indices
  T3VertexBuffer: u32 numVerts, u32 stride, 16 bytes, 12 x (u32 offset, u32 count, u32 type), data
"""
import struct

import numpy as np

from .binio import Reader, Writer, read_msv5_header, build_msv5_header, encode_name

# Vertex component slots (index into the 12-entry component table)
SLOT_POSITION = 0
SLOT_UV0 = 1
SLOT_NORMAL = 2
SLOT_WEIGHTS = 3
SLOT_INDICES = 4
SLOT_VALUE = 6       # one float per vertex, values 0..1 (purpose unknown; preserved)
SLOT_TANGENT = 7
SLOT_NORMAL2 = 8     # second normal (nearly identical to normal; likely for outlines)
SLOT_UV1 = 10
NUM_UV_CHANNELS = 4      # the mesh stores 4 (u, v) scale pairs
# Which (u, v) scale pair each UV channel uses. Confirmed from game data: UV 0 (slot 1) uses
# pair 0 and the detail channel (slot 10) uses pair 3 (sk54_kenny203_headNoHatBandaged has
# pair 3 = (1.982, 1) and its bandage detail UVs only line up with that scale). Pairs 1 and 2
# are assumed for channels 2 and 3.
# scale pairs are stored in the order UV1, UV4, UV2, UV3 (3ds Max importer numbering, where
# UV1 = slot 1, UV2 = slot 9, UV3 = slot 10, UV4 = slot 11). Our channels are
# [slot 1, slot 10, slot 9, slot 11], i.e. [UV1, UV3, UV2, UV4]
UV_SCALE_PAIR = [0, 3, 2, 1]
# channel names in the 3ds Max importer's numbering
UV_CHANNEL_NAMES = ['UV1', 'UV3', 'UV2', 'UV4']
# vertex slot of each channel
UV_CHANNEL_SLOT = [1, 10, 9, 11]


def uv_scale(scales, channel):
    p = UV_SCALE_PAIR[channel]
    return [scales[2 * p], scales[2 * p + 1]]


def uv_channel_slots(components):
    """Vertex-component slot used by each of the 4 UV channels (None = not in this layout).
    Channels: 0 = slot 1 (UV1, diffuse), 1 = slot 10 (UV3, ink/detail), 2 = slot 9 (UV2),
    3 = slot 11 (UV4) - numbering as in the TWD S2 ("Version 14") 3ds Max importer. TWD S2
    character meshes use slots 1 and 10 only."""
    def uv(slot):
        return slot if slot < len(components) and components[slot][1] == 2 else None
    return [uv(SLOT_UV0), uv(SLOT_UV1), uv(9), uv(11)]

# component type -> (numpy dtype, normalisation divisor or None)
COMP_TYPES = {
    1: ('<f4', None),      # float32
    4: ('<i2', 32767.0),   # snorm16
    5: ('<u2', 65535.0),   # unorm16
    8: ('u1', None),       # uint8
}

# Defaults taken from sk54_kenny202.d3dmesh (TWD S2), used for meshes created in Blender.
_DEFAULT_CLASS_TABLE = bytes.fromhex(
    '0d0000007dcb4ccf3698a1982c73555b4116d779b93c2884ad4e39da91172e642d08d9750177ca8ef8cc'
    '571e57872a8593f8cfb0e95b7baefbf363ef17022dd2ab623d76f76267c19a5364561c5033c92be70d'
    '92ee7409dbb09fd86334024f00d3f37284d661876f7ac332659fabbb27071a1fe644a2bc7bacd68c2a'
    'f0ebeae2d10f535d7653efde0d807990b3b52332cfd736a021a3f122b5e70c613dd83dac')
DEFAULT_HEADER = b'5VSM' + b'\0' * 12 + _DEFAULT_CLASS_TABLE

DEFAULT_COMPONENTS = [(0, 3, 1), (12, 2, 4), (36, 3, 4), (24, 4, 5), (20, 4, 8), (0, 0, 0),
                      (32, 1, 1), (52, 4, 4), (44, 3, 4), (0, 0, 0), (16, 2, 4), (0, 0, 0)]
DEFAULT_STRIDE = 60
DEFAULT_VB_HEADER = struct.pack('<4I', 0, 0, 0, 0x94)
DEFAULT_TRAILER = struct.pack('<35f', 0.6, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1,
                              0, 0, 0, 0, -1, 0, 0.5, 0, 0, 1, 0, 0, 1, 1, 1, 1)
DEFAULT_MESH_FLAGS = bytes.fromhex('0100b400')
DEFAULT_POST_SETS = bytes.fromhex('0800000000000000')
DEFAULT_PRE_TEX = bytes.fromhex('080000000000000008000000000000000800000000000000'
                                '0100000000000000')
DEFAULT_POST_TEX_TAIL = bytes.fromhex('08000000000000000800000000000000')
NUM_TEXTURE_TYPES = 11
TRAILER_SIZE = 140


def _sphere_read(r):
    b = r.block()
    return list(struct.unpack('<4f', b[:16]))


def _sphere_write(w, s):
    w.block(struct.pack('<4f', *s))


class TriangleSet:
    def __init__(self):
        self.flags = 0x1c0
        self.palette = 0
        self.unk_a = -1
        self.unk_b = -1
        self.min_vert = 0
        self.max_vert = 0
        self.start_index = 0
        self.num_tris = 0
        self.bbox = [0.0] * 6
        self.sphere = [0.0] * 4
        self.tex_indices = [-1] * NUM_TEXTURE_TYPES
        self.local_xforms = b''      # payload of the local-transform block (usually empty array)
        self.num_indices = 0
        self.trailer = DEFAULT_TRAILER

    def read(self, r):
        self.flags = r.u32()
        self.palette = r.u32()
        self.unk_a = r.i32()
        self.unk_b = r.i32()
        self.min_vert, self.max_vert, self.start_index, self.num_tris = (r.u32() for _ in range(4))
        self.bbox = r.fs(6)
        self.sphere = _sphere_read(r)
        tb = r.block()
        self.tex_indices = list(struct.unpack('<%di' % (len(tb) // 4), tb))
        self.local_xforms = r.block()
        self.num_indices = r.u32()
        self.trailer = r.raw(TRAILER_SIZE)

    def write(self, w):
        w.u32(self.flags)
        w.u32(self.palette)
        w.i32(self.unk_a)
        w.i32(self.unk_b)
        for v in (self.min_vert, self.max_vert, self.start_index, self.num_tris):
            w.u32(v)
        w.fs(self.bbox)
        _sphere_write(w, self.sphere)
        w.block(struct.pack('<%di' % len(self.tex_indices), *self.tex_indices))
        w.block(self.local_xforms)
        w.u32(self.num_indices)
        w.raw(self.trailer)


def _is_palette_block(d, p):
    if p + 8 > len(d):
        return False
    s, c = struct.unpack_from('<II', d, p)
    if s < 8 or p + s > len(d) or c > 256 or c == 0:
        return False
    q = p + 8
    for _ in range(c):
        if q + 4 > p + s:
            return False
        k = struct.unpack_from('<I', d, q)[0]
        q += 4 + 56 * k
        if q > p + s:
            return False
    return q == p + s


def _is_texture_block(d, p):
    if p + 4 > len(d):
        return False
    s = struct.unpack_from('<I', d, p)[0]
    if s < 8 or p + s > len(d):
        return False
    q = p + 4
    types = 0
    total = 0
    while q < p + s:
        k = struct.unpack_from('<I', d, q)[0]
        q += 4
        if k > 4096:
            return False
        total += k
        for i in range(k):
            if q + 72 > p + s or struct.unpack_from('<I', d, q)[0] != 12:
                return False
            q += 72
        types += 1
    return q == p + s and 4 <= types <= 32 and total > 0


class D3DMesh:
    def __init__(self):
        self.header = DEFAULT_HEADER
        self.name = 'mesh.d3dmesh'
        self.version = 14
        self.mesh_flags = DEFAULT_MESH_FLAGS
        self.bbox = [0.0] * 6
        self.sphere = [0.0] * 4
        self.sets = []
        self.has_palette_block = True
        self.post_sets_raw = DEFAULT_POST_SETS
        self.palettes = []          # list of list of dict(hash,bbox,sphere,count)
        self.pre_tex_raw = DEFAULT_PRE_TEX
        self.textures = [[] for _ in range(NUM_TEXTURE_TYPES)]  # list of list of dict
        self.uv_scales = [1.0] * 8
        self.post_tex_tail = DEFAULT_POST_TEX_TAIL
        self.ib_flag = b'0'
        self.ib_format = 101
        self.ib_post = b'\0' * 8
        self.indices = np.zeros(0, np.uint32)
        self.vb_header = DEFAULT_VB_HEADER
        self.stride = DEFAULT_STRIDE
        self.components = list(DEFAULT_COMPONENTS)
        self.num_verts = 0
        self.vertex_data = b''
        self.tail = b''

    # ------------------------------------------------------------------ read
    @classmethod
    def from_file(cls, path):
        with open(path, 'rb') as f:
            return cls.from_bytes(f.read())

    @classmethod
    def from_bytes(cls, data):
        m = cls()
        hdr, start, ds, dbg, asz = read_msv5_header(data)
        if asz:
            raise ValueError('This d3dmesh uses async vertex streams (a newer Telltale format); '
                             'only The Walking Dead: Season Two style meshes are supported.')
        m.header = hdr
        r = Reader(data, start)
        nb = r.block()
        m.name = nb[4:4 + struct.unpack_from('<I', nb, 0)[0]].decode('latin-1')
        m.version = r.u32()
        m.mesh_flags = r.raw(4)
        m.bbox = r.fs(6)
        m.sphere = _sphere_read(r)

        bstart = r.p
        bsize = r.u32()
        n = r.u32()
        m.sets = []
        for _ in range(n):
            ts = TriangleSet()
            ts.read(r)
            m.sets.append(ts)
        if r.p != bstart + bsize:
            raise ValueError('Triangle set block did not parse cleanly (unsupported mesh variant).')

        # Locate the texture table first (validated structurally), then the bone palette
        # block among the blocks in between.
        p0 = r.p
        for tpos in range(p0, min(p0 + 65536, len(data))):
            if _is_texture_block(data, tpos):
                break
        else:
            raise ValueError('Could not locate the texture table.')
        p = p0
        ppos = None
        while p < tpos:
            if _is_palette_block(data, p):
                ppos = p
                break
            sz = struct.unpack_from('<I', data, p)[0]
            if sz < 4:
                break
            p += sz
        m.palettes = []
        if ppos is None:
            m.has_palette_block = False
            m.post_sets_raw = bytes(data[p0:tpos])
            m.pre_tex_raw = b''
        else:
            m.post_sets_raw = bytes(data[p0:ppos])
            r.p = ppos
            r.u32()
            npal = r.u32()
            for _ in range(npal):
                k = r.u32()
                pal = []
                for _ in range(k):
                    h = r.u64()
                    bb = r.fs(6)
                    sp = _sphere_read(r)
                    c = r.u32()
                    pal.append(dict(hash=h, bbox=bb, sphere=sp, count=c))
                m.palettes.append(pal)
            m.pre_tex_raw = bytes(data[r.p:tpos])

        r.p = tpos
        tend = tpos + r.u32()
        m.textures = []
        while r.p < tend:
            k = r.u32()
            lst = []
            for _ in range(k):
                hb = r.block()
                h = struct.unpack_from('<Q', hb, 0)[0]
                fl = r.u32()
                nh = r.u64()
                bb = r.fs(6)
                sp = _sphere_read(r)
                f = r.f32()
                lst.append(dict(hash=h, flags=fl, name_hash=nh, bbox=bb, sphere=sp, value=f))
            m.textures.append(lst)

        # index buffer: locate by structural validation
        p0 = r.p
        ib = None
        for p in range(p0, min(p0 + 4096, len(data) - 17)):
            if data[p] not in (0x30, 0x31):
                continue
            fmt, cnt = struct.unpack_from('<II', data, p + 1)
            if fmt not in (101, 102) or cnt == 0:
                continue
            isz = 2 if fmt == 101 else 4
            q = p + 17 + cnt * isz
            if q + 24 + 144 > len(data):
                continue
            nv, stride = struct.unpack_from('<II', data, q)
            if nv == 0 or stride == 0 or stride > 512:
                continue
            if q + 24 + 144 + nv * stride > len(data):
                continue
            ib = p
            break
        if ib is None:
            raise ValueError('Could not locate the index/vertex buffers.')
        between = bytes(data[p0:ib])
        if len(between) >= 32:
            m.uv_scales = list(struct.unpack_from('<8f', between, 0))
            m.post_tex_tail = between[32:]
        else:
            m.uv_scales = [1.0] * 8
            m.post_tex_tail = between
            m._no_uv_scales = True
        r.p = ib
        m.ib_flag = r.raw(1)
        m.ib_format = r.u32()
        cnt = r.u32()
        m.ib_post = r.raw(8)
        dt = '<u2' if m.ib_format == 101 else '<u4'
        m.indices = np.frombuffer(r.raw(cnt * np.dtype(dt).itemsize), dt).astype(np.uint32)

        m.num_verts = r.u32()
        m.stride = r.u32()
        m.vb_header = r.raw(16)
        m.components = [tuple(r.u32() for _ in range(3)) for _ in range(12)]
        m.vertex_data = r.raw(m.num_verts * m.stride)
        m.tail = bytes(data[r.p:])
        return m

    # ----------------------------------------------------------------- write
    def to_bytes(self):
        w = Writer()
        nm = encode_name(self.name)
        w.block(struct.pack('<I', len(nm)) + nm)
        w.u32(self.version)
        w.raw(self.mesh_flags)
        w.fs(self.bbox)
        _sphere_write(w, self.sphere)
        b = w.begin_block()
        w.u32(len(self.sets))
        for ts in self.sets:
            ts.write(w)
        w.end_block(b)
        w.raw(self.post_sets_raw)
        if self.has_palette_block or self.palettes:
            if not self.has_palette_block:
                # template had no palette block: fall back to the skinned layout
                self.post_sets_raw, self.pre_tex_raw = DEFAULT_POST_SETS, DEFAULT_PRE_TEX
                return self._rewrite_with_defaults()
            b = w.begin_block()
            w.u32(len(self.palettes))
            for pal in self.palettes:
                w.u32(len(pal))
                for e in pal:
                    w.u64(e['hash'])
                    w.fs(e['bbox'])
                    _sphere_write(w, e['sphere'])
                    w.u32(e['count'])
            w.end_block(b)
        w.raw(self.pre_tex_raw)
        b = w.begin_block()
        for lst in self.textures:
            w.u32(len(lst))
            for e in lst:
                w.block(struct.pack('<Q', e['hash']))
                w.u32(e['flags'])
                w.u64(e['name_hash'])
                w.fs(e['bbox'])
                _sphere_write(w, e['sphere'])
                w.f32(e['value'])
        w.end_block(b)
        if not getattr(self, '_no_uv_scales', False):
            w.fs(self.uv_scales)
        w.raw(self.post_tex_tail)
        w.raw(self.ib_flag)
        idx = np.asarray(self.indices)
        if self.ib_format == 101 and len(idx) and idx.max() > 0xFFFF:
            raise ValueError('Too many vertices for 16-bit indices (max 65535).')
        w.u32(self.ib_format)
        w.u32(len(idx))
        w.raw(self.ib_post)
        w.raw(idx.astype('<u2' if self.ib_format == 101 else '<u4').tobytes())
        w.u32(self.num_verts)
        w.u32(self.stride)
        w.raw(self.vb_header)
        for c in self.components:
            for v in c:
                w.u32(v)
        w.raw(self.vertex_data)
        w.raw(self.tail)
        body = w.bytes()
        return build_msv5_header(self.header, len(body)) + body

    def _rewrite_with_defaults(self):
        self.has_palette_block = True
        return self.to_bytes()

    def save(self, path):
        data = self.to_bytes()
        with open(path, 'wb') as f:
            f.write(data)

    # -------------------------------------------------------- vertex access
    def decode_vertices(self):
        """Returns {slot: float/int numpy array (num_verts, count)} for every used slot."""
        raw = np.frombuffer(self.vertex_data, np.uint8).reshape(self.num_verts, self.stride)
        out = {}
        for slot, (off, cnt, typ) in enumerate(self.components):
            if cnt == 0:
                continue
            if typ not in COMP_TYPES:
                raise ValueError('Unsupported vertex component type %d (slot %d)' % (typ, slot))
            dt, div = COMP_TYPES[typ]
            size = np.dtype(dt).itemsize * cnt
            chunk = np.ascontiguousarray(raw[:, off:off + size])
            a = chunk.view(dt).reshape(self.num_verts, cnt)
            if div is not None:
                a = a.astype(np.float64) / div
            elif typ == 1:
                a = a.astype(np.float64)
            else:
                a = a.astype(np.int64)
            out[slot] = a
        return out

    def encode_vertices(self, arrays, num_verts):
        """arrays: {slot: array (num_verts, count)} -> sets vertex_data."""
        buf = np.zeros((num_verts, self.stride), np.uint8)
        for slot, (off, cnt, typ) in enumerate(self.components):
            if cnt == 0:
                continue
            dt, div = COMP_TYPES[typ]
            a = arrays.get(slot)
            if a is None:
                a = np.zeros((num_verts, cnt))
            a = np.asarray(a, np.float64).reshape(num_verts, cnt)
            if div is not None:
                lo = -1.0 if typ == 4 else 0.0
                a = np.round(np.clip(a, lo, 1.0) * div)
            elif typ == 8:
                a = np.clip(np.round(a), 0, 255)
            v = np.ascontiguousarray(a.astype(dt))
            buf[:, off:off + v.dtype.itemsize * cnt] = v.view(np.uint8).reshape(num_verts, -1)
        self.vertex_data = buf.tobytes()
        self.num_verts = num_verts
