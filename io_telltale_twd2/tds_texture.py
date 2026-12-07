"""Convert Season Two (.d3dtx 5VSM) textures for The Telltale Definitive Series (6VSM).

The Definitive Series cannot read Season Two textures. A converted texture copies the
header fields of a Definitive Series texture of the same kind (the template: e.g. the target
mesh's own diffuse, normal or detail map), with the new name, size, mip chain and pixels.
Detail (ink) maps are inverted: Season Two draws black lines on white, the Definitive
Series white lines on black.
"""
import os
import struct

import numpy as np

from . import texcodec as TC
from .d3dtx import _find_header, FMT_DXT1, FMT_DXT5, FMT_L8


def is_season2_texture(path):
    try:
        with open(path, 'rb') as f:
            return f.read(4) == b'5VSM'
    except OSError:
        return False


def _layout6(d):
    """Offsets in a 6VSM texture: (name block start, mips field, stream header, default end)."""
    nc = struct.unpack_from('<I', d, 16)[0]
    start = 20 + nc * 12
    end = start + struct.unpack_from('<I', d, 4)[0]
    asz = struct.unpack_from('<I', d, 12)[0]
    o = start + 4                                   # version
    o += struct.unpack_from('<I', d, o)[0]          # sampler state block
    o += struct.unpack_from('<I', d, o)[0]          # platform block
    name_at = o
    o += struct.unpack_from('<I', d, o)[0]          # name block
    o += struct.unpack_from('<I', d, o)[0]          # import name block
    o += 4 + 1                                      # import scale, bool
    mips_at = o
    for n in range(1, 64):
        h = end - 12 - 24 * n
        if h <= mips_at:
            break
        cnt, _aux, total = struct.unpack_from('<3I', d, h)
        if cnt == n and total == asz:
            return start, name_at, mips_at, h, end
    raise ValueError('stream header not found')


def _load_rgba(path):
    from .bake import Tex
    t = Tex(path)
    img = t.level(0)
    if img.ndim == 2:
        img = np.stack([img, img, img, np.full_like(img, 255)], -1)
    return img


def _down(a):
    a = a.astype(np.float32)
    if a.shape[0] > 1:
        a = (a[0::2] + a[1::2]) / 2
    if a.shape[1] > 1:
        a = (a[:, 0::2] + a[:, 1::2]) / 2
    return np.clip(a + 0.5, 0, 255).astype(np.uint8)


def convert(src, template, dst, name, invert=False):
    """Write dst: the pixels of src (any supported texture) in template's format.
    template: a Definitive Series .d3dtx path, or a TEMPLATES key / bytes."""
    if isinstance(template, (bytes, bytearray)):
        T = bytes(template)
    elif template in TEMPLATES:
        T = template_bytes(template)
    else:
        with open(template, 'rb') as f:
            T = f.read()
    if T[:4] != b'6VSM':
        raise ValueError('the template is not a Definitive Series texture')
    start, name_at, mips_at, sh, end = _layout6(T)
    tmips, tw, th, depth, arr, fmt = struct.unpack_from('<6I', T, mips_at)
    if fmt not in (FMT_DXT1, FMT_DXT5):
        raise ValueError('template format 0x%X not supported' % fmt)
    img = _load_rgba(src)
    if invert:
        img = img.copy()
        img[..., :3] = 255 - img[..., :3]
        img[..., 3] = 255
    h, w = img.shape[:2]
    if w & (w - 1) or h & (h - 1):
        raise ValueError('%s: size %dx%d is not a power of two' % (os.path.basename(src), w, h))
    # mips down to 4x4, as the game's textures have them
    levels = [img]
    while min(levels[-1].shape[:2]) > 4:
        levels.append(_down(levels[-1]))
    fname = 'DXT1' if fmt == FMT_DXT1 else 'DXT5'
    bs = 8 if fmt == FMT_DXT1 else 16
    blobs = [bytes(TC.encode(lv, fname)) for lv in levels]
    nm = (name if name.lower().endswith('.d3dtx') else name + '.d3dtx').encode('latin-1')
    body = bytearray(T[start:name_at])
    body += struct.pack('<II', len(nm) + 8, len(nm)) + nm
    body += T[name_at + struct.unpack_from('<I', T, name_at)[0]:mips_at]
    body += struct.pack('<6I', len(levels), w, h, depth, arr, fmt)
    body += T[mips_at + 24:sh]
    total = sum(len(b) for b in blobs)
    body += struct.pack('<3I', len(levels), 0, total)
    for m in reversed(range(len(levels))):
        lh, lw = levels[m].shape[:2]
        pitch = max(1, (lw + 3) // 4) * bs
        body += struct.pack('<6I', 0, m, 1, len(blobs[m]), pitch, len(blobs[m]))
    data = b''.join(blobs[m] for m in reversed(range(len(levels))))
    hdr = bytearray(T[:start])
    struct.pack_into('<III', hdr, 4, len(body), 0, len(data))
    with open(dst, 'wb') as f:
        f.write(bytes(hdr) + bytes(body) + data)
    return w, h, fmt


ALPHA_NONE, ALPHA_TEST, ALPHA_BLEND = 0, 1, 2


def alpha_mode(path):
    """T3Texture mAlphaMode of a Definitive Series texture (0 none, 1 test, 2 blend), or None.

    Fields after the format: multisample, resource usage, type, 2 u32, swizzle block,
    specular exponent, HDR lightmap scale, toon cutoff (3 f32), alpha mode, colour mode, ..."""
    try:
        with open(path, 'rb') as f:
            d = f.read()
        if d[:4] != b'6VSM':
            return None
        _s, _n, mips_at, sh, _e = _layout6(d)
        p = mips_at + 24 + 20
        p += struct.unpack_from('<I', d, p)[0]
        p += 12
        if p + 4 > sh:
            return None
        v = struct.unpack_from('<i', d, p)[0]
        return v if -1 <= v <= 8 else None
    except Exception:
        return None


def alpha_coverage(path, size=128):
    """(fraction of pixels with alpha < 250, fraction with 16 < alpha < 240) at a small mip."""
    from .bake import Tex
    t = Tex(path)
    m = 0
    while m + 1 < t.mips and (t.w >> m) > size:
        m += 1
    img = t.level(m)
    if img.ndim != 3:
        return 0.0, 0.0
    a = img[..., 3]
    return float((a < 250).mean()), float(((a > 16) & (a < 240)).mean())


# Built-in Definitive Series texture headers (from the game's own files) by kind, so Season Two
# textures convert without a template file
TEMPLATES = {
    'diffuse': (
        '3656534d8d01000000000000a8aa0a0007000000e2cc386f7e9e243e61ab30a7e388097a485d7f93b0cee3b28c590584'
        'b7fb888eaf7daca47aba6e8789886cfa0549485b071a1fe644a2bc7b02cc9fe10ff420e620baa1ef40fcf49aea0e30ae'
        'f119465861ea575009000000080000001101000008000000020000002000000018000000736b35345f6b656e6e793230'
        '325f626f64792e643364747808000000000000000000803f300900000000040000000400000100000001000000400000'
        '00000000000100000000000000000000000f0000000800000000010203000000410000c040000080bf00000000000000'
        '0000000000000000000000803f0000803f080000000000000008000000000000000900000000000000a8aa0a00000000'
        '000800000001000000080000000800000008000000000000000700000001000000200000001000000020000000000000'
        '000600000001000000800000002000000080000000000000000500000001000000000200004000000000020000000000'
        '000400000001000000000800008000000000080000000000000300000001000000002000000001000000200000000000'
        '000200000001000000008000000002000000800000000000000100000001000000000002000004000000000200000000'
        '000000000001000000000008000008000000000800'
    ),
    'diffuse_alpha': (
        '3656534d7b010000000000005055050007000000e2cc386f7e9e243e61ab30a7e388097a485d7f93b0cee3b28c590584'
        'b7fb888eaf7daca47aba6e8789886cfa0549485b071a1fe644a2bc7b02cc9fe10ff420e620baa1ef40fcf49aea0e30ae'
        'f119465861ea57500900000008000000110100000800000002000000260000001e000000736b35345f6b656e6e793230'
        '325f686169725f616c7068612e643364747808000000000000000000803f300800000000020000000200000100000001'
        '00000042000000000000000100000000000000000000000f0000000800000000010203000000410000c040000080bf02'
        '0000000000000000000000000000000000803f0000803f08000000000000000800000000000000080000000000000050'
        '550500000000000700000001000000100000001000000010000000000000000600000001000000400000002000000040'
        '000000000000000500000001000000000100004000000000010000000000000400000001000000000400008000000000'
        '040000000000000300000001000000001000000001000000100000000000000200000001000000004000000002000000'
        '400000000000000100000001000000000001000004000000000100000000000000000001000000000004000008000000'
        '000400'
    ),
    'normal': (
        '3656534d78010000000000005055050007000000e2cc386f7e9e243e61ab30a7e388097a485d7f93b0cee3b28c590584'
        'b7fb888eaf7daca47aba6e8789886cfa0549485b071a1fe644a2bc7b02cc9fe10ff420e620baa1ef40fcf49aea0e30ae'
        'f119465861ea57500900000008000000110100000800000002000000230000001b000000736b35345f6b656e6e793230'
        '325f626f64795f6e6d2e643364747808000000000000000000803f300800000000020000000200000100000001000000'
        '4200000000000000000000000000000000000000030000000800000003020100000000410000c040000080bf02000000'
        '0000000000000000000000000000803f0000803f08000000000000000800000000000000080000000000000050550500'
        '000000000700000001000000100000001000000010000000000000000600000001000000400000002000000040000000'
        '000000000500000001000000000100004000000000010000000000000400000001000000000400008000000000040000'
        '000000000300000001000000001000000001000000100000000000000200000001000000004000000002000000400000'
        '000000000100000001000000000001000004000000000100000000000000000001000000000004000008000000000400'
    ),
    'detail': (
        '3656534dac010000000000005055550007000000e2cc386f7e9e243e61ab30a7e388097a485d7f93b0cee3b28c590584'
        'b7fb888eaf7daca47aba6e8789886cfa0549485b071a1fe644a2bc7b02cc9fe10ff420e620baa1ef40fcf49aea0e30ae'
        'f119465861ea57500900000008000000110100000800000002000000270000001f000000736b35345f6b656e6e793230'
        '325f626f64795f64657461696c2e643364747808000000000000000000803f300a000000000800000008000001000000'
        '0100000042000000000000000100000000000000000000000f0000000800000000010203000000410000c040000080bf'
        '020000000200000000000000000000000000803f0000803f080000000000000008000000000000000a00000000000000'
        '505555000000000009000000010000001000000010000000100000000000000008000000010000004000000020000000'
        '400000000000000007000000010000000001000040000000000100000000000006000000010000000004000080000000'
        '000400000000000005000000010000000010000000010000001000000000000004000000010000000040000000020000'
        '004000000000000003000000010000000000010000040000000001000000000002000000010000000000040000080000'
        '000004000000000001000000010000000000100000100000000010000000000000000000010000000000400000200000'
        '00004000'
    ),
    'specular': (
        '3656534d77010000000000005055050007000000e2cc386f7e9e243e61ab30a7e388097a485d7f93b0cee3b28c590584'
        'b7fb888eaf7daca47aba6e8789886cfa0549485b071a1fe644a2bc7b02cc9fe10ff420e620baa1ef40fcf49aea0e30ae'
        'f119465861ea57500900000008000000110100000800000002000000220000001a000000736b35345f6b656e6e795f62'
        '6f64795f737065632e643364747808000000000000000000803f30080000000002000000020000010000000100000042'
        '000000000000000100000000000000000000000f0000000800000000010203000000410000c040000080bf0200000000'
        '00000000000000000000000000803f0000803f0800000000000000080000000000000008000000000000005055050000'
        '000000070000000100000010000000100000001000000000000000060000000100000040000000200000004000000000'
        '000000050000000100000000010000400000000001000000000000040000000100000000040000800000000004000000'
        '000000030000000100000000100000000100000010000000000000020000000100000000400000000200000040000000'
        '0000000100000001000000000001000004000000000100000000000000000001000000000004000008000000000400'
    ),
}

KINDS = ('diffuse', 'diffuse_alpha', 'normal', 'detail', 'specular')


def template_bytes(kind):
    return bytes.fromhex(''.join(TEMPLATES[kind]))


def kind_of(name, src=None):
    """Texture kind from its name (_nm, _detail / _ink, _spec), and for colour maps, whether
    the picture has transparency."""
    n = os.path.splitext(os.path.basename(name))[0].lower()
    if n.endswith('_nm') or n.endswith('_normal'):
        return 'normal'
    if n.endswith('_detail') or n.endswith('_ink'):
        return 'detail'
    if n.endswith('_spec') or n.endswith('_specular'):
        return 'specular'
    if src is not None:
        try:
            img = _load_rgba(src)
            if img.ndim == 3 and (img[..., 3] < 250).mean() > 0.002:
                return 'diffuse_alpha'
        except Exception:
            pass
    return 'diffuse'


def convert_file(src, out_dir, kind='AUTO', template=None, invert=None):
    """Convert one Season Two .d3dtx into out_dir. Returns (destination, kind used).
    kind: 'AUTO' or one of KINDS; template: a Definitive Series .d3dtx to copy the format
    from instead of the built-in one; invert: None = invert detail (ink) maps."""
    base = os.path.basename(src)
    name = os.path.splitext(base)[0]
    if kind == 'AUTO':
        kind = kind_of(name, src)
    if invert is None:
        invert = kind == 'detail'
    os.makedirs(out_dir, exist_ok=True)
    dst = os.path.join(out_dir, name + '.d3dtx')
    if os.path.abspath(dst) == os.path.abspath(src):
        raise ValueError('the output folder is the source folder: pick another one')
    convert(src, template or kind, dst, name, invert=invert)
    return dst, kind
