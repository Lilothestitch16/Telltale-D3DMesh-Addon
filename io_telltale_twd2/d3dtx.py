"""Convert Telltale .d3dtx textures to .dds so Blender can load them.

Supports TWD Season Two ("5VSM") and The Walking Dead: The Telltale Definitive Series
("6VSM", T3Texture version 9).

Only used for material previews on import. Mip data is stored smallest-first in the async
section, with standard BCn block layout.
"""
import struct

FMT_ARGB8 = 0x00
FMT_L8 = 0x10   # single channel: ink detail maps and eyelash alpha masks
FMT_A8 = 0x11
FMT_DXT1 = 0x40
FMT_DXT3 = 0x41
FMT_DXT5 = 0x42
FMT_BC4 = 0x43
FMT_BC5 = 0x44


def _find_header(d):
    """(mips, width, height, format)."""
    i = d.find(b'.d3dtx')
    if i < 0:
        raise ValueError('texture name not found')
    o = i + 6
    o += struct.unpack_from('<I', d, o)[0]   # import-name string block
    o += 4                                    # import scale
    o += 1                                    # bool
    if d[:4] == b'6VSM':
        # Definitive Series: mips, width, height, depth, array size, format
        mips, w, h, _depth, _arr, fmt = struct.unpack_from('<6I', d, o)
        return mips, w, h, fmt
    return struct.unpack_from('<4I', d, o)    # mips, width, height, format


def _regions(d, mips, asz):
    """[(mip, size, pitch)] in file order (smallest mip first)."""
    if d[:4] == b'6VSM':
        return _regions6(d, mips, asz)
    for o in range(0x40, len(d) - asz - 16 * mips + 1):
        if struct.unpack_from('<II', d, o) != (mips - 1, 1):
            continue
        regs = []
        p = o
        for k in range(mips):
            m, f, s, pt = struct.unpack_from('<4I', d, p)
            if m != mips - 1 - k or f < 1:
                break
            regs.append((m, s, pt))
            p += 16
        if len(regs) == mips and sum(r[1] for r in regs) == asz:
            return regs
    raise ValueError('mip table not found')


def _regions6(d, mips, asz):
    """Definitive Series stream header at the end of the default section:
    u32 region count, u32 aux count, u32 total size, then per region
    u32 face, mip, mip count, size, pitch, slice pitch."""
    nc = struct.unpack_from('<I', d, 16)[0]
    end = 20 + nc * 12 + struct.unpack_from('<I', d, 4)[0]
    for n in range(1, 64):
        o = end - 12 - 24 * n
        if o < 0:
            break
        cnt, _aux, total = struct.unpack_from('<3I', d, o)
        if cnt == n and total == asz:
            regs = []
            for k in range(n):
                _f, m, _c, size, pitch, _sp = struct.unpack_from('<6I', d, o + 12 + 24 * k)
                regs.append((m, size, pitch))
            if sum(r[1] for r in regs) == asz:
                return regs
    raise ValueError('mip table not found')


def d3dtx_to_dds(src, dst):
    """Writes a DDS file. Returns (width, height, format) or raises ValueError."""
    with open(src, 'rb') as f:
        d = f.read()
    if d[:4] not in (b'5VSM', b'6VSM'):
        raise ValueError('not a TWD S2 / Definitive Series d3dtx')
    asz = struct.unpack_from('<I', d, 12)[0]
    mips, w, h, fmt = _find_header(d)
    regs = _regions(d, mips, asz)
    data = d[len(d) - asz:]
    chunks = {}
    p = 0
    for m, s, pitch in regs:
        chunks[m] = (data[p:p + s], pitch)
        p += s

    DDSD = 0x1 | 0x2 | 0x4 | 0x1000 | 0x20000
    caps = 0x1000 | (0x400000 | 0x8 if mips > 1 else 0)
    fourcc = {FMT_DXT1: b'DXT1', FMT_DXT3: b'DXT3', FMT_DXT5: b'DXT5',
              FMT_BC4: b'ATI1', FMT_BC5: b'ATI2'}.get(fmt)
    levels = []
    if fourcc:
        for m in range(mips):
            levels.append(chunks[m][0])
        pf = struct.pack('<II4s20x', 32, 0x4, fourcc)
        flags = DDSD | 0x80000
        pitch_or_size = len(levels[0])
    else:
        # uncompressed: strip row padding
        bpp = {FMT_ARGB8: 4, FMT_L8: 1, FMT_A8: 1}.get(fmt)
        if bpp is None:
            raise ValueError('unsupported texture format 0x%X' % fmt)
        for m in range(mips):
            b, pitch = chunks[m]
            mw = max(1, w >> m)
            mh = max(1, h >> m)
            row = mw * bpp
            levels.append(b''.join(b[y * pitch:y * pitch + row] for y in range(mh)))
        if bpp == 4:
            pf = struct.pack('<IIIIIIII', 32, 0x41, 0, 32, 0xFF0000, 0xFF00, 0xFF, 0xFF000000)
        elif fmt == FMT_A8:
            pf = struct.pack('<IIIIIIII', 32, 0x2, 0, 8, 0, 0, 0, 0xFF)
        else:
            pf = struct.pack('<IIIIIIII', 32, 0x20000, 0, 8, 0xFF, 0, 0, 0)
        flags = DDSD | 0x8
        pitch_or_size = w * bpp
    hdr = struct.pack('<4sIIIIIII44x', b'DDS ', 124, flags, h, w, pitch_or_size, 0, mips) + pf + \
        struct.pack('<IIIII', caps, 0, 0, 0, 0)
    with open(dst, 'wb') as f:
        f.write(hdr)
        for b in levels:
            f.write(b)
    return w, h, fmt
