"""Telltale .anm (Animation, version 5) as used by The Walking Dead: The Telltale Definitive
Series (MSV6) and Season Two (MSV5).

Layout (default section, Animation::SerializeAsync):
    u32 mVersion (5), Flags mFlags, Symbol mName, f32 mLength, f32 mAdditiveMask,
    char mToolProps ('0'),
    u32 block size, u32 number of value interfaces, u32 value data buffer size,
    u32 number of value types, per type (u64 type CRC, u16 count, u16 version),
    then each interface's data, grouped by type in that order,
    then u32 mFlags per interface, then u16 (1 = names follow) + u64 name CRC per interface.

Value types read here:
    CompressedSkeletonPoseKeys2 - every animated bone of the skeleton in one packed stream
    KeyframedValue<Transform>   - one bone, plain keys (usually root / attachment bones)
    KeyframedValue<float>, ...  - other plain tracks are kept as raw bytes

The CompressedSkeletonPoseKeys2 bitstream decoding follows TelltaleChimera by Asil Zogby (MIT
licence, https://github.com/asilz/TelltaleChimera): an 88-byte header (6 x Vector3 min / range
for delta translation, delta rotation and absolute translation, f32 time range, i32 bone count,
i32 sample data size, 4 bytes), 8 bytes, the packed samples (from byte 96), the bone name CRCs, then one u32 key per
key in time order: bit 31 delta, bit 30 rotation, bits 28-29 the dropped quaternion axis,
bits 16-27 bone, bits 0-15 time. Samples are consumed in batches of four per kind. Translations
are in units of the bone's rest length. Verified here against kenny's skeleton and by key-to-key
continuity: the dropped quaternion component is w / x / y / z for 0 / 1 / 2 / 3 (TelltaleChimera
swizzles it differently), and delta rotations apply as previous * delta.
"""

import struct

import numpy as np

T_CSPK2 = 0x59d13f814fd13b69          # CompressedSkeletonPoseKeys2
T_KFV_TRANSFORM = 0x5d3e9fc6fa9369bf  # KeyframedValue<Transform>
T_KFV_FLOAT = 0x6b070125830ef084      # KeyframedValue<float>

TYPE_NAMES = {T_CSPK2: 'CompressedSkeletonPoseKeys2',
              T_KFV_TRANSFORM: 'KeyframedValue<Transform>',
              T_KFV_FLOAT: 'KeyframedValue<float>'}

TANGENT_MODES = {0: 'Unknown', 1: 'Stepped', 2: 'Knot', 3: 'Smooth', 4: 'Flat'}


def _meta_size(data):
    return 20 + 12 * struct.unpack_from('<I', data, 16)[0]


class Track:
    """Keys of one bone: rotations [(time, (x, y, z, w))], translations [(time, (x, y, z))].
    `relative` translations are multiplied by the bone's rest length (compressed tracks)."""

    def __init__(self, name_hash, relative=False):
        self.hash = name_hash
        self.rot = []
        self.loc = []
        self.relative = relative


class Animation:
    def __init__(self):
        self.version = 5
        self.flags = 0
        self.name = 0
        self.length = 0.0
        self.additive_mask = 0.0
        self.types = []           # (type CRC, count, version)
        self.values = []          # dicts: type, name, flags, data / track
        self.tracks = {}          # bone CRC -> Track

    @classmethod
    def from_file(cls, path):
        with open(path, 'rb') as f:
            return cls.from_bytes(f.read())

    @classmethod
    def from_bytes(cls, data):
        if data[:4] not in (b'6VSM', b'5VSM'):
            raise ValueError('Not a Telltale .anm (MSV5 / MSV6)')
        o = _meta_size(data)
        return cls.parse_body(data, o, o + struct.unpack_from('<I', data, 4)[0])

    @classmethod
    def parse_body(cls, data, o, end_of_section=None):
        """An Animation starting at offset o (a file's default section, or the block of a
        chore resource's mControlAnimation)."""
        a = cls()
        a.version, a.flags, a.name = struct.unpack_from('<IIQ', data, o)
        a.length, a.additive_mask = struct.unpack_from('<ff', data, o + 16)
        o += 25                                     # + mToolProps char
        blk, nif, bufsz, ntypes = struct.unpack_from('<IIII', data, o)
        end = o + blk
        o += 16
        for _ in range(ntypes):
            a.types.append(struct.unpack_from('<QHH', data, o))
            o += 12
        for t, n, ver in a.types:
            for _ in range(n):
                v = {'type': t, 'version': ver}
                if t == T_CSPK2:
                    sz = struct.unpack_from('<I', data, o)[0]
                    v['data'] = data[o + 4:o + 4 + sz]
                    o += 4 + sz
                elif t in (T_KFV_TRANSFORM, T_KFV_FLOAT):
                    o = _read_kfv(data, o, t, v)
                else:
                    raise ValueError('Unsupported animation value type %016x' % t)
                a.values.append(v)
        for v in a.values:
            v['flags'] = struct.unpack_from('<I', data, o)[0]
            o += 4
        if o + 2 <= end:
            has = struct.unpack_from('<H', data, o)[0]
            o += 2
            if has:
                for v in a.values:
                    v['name'] = struct.unpack_from('<Q', data, o)[0]
                    o += 8
        a._build_tracks()
        return a

    # ------------------------------------------------------------------ tracks
    def _build_tracks(self):
        for v in self.values:
            if v['type'] == T_CSPK2:
                for h, tr in decode_cspk2(v['data']).items():
                    self.tracks[h] = tr
            elif v['type'] == T_KFV_TRANSFORM:
                tr = Track(v['bone'])
                for s in v['samples']:
                    q, t = s['value']
                    tr.rot.append((s['time'], q))
                    tr.loc.append((s['time'], t))
                self.tracks[v['bone']] = tr

    def describe(self, resolver=None):
        nm = (lambda h: resolver.bone(h)) if resolver else (lambda h: '%016x' % h)
        lines = ['Animation v%d, %.3f s, %d values' % (self.version, self.length,
                                                       len(self.values))]
        for t, n, ver in self.types:
            lines.append('  %s x%d' % (TYPE_NAMES.get(t, '%016x' % t), n))
        for h, tr in self.tracks.items():
            lines.append('  %-24s rot %3d keys, loc %3d keys%s' % (
                nm(h), len(tr.rot), len(tr.loc), ' (relative)' if tr.relative else ''))
        return '\n'.join(lines)


def _read_kfv(data, o, t, v):
    """KeyframedValue<T>: block(AnimatedValueInterface: block(name u64, flags u32)), min, max,
    block DCArray of samples (f32 time, char interpolate, u32 tangent mode, value)."""
    o += 4                                          # AnimatedValueInterface<T> block size
    o += 4                                          # AnimationValueInterfaceBase block size
    v['bone'], v['value_flags'] = struct.unpack_from('<QI', data, o)
    o += 12

    def value(o):
        if t == T_KFV_TRANSFORM:
            q = struct.unpack_from('<4f', data, o + 4)
            p = struct.unpack_from('<3f', data, o + 20)
            return (q, p), o + struct.unpack_from('<I', data, o)[0]
        return struct.unpack_from('<f', data, o)[0], o + 4

    v['min'], o = value(o)
    v['max'], o = value(o)
    blk, n = struct.unpack_from('<II', data, o)
    o += 8
    v['samples'] = []
    for _ in range(n):
        time = struct.unpack_from('<f', data, o)[0]
        interp = data[o + 4] == ord('1')
        tangent = struct.unpack_from('<I', data, o + 5)[0]
        val, o = value(o + 9)
        v['samples'].append({'time': time, 'interpolate': interp, 'tangent': tangent,
                             'value': val})
    return o


def decode_cspk2(buf):
    """CompressedSkeletonPoseKeys2 -> {bone CRC: Track}. Rotations are (x, y, z, w) local
    rotations; translations are local positions in units of the bone's rest length."""
    h = struct.unpack_from('<18f', buf, 0)
    min_dv, rng_dv = np.array(h[0:3]), np.array(h[3:6])
    min_dq, rng_dq = np.array(h[6:9]), np.array(h[9:12])
    min_v, rng_v = np.array(h[12:15]), np.array(h[15:18])
    range_time, nbones, sample_size = struct.unpack_from('<fii', buf, 72)
    rng_v = rng_v * np.array([9.536752e-07, 2.384186e-07, 2.384186e-07])
    rng_dv = rng_dv * np.array([0.0009775171, 0.0004885198, 0.0004885198])
    rng_dq = rng_dq * np.array([0.0009775171, 0.0004885198, 0.0004885198])
    base = 96                                       # 88-byte header + 8 bytes
    samples = buf[base:base + sample_size]
    names = struct.unpack_from('<%dQ' % nbones, buf, base + sample_size)
    keys = np.frombuffer(buf, '<u4', offset=base + sample_size + 8 * nbones)
    words = np.frombuffer(samples, '<u4')
    pos = [0]

    def take(n):
        w = words[pos[0]:pos[0] + n]
        pos[0] += n
        return w.astype(np.int64)

    def unpack3(w):
        return np.stack([w & 0x3ff, (w >> 10) & 0x7ff, w >> 21], 1).astype(np.float64)

    def unpack3_wide(lo, hi):
        return np.stack([((hi & 0x3ff) << 10) | (lo & 0x3ff),
                         (((hi >> 10) & 0x7ff) << 11) | ((lo >> 10) & 0x7ff),
                         ((hi >> 21) << 11) | (lo >> 21)], 1).astype(np.float64)

    def with_w(xyz):
        w2 = 1.0 - (xyz ** 2).sum(1)
        return np.concatenate([xyz, np.sqrt(np.maximum(w2, 0.0))[:, None]], 1)

    staged = {'dv': (None, 4), 'v': (None, 4), 'dq': (None, 4), 'q': (None, 4)}

    def next_of(kind):
        arr, i = staged[kind]
        if i > 3:
            if kind == 'dv':
                arr = unpack3(take(4)) * rng_dv + min_dv
            elif kind == 'dq':
                arr = with_w(unpack3(take(4)) * rng_dq + min_dq)
            elif kind == 'v':
                w = take(8)
                arr = unpack3_wide(w[:4], w[4:]) * rng_v + min_v
            else:
                w = take(8)
                xyz = unpack3_wide(w[:4], w[4:]) * np.array([1.3487e-06, 3.371749e-07,
                                                             3.371749e-07]) - 0.7071068
                arr = with_w(xyz)
            i = 0
        staged[kind] = (arr, i + 1)
        return arr[i]

    tracks = {nm: Track(nm, relative=True) for nm in names}
    cur_v = [np.zeros(3) for _ in range(nbones)]
    cur_q = [np.array([0.0, 0.0, 0.0, 1.0]) for _ in range(nbones)]
    for k in keys.tolist():
        bone = (k >> 16) & 0xfff
        if bone >= nbones:
            continue
        t = (k & 0xffff) * 1.525902e-05 * range_time
        delta = bool(k & 0x80000000)
        if not k & 0x40000000:                      # translation
            v = next_of('dv') + cur_v[bone] if delta else next_of('v')
            cur_v[bone] = v
            tracks[names[bone]].loc.append((t, tuple(v)))
        else:                                       # rotation
            if delta:
                q = _qmul(cur_q[bone], next_of('dq'))   # previous * delta
            else:
                # "smallest three": three stored components plus the rebuilt largest one;
                # bits 28-29 say which was dropped: 0 = w, 1 = x, 2 = y, 3 = z (the others
                # are stored in x, y, z, w order)
                c = next_of('q')
                drop = (3, 0, 1, 2)[(k >> 28) & 3]
                q = np.zeros(4)
                q[[i for i in range(4) if i != drop]] = c[:3]
                q[drop] = c[3]
            q = q / (np.linalg.norm(q) or 1.0)
            cur_q[bone] = q
            tracks[names[bone]].rot.append((t, tuple(q)))
    return tracks


def _qmul(a, b):
    """Hamilton product a * b, quaternions as (x, y, z, w)."""
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return np.array([aw * bx + ax * bw + ay * bz - az * by,
                     aw * by - ax * bz + ay * bw + az * bx,
                     aw * bz + ax * by - ay * bx + az * bw,
                     aw * bw - ax * bx - ay * by - az * bz])
