"""Move parts that use another character's textures onto the target mesh's own textures.

TWD S2 may not load a texture the original mesh did not use (Luke's jeans on Kenny render
black even with Luke's .d3dtx shipped in the mod). This bakes such parts into the target's own
textures instead:

* parts whose colour texture is new are grouped by that texture
* a host is picked: one of the target's own colour textures, same size, used by the mesh
* the part's UV islands are placed in free space of the host (the area of deleted geometry,
  e.g. Kenny's own legs); small host islands in the way are moved elsewhere with their pixels
* the part's pixels (colour, ink, normal map when the host has one) are copied into the host
  textures, whose edited copies are written next to the mesh
* the part then uses the host's material and textures; the new textures are no longer needed

Works on the written .d3dmesh file. Needs only numpy (DXT coding in texcodec.py), which
Blender ships.
"""
import io
import os
import struct

import numpy as np

from . import d3dmesh as D
from .d3dtx import _find_header, _regions
from . import texcodec as TC
from .hashdb import crc64

FMT_DXT1, FMT_DXT5, FMT_L8 = 0x40, 0x42, 0x10
FMT_BC4, FMT_BC5 = 0x43, 0x44
_CODEC = {FMT_DXT1: 'DXT1', FMT_DXT5: 'DXT5', FMT_BC4: 'BC4', FMT_BC5: 'BC5'}
SLOT_DIFFUSE, SLOT_NORMAL, SLOT_DETAIL = 0, 2, 4
GRID = 256          # placement search resolution
DIL = 2             # safety margin (grid pixels) around islands


class BakeError(Exception):
    pass


def _texture_hash(name):
    return crc64(name + '.d3dtx')


# ------------------------------------------------------------------ textures
class Tex:
    def __init__(self, path):
        with open(path, 'rb') as f:
            self.d = f.read()
        self.path = path
        self.inverted = self.d[:4] == b'6VSM'    # Definitive Series: ink is white on black
        self.asz = struct.unpack_from('<I', self.d, 12)[0]
        self.mips, self.w, self.h, self.fmt = _find_header(self.d)
        if self.fmt not in (FMT_DXT1, FMT_DXT5, FMT_L8, FMT_BC4, FMT_BC5):
            raise BakeError('%s: texture format 0x%X not supported'
                            % (os.path.basename(path), self.fmt))
        self.regs = _regions(self.d, self.mips, self.asz)
        data = self.d[len(self.d) - self.asz:]
        self.chunks = {}
        p = 0
        for m, s, pitch in self.regs:
            self.chunks[m] = [bytearray(data[p:p + s]), pitch]
            p += s

    def level(self, m):
        mw, mh = max(1, self.w >> m), max(1, self.h >> m)
        b, pitch = self.chunks[m]
        if self.fmt in _CODEC:
            return TC.decode(b, mw, mh, _CODEC[self.fmt])
        return np.frombuffer(bytes(b), np.uint8).reshape(-1, pitch)[:mh, :mw].copy()

    def set_level(self, m, arr, changed):
        if self.fmt in (FMT_BC4, FMT_BC5):
            raise BakeError('%s: BC4/BC5 textures can be read but not edited'
                            % os.path.basename(self.path))
        mw, mh = max(1, self.w >> m), max(1, self.h >> m)
        b, pitch = self.chunks[m]
        if self.fmt in (FMT_DXT1, FMT_DXT5):
            bw, bh = max(4, mw), max(4, mh)
            enc = TC.encode(arr, 'DXT1' if self.fmt == FMT_DXT1 else 'DXT5')
            bs = 8 if self.fmt == FMT_DXT1 else 16
            nbx = (bw + 3) // 4
            ch = np.zeros(((bh + 3) // 4 * 4, nbx * 4), bool)
            ch[:mh, :mw] = changed
            blk = ch.reshape(ch.shape[0] // 4, 4, nbx, 4).any(axis=(1, 3))
            for by, bx in zip(*np.nonzero(blk)):
                o = (by * nbx + bx) * bs
                if o + bs <= len(b):
                    b[o:o + bs] = enc[o:o + bs]
        else:
            rows = np.frombuffer(bytes(b), np.uint8).reshape(-1, pitch).copy()
            sub = rows[:mh, :mw]
            sub[changed] = arr[changed]
            rows[:mh, :mw] = sub
            b[:] = rows.tobytes()

    def save(self, path):
        data = b''.join(bytes(self.chunks[m][0]) for m, s, p in self.regs)
        with open(path, 'wb') as f:
            f.write(self.d[:len(self.d) - self.asz] + data)


def _down(a):
    h, w = a.shape[:2]
    a = a.astype(np.float32)
    if h > 1:
        a = (a[0::2] + a[1::2]) / 2
    if w > 1:
        a = (a[:, 0::2] + a[:, 1::2]) / 2
    return np.clip(a + 0.5, 0, 255).astype(np.uint8)


def _down_mask(m):
    h, w = m.shape
    if h > 1:
        m = m[0::2] | m[1::2]
    if w > 1:
        m = m[:, 0::2] | m[:, 1::2]
    return m


def _rebuild(tex, base0, changed0):
    cur, ch = base0, changed0
    for m in range(tex.mips):
        if m > 0:
            cur, ch = _down(cur), _down_mask(ch)
            orig = tex.level(m)
            cur = np.where(ch[..., None] if cur.ndim == 3 else ch, cur, orig)
        if ch.any():
            tex.set_level(m, cur, ch)


# ------------------------------------------------------------------ geometry
def _raster(tris, uv, size, off=(0.0, 0.0)):
    return TC.raster(tris, uv, size, off)


def _dilate(m, n):
    m = m.copy()
    for _ in range(n):
        g = m.copy()
        g[1:] |= m[:-1]
        g[:-1] |= m[1:]
        g[:, 1:] |= m[:, :-1]
        g[:, :-1] |= m[:, 1:]
        m = g
    return m


def _islands(tris, nverts):
    parent = np.arange(nverts)

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for t in tris:
        r = find(t[0])
        for v in t[1:]:
            parent[find(v)] = r
    roots = np.array([find(t[0]) for t in tris])
    return [np.nonzero(roots == r)[0] for r in np.unique(roots)]


def _place(mask, occ, prefer=(0, 0), step=1):
    """top-left offset (dx, dy) in grid pixels where `mask` (cropped) fits in free `occ`."""
    ys, xs = np.nonzero(mask)
    y0, x0 = ys.min(), xs.min()
    msk = mask[y0:ys.max() + 1, x0:xs.max() + 1]
    h, w = msk.shape
    S = occ.shape[0]
    cands = [(abs(xx - (x0 + prefer[0])) + abs(yy - (y0 + prefer[1])), yy, xx)
             for yy in range(0, S - h + 1, step) for xx in range(0, S - w + 1, step)]
    cands.sort()
    for _, yy, xx in cands:
        if not (occ[yy:yy + h, xx:xx + w] & msk).any():
            return xx - x0, yy - y0
    return None


# ------------------------------------------------------------------ main
def _uv_scale(M, ch):
    if getattr(M, 'uv_scales', None) is None:
        return np.array([1.0, 1.0])
    return np.array(D.uv_scale(M.uv_scales, ch))


def bake_new_textures(mesh_path, orig_order, names, find_texture, out_dir, report,
                      own_prefix=None, model=None):
    """orig_order: texture_order of the target mesh (hex hashes per slot).
    names: texture names used by the mesh. find_texture(name) -> path or None.
    model: the mesh to work on, if not a Season Two file (see bake_tds.TDSModel).
    Returns the texture names the mesh no longer uses."""
    by_hash = {_texture_hash(n): n for n in names}
    M = model if model is not None else D.D3DMesh.from_file(mesh_path)
    if not orig_order or not M.textures:
        return []
    orig0 = set(orig_order[0]) if orig_order else set()
    tname = lambda slot, i: by_hash.get(M.textures[slot][i]['hash'])  # noqa: E731

    groups = {}
    for si, s in enumerate(M.sets):
        i = s.tex_indices[SLOT_DIFFUSE]
        if i < 0:
            continue
        if '%016x' % M.textures[SLOT_DIFFUSE][i]['hash'] not in orig0:
            groups.setdefault(i, []).append(si)
    if not groups:
        return []
    if own_prefix is None:
        own_prefix = os.path.splitext(os.path.basename(mesh_path))[0]
    own_prefix = own_prefix.lower()

    A = M.decode_vertices()
    sc = _uv_scale(M, 0)
    uv0 = np.asarray(A[1][:, :2], np.float64) * sc
    has_uv1 = 10 in A and A[10] is not None
    sc1 = _uv_scale(M, 1)
    uv1 = np.asarray(A[10][:, :2], np.float64) * sc1 if has_uv1 else uv0.copy()

    def tris(si):
        s = M.sets[si]
        return M.indices[s.start_index:s.start_index + s.num_tris * 3].reshape(-1, 3).astype(int)

    loaded = {}

    def tex(name):
        if name not in loaded:
            p = find_texture(name)
            loaded[name] = Tex(p) if p else None
        return loaded[name]

    edited = {}          # host texture name -> (Tex, mip0 array, changed mask)
    baked = []
    for new_idx, sets in groups.items():
        new_name = tname(SLOT_DIFFUSE, new_idx)
        if not new_name:
            continue
        try:
            src = tex(new_name)
        except BakeError as ex:
            report(str(ex))
            continue
        if src is None:
            report('Could not bake %s: %s.d3dtx not found' % (new_name, new_name))
            continue
        part_t = np.vstack([tris(si) for si in sets])
        part_sets = set(sets)
        # UVs in a neighbouring tile (the texture repeats): bring them into 0..1
        pvv = np.unique(part_t)
        lo = np.floor(uv0[pvv].min(0) + 0.002)
        hi = np.floor(uv0[pvv].max(0) - 0.002)
        if (lo == hi).all() and lo.any():
            same1 = np.abs(uv1[pvv] - uv0[pvv]).max() < 1e-3
            uv0[pvv] -= lo
            if same1:
                uv1[pvv] -= lo
        pu = uv0[pvv]
        if pu.min() < -0.002 or pu.max() > 1.002:
            report('Could not bake %s: its UVs go outside the texture (tiling)' % new_name)
            continue

        # candidate hosts: the target's own colour textures, same size, used by other sets
        hosts = {}
        for si, s in enumerate(M.sets):
            i = s.tex_indices[SLOT_DIFFUSE]
            if si in part_sets or i < 0:
                continue
            if '%016x' % M.textures[SLOT_DIFFUSE][i]['hash'] in orig0:
                hosts.setdefault(i, []).append(si)
        part0 = M.sets[sets[0]]
        part_alpha = struct.unpack_from('<I', part0.trailer, 96)[0]
        part_detail = part0.tex_indices[SLOT_DETAIL] >= 0
        plans = []
        tried = []
        for h_idx, h_sets in hosts.items():
            h_name = tname(SLOT_DIFFUSE, h_idx)
            if not h_name:
                continue
            # only the target character's own textures: shared ones (Luke's head on Kenny's
            # hands, sk_wdSharedParts eyes) are used by other characters too
            if not h_name.lower().startswith(own_prefix):
                continue
            hs = M.sets[h_sets[0]]
            if struct.unpack_from('<I', hs.trailer, 96)[0] != part_alpha:
                continue
            hu = uv0[np.unique(np.vstack([tris(x) for x in h_sets]))]
            if hu.min() < -0.002 or hu.max() > 1.002:
                tried.append('%s wraps around (tiling UVs)' % h_name)
                continue
            try:
                ht = edited[h_name][0] if h_name in edited else tex(h_name)
            except BakeError as ex:
                tried.append(str(ex))
                continue
            if ht is None:
                tried.append('%s.d3dtx not found' % h_name)
                continue
            if ht.w != ht.h:
                tried.append('%s is not square (%dx%d)' % (h_name, ht.w, ht.h))
                continue
            pv_all = np.unique(part_t)
            c0 = uv0[pv_all].min(0)
            res = None
            for scale in (1.0, 0.9, 0.8, 0.7, 0.6, 0.5):
                uvs = uv0
                if scale != 1.0:
                    uvs = uv0.copy()
                    uvs[pv_all] = (uv0[pv_all] - c0) * scale + c0
                res = _try_host(M, uvs, uv1, part_t, h_sets, tris, edited.get(h_name))
                if res is not None:
                    break
            if res is None:
                tried.append('no room in %s' % h_name)
                continue
            placements, moves, moved_area = res
            # new uv = uv * scale + offset
            placements = [(gt, scale, c0 * (1 - scale) + shift) for gt, shift in placements]
            score = ((hs.tex_indices[SLOT_DETAIL] >= 0) != part_detail, scale < 1.0,
                     moved_area)
            plans.append((score, h_idx, h_sets, h_name, ht, (placements, moves, moved_area)))
        plans.sort(key=lambda p: p[0])
        done = False
        for score, h_idx, h_sets, h_name, ht, (placements, moves, _) in plans:
            host_set = M.sets[h_sets[0]]
            snapshot = {k: (v[0], v[1].copy(), v[2].copy()) for k, v in edited.items()}
            ok = _copy_pixels(M, uv0, uv1, placements, sets, moves, host_set, src, h_name,
                              ht, tex, tname, new_idx, edited, report)
            if not ok:
                edited.clear()
                edited.update(snapshot)
                tried.append('textures of %s could not be edited' % h_name)
                continue
            for gt, scale, off in placements:
                pv = np.unique(gt)
                uv0[pv] = uv0[pv] * scale + off
                uv1[pv] = uv0[pv]          # ink was resampled onto the colour layout
            for mt, (dx, dy) in moves:
                v = np.unique(mt)
                uv0[v] += (dx, dy)
                uv1[v] += (dx, dy)
            for si in sets:
                s = M.sets[si]
                s.flags = host_set.flags
                s.trailer = host_set.trailer
                s.tex_indices = list(host_set.tex_indices)
            baked.append(new_name)
            report('Baked %s into %s (%d small piece(s) of %s moved to free space%s)'
                   % (new_name, h_name, len(moves), h_name,
                      '; scaled to %d%%' % round(placements[0][1] * 100)
                      if placements[0][1] < 1 else ''))
            done = True
            break
        if not done:
            report('Could not bake %s: %s' % (new_name, '; '.join(tried) or 'no host texture'))

    if not baked:
        return []
    A[1][:, :2] = uv0 / sc
    if has_uv1:
        A[10][:, :2] = uv1 / sc1
    M.encode_vertices({k: v for k, v in A.items() if v is not None}, M.num_verts)
    before = {e['hash'] for t in M.textures for e in t}
    for slot in range(len(M.textures)):
        used = sorted({s.tex_indices[slot] for s in M.sets if s.tex_indices[slot] >= 0})
        remap = {o: n for n, o in enumerate(used)}
        M.textures[slot] = [M.textures[slot][o] for o in used]
        for s in M.sets:
            if s.tex_indices[slot] >= 0:
                s.tex_indices[slot] = remap[s.tex_indices[slot]]
    M.save(mesh_path)
    after = {e['hash'] for t in M.textures for e in t}
    gone = [by_hash[h] for h in before - after if h in by_hash]
    for name, (t, img, ch) in edited.items():
        _rebuild(t, img, ch)
        base = os.path.basename(t.path)
        base = base.split('-', 1)[1] if len(base) > 9 and base[8] == '-' else base
        t.save(os.path.join(out_dir, base))
        report('Wrote edited %s next to the mesh - ship it with the mod' % base)
    return gone


def _try_host(M, uv0, uv1, part_t, h_sets, tris, already):
    """Plan where the part goes in the host texture.
    Returns (placements [(tris, shift)], moves [(host tris, shift)], moved area) or None."""
    G = GRID
    host_t = np.vstack([tris(si) for si in h_sets])
    host_isl = [[ix, _dilate(_raster(host_t[ix], uv0, G), DIL), np.zeros(2, int)]
                for ix in _islands(host_t, M.num_verts)]
    host_area = sum(int(m.sum()) for _, m, _ in host_isl) or 1
    fixed = np.zeros((G, G), bool)               # placed parts + earlier bakes: never moved
    if already is not None:
        fixed |= _dilate(_down_to(already[2], G), DIL)

    def cur_mask(item):
        ix, m, off = item
        if not off.any():
            return m
        out = np.zeros_like(m)
        ys, xs = np.nonzero(m)
        out[ys + off[1], xs + off[0]] = True
        return out

    def attempt(groups):
        state = [[ix, m, off.copy()] for ix, m, off in host_isl]
        fx = fixed.copy()
        placements = []
        moved_area = 0
        for gt in groups:
            part = _dilate(_raster(gt, uv0, G), DIL)
            ys, xs = np.nonzero(part)
            if not len(xs):
                continue
            dys = np.arange(-ys.min(), G - ys.max())
            dxs = np.arange(-xs.min(), G - xs.max())
            if not len(dys) or not len(dxs):
                return None
            P = np.zeros((2 * G, 2 * G))
            P[:G, :G] = part
            FP = np.conj(np.fft.fft2(P))
            sel = np.ix_(dys % (2 * G), dxs % (2 * G))

            def hits(mask):
                O = np.zeros((2 * G, 2 * G))
                O[:G, :G] = mask
                return np.real(np.fft.ifft2(np.fft.fft2(O) * FP))[sel] > 0.5
            cost = hits(fx) * 1e12
            masks = [cur_mask(it) for it in state]
            for it, cm in zip(state, masks):
                cost = cost + hits(cm) * float(it[1].sum())
            dist = np.abs(dys)[:, None] + np.abs(dxs)[None, :]
            iy, ix_ = np.unravel_index(np.argmin(cost * (4 * G) + dist), cost.shape)
            if cost[iy, ix_] >= 1e12:
                return None
            dx, dy = int(dxs[ix_]), int(dys[iy])
            dest = np.zeros((G, G), bool)
            dest[ys + dy, xs + dx] = True
            fx |= dest
            placements.append((gt, np.array([dx / G, dy / G])))
            # move host islands in the way into free space
            occ = fx.copy()
            for cm in masks:
                occ |= cm
            for it, cm in zip(state, masks):
                if not (cm & dest).any():
                    continue
                off = _place(cm, (occ & ~cm) | fx)
                if off is None or not any(off):
                    return None
                ox, oy = off
                ys2, xs2 = np.nonzero(cm)
                occ[ys2 + oy, xs2 + ox] = True
                it[2] = it[2] + np.array([ox, oy])
                moved_area += int(it[1].sum())
            if moved_area > 0.25 * host_area:
                return None
        if not placements:
            return None
        moves = [(host_t[ix], off / G) for ix, m, off in state if off.any()]
        return placements, moves, moved_area

    res = attempt([part_t])
    if res is None:
        # one piece does not fit: place the part's UV islands one by one, largest first
        isl = sorted(_islands(part_t, M.num_verts), key=len, reverse=True)
        res = attempt([part_t[ix] for ix in isl])
    return res


def _down_to(mask, G):
    f = mask.shape[0] // G
    return mask.reshape(G, f, G, f).any(axis=(1, 3))


def _copy_pixels(M, uv0, uv1, placements, sets, moves, host_set, src, h_name, ht, tex,
                 tname, new_idx, edited, report):
    S = ht.w

    def get_edit(name, t):
        if name not in edited:
            edited[name] = (t, t.level(0).copy(), np.zeros((t.h, t.w), bool))
        return edited[name]

    def paste(dst_name, dst_t, src_t, uvs, fill=None, src_uvs=None, invert=False):
        """src_uvs: where the part samples src_t, if not at `uvs` (ink UVs that differ from
        the colour UVs): pixels are then resampled triangle by triangle."""
        St = dst_t.w
        _, img, ch = get_edit(dst_name, dst_t)
        orig = dst_t.level(0)
        for mt, (dx, dy) in moves:
            m = _dilate(_raster(mt, uvs, St), 6 * St // 1024 + 1)
            ys, xs = np.nonzero(m)
            ox, oy = int(round(dx * St)), int(round(dy * St))
            img[ys + oy, xs + ox] = orig[ys, xs]
            ch[ys + oy, xs + ox] = True
        if src_t is not None:
            sl = src_t.level(0)
            if sl.ndim != img.ndim:
                sl = sl[..., 0] if img.ndim == 2 else np.dstack([sl] * 3 + [np.full_like(sl, 255)])
            if invert:
                sl = sl.copy()
                if sl.ndim == 3:
                    sl[..., :3] = 255 - sl[..., :3]
                else:
                    sl = 255 - sl
            if (src_t.w, src_t.h) != (dst_t.w, dst_t.h) and src_uvs is None:
                src_uvs = uvs          # other size: resample triangle by triangle
        for gt, scale, shift in placements:
            if src_t is not None and (src_uvs is not None or scale != 1.0):
                _resample(img, ch, sl, gt, uvs * scale, shift,
                          src_uvs if src_uvs is not None else uvs, St)
                continue
            if src_t is None and scale != 1.0:
                m = _dilate(_raster(gt, uvs * scale + shift, St), 6 * St // 1024 + 1)
                img[m] = fill if img.ndim == 3 else 255
                ch |= m
                continue
            m = _dilate(_raster(gt, uvs, St), 6 * St // 1024 + 1)
            ys, xs = np.nonzero(m)
            ox, oy = int(round(shift[0] * St)), int(round(shift[1] * St))
            ty, tx = ys + oy, xs + ox
            ok = (ty >= 0) & (ty < St) & (tx >= 0) & (tx < St)
            if src_t is not None:
                img[ty[ok], tx[ok]] = sl[ys[ok], xs[ok]]
            else:
                img[ty[ok], tx[ok]] = fill if img.ndim == 3 else 255
            ch[ty[ok], tx[ok]] = True

    # colour
    paste(h_name, ht, src, uv0)
    # ink (detail) and normal map, if the host material has them
    part0 = M.sets[sets[0]]
    pv = np.unique(np.vstack([p[0] for p in placements]))
    ink_differs = np.abs(uv1[pv] - uv0[pv]).max() > 1e-3
    for slot, uvs, fill in ((SLOT_DETAIL, uv0, 255), (SLOT_NORMAL, uv0, (255, 255, 128, 128))):
        hi = host_set.tex_indices[slot]
        if hi < 0:
            continue
        hname = tname(slot, hi)
        try:
            htex = edited[hname][0] if hname in edited else tex(hname)
        except BakeError as ex:
            report(str(ex))
            return False
        if htex is None or htex.w != htex.h:
            report('%s.d3dtx not found' % hname)
            return False
        pi = part0.tex_indices[slot]
        stex = None
        if pi >= 0:
            sname = tname(slot, pi)
            try:
                stex = tex(sname) if sname else None
            except BakeError as ex:
                report(str(ex))
                stex = None
        inv = False
        if slot == SLOT_DETAIL:
            # Definitive Series ink is white on black, Season Two black on white
            if htex.inverted:
                fill = (0, 0, 0, 255)
            inv = stex is not None and stex.inverted != htex.inverted
        paste(hname, htex, stex, uvs, fill=fill,
              src_uvs=uv1 if (slot == SLOT_DETAIL and ink_differs) else None, invert=inv)
    return True


def _resample(img, ch, src, tris, uvs, shift, src_uvs, S):
    """copy src -> img per triangle: destination at (uvs + shift), source at src_uvs."""
    H, W = src.shape[:2]
    for t in tris:
        d = (uvs[t] + shift) * S
        sp = src_uvs[t] * np.array([W, H])
        x0, y0 = np.floor(d.min(0)).astype(int) - 3
        x1, y1 = np.ceil(d.max(0)).astype(int) + 3
        x0, y0 = max(x0, 0), max(y0, 0)
        x1, y1 = min(x1, S - 1), min(y1, S - 1)
        if x1 < x0 or y1 < y0:
            continue
        gy, gx = np.mgrid[y0:y1 + 1, x0:x1 + 1]
        px, py = gx + 0.5, gy + 0.5
        (ax, ay), (bx, by), (cx, cy) = d
        den = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(den) < 1e-9:
            continue
        l1 = ((by - cy) * (px - cx) + (cx - bx) * (py - cy)) / den
        l2 = ((cy - ay) * (px - cx) + (ax - cx) * (py - cy)) / den
        l3 = 1 - l1 - l2
        inside = (l1 >= -0.2) & (l2 >= -0.2) & (l3 >= -0.2)
        if not inside.any():
            continue
        sx = l1 * sp[0, 0] + l2 * sp[1, 0] + l3 * sp[2, 0]
        sy = l1 * sp[0, 1] + l2 * sp[1, 1] + l3 * sp[2, 1]
        sx = np.clip(sx, 0, W - 1).astype(int)
        sy = np.clip(sy, 0, H - 1).astype(int)
        yy, xx = gy[inside], gx[inside]
        img[yy, xx] = src[sy[inside], sx[inside]]
        ch[yy, xx] = True
