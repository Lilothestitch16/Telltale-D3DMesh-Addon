"""Baking for The Telltale Definitive Series: presents a Definitive Series mesh to bake.py
in the shape it expects (triangle sets with per-slot texture indices) and writes the result
back: parts that were baked take the host's material group, unused materials are dropped,
and the mesh is rebuilt."""
import struct

import numpy as np

from . import tds_mesh as T
from .bake import SLOT_DIFFUSE, SLOT_NORMAL, SLOT_DETAIL

SLOTS = {SLOT_DIFFUSE: 'diffuse', SLOT_NORMAL: 'normal', SLOT_DETAIL: 'detail'}


class _Set:
    pass


class TDSModel:
    def __init__(self, path):
        self.path = path
        self.m = T.TDSMesh.from_file(path)
        m = self.m
        self.v = m.decode_vertices()
        self.num_verts = m.num_verts
        self.uv_scales = None
        self.textures = [[] for _ in range(5)]
        index = [{} for _ in range(5)]
        mat_by_hash = {mm.hash: mm for mm in m.materials}
        self.sets = []
        idx = []
        cur = 0
        for g, fl, tris in m.triangles():
            s = _Set()
            s.flags = g                     # bake.py copies the host's: the material group
            mm = mat_by_hash.get(m.groups[g].mat_hash)
            tex = mm.textures() if mm else {}
            s.tex_indices = [-1] * 5
            for slot, name in SLOTS.items():
                h = tex.get(name)
                if name == 'detail' and h is None:
                    h = tex.get('ink')
                if h is None:
                    continue
                if h not in index[slot]:
                    index[slot][h] = len(self.textures[slot])
                    self.textures[slot].append({'hash': h})
                s.tex_indices[slot] = index[slot][h]
            # hosts must be the same kind of material: the game material's layout stands
            # in for Season Two's alpha mode
            key = (len(mm.body) if mm else 0) ^ ((mm.type_hash & 0xFFFF) << 16 if mm else 0)
            s.trailer = b'\0' * 96 + struct.pack('<I', key & 0xFFFFFFFF)
            s.start_index = cur
            s.num_tris = len(tris)
            idx.append(tris.ravel())
            cur += len(tris) * 3
            self.sets.append(s)
        self.indices = np.concatenate(idx) if idx else np.zeros(0, np.int64)
        self.shadow = set(m.shadow_groups())

    def decode_vertices(self):
        uv0 = self.v['uv0'].copy()
        uv1 = self.v.get('uv1', uv0).copy()
        return {1: uv0, 10: uv1}

    def encode_vertices(self, A, n):
        self.v['uv0'] = np.asarray(A[1], np.float64)[:, :2]
        if 10 in A and 'uv1' in self.v:
            self.v['uv1'] = np.asarray(A[10], np.float64)[:, :2]

    def save(self, path):
        m = self.m
        group_tris = {}
        for s in self.sets:
            t = self.indices[s.start_index:s.start_index + s.num_tris * 3].reshape(-1, 3)
            group_tris.setdefault(s.flags, []).append(t)
        used = sorted(group_tris)
        remap = {g: i for i, g in enumerate(used)}
        groups = [m.groups[g] for g in used]
        keep = {g.mat_hash for g in groups}
        m.materials = [mm for mm in m.materials if mm.hash in keep]
        m.groups = groups
        gt = {remap[g]: np.concatenate(t) for g, t in group_tris.items()}
        m.rebuild(self.v, gt, {remap[g] for g in self.shadow if g in remap})
        m.save(path)
