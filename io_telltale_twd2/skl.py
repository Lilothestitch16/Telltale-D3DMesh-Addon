"""Reader/writer for Telltale .skl skeletons: The Walking Dead: Season Two (MSV5) and
The Walking Dead: The Telltale Definitive Series (MSV6).

Definitive Series bones differ in two places: a u64 mirror-bone name hash follows the parent
index, then an i32 mirror-bone index; resource groups are (u64 name hash, f32 weight) instead of (String, f32).

  MSV5 header
  block DCArray<Skeleton::Entry>: u32 count, entries:
    u64 jointNameHash, u64 parentNameHash, i32 parentIndex,
    3 f32 local position, 4 f32 local rotation (x, y, z, w),
    block Transform (4 f32 rotation, 3 f32 translation; identity in practice),
    3 f32 global translation scale, 3 f32 local translation scale, 3 f32 anim translation scale,
    block resource groups: u32 count, count x (String name, f32 weight),
    block bone constraints (preserved as raw bytes),
    u32 flags
Positions are in the parent's space, Y-up, metres.

Engine names (Skeleton / SkeletonEntry): mJointName, mParentName, mParentIndex, [Definitive:
mMirrorBoneName, mMirrorBoneIndex], mLocalPos, mLocalQuat, mRestXform (Transform, 32 bytes),
mGlobalTranslationScale, mLocalTranslationScale, mAnimTranslationScale,
mResourceGroupMembership, mBoneConstraints (48 bytes: mBoneType, mHingeAxis, 3 x TRange<float> mAxisRange), mFlags.
"""
import math
import struct

from .binio import Reader, Writer, read_msv_header, build_msv5_header
from .hashdb import crc64

DEFAULT_HEADER = b'5VSM' + b'\0' * 12 + bytes.fromhex(
    '07000000399d75fff736d926be2a154f5933459d9e4afae984f31e0cb09fd86334024f00d3f37284b932'
    '8959ee6741635c1135d0b34a3980dd6fdd8693a9e977bc3ec8d4005420f0d54a92ef4116d779b93c28'
    '84ad4e39da')

# Bone (resource) group names seen in TWD skeletons; Definitive Series files store them as
# hashes only
GROUP_NAMES_LIST = [
    'AG_Root', 'AG_BodyUpper', 'AG_BodyLower', 'AG_ArmLeft', 'AG_ArmRight', 'AG_ShoulderLeft',
    'AG_ShoulderRight', 'AG_HandLeft', 'AG_HandRight', 'AG_FingersLeft', 'AG_FingersRight',
    'AG_IndexFLeft', 'AG_IndexFRight', 'AG_ThumbLeft', 'AG_ThumbRight', 'AG_Neck', 'AG_Head',
    'AG_Face', 'AG_Brows', 'AG_BrowLeft', 'AG_BrowRight', 'AG_Mouth', 'AG_EyeLids', 'AG_Eyes',
    'AG_LegLeft', 'AG_LegRight', 'AG_FootLeft', 'AG_FootRight', 'AG_Extra', 'AG_Tongue',
    'AG_Jaw', 'AG_Lips', 'AG_Cheeks', 'AG_Nose', 'AG_EyeLeft', 'AG_EyeRight', 'AG_Hair',
    'AG_Tail', 'AG_Spine', 'AG_Pelvis', 'AG_Chest', 'AG_Clavicles', 'AG_Toes', 'AG_Prop']
GROUP_NAMES = {crc64(n): n for n in GROUP_NAMES_LIST}

_PI = math.pi
# BoneConstraints: size, mBoneType 1, mHingeAxis (0, 1, 0), mAxisRange 3 x TRange<float> (-pi, pi)
DEFAULT_CONSTRAINT = struct.pack('<IIIfI', 0x30, 1, 0, 1.0, 0) + \
    struct.pack('<I6f', 0x1c, -_PI, _PI, -_PI, _PI, -_PI, _PI)
DEFAULT_XFORM = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]
DEFAULT_SCALES = [1.0] * 9


class Bone:
    def __init__(self):
        self.hash = 0
        self.parent_hash = 0
        self.parent = -1
        self.pos = [0.0, 0.0, 0.0]
        self.rot = [0.0, 0.0, 0.0, 1.0]   # x y z w
        self.xform = list(DEFAULT_XFORM)
        self.scales = list(DEFAULT_SCALES)
        self.groups = []                  # [(name, weight)]
        self.constraint = DEFAULT_CONSTRAINT  # whole block including size
        self.flags = 0
        self.mirror_hash = None           # Definitive Series only (None = own hash)
        self.mirror_index = 0             # Definitive Series only


def _bone_constraints(self):
    """mBoneConstraints: block (u32 size 48), u32 mBoneType, Vector3 mHingeAxis, block (u32
    size 28) of 3 x TRange<float> mAxisRange (min, max in radians, x / y / z). Returns a dict,
    or the raw hex for any other layout."""
    c = self.constraint
    if len(c) == 48 and struct.unpack_from('<I', c, 20)[0] == 28:
        t, hx, hy, hz = struct.unpack_from('<I3f', c, 4)
        r = struct.unpack_from('<6f', c, 24)
        return {'mBoneType': t, 'mHingeAxis': [hx, hy, hz],
                'mAxisRange': [{'min': r[2 * k], 'max': r[2 * k + 1]} for k in range(3)]}
    return {'raw': c.hex()}


Bone.constraints = _bone_constraints


class Skeleton:
    def __init__(self):
        self.header = DEFAULT_HEADER
        self.bones = []
        self.version = 5                  # 5 = TWD S2 (MSV5), 6 = Definitive Series (MSV6)

    @classmethod
    def from_file(cls, path):
        with open(path, 'rb') as f:
            return cls.from_bytes(f.read())

    @classmethod
    def from_bytes(cls, data):
        s = cls()
        hdr, start, ds, dbg, asz, ver = read_msv_header(data)
        s.header = hdr
        s.version = ver
        r = Reader(data, start)
        bsize = r.u32()
        n = r.u32()
        for _ in range(n):
            b = Bone()
            b.hash = r.u64()
            b.parent_hash = r.u64()
            b.parent = r.i32()
            if ver == 6:
                b.mirror_hash = r.u64()
                b.mirror_index = r.i32()
            b.pos = r.fs(3)
            b.rot = r.fs(4)
            xb = r.block()
            b.xform = list(struct.unpack_from('<7f', xb, 0)) if len(xb) >= 28 else list(DEFAULT_XFORM)
            b.scales = r.fs(9)
            gb = r.block()
            gn = struct.unpack_from('<I', gb, 0)[0]
            q = 4
            for _ in range(gn):
                if ver == 6:
                    h, wgt = struct.unpack_from('<Qf', gb, q)
                    q += 12
                    b.groups.append((GROUP_NAMES.get(h, '0x%016x' % h), wgt))
                    continue
                L = struct.unpack_from('<I', gb, q)[0]
                nm = gb[q + 4:q + 4 + L].decode('latin-1')
                wgt = struct.unpack_from('<f', gb, q + 4 + L)[0]
                q += 8 + L
                b.groups.append((nm, wgt))
            cs = r.peek_u32()
            b.constraint = r.raw(cs)
            b.flags = r.u32()
            s.bones.append(b)
        if r.p != start + bsize:
            raise ValueError('Skeleton did not parse cleanly (unsupported variant).')
        return s

    def to_bytes(self):
        w = Writer()
        blk = w.begin_block()
        w.u32(len(self.bones))
        for b in self.bones:
            w.u64(b.hash)
            w.u64(b.parent_hash)
            w.i32(b.parent)
            if self.version == 6:
                w.u64(b.hash if b.mirror_hash is None else b.mirror_hash)
                w.i32(b.mirror_index)
            w.fs(b.pos)
            w.fs(b.rot)
            w.block(struct.pack('<7f', *b.xform))
            w.fs(b.scales)
            g = Writer()
            g.u32(len(b.groups))
            for nm, wgt in b.groups:
                if self.version == 6:
                    g.u64(int(nm[2:], 16) if nm.startswith('0x') else crc64(nm))
                else:
                    g.string(nm)
                g.f32(wgt)
            w.block(g.bytes())
            w.raw(b.constraint)
            w.u32(b.flags)
        w.end_block(blk)
        body = w.bytes()
        return build_msv5_header(self.header, len(body)) + body

    def save(self, path):
        with open(path, 'wb') as f:
            f.write(self.to_bytes())
