"""Save .d3dtx textures (Season Two and Definitive Series) as DDS, PNG or TGA files.

DDS keeps the game's compressed data and mip maps as they are. PNG and TGA hold the full-size
image, decoded here in numpy (DXT1/DXT5/BC4/BC5/8-bit), or through Blender's own image
loader for other formats. No Pillow needed.
"""
import os
import struct
import tempfile
import zlib

import numpy as np

FORMATS = ('DDS', 'PNG', 'TGA')


def _png(path, img):
    h, w, c = img.shape
    ctype = {1: 0, 3: 2, 4: 6}[c]
    raw = b''.join(b'\x00' + img[y].tobytes() for y in range(h))

    def chunk(tag, data):
        return (struct.pack('>I', len(data)) + tag + data +
                struct.pack('>I', zlib.crc32(tag + data) & 0xFFFFFFFF))
    with open(path, 'wb') as f:
        f.write(b'\x89PNG\r\n\x1a\n')
        f.write(chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, ctype, 0, 0, 0)))
        f.write(chunk(b'IDAT', zlib.compress(raw, 6)))
        f.write(chunk(b'IEND', b''))


def _tga(path, img):
    h, w, c = img.shape
    if c == 1:
        hdr = struct.pack('<BBBHHBHHHHBB', 0, 0, 3, 0, 0, 0, 0, 0, w, h, 8, 0x20)
        data = img.tobytes()
    else:
        if c == 3:
            img = np.concatenate([img, np.full((h, w, 1), 255, np.uint8)], 2)
        bgra = img[..., [2, 1, 0, 3]]
        hdr = struct.pack('<BBBHHBHHHHBB', 0, 0, 2, 0, 0, 0, 0, 0, w, h, 32, 0x28)
        data = np.ascontiguousarray(bgra).tobytes()
    with open(path, 'wb') as f:
        f.write(hdr + data)


def decode(src):
    """Full-size image of a .d3dtx: (h, w, 4) or (h, w) uint8, top row first."""
    from .bake import Tex, BakeError
    try:
        return Tex(src).level(0)
    except BakeError:
        pass
    return _decode_with_blender(src)


def _decode_with_blender(src):
    import bpy
    from .d3dtx import d3dtx_to_dds
    fd, tmp = tempfile.mkstemp(suffix='.dds')
    os.close(fd)
    try:
        d3dtx_to_dds(src, tmp)
        im = bpy.data.images.load(tmp, check_existing=False)
        try:
            w, h = im.size
            px = np.empty(w * h * 4, np.float32)
            im.pixels.foreach_get(px)
        finally:
            bpy.data.images.remove(im)
        img = np.clip(px.reshape(h, w, 4) * 255.0 + 0.5, 0, 255).astype(np.uint8)
        return img[::-1].copy()                  # Blender's rows start at the bottom
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def save_texture(src, out_dir, formats, name=None):
    """Write <name>.dds / .png / .tga for the .d3dtx at src. Returns the written paths."""
    from .d3dtx import d3dtx_to_dds
    name = name or os.path.splitext(os.path.basename(src))[0]
    os.makedirs(out_dir, exist_ok=True)
    out = []
    img = None
    for fmt in formats:
        dst = os.path.join(out_dir, name + '.' + fmt.lower())
        if fmt == 'DDS':
            d3dtx_to_dds(src, dst)
        else:
            if img is None:
                img = decode(src)
                if img.ndim == 2:
                    img = img[..., None]
            (_png if fmt == 'PNG' else _tga)(dst, img)
        out.append(dst)
    return out
