"""DXT1 / DXT5 (BC1 / BC3) decoding and encoding and triangle rasterising in pure numpy.

Blender's Python has numpy but not Pillow, so the texture baking in bake.py uses these.
"""
import numpy as np


# ------------------------------------------------------------------ decode
def _565(c):
    r = ((c >> 11) & 31).astype(np.float32) * (255.0 / 31)
    g = ((c >> 5) & 63).astype(np.float32) * (255.0 / 63)
    b = (c & 31).astype(np.float32) * (255.0 / 31)
    return np.stack([r, g, b], -1)


def _color_blocks(blk, force4):
    """blk: (N, 8) uint8 -> (N, 16, 4) uint8 RGBA."""
    c0 = blk[:, 0].astype(np.uint32) | (blk[:, 1].astype(np.uint32) << 8)
    c1 = blk[:, 2].astype(np.uint32) | (blk[:, 3].astype(np.uint32) << 8)
    idx = (blk[:, 4].astype(np.uint32) | (blk[:, 5].astype(np.uint32) << 8) |
           (blk[:, 6].astype(np.uint32) << 16) | (blk[:, 7].astype(np.uint32) << 24))
    a, b = _565(c0), _565(c1)
    four = (c0 > c1) | force4
    pal = np.empty((len(blk), 4, 4), np.float32)
    pal[:, 0, :3], pal[:, 1, :3] = a, b
    pal[:, :, 3] = 255
    pal[:, 2, :3] = np.where(four[:, None], (2 * a + b) / 3, (a + b) / 2)
    pal[:, 3, :3] = np.where(four[:, None], (a + 2 * b) / 3, 0)
    pal[:, 3, 3] = np.where(four, 255, 0)
    sel = (idx[:, None] >> (2 * np.arange(16, dtype=np.uint32))[None, :]) & 3
    out = np.take_along_axis(pal, sel[:, :, None].astype(np.int64).repeat(4, 2), 1)
    return np.clip(out + 0.5, 0, 255).astype(np.uint8)


def _alpha_blocks(blk):
    """blk: (N, 8) uint8 (BC3 alpha) -> (N, 16) uint8."""
    a0 = blk[:, 0].astype(np.float32)
    a1 = blk[:, 1].astype(np.float32)
    bits = np.zeros(len(blk), np.uint64)
    for i in range(6):
        bits |= blk[:, 2 + i].astype(np.uint64) << np.uint64(8 * i)
    pal = np.empty((len(blk), 8), np.float32)
    pal[:, 0], pal[:, 1] = a0, a1
    eight = a0 > a1
    for i in range(1, 7):
        p8 = ((7 - i) * a0 + i * a1) / 7
        if i <= 4:
            p6 = ((5 - i) * a0 + i * a1) / 5
        else:
            p6 = np.full_like(a0, 0.0 if i == 5 else 255.0)
        pal[:, i + 1] = np.where(eight, p8, p6)
    sel = ((bits[:, None] >> (np.uint64(3) * np.arange(16, dtype=np.uint64))[None, :])
           & np.uint64(7)).astype(np.int64)
    return np.clip(np.take_along_axis(pal, sel, 1) + 0.5, 0, 255).astype(np.uint8)


def decode(data, w, h, fmt):
    """DXT data of one mip -> (h, w, 4) uint8 RGBA. fmt: 'DXT1' or 'DXT5'."""
    bw, bh = max(1, (w + 3) // 4), max(1, (h + 3) // 4)
    bs = 8 if fmt in ('DXT1', 'BC4') else 16
    raw = np.frombuffer(bytes(data[:bw * bh * bs]), np.uint8).reshape(-1, bs)
    if fmt in ('BC4', 'BC5'):
        # one / two channels coded like DXT5 alpha: red (BC4), red + green (BC5)
        px = np.zeros((len(raw), 16, 4), np.uint8)
        px[:, :, 3] = 255
        r = _alpha_blocks(raw[:, :8])
        px[:, :, 0] = r
        if fmt == 'BC5':
            px[:, :, 1] = _alpha_blocks(raw[:, 8:16])
        else:
            px[:, :, 1] = r
            px[:, :, 2] = r
    elif fmt == 'DXT1':
        px = _color_blocks(raw, np.zeros(len(raw), bool))
    else:
        px = _color_blocks(raw[:, 8:], np.ones(len(raw), bool))
        px[:, :, 3] = _alpha_blocks(raw[:, :8])
    img = px.reshape(bh, bw, 4, 4, 4).transpose(0, 2, 1, 3, 4).reshape(bh * 4, bw * 4, 4)
    return img[:h, :w].copy()


# ------------------------------------------------------------------ encode
def _to565(c):
    c = np.clip(c, 0, 255)
    return ((np.rint(c[..., 0] * 31 / 255).astype(np.uint32) << 11) |
            (np.rint(c[..., 1] * 63 / 255).astype(np.uint32) << 5) |
            np.rint(c[..., 2] * 31 / 255).astype(np.uint32))


def _encode_color(px):
    """px: (N, 16, 3) float -> (N, 8) uint8, 4-colour mode."""
    n = len(px)
    mean = px.mean(1, keepdims=True)
    d = px - mean
    cov = np.einsum('nki,nkj->nij', d, d)
    axis = np.ones((n, 3), np.float32)
    for _ in range(8):                                   # power iteration
        axis = np.einsum('nij,nj->ni', cov, axis)
        axis /= np.linalg.norm(axis, axis=1, keepdims=True) + 1e-12
    proj = np.einsum('nki,ni->nk', d, axis)
    lo = np.take_along_axis(px, proj.argmin(1)[:, None, None].repeat(3, 2), 1)[:, 0]
    hi = np.take_along_axis(px, proj.argmax(1)[:, None, None].repeat(3, 2), 1)[:, 0]
    c0, c1 = _to565(hi), _to565(lo)
    swap = c0 < c1
    c0, c1 = np.where(swap, c1, c0), np.where(swap, c0, c1)
    a, b = _565(c0), _565(c1)
    pal = np.stack([a, b, (2 * a + b) / 3, (a + 2 * b) / 3], 1)
    dist = ((px[:, :, None, :] - pal[:, None, :, :]) ** 2).sum(-1)
    sel = dist.argmin(2).astype(np.uint32)
    sel[c0 == c1] = 0
    # c0 == c1 would mean 3-colour mode; nudge so the block stays 4-colour
    eq = c0 == c1
    c1 = np.where(eq & (c1 > 0), c1 - 1, c1)
    c0 = np.where(eq & (c1 == 0) & (c0 == 0), 1, c0)
    idx = np.zeros(n, np.uint32)
    for k in range(16):
        idx |= sel[:, k] << np.uint32(2 * k)
    out = np.zeros((n, 8), np.uint8)
    out[:, 0], out[:, 1] = c0 & 255, c0 >> 8
    out[:, 2], out[:, 3] = c1 & 255, c1 >> 8
    for k in range(4):
        out[:, 4 + k] = (idx >> np.uint32(8 * k)) & 255
    return out


def _encode_alpha(a):
    """a: (N, 16) float -> (N, 8) uint8 (8-alpha mode)."""
    n = len(a)
    a0 = np.clip(np.rint(a.max(1)), 0, 255)
    a1 = np.clip(np.rint(a.min(1)), 0, 255)
    same = a0 == a1
    a0 = np.where(same & (a0 < 255), a0 + 1, a0)
    a1 = np.where(same & (a0 == 255) & (a1 == 255), 254, a1)
    pal = np.stack([a0, a1] + [((7 - i) * a0 + i * a1) / 7 for i in range(1, 7)], 1)
    sel = np.abs(a[:, :, None] - pal[:, None, :]).argmin(2).astype(np.uint64)
    bits = np.zeros(n, np.uint64)
    for k in range(16):
        bits |= sel[:, k] << np.uint64(3 * k)
    out = np.zeros((n, 8), np.uint8)
    out[:, 0], out[:, 1] = a0.astype(np.uint8), a1.astype(np.uint8)
    for k in range(6):
        out[:, 2 + k] = ((bits >> np.uint64(8 * k)) & np.uint64(255)).astype(np.uint8)
    return out


def encode(img, fmt):
    """(h, w, 3|4) uint8 -> DXT bytes (blocks in raster order). h, w padded to 4."""
    h, w = img.shape[:2]
    bh, bw = max(1, (h + 3) // 4), max(1, (w + 3) // 4)
    pad = np.zeros((bh * 4, bw * 4, 4), np.float32)
    pad[..., 3] = 255
    pad[:h, :w, :img.shape[2]] = img
    if h < bh * 4:
        pad[h:, :w] = pad[h - 1:h, :w]
    if w < bw * 4:
        pad[:, w:] = pad[:, w - 1:w]
    blocks = pad.reshape(bh, 4, bw, 4, 4).transpose(0, 2, 1, 3, 4).reshape(-1, 16, 4)
    col = _encode_color(blocks[:, :, :3])
    if fmt == 'DXT1':
        return col.tobytes()
    alp = _encode_alpha(blocks[:, :, 3])
    return np.concatenate([alp, col], 1).tobytes()


# ------------------------------------------------------------------ raster
def raster(tris, uv, size, off=(0.0, 0.0)):
    """Fill triangles (vertex indices into uv, coordinates 0..1) on a size x size grid.
    Pixels whose centre is inside, plus each corner's pixel (so tiny triangles show)."""
    m = np.zeros((size, size), bool)
    if len(tris) == 0:
        return m
    p = (np.asarray(uv, np.float64)[np.asarray(tris)] + off) * size     # (T, 3, 2)
    for (ax, ay), (bx, by), (cx, cy) in p:
        x0 = max(int(np.floor(min(ax, bx, cx))), 0)
        x1 = min(int(np.ceil(max(ax, bx, cx))), size - 1)
        y0 = max(int(np.floor(min(ay, by, cy))), 0)
        y1 = min(int(np.ceil(max(ay, by, cy))), size - 1)
        if x1 < x0 or y1 < y0:
            continue
        gy, gx = np.mgrid[y0:y1 + 1, x0:x1 + 1]
        px, py = gx + 0.5, gy + 0.5
        e0 = (bx - ax) * (py - ay) - (by - ay) * (px - ax)
        e1 = (cx - bx) * (py - by) - (cy - by) * (px - bx)
        e2 = (ax - cx) * (py - cy) - (ay - cy) * (px - cx)
        eps = 1e-9
        inside = ((e0 >= -eps) & (e1 >= -eps) & (e2 >= -eps)) | \
                 ((e0 <= eps) & (e1 <= eps) & (e2 <= eps))
        m[gy[inside], gx[inside]] = True
    c = np.floor(p.reshape(-1, 2)).astype(int)
    ok = (c[:, 0] >= 0) & (c[:, 0] < size) & (c[:, 1] >= 0) & (c[:, 1] < size)
    m[c[ok, 1], c[ok, 0]] = True
    return m
