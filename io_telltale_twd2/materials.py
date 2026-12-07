"""TWD Season Two material ("triangle set") parameters.

Reverse-engineered from sk54_kenny202 (13 triangle sets, 16 textures). Field meanings were
derived by correlating values with which textures each set uses; "unknown" fields are kept
verbatim.

Triangle-set flags (u32):
    0x000001C0  always set
    0x00000020  normal map present (texture slot 2)
    0x00300000  specular lighting on (trailer[19..21] non-zero exactly when set)
    0x00800000  detail (ink) texture present (texture slot 4)
    other bits  preserved (e.g. 0x01000000 seen once on a hair set)

Material parameter block (35 x 4 bytes after numIndices):
    [0]      normal-map strength   (0.6 when a normal map is used, else 0)
    [1]      unknown (0)
    [2]      unknown (0.229416 on skin/cloth/hair, 1.0 on eyes, mouth, some hair cards)
    [3..18]  four RGBA colours, always (0,0,0,1)  - preserved
    [19]     specular intensity    (0.15 / 0.2)
    [20]     specular exponent     (13)
    [21]     specular extra        (0.25; Fresnel / rim term?)
    [22]     unknown (0)
    [23]     unknown (-1.0)
    [24]     alpha mode (int)      0 = opaque, 3 = alpha blended (hair cards)
    [25]     alpha test threshold  (0.5, 0 on the soft hair texture)
    [26..30] unknown (0,0,1,0,0)
    [31..34] diffuse tint RGBA     (1,1,1,1)

Texture slots (the 11 per-set texture indices):
    0 diffuse (DXT1, or DXT5 with alpha)   - UV0
    2 normal map (DXT5: X in blue, Y in alpha, green = cavity/occlusion mask)
    4 detail / ink lines (L8 greyscale, multiplied)  - UV1
    others unused in the sample, preserved.

Texture table entry flags: 0x02 | 0x08 if used with a normal map | 0x20 if alpha blended.
Texture table value: largest (world area / UV0 area) over the triangles using the texture.
"""
import struct

FLAG_BASE = 0x000001C0
FLAG_NORMAL = 0x00000020
FLAG_SPECULAR = 0x00300000
FLAG_DETAIL = 0x00800000
MODELED_FLAGS = FLAG_NORMAL | FLAG_SPECULAR | FLAG_DETAIL

SLOT_DIFFUSE = 0
SLOT_NORMAL = 2
SLOT_DETAIL = 4

ALPHA_OPAQUE = 0
ALPHA_BLEND = 3

DEFAULT_TRAILER = struct.pack(
    '<35f', 0, 0, 0.229416, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1,
    0, 0, 0, 0, -1, 0, 0.5, 0, 0, 1, 0, 0, 1, 1, 1, 1)
DEFAULT_SPEC = (0.15, 13.0, 0.25)
DEFAULT_BUMP = 0.6


def decode(flags, trailer):
    f = list(struct.unpack('<35f', trailer[:140]))
    i = struct.unpack('<35I', trailer[:140])
    return dict(
        extra_flags=flags & ~MODELED_FLAGS,
        use_normal=bool(flags & FLAG_NORMAL),
        use_specular=bool(flags & FLAG_SPECULAR),
        use_detail=bool(flags & FLAG_DETAIL),
        bump_strength=f[0],
        param2=f[2],
        spec_intensity=f[19],
        spec_power=f[20],
        spec_extra=f[21],
        alpha_mode=int(i[24]),
        alpha_threshold=f[25],
        tint=tuple(f[31:35]),
    )


def encode(p, base_trailer=None, has_normal_tex=None, has_detail_tex=None):
    """p: dict like decode(). has_*_tex override the use_* flags from the textures present."""
    raw = bytearray(base_trailer if base_trailer and len(base_trailer) >= 140 else DEFAULT_TRAILER)
    use_n = p['use_normal'] if has_normal_tex is None else has_normal_tex
    use_d = p['use_detail'] if has_detail_tex is None else has_detail_tex
    flags = (int(p.get('extra_flags', FLAG_BASE)) & ~MODELED_FLAGS) | FLAG_BASE
    if use_n:
        flags |= FLAG_NORMAL
    if p['use_specular']:
        flags |= FLAG_SPECULAR
    if use_d:
        flags |= FLAG_DETAIL
    struct.pack_into('<f', raw, 0, p['bump_strength'] if use_n else 0.0)
    struct.pack_into('<f', raw, 8, p['param2'])
    if p['use_specular']:
        struct.pack_into('<3f', raw, 19 * 4, p['spec_intensity'], p['spec_power'], p['spec_extra'])
    else:
        struct.pack_into('<3f', raw, 19 * 4, 0.0, 0.0, 0.0)
    struct.pack_into('<I', raw, 24 * 4, int(p['alpha_mode']) & 0xFFFFFFFF)
    struct.pack_into('<f', raw, 25 * 4, p['alpha_threshold'])
    struct.pack_into('<4f', raw, 31 * 4, *p['tint'])
    return flags, bytes(raw)


def texture_flags(used_with_normal, used_with_alpha):
    return 0x02 | (0x08 if used_with_normal else 0) | (0x20 if used_with_alpha else 0)
