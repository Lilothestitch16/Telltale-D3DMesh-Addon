"""Reader/writer for The Walking Dead: The Telltale Definitive Series .d3dmesh (MSV6, v55).

Layout of the default section (all little-endian):

  name block (u32 size, string), 0x15 bytes (kept)
  materials: u32 count, count x (u64 material hash, u64 type hash, block: PropertySet)
  u32 0, u8 '0', u32 offset from this field to the async data
  block LODs: u32 count, per LOD
      block batches:        u32 count, count x Batch      (all triangles, by material)
      block shadow batches: u32 count, count x Batch      (casting materials only)
      block flags, bbox 6f, sphere, 10 u32 (tri total, batch total, vertex count ...)
      block bones: u32 count, count x u64 bone hash      (vertex bone indices point here)
  block (empty), block material groups (batch.mat indexes these), block (empty),
  block bone bounds, block (empty), block 8 x u32 (kept)
  block flags, bbox 6f, sphere, u32, position scale 3f, 3f, position offset 3f, u32, u64
  u32 vertex count, u32 vertex flags, block (kept), u32 uv clamp count + entries (kept)
  u32, u32, u32 face buffer count, u32 attribute count, u32 vertex buffer count,
  attributes 5 u32 each, face buffers 5 u32 each, vertex buffers 5 u32 each

Async section: index buffer 0 (u16: triangles of all batches, then 6 indices per triangle of
adjacency), index buffer 1 (u16: shadow triangles), then the vertex buffers in order.

Batch: bbox 6f, sphere, u32 flags (3 = every vertex on one bone, 1 = skinned), u32 vmin,
vmax, vstart, istart, ntri, nidx, block (kept), u32 group, i32 adjacency start.
"""
import struct

import numpy as np

from .binio import Reader, Writer

FLAG_RIGID, FLAG_SKINNED = 3, 1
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

# vertex attribute types / formats
A_POS, A_NORMAL, A_TANGENT, A_WEIGHTS, A_BONES, A_COLOR, A_UV = 0, 1, 2, 3, 4, 5, 6
F_UNORM16X4, F_WEIGHTS1010102, F_U8X4, F_SNORM8X4, F_UNORM8X4, F_FLOAT2 = 26, 41, 32, 37, 38, 2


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


class Batch:
    def read(self, r):
        self.bbox = r.fs(6)
        self.sphere = _sphere(r)
        self.flags = r.u32()
        self.vmin, self.vmax, self.vstart, self.istart, self.ntri, self.nidx = \
            [r.u32() for _ in range(6)]
        self.extra = r.block()
        self.group = r.u32()
        self.adj = r.i32()
        return self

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
    """Material group: what a batch's `group` index refers to."""

    def read(self, r):
        hb = r.block()
        self.mat_hash = struct.unpack_from('<Q', hb)[0]
        self.hash2 = r.u64()
        self.zero = r.u64()
        self.bbox = r.fs(6)
        self.sphere = _sphere(r)
        self.tail = r.u32()
        return self

    def write(self, w):
        w.block(struct.pack('<Q', self.mat_hash))
        w.u64(self.hash2)
        w.u64(self.zero)
        w.fs(self.bbox)
        _wsphere(w, self.sphere)
        w.u32(self.tail)


class BoneBounds:
    def read(self, r):
        self.hash = r.u64()
        self.bbox = r.fs(6)
        self.sphere = _sphere(r)
        self.count = r.u32()
        return self

    def write(self, w):
        w.u64(self.hash)
        w.fs(self.bbox)
        _wsphere(w, self.sphere)
        w.u32(self.count)


class LOD:
    pass


def _raw_block(r):
    n = r.peek_u32()
    return r.raw(n)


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
        self.pre = r.raw(0x15)
        self.materials = []
        for _ in range(r.u32()):
            mh = r.u64()
            th = r.u64()
            body = _raw_block(r)
            self.materials.append(Material(mh, th, body))
        self.post_mats = r.raw(5)
        fp = r.p
        async_start = fp + r.u32()
        if async_start != start + ds:
            raise ValueError('Unexpected async offset')
        s3 = r.p + r.u32()
        self.lods = []
        for _ in range(r.u32()):
            L = LOD()
            e = r.p + r.u32()
            L.batches = [Batch().read(r) for _ in range(r.u32())]
            r.p = e
            e = r.p + r.u32()
            L.shadow = [Batch().read(r) for _ in range(r.u32())]
            r.p = e
            L.info_flags = r.block()
            L.bbox = r.fs(6)
            L.sphere = _sphere(r)
            L.info = [r.u32() for _ in range(10)]
            e = r.p + r.u32()
            L.bones = [r.u64() for _ in range(r.u32())]
            r.p = e
            self.lods.append(L)
        if r.p != s3:
            raise ValueError('LOD section size mismatch')
        self.sect4 = _raw_block(r)
        e = r.p + r.u32()
        self.groups = [Group().read(r) for _ in range(r.u32())]
        r.p = e
        self.sect6 = _raw_block(r)
        e = r.p + r.u32()
        self.bone_bounds = [BoneBounds().read(r) for _ in range(r.u32())]
        r.p = e
        self.sect8 = _raw_block(r)
        self.sect9 = _raw_block(r)
        self.s10_flags = r.block()
        self.bbox = r.fs(6)
        self.sphere = _sphere(r)
        self.s10_u = r.u32()
        self.pos_scale = r.fs(3)
        self.s10_mid = r.fs(3)
        self.pos_offset = r.fs(3)
        self.s10_u2 = r.u32()
        self.s10_hash = r.u64()
        self.num_verts = r.u32()
        self.vflags = r.u32()
        self.s11a = _raw_block(r)
        nuv = r.u32()
        self.uv_clamps = r.raw(nuv * 20)
        self.nuv_clamps = nuv
        self.extra31 = b''
        if self.vflags == 0x31:
            # extra vertex-cache info (not in the samples): keep it
            p0 = r.p
            r.p += 36
            r.p = r.p + r.u32()
            self.extra31 = bytes(d[p0:r.p])
        self.s12_a = r.u32()
        self.s12_b = r.u32()
        nfb = r.u32()
        nat = r.u32()
        nvb = r.u32()
        self.attrs = [[r.u32() for _ in range(5)] for _ in range(nat)]
        self.face_buffers = [[r.u32() for _ in range(5)] for _ in range(nfb)]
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
        w.raw(self.post_mats)
        async_field = len(w.b)
        w.u32(0)
        s3 = w.begin_block()
        w.u32(len(self.lods))
        for L in self.lods:
            p = w.begin_block()
            w.u32(len(L.batches))
            for b in L.batches:
                b.write(w)
            w.end_block(p)
            p = w.begin_block()
            w.u32(len(L.shadow))
            for b in L.shadow:
                b.write(w)
            w.end_block(p)
            w.block(L.info_flags)
            w.fs(L.bbox)
            _wsphere(w, L.sphere)
            for v in L.info:
                w.u32(v)
            p = w.begin_block()
            w.u32(len(L.bones))
            for h in L.bones:
                w.u64(h)
            w.end_block(p)
        w.end_block(s3)
        w.raw(self.sect4)
        p = w.begin_block()
        w.u32(len(self.groups))
        for g in self.groups:
            g.write(w)
        w.end_block(p)
        w.raw(self.sect6)
        p = w.begin_block()
        w.u32(len(self.bone_bounds))
        for b in self.bone_bounds:
            b.write(w)
        w.end_block(p)
        w.raw(self.sect8)
        w.raw(self.sect9)
        w.block(self.s10_flags)
        w.fs(self.bbox)
        _wsphere(w, self.sphere)
        w.u32(self.s10_u)
        w.fs(self.pos_scale)
        w.fs(self.s10_mid)
        w.fs(self.pos_offset)
        w.u32(self.s10_u2)
        w.u64(self.s10_hash)
        w.u32(self.num_verts)
        w.u32(self.vflags)
        w.raw(self.s11a)
        w.u32(self.nuv_clamps)
        w.raw(self.uv_clamps)
        w.raw(self.extra31)
        w.u32(self.s12_a)
        w.u32(self.s12_b)
        w.u32(len(self.face_buffers))
        w.u32(len(self.attrs))
        w.u32(len(self.vertex_buffers))
        for lst in (self.attrs, self.face_buffers, self.vertex_buffers):
            for e in lst:
                for v in e:
                    w.u32(v)
        default = w.bytes()
        default = bytearray(default)
        struct.pack_into('<I', default, async_field, len(default) - async_field)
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

    def decode_vertices(self):
        """dict: name -> array. Names: position, normal, tangent, normal2, color1, uv0, uv1,
        weights (n,4), bones (n,4)."""
        nv = self.num_verts
        out = {}
        for typ, fmt, layer, buf, off in self.attrs:
            stride = self.vertex_buffers[buf][4]
            raw = np.frombuffer(self.vb_data[buf], np.uint8).reshape(nv, stride)
            if fmt == F_UNORM16X4:
                a = raw[:, off:off + 8].copy().view(np.uint16).astype(np.float64) / 65535.0
            elif fmt == F_WEIGHTS1010102:
                v = raw[:, off:off + 4].copy().view(np.uint32).ravel().astype(np.int64)
                w2 = ((v & 0x3FF) / 1023.0) / 8.0 + (v >> 30) / 8.0
                w3 = (((v >> 10) & 0x3FF) / 1023.0) / 3.0
                w4 = (((v >> 20) & 0x3FF) / 1023.0) / 4.0
                a = np.stack([1.0 - w2 - w3 - w4, w2, w3, w4], 1)
            elif fmt == F_U8X4:
                a = raw[:, off:off + 4].astype(np.int64)
            elif fmt == F_SNORM8X4:
                a = np.maximum(raw[:, off:off + 4].copy().view(np.int8).astype(np.float64) / 127.0, -1.0)
            elif fmt == F_UNORM8X4:
                a = raw[:, off:off + 4].astype(np.float64) / 255.0
            elif fmt == F_FLOAT2:
                a = raw[:, off:off + 8].copy().view(np.float32).astype(np.float64)
            else:
                continue
            if typ == A_POS:
                a = a[:, :3] * np.array(self.pos_scale) + np.array(self.pos_offset)
                out['position'] = a
            elif typ == A_NORMAL:
                out['normal' if layer == 0 else 'normal%d' % (layer + 1)] = a
            elif typ == A_TANGENT:
                out['tangent'] = a
            elif typ == A_WEIGHTS:
                out['weights'] = a
            elif typ == A_BONES:
                out['bones'] = a
            elif typ == A_COLOR:
                out['color%d' % layer] = a
            elif typ == A_UV:
                out['uv%d' % layer] = a
        return out

    def encode_vertices(self, v):
        """Rewrites all vertex buffers from the dict returned by decode_vertices (same keys,
        new vertex count). Missing attributes are zero."""
        pos = np.asarray(v['position'], np.float64)
        nv = len(pos)
        lo = pos.min(0)
        hi = pos.max(0)
        scale = np.where(hi - lo > 1e-12, hi - lo, 1.0)
        self.pos_scale = [float(x) for x in scale]
        self.pos_offset = [float(x) for x in lo]
        self.num_verts = nv
        bufs = [np.zeros((nv, vb[4]), np.uint8) for vb in self.vertex_buffers]
        for typ, fmt, layer, buf, off in self.attrs:
            key = {A_POS: 'position', A_TANGENT: 'tangent', A_WEIGHTS: 'weights',
                   A_BONES: 'bones'}.get(typ)
            if typ == A_NORMAL:
                key = 'normal' if layer == 0 else 'normal%d' % (layer + 1)
            elif typ == A_COLOR:
                key = 'color%d' % layer
            elif typ == A_UV:
                key = 'uv%d' % layer
            a = v.get(key)
            if a is None:
                continue
            a = np.asarray(a, np.float64)
            if typ == A_POS:
                q = np.clip(np.round((pos - lo) / scale * 65535.0), 0, 65535).astype(np.uint16)
                b = np.zeros((nv, 4), np.uint16)
                b[:, :3] = q
                bufs[buf][:, off:off + 8] = b.view(np.uint8).reshape(nv, 8)
            elif fmt == F_WEIGHTS1010102:
                bufs[buf][:, off:off + 4] = pack_weights(a).view(np.uint8).reshape(nv, 4)
            elif fmt == F_U8X4:
                b = np.zeros((nv, 4), np.uint8)
                b[:, :a.shape[1]] = np.clip(a, 0, 255).astype(np.uint8)
                bufs[buf][:, off:off + 4] = b
            elif fmt == F_SNORM8X4:
                b = np.zeros((nv, 4), np.float64)
                b[:, :min(4, a.shape[1])] = a[:, :4]
                bufs[buf][:, off:off + 4] = np.clip(np.round(b * 127.0), -127, 127) \
                    .astype(np.int8).view(np.uint8)
            elif fmt == F_UNORM8X4:
                b = np.zeros((nv, 4), np.float64)
                b[:, :min(4, a.shape[1])] = a[:, :4]
                bufs[buf][:, off:off + 4] = np.clip(np.round(b * 255.0), 0, 255).astype(np.uint8)
            elif fmt == F_FLOAT2:
                bufs[buf][:, off:off + 8] = a[:, :2].astype(np.float32).view(np.uint8).reshape(nv, 8)
        self.vb_data = [b.tobytes() for b in bufs]
        for vb in self.vertex_buffers:
            vb[3] = nv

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
