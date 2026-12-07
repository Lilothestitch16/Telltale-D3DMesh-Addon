"""Reader/writer for The Walking Dead: The Telltale Definitive Series .d3dmesh (MSV6, T3MeshData
version 55).

Field names follow the Telltale engine's own (as used by the community D3DMesh tools:
TelltaleD3DMeshHeaderV55, T3MeshLOD, T3MeshBatch, T3MeshMaterial, T3MeshBoneEntry,
T3MeshLocalTransformEntry, T3MaterialRequirements, T3MeshEffectPreload, T3GFXBuffer,
GFXPlatformAttributeParams). All little-endian; "block" = u32 byte count including itself.

  D3DMesh header
    block   name (u32 length + string)
    u32     mVersion (55), char mToolProps ('0'), f32 mLightmapGlobalScale,
    u32     mLightmapTexCoordVersion, u64 mLODParamCRC
    u32     mInternalResources count, per resource: u64 name hash, u64 type hash,
            block PropertySet (the materials: copies of material .prop files)
    u32     mToolProps block size (0 in shipped files) [+ data]
    char    mHasOcclusionData ('0' / '1' + block of occlusion data)
    u32     mT3MeshData block size (= offset from this field to the end of the default section)
  T3MeshData
    array   mLODs (u32 capacity = byte size, u32 length), T3MeshLOD each
    array   mTextures (kept as bytes)
    array   mMaterials, T3MeshMaterial each (76 bytes; batches index these)
    array   mMaterialOverrides (kept as bytes)
    array   mBones, T3MeshBoneEntry each (56 bytes)
    array   mLocalTransforms, T3MeshLocalTransformEntry each (36 bytes)
    40 B    T3MaterialRequirements
    block   mVertexStreams (u32 bit mask of the vertex attributes present)
    24 B    mBoundingBox, 20 B mBoundingSphere
    u32     mEndianType, 3 f32 mPositionScale, 3 f32 mPositionWScale, 3 f32 mPositionOffset,
    f32     mLightmapTexelAreaPerSurfaceArea, u64 mPropertyKeyBase, u32 mVertexCount, u32 mFlags
    array   mMeshPreload, T3MeshEffectPreload each
    u32     UNKNOWN1, UNKNOWN2, mVertexCountPerInstance,
    u32     mIndexBufferCount, mVertexBufferCount, mAttributeCount
            GFXPlatformAttributeParams x mAttributeCount (5 u32: attribute, format, attribute
            index (layer), buffer index, buffer offset), T3GFXBuffer x mIndexBufferCount,
            T3GFXBuffer x mVertexBufferCount (5 u32: resource usage, format, buffer usage,
            count, stride)

  T3MeshLOD: array mBatches0 (draw), array mBatches1 (shadow casters), block mVertexStreams,
    bbox, sphere, u32 mFlags, mVertexStateIndex, mNumPrimitives (triangles of both batch
    lists), mNumBatches (both lists), mVertexStart, mVertexCount, mTextureAtlasWidth,
    mTextureAtlasHeight, f32 mPixelSize, f32 mDistance, array mBones (u64 bone hashes; vertex
    bone indices point into it)
  T3MeshBatch: bbox, sphere, u32 mBatchUsage (1 deformable, 2 deformable single bone,
    4 double sided, 8 triangle strip), mMinVertIndex, mMaxVertIndex, mBaseIndex, mStartIndex,
    mNumPrimitives, mNumIndices, block texture indices (up to 2 i32, then -1), u32
    mMaterialIndex, u32 mAdjacencyStartIndex

Async section: index buffer 0 (u16: triangles of all mBatches0, then 6 indices per triangle
of edge adjacency), index buffer 1 (u16: mBatches1 triangles), then the vertex buffers.
"""
import struct

import numpy as np

from .binio import Reader, Writer

# T3MeshBatchUsageFlag
USAGE_DEFORMABLE, USAGE_DEFORMABLE_SINGLE, USAGE_DOUBLE_SIDED, USAGE_TRIANGLE_STRIP = 1, 2, 4, 8
FLAG_RIGID = USAGE_DEFORMABLE | USAGE_DEFORMABLE_SINGLE    # 3: every vertex on one bone
FLAG_SKINNED = USAGE_DEFORMABLE                            # 1
NULL_HANDLE = 0x2ED7496AD9087E6D          # empty Handle<T3Texture>
TEXTURE_HANDLE_TYPE = 0x52A09151F1C3F2C7  # Handle<T3Texture>
TEX_KEYS = {
    0x8648FA82D1DBEE1A: 'diffuse',
    0x1E3F6B9F2550389D: 'normal',
    0x4930B970A7FD511F: 'detail',
    0xFF787A61EAC8A5B5: 'ink',
    0xD5B57775DB361670: 'specular',
}
KEY_OF_SLOT = {v: k for k, v in TEX_KEYS.items()}

# GFXPlatformVertexAttribute
A_POS, A_NORMAL, A_TANGENT, A_WEIGHTS, A_BONES, A_COLOR, A_UV = 0, 1, 2, 3, 4, 5, 6
ATTRIBUTE_NAMES = ['Position', 'Normal', 'Tangent', 'BlendWeight', 'BlendIndex', 'Color',
                   'TexCoord']

# GFXPlatformFormat
GFX_FORMATS = [
    'None', 'F32', 'F32x2', 'F32x3', 'F32x4', 'F16x2', 'F16x4', 'S32', 'U32', 'S32x2',
    'U32x2', 'S32x3', 'U32x3', 'S32x4', 'U32x4', 'S16', 'U16', 'S16x2', 'U16x2', 'S16x4',
    'U16x4', 'SN16', 'UN16', 'SN16x2', 'UN16x2', 'SN16x4', 'UN16x4', 'S8', 'U8', 'S8x2',
    'U8x2', 'S8x4', 'U8x4', 'SN8', 'UN8', 'SN8x2', 'UN8x2', 'SN8x4', 'UN8x4',
    'SN10_SN11_SN11', 'SN10x3_SN2', 'UN10x3_UN2', 'D3DCOLOR']
FMT = {n: i for i, n in enumerate(GFX_FORMATS)}
F_UNORM16X4, F_WEIGHTS1010102, F_U8X4, F_SNORM8X4, F_UNORM8X4, F_FLOAT2 = \
    FMT['UN16x4'], FMT['UN10x3_UN2'], FMT['U8x4'], FMT['SN8x4'], FMT['UN8x4'], FMT['F32x2']

# (numpy dtype, components, normalisation) of the simple formats
_SIMPLE = {
    'F32': ('<f4', 1, None), 'F32x2': ('<f4', 2, None), 'F32x3': ('<f4', 3, None),
    'F32x4': ('<f4', 4, None), 'F16x2': ('<f2', 2, None), 'F16x4': ('<f2', 4, None),
    'S32': ('<i4', 1, None), 'U32': ('<u4', 1, None), 'S32x2': ('<i4', 2, None),
    'U32x2': ('<u4', 2, None), 'S32x3': ('<i4', 3, None), 'U32x3': ('<u4', 3, None),
    'S32x4': ('<i4', 4, None), 'U32x4': ('<u4', 4, None), 'S16': ('<i2', 1, None),
    'U16': ('<u2', 1, None), 'S16x2': ('<i2', 2, None), 'U16x2': ('<u2', 2, None),
    'S16x4': ('<i2', 4, None), 'U16x4': ('<u2', 4, None),
    'SN16': ('<i2', 1, 32767.0), 'UN16': ('<u2', 1, 65535.0), 'SN16x2': ('<i2', 2, 32767.0),
    'UN16x2': ('<u2', 2, 65535.0), 'SN16x4': ('<i2', 4, 32767.0), 'UN16x4': ('<u2', 4, 65535.0),
    'S8': ('i1', 1, None), 'U8': ('u1', 1, None), 'S8x2': ('i1', 2, None),
    'U8x2': ('u1', 2, None), 'S8x4': ('i1', 4, None), 'U8x4': ('u1', 4, None),
    'SN8': ('i1', 1, 127.0), 'UN8': ('u1', 1, 255.0), 'SN8x2': ('i1', 2, 127.0),
    'UN8x2': ('u1', 2, 255.0), 'SN8x4': ('i1', 4, 127.0), 'UN8x4': ('u1', 4, 255.0),
    'D3DCOLOR': ('u1', 4, 255.0),
}


def format_stride(fmt):
    name = GFX_FORMATS[fmt] if 0 <= fmt < len(GFX_FORMATS) else None
    if name in _SIMPLE:
        dt, n, _ = _SIMPLE[name]
        return np.dtype(dt).itemsize * n
    if name in ('SN10_SN11_SN11', 'SN10x3_SN2', 'UN10x3_UN2'):
        return 4
    return 0


def is_tds(data):
    return data[:4] == b'6VSM'


def _sphere(r):
    n = r.u32()
    if n != 20:
        raise ValueError('Unexpected sphere block size %d at 0x%X' % (n, r.p - 4))
    return r.fs(4)


def _wsphere(w, s):
    w.u32(20)
    w.fs([float(x) for x in s])


def _array(r, read_one):
    """Telltale DCArray: u32 capacity (byte size incl. these 8 bytes), u32 length, items."""
    end = r.p + r.u32()
    items = [read_one(r) for _ in range(r.u32())]
    if r.p != end:
        raise ValueError('array size mismatch at 0x%X' % r.p)
    return items


def _warray(w, items, write_one):
    p = w.begin_block()
    w.u32(len(items))
    for it in items:
        write_one(w, it)
    w.end_block(p)


def _raw_block(r):
    n = r.peek_u32()
    return r.raw(n)


class Batch:
    """T3MeshBatch."""

    def read(self, r):
        self.bbox = r.fs(6)
        self.sphere = _sphere(r)
        self.flags = r.u32()                       # mBatchUsage
        self.vmin, self.vmax, self.vstart, self.istart, self.ntri, self.nidx = \
            [r.u32() for _ in range(6)]            # min/max vert, base index, start, prims, indices
        self.extra = r.block()                     # texture indices block (i32 ..., -1)
        self.group = r.u32()                       # mMaterialIndex
        self.adj = r.i32()                         # mAdjacencyStartIndex
        return self

    @property
    def texture_indices(self):
        vals = [struct.unpack_from('<i', self.extra, 4 * k)[0]
                for k in range(len(self.extra) // 4)]
        return [v for v in vals if v != -1]

    def write(self, w):
        w.fs(self.bbox)
        _wsphere(w, self.sphere)
        w.u32(self.flags)
        for v in (self.vmin, self.vmax, self.vstart, self.istart, self.ntri, self.nidx):
            w.u32(v)
        w.block(self.extra)
        w.u32(self.group)
        w.i32(self.adj)

    def copy(self):
        b = Batch()
        b.__dict__.update(self.__dict__)
        b.bbox = list(self.bbox)
        b.sphere = list(self.sphere)
        return b


class Material:
    """An internal resource: a material property set (copy of a material .prop)."""

    def __init__(self, mhash, thash, body):
        self.hash = mhash
        self.type_hash = thash
        self.body = bytes(body)

    def _tex_param(self):
        i = self.body.find(struct.pack('<Q', TEXTURE_HANDLE_TYPE))
        if i < 0:
            return None, 0
        return i + 12, struct.unpack_from('<I', self.body, i + 8)[0]

    def textures(self):
        """{slot name or key hash: texture hash} (empty handles left out)."""
        p, n = self._tex_param()
        out = {}
        if p is None:
            return out
        for k in range(n):
            key, val = struct.unpack_from('<QQ', self.body, p + 16 * k)
            if val != NULL_HANDLE:
                out[TEX_KEYS.get(key, key)] = val
        return out

    def set_texture(self, slot, tex_hash):
        """Replace the handle of an existing texture parameter. Returns True if found."""
        key = KEY_OF_SLOT.get(slot, slot)
        p, n = self._tex_param()
        if p is None:
            return False
        b = bytearray(self.body)
        for k in range(n):
            kk = struct.unpack_from('<Q', b, p + 16 * k)[0]
            if kk == key:
                struct.pack_into('<Q', b, p + 16 * k + 8, tex_hash)
                self.body = bytes(b)
                return True
        return False


class Group:
    """T3MeshMaterial (76 bytes): what a batch's mMaterialIndex refers to.

    mat_hash = mMaterialPropertySetHandle (the internal resource), hash2 = mBaseMaterialName
    (hash of the material's name), zero = mLegacyRenderTextureProperty, tail = mFlags."""

    def read(self, r):
        hb = r.block()
        self.mat_hash = struct.unpack_from('<Q', hb)[0]
        self.hash2 = r.u64()
        self.zero = r.u64()
        self.bbox = r.fs(6)
        self.sphere = _sphere(r)
        self.tail = r.u32()
        return self

    base_material_name = property(lambda s: s.hash2)
    legacy_render_texture_property = property(lambda s: s.zero)

    def write(self, w):
        w.block(struct.pack('<Q', self.mat_hash))
        w.u64(self.hash2)
        w.u64(self.zero)
        w.fs(self.bbox)
        _wsphere(w, self.sphere)
        w.u32(self.tail)


class BoneBounds:
    """T3MeshBoneEntry (56 bytes)."""

    def read(self, r):
        self.hash = r.u64()
        self.bbox = r.fs(6)
        self.sphere = _sphere(r)
        self.count = r.u32()                       # mNumVerts
        return self

    def write(self, w):
        w.u64(self.hash)
        w.fs(self.bbox)
        _wsphere(w, self.sphere)
        w.u32(self.count)


class LocalTransform:
    """T3MeshLocalTransformEntry: Transform (block: quaternion xyzw, translation) + u32
    mCameraFacingType."""

    def read(self, r):
        r.u32()
        self.rotation = r.fs(4)
        self.translation = r.fs(3)
        self.camera_facing = r.u32()
        return self

    def write(self, w):
        w.u32(32)
        w.fs(self.rotation)
        w.fs(self.translation)
        w.u32(self.camera_facing)


class EffectPreloadEntry:
    """T3MeshEffectPreloadEntry: i32 mEffectType, block mStaticEffectFeatures (3 u32),
    u64 mMaterialCRC, array mDynamicEffectFeatures (block (BitSetBase<1> features), u32
    priority)."""

    def read(self, r):
        self.effect_type = r.i32()
        r.u32()
        self.static_features = [r.u32() for _ in range(3)]
        self.material_crc = r.u64()
        self.dynamic = _array(r, lambda r_: (struct.unpack('<I', r_.block()[:4])[0], r_.u32()))
        return self

    def write(self, w):
        w.i32(self.effect_type)
        w.u32(16)
        for v in self.static_features:
            w.u32(v)
        w.u64(self.material_crc)
        def one(w_, d):
            w_.block(struct.pack('<I', d[0]))
            w_.u32(d[1])
        _warray(w, self.dynamic, one)


class EffectPreload:
    """T3MeshEffectPreload: u32 mEffectQuality, array entries, u32 mTotalEffectCount."""

    def read(self, r):
        self.quality = r.u32()
        self.entries = _array(r, lambda r_: EffectPreloadEntry().read(r_))
        self.total = r.u32()
        return self

    def write(self, w):
        w.u32(self.quality)
        _warray(w, self.entries, lambda w_, e: e.write(w_))
        w.u32(self.total)


class LOD:
    """T3MeshLOD. info = [mFlags, mVertexStateIndex, mNumPrimitives, mNumBatches, mVertexStart,
    mVertexCount, mTextureAtlasWidth, mTextureAtlasHeight, mPixelSize, mDistance] (the last
    two are f32, kept as their u32 bits)."""

    INFO_NAMES = ['flags', 'vertex_state_index', 'num_primitives', 'num_batches',
                  'vertex_start', 'vertex_count', 'texture_atlas_width',
                  'texture_atlas_height', 'pixel_size', 'distance']

    def read(self, r):
        self.batches = _array(r, lambda r_: Batch().read(r_))
        self.shadow = _array(r, lambda r_: Batch().read(r_))
        self.info_flags = r.block()                # mVertexStreams
        self.bbox = r.fs(6)
        self.sphere = _sphere(r)
        self.info = [r.u32() for _ in range(10)]
        self.bones = _array(r, lambda r_: r_.u64())
        return self

    def write(self, w):
        _warray(w, self.batches, lambda w_, b: b.write(w_))
        _warray(w, self.shadow, lambda w_, b: b.write(w_))
        w.block(self.info_flags)
        w.fs(self.bbox)
        _wsphere(w, self.sphere)
        for v in self.info:
            w.u32(v)
        _warray(w, self.bones, lambda w_, h: w_.u64(h))

    @property
    def pixel_size(self):
        return struct.unpack('<f', struct.pack('<I', self.info[8]))[0]

    @property
    def distance(self):
        return struct.unpack('<f', struct.pack('<I', self.info[9]))[0]


class TDSMesh:
    @classmethod
    def from_file(cls, path):
        with open(path, 'rb') as f:
            return cls.from_bytes(f.read())

    @classmethod
    def from_bytes(cls, data):
        m = cls()
        m._parse(data)
        return m

    # ------------------------------------------------------------------ parse
    def _parse(self, d):
        if d[:4] != b'6VSM':
            raise ValueError('Not a Definitive Series mesh')
        ds, dbg, asz, nc = struct.unpack_from('<IIII', d, 4)
        start = 20 + nc * 12
        self.header = bytes(d[:start])
        r = Reader(d, start)
        nb = r.block()
        n = struct.unpack_from('<I', nb)[0]
        self.name = nb[4:4 + n].decode('latin-1')
        self.pre = r.raw(0x15)                      # see version ... lod_param_crc below
        self.materials = []
        for _ in range(r.u32()):
            mh = r.u64()
            th = r.u64()
            body = _raw_block(r)
            self.materials.append(Material(mh, th, body))
        # mToolProps block: 0 in shipped files, else a block of that many bytes
        tp = r.u32()
        self.tool_props = struct.pack('<I', tp) + (r.raw(tp - 4) if tp >= 4 else b'')
        self.has_occlusion = r.raw(1)
        self.occlusion = _raw_block(r) if self.has_occlusion == b'1' else b''
        fp = r.p
        if fp + r.u32() != start + ds:
            raise ValueError('T3MeshData block size does not reach the end of the header')
        self.lods = _array(r, lambda r_: LOD().read(r_))
        self.textures_array = _raw_block(r)         # mTextures (empty in the samples)
        self.groups = _array(r, lambda r_: Group().read(r_))
        self.material_overrides = _raw_block(r)
        self.bone_bounds = _array(r, lambda r_: BoneBounds().read(r_))
        self.local_transforms = _array(r, lambda r_: LocalTransform().read(r_))
        mr = r.raw(40)                              # T3MaterialRequirements
        self.material_requirements = list(struct.unpack('<10I', mr))
        self.vertex_streams = r.block()             # mVertexStreams
        self.bbox = r.fs(6)
        self.sphere = _sphere(r)
        self.endian_type = r.u32()
        self.pos_scale = r.fs(3)
        self.pos_wscale = r.fs(3)
        self.pos_offset = r.fs(3)
        self.lightmap_texel_area = r.f32()
        self.property_key_base = r.u64()
        self.num_verts = r.u32()
        self.vflags = r.u32()                       # mFlags
        self.mesh_preload = _array(r, lambda r_: EffectPreload().read(r_))
        self.unknown1 = r.u32()
        self.unknown2 = r.u32()
        self.vertex_count_per_instance = r.u32()
        nib = r.u32()
        nvb = r.u32()
        nat = r.u32()
        self.attrs = [[r.u32() for _ in range(5)] for _ in range(nat)]
        self.face_buffers = [[r.u32() for _ in range(5)] for _ in range(nib)]
        self.vertex_buffers = [[r.u32() for _ in range(5)] for _ in range(nvb)]
        if r.p != start + ds:
            raise ValueError('Default section size mismatch (%d bytes left)' % (start + ds - r.p))
        # async buffers
        p = start + ds
        self.index_buffers = []
        for fb in self.face_buffers:
            n, s = fb[3], fb[4]
            self.index_buffers.append(np.frombuffer(d, np.uint16 if s == 2 else np.uint32, n, p).copy())
            p += n * s
        self.vb_data = []
        for vb in self.vertex_buffers:
            n = vb[3] * vb[4]
            self.vb_data.append(bytes(d[p:p + n]))
            p += n
        self.tail = bytes(d[p:])

    # header fields kept together in `pre`
    version = property(lambda s: struct.unpack_from('<I', s.pre, 0)[0])
    lightmap_global_scale = property(lambda s: struct.unpack_from('<f', s.pre, 5)[0])
    lightmap_texcoord_version = property(lambda s: struct.unpack_from('<I', s.pre, 9)[0])
    lod_param_crc = property(lambda s: struct.unpack_from('<Q', s.pre, 13)[0])

    # ------------------------------------------------------------------ write
    def to_bytes(self):
        w = Writer()
        nm = self.name.encode('latin-1')
        w.block(struct.pack('<I', len(nm)) + nm)
        w.raw(self.pre)
        w.u32(len(self.materials))
        for m in self.materials:
            w.u64(m.hash)
            w.u64(m.type_hash)
            w.raw(m.body)
        w.raw(self.tool_props)
        w.raw(self.has_occlusion)
        w.raw(self.occlusion)
        data_field = len(w.b)
        w.u32(0)
        _warray(w, self.lods, lambda w_, L: L.write(w_))
        w.raw(self.textures_array)
        _warray(w, self.groups, lambda w_, g: g.write(w_))
        w.raw(self.material_overrides)
        _warray(w, self.bone_bounds, lambda w_, b: b.write(w_))
        _warray(w, self.local_transforms, lambda w_, t: t.write(w_))
        w.raw(struct.pack('<10I', *self.material_requirements))
        w.block(self.vertex_streams)
        w.fs(self.bbox)
        _wsphere(w, self.sphere)
        w.u32(self.endian_type)
        w.fs(self.pos_scale)
        w.fs(self.pos_wscale)
        w.fs(self.pos_offset)
        w.f32(self.lightmap_texel_area)
        w.u64(self.property_key_base)
        w.u32(self.num_verts)
        w.u32(self.vflags)
        _warray(w, self.mesh_preload, lambda w_, e: e.write(w_))
        w.u32(self.unknown1)
        w.u32(self.unknown2)
        w.u32(self.vertex_count_per_instance)
        w.u32(len(self.face_buffers))
        w.u32(len(self.vertex_buffers))
        w.u32(len(self.attrs))
        for lst in (self.attrs, self.face_buffers, self.vertex_buffers):
            for e in lst:
                for v in e:
                    w.u32(v)
        default = bytearray(w.bytes())
        struct.pack_into('<I', default, data_field, len(default) - data_field)
        a = bytearray()
        for ib, fb in zip(self.index_buffers, self.face_buffers):
            a += np.asarray(ib, np.uint16 if fb[4] == 2 else np.uint32).tobytes()
        for vb in self.vb_data:
            a += vb
        a += self.tail
        h = bytearray(self.header)
        struct.pack_into('<III', h, 4, len(default), 0, len(a))
        return bytes(h) + bytes(default) + bytes(a)

    def save(self, path):
        with open(path, 'wb') as f:
            f.write(self.to_bytes())

    def describe(self):
        """Readable summary of the header fields (for reports and debugging)."""
        lines = ['%s: version %d, %d vertices, %d LOD(s), %d material(s), %d bone(s)'
                 % (self.name, self.version, self.num_verts, len(self.lods), len(self.groups),
                    len(self.bone_bounds))]
        for i, L in enumerate(self.lods):
            lines.append('  LOD %d: %d draw + %d shadow batches, %d triangles (both), '
                         '%d vertices, pixel size %g, distance %g'
                         % (i, len(L.batches), len(L.shadow), L.info[2], L.info[5],
                            L.pixel_size, L.distance))
        for typ, fmt, layer, buf, off in self.attrs:
            lines.append('  attribute %s[%d]: %s (buffer %d, stride %d)'
                         % (ATTRIBUTE_NAMES[typ] if typ < len(ATTRIBUTE_NAMES) else typ, layer,
                            GFX_FORMATS[fmt] if fmt < len(GFX_FORMATS) else fmt, buf,
                            self.vertex_buffers[buf][4]))
        lines.append('  vertex streams 0x%08X, mesh flags 0x%X, %d effect preload(s), '
                     'occlusion data: %s' % (struct.unpack_from('<I', self.vertex_streams)[0],
                                             self.vflags, len(self.mesh_preload),
                                             'yes' if self.has_occlusion == b'1' else 'no'))
        return '\n'.join(lines)

    # ------------------------------------------------------------ geometry
    def material_of_group(self, gi):
        h = self.groups[gi].mat_hash
        for i, m in enumerate(self.materials):
            if m.hash == h:
                return i
        return -1

    def triangles(self, lod=0):
        """[(group index, flags, (n,3) int array)] for every batch."""
        L = self.lods[lod]
        ib = self.index_buffers[0]
        out = []
        for b in L.batches:
            t = ib[b.istart:b.istart + b.nidx].astype(np.int64).reshape(-1, 3) + b.vstart
            out.append((b.group, b.flags, t))
        return out

    def shadow_groups(self, lod=0):
        return sorted({b.group for b in self.lods[lod].shadow})

    @staticmethod
    def _key(typ, layer):
        if typ == A_POS:
            return 'position'
        if typ == A_NORMAL:
            return 'normal' if layer == 0 else 'normal%d' % (layer + 1)
        if typ == A_TANGENT:
            return 'tangent'
        if typ == A_WEIGHTS:
            return 'weights'
        if typ == A_BONES:
            return 'bones'
        if typ == A_COLOR:
            return 'color%d' % layer
        if typ == A_UV:
            return 'uv%d' % layer
        return 'attr%d_%d' % (typ, layer)

    def decode_vertices(self):
        """dict: name -> array. Names: position, normal, tangent, normal2, color1, uv0, uv1 ...,
        weights (n,4, largest first), bones (n,4 indices into the LOD's bone list).

        Formats (GFXPlatformFormat) are read generically; positions are
        `value * mPositionScale + mPositionOffset` for every position format."""
        nv = self.num_verts
        out = {}
        for typ, fmt, layer, buf, off in self.attrs:
            stride = self.vertex_buffers[buf][4]
            raw = np.frombuffer(self.vb_data[buf], np.uint8).reshape(nv, stride)
            name = GFX_FORMATS[fmt] if 0 <= fmt < len(GFX_FORMATS) else None
            if name in _SIMPLE:
                dt, n, norm = _SIMPLE[name]
                size = np.dtype(dt).itemsize * n
                a = np.ascontiguousarray(raw[:, off:off + size]).view(dt).reshape(nv, n)
                a = a.astype(np.float64)
                if norm:
                    a = a / norm
                    if np.dtype(dt).kind == 'i':
                        a = np.maximum(a, -1.0)
            elif name == 'UN10x3_UN2':
                v = np.ascontiguousarray(raw[:, off:off + 4]).view('<u4').ravel().astype(np.int64)
                x, y, z, w = v & 0x3FF, (v >> 10) & 0x3FF, (v >> 20) & 0x3FF, v >> 30
                if typ == A_WEIGHTS:
                    # weights 2-4 (largest first); the first is 1 - the rest
                    w2 = (x / 1023.0) / 8.0 + w / 8.0
                    w3 = (y / 1023.0) / 3.0
                    w4 = (z / 1023.0) / 4.0
                    a = np.stack([1.0 - w2 - w3 - w4, w2, w3, w4], 1)
                else:
                    a = np.stack([x / 1023.0, y / 1023.0, z / 1023.0, w / 3.0], 1)
                    if typ == A_POS:
                        # untested (no sample uses it): the 2-bit w scales mPositionWScale
                        a[:, :3] += a[:, 3:4] * np.array(self.pos_wscale)
            else:
                continue
            if typ == A_POS:
                a = a[:, :3] * np.array(self.pos_scale) + np.array(self.pos_offset)
            elif typ == A_BONES:
                a = np.round(a).astype(np.int64)
            out[self._key(typ, layer)] = a
        return out

    def encode_vertices(self, v):
        """Rewrites all vertex buffers from the dict returned by decode_vertices (same keys,
        new vertex count). Missing attributes are zero."""
        pos = np.asarray(v['position'], np.float64)
        nv = len(pos)
        lo = pos.min(0)
        hi = pos.max(0)
        pfmt = next((GFX_FORMATS[a[1]] for a in self.attrs if a[0] == A_POS), 'UN16x4')
        if pfmt.startswith('F32'):
            scale, lo = np.ones(3), np.zeros(3)        # floats stored as they are
        else:
            scale = np.where(hi - lo > 1e-12, hi - lo, 1.0)
            self.pos_wscale = [0.0, 0.0, 0.0]
        self.pos_scale = [float(x) for x in scale]
        self.pos_offset = [float(x) for x in lo]
        self.num_verts = nv
        for vb in self.vertex_buffers:
            vb[3] = nv
        bufs = [np.zeros((nv, vb[4]), np.uint8) for vb in self.vertex_buffers]
        for typ, fmt, layer, buf, off in self.attrs:
            a = v.get(self._key(typ, layer))
            if a is None:
                continue
            a = np.asarray(a, np.float64)
            if a.ndim == 1:
                a = a[:, None]
            name = GFX_FORMATS[fmt] if 0 <= fmt < len(GFX_FORMATS) else None
            if typ == A_POS:
                a = (pos - lo) / scale
            if name in _SIMPLE:
                dt, n, norm = _SIMPLE[name]
                b = np.zeros((nv, n), np.float64)
                b[:, :min(n, a.shape[1])] = a[:, :n]
                if norm:
                    signed = np.dtype(dt).kind == 'i'
                    b = np.clip(b, -1.0 if signed else 0.0, 1.0) * norm
                if np.dtype(dt).kind in 'iu':
                    info = np.iinfo(dt)
                    b = np.clip(np.round(b), info.min, info.max)
                data = b.astype(dt).view(np.uint8).reshape(nv, -1)
            elif name == 'UN10x3_UN2':
                if typ == A_WEIGHTS:
                    data = pack_weights(a).view(np.uint8).reshape(nv, 4)
                else:
                    q = np.clip(np.round(a[:, :3] * 1023.0), 0, 1023).astype(np.uint32)
                    vals = q[:, 0] | (q[:, 1] << 10) | (q[:, 2] << 20)
                    data = vals.astype('<u4').view(np.uint8).reshape(nv, 4)
            else:
                continue
            bufs[buf][:, off:off + data.shape[1]] = data
        self.vb_data = [b.tobytes() for b in bufs]

    def uv_layers(self):
        return sorted(a[2] for a in self.attrs if a[0] == A_UV)

    def add_uv_layer(self, layer):
        """Add a float2 UV layer (its own vertex buffer, like the game's UV layers)."""
        if layer in self.uv_layers():
            return
        tpl = next((self.vertex_buffers[a[3]] for a in self.attrs if a[0] == A_UV), None)
        vb = list(tpl) if tpl else [0, F_FLOAT2, 9, self.num_verts, 8]
        vb[1], vb[3], vb[4] = F_FLOAT2, self.num_verts, 8
        self.vertex_buffers.append(vb)
        self.vb_data.append(bytes(self.num_verts * 8))
        self.attrs.append([A_UV, F_FLOAT2, layer, len(self.vertex_buffers) - 1, 0])
        # mVertexStreams: one bit per attribute present; the game's two UV layers are bits
        # 28 and 29, so layer k is taken to be bit 28 + k (inferred, not confirmed)
        bit = 1 << (28 + layer)
        self.vertex_streams = struct.pack('<I', struct.unpack_from('<I', self.vertex_streams)[0] | bit)
        for L in self.lods:
            L.info_flags = struct.pack('<I', struct.unpack_from('<I', L.info_flags)[0] | bit)

    # ------------------------------------------------------------- rebuild
    def rebuild(self, verts, group_tris, shadow_groups, bone_hashes=None):
        """Replace the geometry of LOD 0.

        verts: dict as from decode_vertices (bones index into bone_hashes)
        group_tris: {group index: (n,3) triangles}
        shadow_groups: group indices that cast shadows
        bone_hashes: the bone list (default: keep)."""
        self.encode_vertices(verts)
        # lower LODs would point at the old buffers: only LOD 0 is written
        self.lods = self.lods[:1]
        self.face_buffers = self.face_buffers[:2]
        pos = np.asarray(verts['position'], np.float64)
        W = np.asarray(verts.get('weights', np.zeros((len(pos), 4))), np.float64)
        B = np.asarray(verts.get('bones', np.zeros((len(pos), 4))), np.int64)
        L = self.lods[0]
        if bone_hashes is not None:
            L.bones = list(bone_hashes)
        template = {}
        for b in L.batches:
            template.setdefault((b.group, b.flags), b)
            template.setdefault(b.group, b)
        any_tpl = L.batches[0] if L.batches else None
        # rigid: every corner on the same single bone
        single = (W[:, 1:] <= 0).all(1)
        batches = []
        idx = []
        cursor = 0
        for g in sorted(group_tris):
            tris = np.asarray(group_tris[g], np.int64).reshape(-1, 3)
            if len(tris) == 0:
                continue
            rig = single[tris].all(1) & (B[tris[:, 0], 0] == B[tris[:, 1], 0]) & \
                (B[tris[:, 0], 0] == B[tris[:, 2], 0])
            for flags, sel in ((FLAG_RIGID, rig), (FLAG_SKINNED, ~rig)):
                t = tris[sel]
                if len(t) == 0:
                    continue
                tpl = template.get((g, flags)) or template.get(g) or any_tpl
                b = tpl.copy()
                b.flags = flags
                b.group = g
                b.vstart = 0
                b.vmin = int(t.min())
                b.vmax = int(t.max())
                b.istart = cursor
                b.ntri = len(t)
                b.nidx = len(t) * 3
                b.bbox, b.sphere = bounds(pos[np.unique(t)])
                cursor += b.nidx
                batches.append(b)
                idx.append(t.ravel())
        main = np.concatenate(idx) if idx else np.zeros(0, np.int64)
        if len(pos) > 0xFFFF:
            raise ValueError('Too many vertices (%d) for 16-bit indices' % len(pos))
        adj = adjacency(main.reshape(-1, 3), pos)
        for b in batches:
            b.adj = len(main) + 2 * b.istart
        shadow = []
        sidx = []
        cur = 0
        for b in batches:
            if b.group not in shadow_groups:
                continue
            s = b.copy()
            s.adj = 0
            s.istart = cur
            sidx.append(main[b.istart:b.istart + b.nidx])
            cur += b.nidx
            shadow.append(s)
        L.batches = batches
        L.shadow = shadow
        self.index_buffers = [np.concatenate([main, adj.ravel()]).astype(np.uint16),
                              (np.concatenate(sidx) if sidx else np.zeros(0)).astype(np.uint16)]
        self.face_buffers[0][3] = len(self.index_buffers[0])
        self.face_buffers[1][3] = len(self.index_buffers[1])
        # totals: triangles (main + shadow), batches (main + shadow), vertices
        L.info[2] = (len(main) + cur) // 3
        L.info[3] = len(batches) + len(shadow)
        L.info[5] = len(pos)
        used = np.unique(main) if len(main) else np.arange(len(pos))
        self.bbox, self.sphere = bounds(pos[used])
        L.bbox, L.sphere = list(self.bbox), list(self.sphere)
        # material groups: bbox grown from the origin (as the game's files have it),
        # sphere of the group's first batch
        for gi, g in enumerate(self.groups):
            bs = [b for b in batches if b.group == gi]
            if not bs:
                continue
            mn = np.minimum(0.0, np.min([b.bbox[:3] for b in bs], 0))
            mx = np.maximum(0.0, np.max([b.bbox[3:] for b in bs], 0))
            g.bbox = [float(x) for x in list(mn) + list(mx)]
            g.sphere = list(bs[0].sphere)
        # per-bone bounds of the vertices each bone moves
        old = {bb.hash: bb for bb in self.bone_bounds}
        new = []
        for bi, h in enumerate(L.bones):
            e = old.get(h)
            if e is None:
                e = BoneBounds()
                e.hash = h
                e.bbox = [0.0] * 6
                e.sphere = [0.0] * 4
                e.count = 0
            m = ((B == bi) & (W > 0)).any(1)
            m[np.setdiff1d(np.arange(len(pos)), used)] = False
            e.count = int(m.sum())
            if e.count:
                e.bbox, e.sphere = bounds(pos[m])
            else:
                e.bbox = [0.0] * 6
                e.sphere = [0.0] * 4
            new.append(e)
        self.bone_bounds = new


def bounds(p):
    p = np.asarray(p, np.float64)
    if len(p) == 0:
        return [0.0] * 6, [0.0] * 4
    lo = p.min(0)
    hi = p.max(0)
    c = (lo + hi) / 2.0
    r = float(np.sqrt(((p - c) ** 2).sum(1).max()))
    return [float(x) for x in list(lo) + list(hi)], [float(c[0]), float(c[1]), float(c[2]), r]


def pack_weights(W):
    """(n,4) weights, largest first -> packed u32 (w1 is implied as 1 - the rest)."""
    W = np.asarray(W, np.float64)
    n = len(W)
    Wp = np.zeros((n, 4))
    Wp[:, :W.shape[1]] = W[:, :4]
    s = Wp.sum(1, keepdims=True)
    Wp = np.where(s > 0, Wp / np.maximum(s, 1e-12), [[1, 0, 0, 0]])
    w2 = np.clip(Wp[:, 1], 0, 0.5) * 8.0
    hi = np.clip(np.floor(w2), 0, 3)
    lo = np.round((w2 - hi) * 1023.0)
    over = lo > 1023
    lo[over] = 0
    hi[over] += 1
    hi = np.clip(hi, 0, 3)
    a3 = np.clip(np.round(np.clip(Wp[:, 2], 0, 1 / 3.0) * 3.0 * 1023.0), 0, 1023)
    a4 = np.clip(np.round(np.clip(Wp[:, 3], 0, 0.25) * 4.0 * 1023.0), 0, 1023)
    v = lo.astype(np.uint32) | (a3.astype(np.uint32) << 10) | (a4.astype(np.uint32) << 20) | \
        (hi.astype(np.uint32) << 30)
    return v.astype(np.uint32)


def adjacency(tris, pos):
    """6 indices per triangle: corner, opposite vertex of the neighbour across the edge
    corner->next (or the triangle's own third vertex on open edges). Edges are matched by
    position over the whole mesh; each edge pairs with one neighbour."""
    tris = np.asarray(tris, np.int64).reshape(-1, 3)
    n = len(tris)
    res = np.zeros((n, 6), np.int64)
    if n == 0:
        return res
    _, K = np.unique(np.round(np.asarray(pos, np.float64), 7), axis=0, return_inverse=True)
    K = K.ravel()
    edges = {}
    for t in range(n):
        a, b, c = tris[t]
        for j, (u, v, w) in enumerate(((a, b, c), (b, c, a), (c, a, b))):
            edges.setdefault((K[u], K[v]), []).append((t, j, w))
    done = set()
    for t in range(n):
        a, b, c = tris[t]
        for j, (u, v, w) in enumerate(((a, b, c), (b, c, a), (c, a, b))):
            res[t, 2 * j] = u
            if (t, j) in done:
                continue
            cand = None
            for x in edges.get((K[v], K[u]), ()):
                if x[0] != t and (x[0], x[1]) not in done:
                    cand = x
                    break
            if cand is not None:
                t2, j2, w2 = cand
                res[t, 2 * j + 1] = w2
                res[t2, 2 * j2 + 1] = w
                done.add((t2, j2))
            else:
                res[t, 2 * j + 1] = w
            done.add((t, j))
    return res
