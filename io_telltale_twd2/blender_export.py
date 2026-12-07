"""Export Blender armatures/meshes to Telltale TWD Season Two .skl / .d3dmesh."""
import json
import os

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Quaternion

from . import d3dmesh as D
from . import materials as MT
from .blender_import import CONV, CONV_INV, tex_prop
from .hashdb import crc64, symbol_hash, texture_hash
from .skl import Bone, Skeleton, DEFAULT_CONSTRAINT, DEFAULT_SCALES, DEFAULT_XFORM

DEFAULT_ROOT_PARENT_HASH = 0x7dc5f26128ec8012


# ---------------------------------------------------------------- skeleton
def _ordered_bones(arm):
    bones = list(arm.bones)
    bones.sort(key=lambda b: (b.get('tt_index', 1 << 30), b.name))
    out = []
    done = set()

    def visit(b):
        if b.name in done:
            return
        if b.parent is not None:
            visit(b.parent)
        done.add(b.name)
        out.append(b)
    for b in bones:
        visit(b)
    return out


def export_skl(arm_obj, path):
    arm = arm_obj.data
    skel = Skeleton()
    if 'tt_skl_header' in arm_obj:
        skel.header = bytes.fromhex(arm_obj['tt_skl_header'])
    skel.version = 6 if skel.header[:4] == b'6VSM' else 5
    bones = _ordered_bones(arm)
    index = {b.name: i for i, b in enumerate(bones)}
    world = {}
    for b in bones:
        M = b.matrix_local.normalized()
        if 'tt_axis_fix' in b:
            # undo the display re-orientation applied on import
            M = M @ Quaternion(list(b['tt_axis_fix'])).normalized().to_matrix().to_4x4().inverted()
        world[b.name] = (CONV_INV @ M).normalized()
    for b in bones:
        sb = Bone()
        sb.hash = symbol_hash(b.name)
        W = world[b.name]
        if b.parent is not None:
            sb.parent = index[b.parent.name]
            sb.parent_hash = symbol_hash(b.parent.name)
            local = world[b.parent.name].inverted() @ W
        else:
            sb.parent = -1
            sb.parent_hash = int(b.get('tt_parent_hash', '%016x' % DEFAULT_ROOT_PARENT_HASH), 16)
            local = W
        t = local.to_translation()
        q = local.to_quaternion().normalized()
        sb.pos = [t.x, t.y, t.z]
        sb.rot = [q.x, q.y, q.z, q.w]
        if 'tt_rest' in b:
            # bone not moved since import: write the original values bit-for-bit
            r = [float(v) for v in b['tt_rest']]
            dq = abs(sum(a * c for a, c in zip(r[3:7], sb.rot)))
            if max(abs(a - c) for a, c in zip(r[:3], sb.pos)) < 2e-4 and dq > 1 - 1e-6:
                sb.pos, sb.rot = r[:3], r[3:7]
        src = b
        while src is not None and 'tt_groups' not in src:
            src = src.parent
        if src is not None:
            sb.groups = [tuple(g) for g in json.loads(src['tt_groups'])]
        else:
            sb.groups = [('AG_BodyUpper', 1.0)]
        sb.constraint = bytes.fromhex(b['tt_constraint']) if 'tt_constraint' in b else DEFAULT_CONSTRAINT
        if 'tt_scales' in b:
            sb.scales = [float(v) for v in b['tt_scales']]
        elif src is not None and 'tt_scales' in src:
            sb.scales = [float(v) for v in src['tt_scales']]
        else:
            sb.scales = list(DEFAULT_SCALES)
        sb.xform = [float(v) for v in b['tt_xform']] if 'tt_xform' in b else list(DEFAULT_XFORM)
        sb.flags = int(b.get('tt_flags', 0))
        if skel.version == 6:
            m = b.get('tt_mirror', b.name)
            if isinstance(m, str) and m.startswith('0x') and m[2:] and m not in index:
                sb.mirror_hash, sb.mirror_index = int(m, 16), index[b.name]
            else:
                m = m if m in index else b.name
                sb.mirror_hash, sb.mirror_index = symbol_hash(m), index[m]
        skel.bones.append(sb)
    skel.save(path)
    return len(skel.bones)


# -------------------------------------------------------------------- mesh
def _bounds(p):
    if len(p) == 0:
        return [0.0] * 6, [0.0] * 4
    mn = p.min(0)
    mx = p.max(0)
    c = (mn + mx) * 0.5
    r = float(np.sqrt(((p - c) ** 2).sum(1).max()))
    return [float(v) for v in mn] + [float(v) for v in mx], [float(c[0]), float(c[1]), float(c[2]), r]


def _inside(inner, outer, eps=1e-4):
    """bbox `inner` (min xyz, max xyz) lies within bbox `outer`."""
    return all(inner[i] >= outer[i] - eps for i in range(3)) and \
        all(inner[i] <= outer[i] + eps for i in range(3, 6))


def _union(a, b):
    return [min(a[i], b[i]) for i in range(3)] + [max(a[i], b[i]) for i in range(3, 6)]


def _sphere_of(bb):
    c = [(bb[i] + bb[i + 3]) * 0.5 for i in range(3)]
    r = (sum((bb[i + 3] - bb[i]) ** 2 for i in range(3)) ** 0.5) * 0.5
    return c + [r]


def _reuse_bounds(new_bb, new_sp, old):
    """Keep the game's original bounds while the new geometry fits; otherwise grow them."""
    if not old:
        return new_bb, new_sp
    obb, osp = old
    if _inside(new_bb, obb):
        return list(obb), list(osp)
    u = _union(obb, new_bb)
    return u, _sphere_of(u)


def _to_tt(a):
    a = np.asarray(a, np.float64).reshape(-1, 3)
    return np.stack([a[:, 0], a[:, 2], -a[:, 1]], 1)


def _gather_object(obj, depsgraph, arm_obj, bone_names, apply_modifiers):
    """Returns per-corner arrays for one object (all triangles)."""
    disabled = []
    for m in obj.modifiers:
        if m.type == 'ARMATURE' and m.show_viewport:
            m.show_viewport = False
            disabled.append(m)
    try:
        if disabled:
            depsgraph.update()
        src = obj.evaluated_get(depsgraph) if apply_modifiers else obj
        me = bpy.data.meshes.new_from_object(src, preserve_all_data_layers=True, depsgraph=depsgraph)
    finally:
        for m in disabled:
            m.show_viewport = True
        if disabled:
            depsgraph.update()

    try:
        # space: armature space if skinned to an armature, else world
        if arm_obj is not None:
            mat = arm_obj.matrix_world.inverted() @ obj.matrix_world
        else:
            mat = obj.matrix_world.copy()
        me.transform(mat)
        if mat.determinant() < 0:
            me.flip_normals()

        # keep the shading normals through triangulation
        nl = len(me.loops)
        cn = np.zeros(nl * 3, np.float32)
        if nl:
            me.corner_normals.foreach_get('vector', cn)
        a = me.attributes.new('_tt_cn', 'FLOAT_VECTOR', 'CORNER')
        a.data.foreach_set('vector', cn)

        bm = bmesh.new()
        bm.from_mesh(me)
        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3])
        bm.to_mesh(me)
        bm.free()

        nl = len(me.loops)
        npoly = len(me.polygons)
        loop_v = np.zeros(nl, np.int32)
        me.loops.foreach_get('vertex_index', loop_v)
        cn = np.zeros(nl * 3, np.float32)
        me.attributes['_tt_cn'].data.foreach_get('vector', cn)
        cn = cn.reshape(-1, 3)
        if 'tt_normal_fix' in me.attributes and 'tt_normal_ref' in me.attributes and \
                me.attributes['tt_normal_fix'].domain == 'CORNER':
            # restore game normals Blender could not represent, where unchanged since import
            fix = np.zeros(nl * 3, np.float32)
            ref = np.zeros(nl * 3, np.float32)
            me.attributes['tt_normal_fix'].data.foreach_get('vector', fix)
            me.attributes['tt_normal_ref'].data.foreach_get('vector', ref)
            # attributes are not transformed with the mesh: bring them into export space
            nmat = np.array(mat.to_3x3().inverted_safe().transposed())
            fix = fix.reshape(-1, 3) @ nmat.T
            ref_raw = ref.reshape(-1, 3) @ nmat.T
            ref = ref_raw.copy()
            for arr in (fix, ref):
                ln = np.linalg.norm(arr, axis=1, keepdims=True)
                arr /= np.where(ln > 0, ln, 1)
            cnu = cn / np.maximum(np.linalg.norm(cn, axis=1, keepdims=True), 1e-12)
            same = ((cnu * ref).sum(1) > 0.9999) | \
                (np.linalg.norm(cn - ref_raw, axis=1) < 1e-5)   # also matches zero-length
            use = (np.abs(fix).sum(1) > 0) & same
            cn[use] = fix[use]
        # never export a zero normal: fall back to the face normal
        zero = np.linalg.norm(cn, axis=1) < 1e-6
        if np.any(zero):
            pn = np.zeros(len(me.polygons) * 3, np.float32)
            me.polygons.foreach_get('normal', pn)
            pn = pn.reshape(-1, 3)
            lp = np.zeros(nl, np.int64)
            for pi_, poly in enumerate(me.polygons):
                lp[poly.loop_start:poly.loop_start + poly.loop_total] = pi_
            cn[zero] = pn[lp[zero]]
        pmat = np.zeros(npoly, np.int32)
        me.polygons.foreach_get('material_index', pmat)
        pset = np.full(npoly, -1, np.int32)
        if 'tt_set' in me.attributes and me.attributes['tt_set'].domain == 'FACE':
            me.attributes['tt_set'].data.foreach_get('value', pset)
        pstart = np.zeros(npoly, np.int32)
        me.polygons.foreach_get('loop_start', pstart)
        co = np.zeros(len(me.vertices) * 3, np.float32)
        me.vertices.foreach_get('co', co)
        co = co.reshape(-1, 3)

        uv_names = [l.name for l in me.uv_layers]
        from .blender_uv import resolve_all_uv_layers
        uv_layer_names, uv_notes = resolve_all_uv_layers(obj.data, uv_names)
        uv0_name, uv1_name = uv_layer_names[0], uv_layer_names[1]
        uv_notes = ['%s: %s' % (obj.name, n) for n in uv_notes]
        if uv0_name is None:
            uv_notes.append('%s: no UV layer - UVs exported as 0' % obj.name)

        def get_uv(name):
            if name is None:
                return None
            u = np.zeros(nl * 2, np.float32)
            me.uv_layers[name].data.foreach_get('uv', u)
            return u.reshape(-1, 2)
        uvs = [get_uv(n) for n in uv_layer_names]
        uv0, uv1 = uvs[0], uvs[1]

        tan = np.zeros((nl, 3), np.float32)
        tsign = np.ones(nl, np.float32)
        if uv0_name is not None and nl:
            try:
                me.calc_tangents(uvmap=uv0_name)
                t = np.zeros(nl * 3, np.float32)
                me.loops.foreach_get('tangent', t)
                tan = t.reshape(-1, 3)
                me.loops.foreach_get('bitangent_sign', tsign)
            except Exception as ex:
                print('Telltale: tangent calculation failed: %s' % ex)

        nvx = len(me.vertices)
        value = np.ones(nvx, np.float32)
        if 'tt_value' in me.attributes and me.attributes['tt_value'].domain == 'POINT':
            me.attributes['tt_value'].data.foreach_get('value', value)
        elif 'tt_color1' in me.attributes and me.attributes['tt_color1'].domain == 'POINT':
            # Definitive Series import: the same per-vertex value is its colour's alpha
            c_ = np.zeros(nvx * 4, np.float32)
            me.attributes['tt_color1'].data.foreach_get('color', c_)
            value = c_.reshape(-1, 4)[:, 3].copy()
        normal2 = None
        if 'tt_normal2' in me.attributes and me.attributes['tt_normal2'].domain == 'POINT':
            normal2 = np.zeros(nvx * 3, np.float32)
            me.attributes['tt_normal2'].data.foreach_get('vector', normal2)
            normal2 = normal2.reshape(-1, 3)
        colors = {}
        for cname in ('tt_color1',):
            at = me.attributes.get(cname)
            if at is not None and at.domain == 'POINT' and at.data_type == 'FLOAT_COLOR':
                c = np.zeros(nvx * 4, np.float32)
                at.data.foreach_get('color', c)
                colors[cname] = c.reshape(-1, 4)
        extra = {}
        for at in me.attributes:
            if at.name.startswith('tt_slot') and at.domain == 'POINT' and at.data_type == 'FLOAT_COLOR':
                c = np.zeros(nvx * 4, np.float32)
                at.data.foreach_get('color', c)
                extra[int(at.name[7:])] = c.reshape(-1, 4)

        # weights (top 4)
        gidx_name = {g.index: g.name for g in obj.vertex_groups}
        weights = []
        for v in me.vertices:
            infl = []
            for g in v.groups:
                n = gidx_name.get(g.group)
                if n is None or g.weight <= 0:
                    continue
                if bone_names is not None and n not in bone_names:
                    continue
                infl.append((g.weight, n))
            infl.sort(key=lambda x: -x[0])
            weights.append(infl[:4])

        mats = [m.name if m else None for m in me.materials]
        mat_objs = [m for m in me.materials]
    finally:
        bpy.data.meshes.remove(me)

    return dict(pset=pset, uvs=uvs, uv_layer_names=uv_layer_names, uv_notes=uv_notes, uv1_missing=uv1_name is None, loop_v=loop_v, cn=cn, pmat=pmat, pstart=pstart, co=co, uv0=uv0, uv1=uv1,
                tan=tan, tsign=tsign, value=value, normal2=normal2, extra=extra,
                weights=weights, mats=mats, mat_objs=mat_objs, colors=colors)


class _MatInfo:
    def __init__(self, mat, ntypes):
        self.name = mat.name if mat else ''
        tp = mat.ttwd2 if mat is not None and hasattr(mat, 'ttwd2') else None
        if tp is not None and tp.is_telltale:
            self.tex = tp.textures()[:ntypes] + [''] * max(0, ntypes - 11)
            self.flags, self.trailer = tp.encode()
            self.alpha = tp.alpha_value() != MT.ALPHA_OPAQUE
        else:
            # material made in Blender (or by add-on 1.0): defaults / legacy properties
            self.tex = [str(mat.get(tex_prop(t), '')) if mat else '' for t in range(ntypes)]
            if not any(self.tex):
                img = None
                if mat is not None and mat.use_nodes and mat.node_tree:
                    for n in mat.node_tree.nodes:
                        if n.type == 'TEX_IMAGE' and n.image:
                            img = n.image
                            break
                self.tex[0] = os.path.splitext(img.name)[0] if img else (mat.name if mat else 'default')
            trailer = bytes.fromhex(mat['tt_trailer']) if mat and 'tt_trailer' in mat else MT.DEFAULT_TRAILER
            flags = int(mat.get('tt_flags', MT.FLAG_BASE)) if mat else MT.FLAG_BASE
            p = MT.decode(flags, trailer)
            if 'tt_flags' not in (mat or {}):
                p['bump_strength'] = MT.DEFAULT_BUMP
            self.flags, self.trailer = MT.encode(p, trailer, has_normal_tex=bool(self.tex[2]),
                                                 has_detail_tex=bool(self.tex[4]))
            self.alpha = p['alpha_mode'] != MT.ALPHA_OPAQUE
        self.has_normal = bool(self.flags & MT.FLAG_NORMAL)
        unk = list(mat['tt_unk']) if mat and 'tt_unk' in mat else [-1, -1]
        self.unk_a, self.unk_b = int(unk[0]), int(unk[1])
        self.local_xforms = bytes.fromhex(mat['tt_local_xforms']) if mat and 'tt_local_xforms' in mat \
            else b'\0\0\0\0'


def _s2_meta(o):
    """The Season Two metadata of an object (None for Definitive Series imports)."""
    if 'tt_mesh_meta' not in o:
        return None
    try:
        mm = json.loads(o['tt_mesh_meta'])
    except ValueError:
        return None
    return None if mm.get('game') == 'tds' else mm


def export_d3dmesh(context, objects, path, arm_obj=None, apply_modifiers=True, max_bones=64,
                   keep_objects_separate=True, add_uv_slots=False, all_uv_layers=False,
                   report=print, template_meta=None):
    objects = [o for o in objects if o.type == 'MESH']
    if not objects:
        raise ValueError('No mesh objects to export.')
    depsgraph = context.evaluated_depsgraph_get()

    meta = None
    texmeta = {}
    target = os.path.basename(path).lower()
    # prefer the stored data of the mesh being written (same file name), else the first one
    for o in objects:
        mm = _s2_meta(o)
        if mm and mm.get('name', '').lower() == target:
            meta = mm
            break
    for o in objects:
        if _s2_meta(o):
            meta = meta or _s2_meta(o)
            for k, v in json.loads(o.get('tt_textures', '{}')).items():
                # keep the largest game value when several source meshes use a texture
                if k in texmeta and len(v) > 2 and len(texmeta[k]) > 2:
                    v = list(v)
                    v[2] = max(v[2], texmeta[k][2])
                texmeta[k] = v
    if meta is None and template_meta is not None:
        meta = template_meta          # e.g. a Definitive Series mesh written for Season Two
    m = D.D3DMesh()
    if meta:
        m.header = bytes.fromhex(meta['header'])
        m.version = meta['version']
        m.mesh_flags = bytes.fromhex(meta['mesh_flags'])
        m.post_sets_raw = bytes.fromhex(meta['post_sets_raw'])
        m.pre_tex_raw = bytes.fromhex(meta['pre_tex_raw'])
        m.post_tex_tail = bytes.fromhex(meta['post_tex_tail'])
        m.has_palette_block = meta.get('has_palette_block', True)
        if meta.get('no_uv_scales'):
            m._no_uv_scales = True
        m.ib_flag = bytes.fromhex(meta['ib_flag'])
        m.ib_format = meta['ib_format']
        m.ib_post = bytes.fromhex(meta['ib_post'])
        m.vb_header = bytes.fromhex(meta['vb_header'])
        m.stride = meta['stride']
        m.components = [tuple(c) for c in meta['components']]
        m.tail = bytes.fromhex(meta['tail'])
        ntypes = meta.get('num_texture_types', D.NUM_TEXTURE_TYPES)
    else:
        ntypes = D.NUM_TEXTURE_TYPES
    m.name = os.path.basename(path)
    if meta is not None and 'palettes' not in meta:
        report('These objects were imported with an older version of the add-on, so the '
               "game's original triangle sets and bone palettes can't be rebuilt. Re-import "
               'the .d3dmesh and redo the changes for a game-safe export.')
    idx_mul = int(objects[0].get('tt_bone_index_mul', 3))

    if arm_obj is None:
        for o in objects:
            for mod in o.modifiers:
                if mod.type == 'ARMATURE' and mod.object:
                    arm_obj = mod.object
                    break
            if arm_obj is None and o.parent and o.parent.type == 'ARMATURE':
                arm_obj = o.parent
            if arm_obj:
                break
    bone_names = set(b.name for b in arm_obj.data.bones) if arm_obj else None
    root_bone = None
    if arm_obj:
        roots = [b for b in _ordered_bones(arm_obj.data) if b.parent is None]
        root_bone = roots[0].name if roots else None

    # ---- gather all corners
    mat_infos = []
    mat_lookup = {}
    C_pos, C_n, C_tan, C_vid, C_mat, C_obj, C_set = [], [], [], [], [], [], []
    R_uv = [[] for _ in range(D.NUM_UV_CHANNELS)]     # per object: UVs or None (no layer)
    R_names, R_n = [], []
    uv_slots = D.uv_channel_slots(m.components)
    V_w, V_value, V_n2, V_extra = [], [], [], {}
    voff = 0
    for o in objects:
        g = _gather_object(o, depsgraph, arm_obj, bone_names, apply_modifiers)
        for n in g['uv_notes']:
            report(n)
        local_mat = []
        for mo in (g['mat_objs'] or [None]):
            key = mo.name if mo else None
            if key not in mat_lookup:
                mat_lookup[key] = len(mat_infos)
                mat_infos.append(_MatInfo(mo, ntypes))
            local_mat.append(mat_lookup[key])
            mi_ = mat_infos[mat_lookup[key]]
            if g['uv1_missing'] and len(mi_.tex) > 4 and mi_.tex[4]:
                report('%s: material "%s" has a detail texture but the mesh has no '
                       'UV3 (ink) layer; UV1 was used' % (o.name, mi_.name))
        nl = len(g['loop_v'])
        pm = np.clip(g['pmat'], 0, len(local_mat) - 1)
        corner_mat = np.repeat(np.array(local_mat)[pm], 3) if len(pm) else np.zeros(0, int)
        C_vid.append(g['loop_v'] + voff)
        C_obj.append(np.full(nl, len(C_obj), np.int64))
        same_src = False
        if meta and _s2_meta(o):
            same_src = _s2_meta(o).get('name') == meta.get('name')
        ps_ = g['pset'].astype(np.int64) if same_src else np.full(len(g['pset']), -1, np.int64)
        C_set.append(np.repeat(ps_, 3) if len(ps_) else np.zeros(0, np.int64))
        C_pos.append(g['co'][g['loop_v']])
        C_n.append(g['cn'])
        for ch in range(D.NUM_UV_CHANNELS):
            R_uv[ch].append(g['uvs'][ch])
        R_names.append((o.name, g['uv_layer_names']))
        R_n.append(nl)
        C_tan.append(np.concatenate([g['tan'], g['tsign'][:, None]], 1))
        C_mat.append(corner_mat)
        V_w += g['weights']
        V_value.append(g['value'])
        nvx = len(g['co'])
        V_n2.append(g['normal2'] if g['normal2'] is not None else np.full((nvx, 3), np.nan, np.float32))
        for s, arr in g['extra'].items():
            V_extra.setdefault(s, []).append((voff, arr))
        voff += nvx
    C_vid = np.concatenate(C_vid)
    C_pos = np.concatenate(C_pos).astype(np.float64)
    C_n = np.concatenate(C_n).astype(np.float64)
    # ---- UV channels. UV1 is required; a missing UV3 (ink) copies UV1. UV2 / UV4 (and UV3 if
    # the layout lacks it) are written only when the layout has their slot - or, with
    # add_uv_slots, when the layer differs from UV1 (layers that are plain copies of UV1, as
    # created on import, never add a slot)
    uv1_all = [u if u is not None else np.zeros((n, 2), np.float32)
               for u, n in zip(R_uv[0], R_n)]
    C_uv = []
    for ch in range(D.NUM_UV_CHANNELS):
        parts = [u if u is not None else (uv1_all[i] if (ch == 1 or all_uv_layers) else
                                          (uv1_all[i] if uv_slots[ch] is None else
                                           np.zeros((R_n[i], 2), np.float32)))
                 for i, u in enumerate(R_uv[ch])]
        arr = np.concatenate(parts).astype(np.float64) if parts else np.zeros((0, 2))
        if uv_slots[ch] is None and ch > 0:
            given = [i for i, u in enumerate(R_uv[ch]) if u is not None]
            differs = bool(given) and np.abs(arr - np.concatenate(uv1_all)).max() > 1e-6
            if differs and ch >= 2 and len(C_uv) > 1 and len(C_uv[1]) == len(arr) \
                    and np.abs(arr - C_uv[1]).max() <= 1e-6:
                differs = False          # a copy of the ink layer (as imported) is unused
            if (differs and add_uv_slots) or all_uv_layers:
                slot = D.UV_CHANNEL_SLOT[ch]
                m.components = list(m.components) + [(0, 0, 0)] * (12 - len(m.components))
                m.components[slot] = (m.stride, 2, 4)
                m.stride += 4
                uv_slots[ch] = slot
                report('Added a %s slot (vertex slot %d) to the mesh layout; vertices are now '
                       '%d bytes' % (D.UV_CHANNEL_NAMES[ch], slot, m.stride))
            elif differs:
                report('%s not exported: this mesh layout has no %s slot (layer "%s" on %s). '
                       'Turn on "Add missing UV slots" to write it'
                       % (D.UV_CHANNEL_NAMES[ch], D.UV_CHANNEL_NAMES[ch],
                          R_names[given[0]][1][ch], ', '.join(R_names[i][0] for i in given)))
        C_uv.append(arr)
    C_tan = np.concatenate(C_tan).astype(np.float64)
    C_mat = np.concatenate(C_mat)
    C_obj = np.concatenate(C_obj)
    C_set = np.concatenate(C_set)
    V_value = np.concatenate(V_value)
    V_n2 = np.concatenate(V_n2)
    ntri = len(C_vid) // 3
    if ntri == 0:
        raise ValueError('Nothing to export (no faces).')

    skinned = any(len(w) for w in V_w)
    if skinned:
        missing = [i for i, w in enumerate(V_w) if not w]
        if missing:
            if root_bone is None:
                raise ValueError('%d vertices have no bone weights.' % len(missing))
            report('%d vertices had no weights; bound to "%s".' % (len(missing), root_bone))
            for i in missing:
                V_w[i] = [(1.0, root_bone)]

    # ---- UV scale (Telltale stores UVs as snorm16 divided by a per-mesh scale)
    tt_uv = [np.stack([c[:, 0], 1.0 - c[:, 1]], 1) for c in C_uv]
    scales = []
    for ch in range(D.NUM_UV_CHANNELS):
        if getattr(m, '_no_uv_scales', False) or uv_slots[ch] is None:
            scales.append(np.ones(2))
        else:
            scales.append(np.maximum(1.0, np.abs(tt_uv[ch]).max(0)))
    m.uv_scales = [1.0] * 8
    for ch, sc in enumerate(scales):
        pr = D.UV_SCALE_PAIR[ch]
        m.uv_scales[2 * pr:2 * pr + 2] = [float(sc[0]), float(sc[1])]
    tt_uv0 = tt_uv[0]
    sc0 = scales[0]

    # ---- quantised corner keys for vertex welding
    q_n = np.round(C_n * 32767).astype(np.int64)
    used_ch = [ch for ch in range(D.NUM_UV_CHANNELS) if uv_slots[ch] is not None]
    q_uv = np.concatenate([np.round(tt_uv[ch] / scales[ch] * 32767).astype(np.int64)
                           for ch in used_ch], 1) if used_ch else np.zeros((len(C_vid), 0), np.int64)
    q_ts = (C_tan[:, 3] < 0).astype(np.int64)

    # ---- build triangle sets: per material, split by bone count
    tri_mat = C_mat[0::3]
    tri_obj = C_obj[0::3]
    tri_set = C_set[0::3]
    vbones = [[n for _, n in w] for w in V_w]
    chunks = []  # (mat_index, [tri indices], set(bones), original set index)
    # Faces imported from a game mesh remember their original triangle set ('tt_set'), so the
    # original sets are rebuilt in the original order; new faces (-1) follow, grouped per
    # object (Keep objects separate) or per material.
    keys = {}
    first = {}
    for t in range(len(tri_mat)):
        k = (int(tri_set[t]),
             int(tri_obj[t]) if keep_objects_separate or tri_set[t] < 0 else 0,
             int(tri_mat[t]))
        if k not in keys:
            keys[k] = []
            first[k] = t
        keys[k].append(t)
    order = sorted(keys, key=lambda k: (k[0] < 0, k[0] if k[0] >= 0 else 0, first[k]))
    groups = [(k[2], np.array(keys[k], np.int64), k[0]) for k in order]
    for mi, tris, oset in groups:
        if len(tris) == 0:
            continue
        cur, cur_b = [], set()
        for t in tris:
            tb = set()
            for c in range(3):
                tb.update(vbones[C_vid[t * 3 + c]])
            if skinned and len(tb) > max_bones:
                raise ValueError('A triangle uses more than %d bones.' % max_bones)
            if skinned and len(cur_b | tb) > max_bones:
                chunks.append((mi, cur, cur_b, oset))
                cur, cur_b = [], set()
            cur.append(t)
            cur_b |= tb
        if cur:
            chunks.append((mi, cur, cur_b, oset))

    # Bone palettes: start from the game's original palettes (same bones, same order) and put
    # every set back on the palette it used; only bones they cannot hold go elsewhere.
    orig_pals = [list(p) for p in (meta or {}).get('palettes', [])]
    set_pal = list((meta or {}).get('set_palette', []))
    palettes = [list(p) for p in orig_pals]
    limit = max(max_bones, max([len(p) for p in orig_pals] or [0]))
    chunk_pal = []
    for mi, tris, bset, oset in chunks:
        if not skinned:
            chunk_pal.append(0)
            continue
        choice = None
        pref = set_pal[oset] if 0 <= oset < len(set_pal) and set_pal[oset] < len(palettes) else None
        if pref is not None and bset <= set(palettes[pref]):
            choice = pref
        if choice is None:
            for pi, pal in enumerate(palettes):
                if bset <= set(pal):
                    choice = pi
                    break
        if choice is None:
            cands = ([pref] if pref is not None else []) + list(range(len(palettes)))
            for pi in cands:
                pal = palettes[pi]
                cap = max_bones if pi >= len(orig_pals) else limit
                if len(set(pal) | bset) <= cap:
                    choice = pi
                    break
        if choice is None:
            palettes.append([])
            choice = len(palettes) - 1
        pal = palettes[choice]
        for b in sorted(bset, key=str.lower):
            if b not in pal:
                pal.append(b)       # appended: existing bones keep their slots
        chunk_pal.append(choice)
    pal_origin = list(range(len(palettes)))
    if skinned:
        # drop palettes no set uses, keep the order of the rest
        used = sorted(set(chunk_pal))
        pal_origin = [u if u < len(orig_pals) else None for u in used]
        remap = {old: new for new, old in enumerate(used)}
        palettes = [palettes[i] for i in used]
        chunk_pal = [remap[c] for c in chunk_pal]
    pal_index = [{b: i for i, b in enumerate(p)} for p in palettes]

    # ---- emit vertices / indices
    out_pos, out_n, out_tan, out_vid = [], [], [], []
    out_uv = [[] for _ in range(D.NUM_UV_CHANNELS)]
    indices = []
    m.sets = []
    nv = 0
    for ci, (mi, tris, bset, oset) in enumerate(chunks):
        mi_info = mat_infos[mi]
        first_v = nv
        lookup = {}
        corners = np.array(tris, np.int64)[:, None] * 3 + np.arange(3)[None, :]
        corners = corners.ravel()
        set_idx = []
        for c in corners:
            k = (int(C_vid[c]), int(q_n[c, 0]), int(q_n[c, 1]), int(q_n[c, 2]), int(q_ts[c])) + \
                tuple(int(x) for x in q_uv[c])
            vi = lookup.get(k)
            if vi is None:
                vi = lookup[k] = nv
                nv += 1
                out_vid.append(int(C_vid[c]))
                out_pos.append(C_pos[c])
                out_n.append(C_n[c])
                for ch in range(D.NUM_UV_CHANNELS):
                    out_uv[ch].append(tt_uv[ch][c])
                out_tan.append(C_tan[c])
            set_idx.append(vi)
        if nv > 65536 and m.ib_format == 101:
            raise ValueError('Mesh has more than 65536 vertices after splitting; '
                             'TWD S2 meshes use 16-bit indices.')
        ts = D.TriangleSet()
        ts.flags = mi_info.flags
        ts.palette = chunk_pal[ci]
        ts.unk_a, ts.unk_b = mi_info.unk_a, mi_info.unk_b
        ts.min_vert = first_v
        ts.max_vert = nv - 1
        ts.start_index = len(indices)
        ts.num_tris = len(tris)
        ts.num_indices = len(tris) * 3
        ts.local_xforms = mi_info.local_xforms
        ts.trailer = mi_info.trailer
        ts._mat = mi_info
        indices += set_idx
        m.sets.append(ts)

    out_vid = np.array(out_vid, np.int64)
    pos_tt = _to_tt(np.array(out_pos))
    n_tt = _to_tt(np.array(out_n))
    ln = np.linalg.norm(n_tt, axis=1, keepdims=True)
    n_tt = n_tt / np.maximum(ln, 1e-8)
    tan = np.array(out_tan)
    t_tt = _to_tt(tan[:, :3])
    t_tt /= np.maximum(np.linalg.norm(t_tt, axis=1, keepdims=True), 1e-8)
    # Telltale's tangent w matches Blender's bitangent sign (verified against game data)
    t_w = np.sign(tan[:, 3])
    t_w[t_w == 0] = 1
    n2 = V_n2[out_vid]
    n2 = np.where(np.isnan(n2), np.array(out_n), n2)
    n2_tt = _to_tt(n2)
    n2_tt /= np.maximum(np.linalg.norm(n2_tt, axis=1, keepdims=True), 1e-8)

    # skin
    bi = np.zeros((nv, 4))
    bw = np.zeros((nv, 4))
    vert_set_pal = np.zeros(nv, np.int64)
    for ts in m.sets:
        vert_set_pal[ts.min_vert:ts.max_vert + 1] = ts.palette
    if skinned:
        for v in range(nv):
            infl = V_w[out_vid[v]]
            tot = sum(w for w, _ in infl)
            ws = [w / tot for w, _ in infl]
            # quantise so the weights sum exactly to 65535
            q = [int(round(w * 65535)) for w in ws]
            q[0] += 65535 - sum(q)
            pidx = pal_index[vert_set_pal[v]]
            for k, (w, n) in enumerate(infl):
                bi[v, k] = pidx[n] * idx_mul
                bw[v, k] = q[k] / 65535.0

    arrays = {
        D.SLOT_POSITION: pos_tt,
        D.SLOT_NORMAL: n_tt,
        D.SLOT_WEIGHTS: bw,
        D.SLOT_INDICES: bi,
        D.SLOT_VALUE: V_value[out_vid][:, None],
        D.SLOT_TANGENT: np.concatenate([t_tt, t_w[:, None]], 1),
        D.SLOT_NORMAL2: n2_tt,
    }
    for ch, slot in enumerate(uv_slots):
        if slot is not None:
            arrays[slot] = np.array(out_uv[ch]) / scales[ch]
    for s, parts in V_extra.items():
        full = np.zeros((voff, 4), np.float32)
        for off, arr in parts:
            full[off:off + len(arr)] = arr
        arrays[s] = full[out_vid]
    for slot, (off, cnt, typ) in enumerate(m.components):
        if cnt and slot in arrays:
            a = np.asarray(arrays[slot], np.float64)
            if a.shape[1] < cnt:
                a = np.concatenate([a, np.zeros((nv, cnt - a.shape[1]))], 1)
            arrays[slot] = a[:, :cnt]
    m.encode_vertices(arrays, nv)
    m.indices = np.array(indices, np.uint32)

    # ---- bounds
    m.bbox, m.sphere = _bounds(pos_tt)
    if meta and meta.get('bounds'):
        m.bbox, m.sphere = _reuse_bounds(m.bbox, m.sphere, meta['bounds'])
    set_bounds = (meta or {}).get('set_bounds', [])
    for ci, ts in enumerate(m.sets):
        ts.bbox, ts.sphere = _bounds(pos_tt[ts.min_vert:ts.max_vert + 1])
        oset = chunks[ci][3]
        if 0 <= oset < len(set_bounds):
            ts.bbox, ts.sphere = _reuse_bounds(ts.bbox, ts.sphere, set_bounds[oset])

    # ---- textures
    m.textures = [[] for _ in range(ntypes)]
    tex_used_verts = [dict() for _ in range(ntypes)]
    for ts in m.sets:
        ts.tex_indices = []
        for t in range(ntypes):
            nm = ts._mat.tex[t] if t < len(ts._mat.tex) else ''
            if not nm:
                ts.tex_indices.append(-1)
                continue
            lst = tex_used_verts[t]
            if nm not in lst:
                lst[nm] = []
            ts.tex_indices.append(list(lst).index(nm))
            lst[nm].append((ts.min_vert, ts.max_vert + 1))
    # keep the game's texture order (sets index into these lists)
    orig_tex = (meta or {}).get('texture_order', [])
    for t in range(ntypes):
        names = list(tex_used_verts[t])
        ohash = orig_tex[t] if t < len(orig_tex) else []
        def okey(nm, ohash=ohash):
            h = '%016x' % texture_hash(nm)
            return (ohash.index(h) if h in ohash else len(ohash), names.index(nm))
        new_names = sorted(names, key=okey)
        if new_names != names:
            remap = {names.index(n): i for i, n in enumerate(new_names)}
            tex_used_verts[t] = {n: tex_used_verts[t][n] for n in new_names}
            for ts in m.sets:
                if ts.tex_indices[t] >= 0:
                    ts.tex_indices[t] = remap[ts.tex_indices[t]]
    uv0_tt = np.array(out_uv[0])
    tri_all = np.array(indices, np.int64).reshape(-1, 3)
    for t in range(ntypes):
        for nm, ranges in tex_used_verts[t].items():
            pts = np.concatenate([pos_tt[a:b] for a, b in ranges])
            bb, sp = _bounds(pts)
            users = [ts for ts in m.sets if ts.tex_indices[t] >= 0 and
                     list(tex_used_verts[t]).index(nm) == ts.tex_indices[t]]
            # value: largest world-area / UV0-area ratio of the triangles using the texture
            val = 0.0
            for ts in users:
                tri = tri_all[ts.start_index // 3:ts.start_index // 3 + ts.num_tris]
                p = pos_tt[tri]
                u = uv0_tt[tri]
                wa = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1) * 0.5
                e1 = u[:, 1] - u[:, 0]
                e2 = u[:, 2] - u[:, 0]
                ua = np.abs(e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]) * 0.5
                ok = ua > 1e-12
                if np.any(ok):
                    val = max(val, float((wa[ok] / ua[ok]).max()))
            flags = MT.texture_flags(any(ts._mat.has_normal for ts in users),
                                     any(ts._mat.alpha for ts in users))
            info = texmeta.get('%d:%s' % (t, nm))
            nh = int(info[1], 16) if info else (symbol_hash(nm) if nm.startswith('0x') else crc64(nm))
            # the game's own value (texture density used to pick mip levels) when the texture
            # came from a game mesh: what we compute can be far lower (Luke's jeans: 6012 vs
            # 884060 in sk54_luke_body) and the engine may then not load usable mips
            if info and len(info) > 2 and info[2] > 0:
                val = max(val, float(info[2]))
            m.textures[t].append(dict(hash=texture_hash(nm), flags=flags, name_hash=nh,
                                      bbox=bb, sphere=sp, value=val or 1.0))

    # ---- palettes
    m.palettes = []
    corner_refs = np.bincount(np.asarray(indices, np.int64), minlength=nv)
    orig_entries = (meta or {}).get('palette_entries', [])
    for pi, pal in enumerate(palettes):
        verts = vert_set_pal == pi
        po = pal_origin[pi] if pi < len(pal_origin) else None
        oents = orig_entries[po] if po is not None and po < len(orig_entries) else []
        opal = orig_pals[po] if po is not None and po < len(orig_pals) else []
        entries = []
        for j, bn in enumerate(pal):
            # game rule (matches 119/120 original entries): bounds of the vertices this bone
            # weights above 0.1; count = triangle corners that use those vertices
            sel = verts & np.any((bi == j * idx_mul) & (bw > 0.1), axis=1)
            if not sel.any():
                sel = verts & np.any((bi == j * idx_mul) & (bw > 0), axis=1)
            bb, sp = _bounds(pos_tt[sel])
            cnt = int(corner_refs[sel].sum())
            if j < len(oents) and j < len(opal) and opal[j] == bn:
                ob, osp, ocnt = oents[j]
                if not sel.any() or _inside(bb, ob):
                    bb, sp, cnt = list(ob), list(osp), ocnt     # unchanged: game's values
                else:
                    bb = _union(ob, bb)
                    sp = _sphere_of(bb)
            entries.append(dict(hash=symbol_hash(bn), bbox=bb, sphere=sp, count=cnt))
        m.palettes.append(entries)

    # textures the mesh being replaced did not use: the game must be able to find them
    new_tex = []
    if orig_tex:
        for t in range(ntypes):
            oh = orig_tex[t] if t < len(orig_tex) else []
            for nm in tex_used_verts[t]:
                if '%016x' % texture_hash(nm) not in oh and nm not in new_tex:
                    new_tex.append(nm)

    m.save(path)
    all_tex = []
    for t in range(ntypes):
        for nm in tex_used_verts[t]:
            if nm not in all_tex:
                all_tex.append(nm)
    return dict(verts=nv, tris=len(indices) // 3, sets=len(m.sets), palettes=len(m.palettes),
                new_textures=new_tex, all_textures=all_tex,
                orig_texture_order=orig_tex)
