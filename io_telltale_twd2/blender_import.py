"""Import Telltale TWD Season Two .skl / .d3dmesh into Blender."""
import json
import math
import os
import re

import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector

from . import d3dmesh as D
from .blender_material import build_nodes
from .skl import Skeleton

# Telltale is Y-up; Blender is Z-up.  (x, y, z)_tt -> (x, -z, y)_blender
CONV = Matrix(((1, 0, 0, 0), (0, 0, -1, 0), (0, 1, 0, 0), (0, 0, 0, 1)))
CONV_INV = CONV.inverted()

TEXTURE_SLOT_NAMES = ['diffuse', 'slot1', 'normal', 'slot3', 'detail', 'slot5',
                      'slot6', 'slot7', 'slot8', 'slot9', 'slot10']


def tex_prop(i):
    nm = TEXTURE_SLOT_NAMES[i] if i < len(TEXTURE_SLOT_NAMES) else 'slot%d' % i
    return 'tt_tex%d_%s' % (i, nm)


def conv_points(a):
    a = np.asarray(a, np.float64)
    return np.stack([a[:, 0], -a[:, 2], a[:, 1]], axis=1)


def _link(context, obj):
    coll = context.collection or context.scene.collection
    coll.objects.link(obj)


def _set_mode_object(context):
    if context.view_layer.objects.active and context.view_layer.objects.active.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')


# ---------------------------------------------------------------- skeleton
def skeleton_world_matrices(skel):
    mats = []
    for b in skel.bones:
        x, y, z, w = b.rot
        local = Matrix.Translation(Vector(b.pos)) @ Quaternion((w, x, y, z)).normalized().to_matrix().to_4x4()
        if 0 <= b.parent < len(mats):
            mats.append(mats[b.parent] @ local)
        else:
            mats.append(local)
    return mats


def _bone_axis_fixes(skel, W, point_to_children):
    """Per bone: (rotation fixing bone-local Y to point at a child, display length)."""
    n = len(skel.bones)
    children = [[] for _ in range(n)]
    for i, b in enumerate(skel.bones):
        if 0 <= b.parent < n:
            children[b.parent].append(i)
    subtree = [1] * n
    for i in reversed(range(n)):
        for c in children[i]:
            subtree[i] += subtree[c]
    fixes = []
    lengths = []
    for i, b in enumerate(skel.bones):
        x, y, z, w = b.rot
        q = Quaternion((w, x, y, z)).normalized()
        incoming = q.inverted() @ Vector(b.pos)   # parent->bone direction in the bone's frame
        cands = [c for c in children[i] if Vector(skel.bones[c].pos).length > 0.002]
        d = None
        if cands:
            if incoming.length > 0.002:
                inc = incoming.normalized()
                c = max(cands, key=lambda c: Vector(skel.bones[c].pos).normalized().dot(inc))
            else:
                c = max(cands, key=lambda c: subtree[c])
            d = Vector(skel.bones[c].pos)
            L = d.length
        else:
            L = 0.0
            if incoming.length > 0.002:
                d = incoming
        if L < 0.005:
            p = b.parent
            L = min(0.05, max(0.01, lengths[p] * 0.5 if 0 <= p < len(lengths) else 0.05))
        lengths.append(L)
        if point_to_children and d is not None and d.length > 1e-6:
            fixes.append(Vector((0, 1, 0)).rotation_difference(d.normalized()))
        else:
            fixes.append(Quaternion())
    return fixes, lengths


def import_skl(context, path, resolver, point_to_children=True):
    skel = Skeleton.from_file(path)
    name = os.path.splitext(os.path.basename(path))[0]
    _set_mode_object(context)
    arm = bpy.data.armatures.new(name)
    obj = bpy.data.objects.new(name + '_skeleton', arm)
    _link(context, obj)
    arm.display_type = 'OCTAHEDRAL' if point_to_children else 'STICK'
    obj.show_in_front = True

    names = []
    used = set()
    for b in skel.bones:
        n = resolver.bone(b.hash)
        base = n
        k = 1
        while n in used:
            n = '%s.%03d' % (base, k)
            k += 1
        used.add(n)
        names.append(n)

    W = skeleton_world_matrices(skel)
    fixes, lengths = _bone_axis_fixes(skel, W, point_to_children)

    context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    ebs = []
    for i, b in enumerate(skel.bones):
        eb = arm.edit_bones.new(names[i])
        eb.head = (0, 0, 0)
        eb.tail = (0, lengths[i], 0)
        eb.matrix = CONV @ W[i] @ fixes[i].to_matrix().to_4x4()
        ebs.append(eb)
    for i, b in enumerate(skel.bones):
        if 0 <= b.parent < len(ebs):
            ebs[i].parent = ebs[b.parent]
    bpy.ops.object.mode_set(mode='OBJECT')

    for i, b in enumerate(skel.bones):
        bone = arm.bones[names[i]]
        bone['tt_index'] = i
        bone['tt_groups'] = json.dumps(b.groups)
        bone['tt_constraint'] = b.constraint.hex()
        bone['tt_scales'] = [float(v) for v in b.scales]
        bone['tt_xform'] = [float(v) for v in b.xform]
        bone['tt_flags'] = int(b.flags)
        bone['tt_rest'] = [float(v) for v in list(b.pos) + list(b.rot)]
        f = fixes[i]
        if f.angle > 1e-7:
            bone['tt_axis_fix'] = [f.w, f.x, f.y, f.z]
        if b.parent < 0:
            bone['tt_parent_hash'] = '%016x' % b.parent_hash
        if skel.version == 6:
            # mirror bone (left <-> right), by name so it survives reordering
            mi = b.mirror_index if 0 <= b.mirror_index < len(names) else i
            bone['tt_mirror'] = names[mi] if skel.bones[mi].hash == (b.mirror_hash or b.hash) \
                else '0x%016x' % (b.mirror_hash or b.hash)
    obj['tt_skl_version'] = skel.version
    obj['tt_skl_header'] = skel.header.hex()
    obj['tt_skl_name'] = os.path.basename(path)
    obj['tt_skl_path'] = os.path.abspath(path)
    return obj


# -------------------------------------------------------------------- mesh
def make_meta(mesh, resolver):
    """What the Season Two exporter needs to write a mesh like this one back."""
    return dict(
        name=mesh.name, header=mesh.header.hex(), version=mesh.version,
        mesh_flags=mesh.mesh_flags.hex(), post_sets_raw=mesh.post_sets_raw.hex(),
        pre_tex_raw=mesh.pre_tex_raw.hex(), post_tex_tail=mesh.post_tex_tail.hex(),
        no_uv_scales=bool(getattr(mesh, '_no_uv_scales', False)),
        has_palette_block=bool(mesh.has_palette_block),
        ib_flag=mesh.ib_flag.hex(), ib_format=mesh.ib_format, ib_post=mesh.ib_post.hex(),
        vb_header=mesh.vb_header.hex(), stride=mesh.stride,
        components=[list(c) for c in mesh.components], tail=mesh.tail.hex(),
        num_texture_types=len(mesh.textures),
        # original bone palettes (bone names, in order) and the palette each set used
        palettes=[[resolver.bone(e['hash']) for e in pal] for pal in mesh.palettes],
        set_palette=[int(ts.palette) for ts in mesh.sets],
        num_tris=int(sum(ts.num_tris for ts in mesh.sets)),
        # original bounds, reused on export while the geometry still fits inside them
        bounds=[list(mesh.bbox), list(mesh.sphere)],
        set_bounds=[[list(ts.bbox), list(ts.sphere)] for ts in mesh.sets],
        palette_entries=[[[list(e['bbox']), list(e['sphere']), int(e['count'])] for e in pal]
                         for pal in mesh.palettes],
        texture_order=[['%016x' % e['hash'] for e in lst] for lst in mesh.textures])

def _want_uv(ch, in_file, uv24):
    """Whether to make the layer for channel ch (0 UV1, 1 UV3, 2 UV2, 3 UV4)."""
    if ch < 2:
        return True
    return uv24 == 'COPY' or (uv24 == 'FILE' and in_file)


def import_d3dmesh(context, path, resolver, armature=None, load_textures=True,
                   merge_by_distance=False, split='NONE', uv24='COPY', layer2=False):
    """Imports a .d3dmesh. split: 'NONE', 'MATERIAL' or 'SET' (one object per triangle set).
    uv24: UV2 / UV4 layers - 'COPY' always (copies of UV1 where the file has none), 'FILE' only
    where the file has them, 'NONE' never.
    Returns the first object; with splitting, all parts share obj['tt_split_group']."""
    from . import blender_tds as BT
    if BT.is_tds_file(path):
        return BT.import_tds_mesh(context, path, resolver, armature=armature,
                                  load_textures=load_textures, split=split, uv24=uv24,
                                  layer2=layer2)
    mesh = D.D3DMesh.from_file(path)
    folder = os.path.dirname(path)
    base = os.path.splitext(os.path.basename(path))[0]
    attrs = mesh.decode_vertices()
    nv = mesh.num_verts
    if D.SLOT_POSITION not in attrs:
        raise ValueError('Mesh has no positions')

    # texture names
    tex_names = [[resolver.texture(e['hash']) for e in lst] for lst in mesh.textures]

    # per-vertex owning set
    vert_set = np.full(nv, -1, np.int64)
    for si, ts in enumerate(mesh.sets):
        if ts.num_tris == 0:
            continue
        idx = mesh.indices[ts.start_index:ts.start_index + ts.num_tris * 3]
        sel = vert_set[idx] < 0
        vert_set[idx[sel]] = si

    # triangles + material per set
    mat_keys = []
    mat_of_set = []
    for ts in mesh.sets:
        names = []
        for t, ti in enumerate(ts.tex_indices):
            names.append(tex_names[t][ti] if 0 <= t < len(tex_names) and 0 <= ti < len(tex_names[t]) else '')
        key = (ts.flags, tuple(names), ts.trailer, ts.unk_a, ts.unk_b, ts.local_xforms)
        if key not in mat_keys:
            mat_keys.append(key)
        mat_of_set.append(mat_keys.index(key))

    tris = []
    tri_mat = []
    tri_set = []
    for si, ts in enumerate(mesh.sets):
        t = mesh.indices[ts.start_index:ts.start_index + ts.num_tris * 3].reshape(-1, 3)
        tris.append(t)
        tri_mat.append(np.full(len(t), mat_of_set[si]))
        tri_set.append(np.full(len(t), si))
    tris = np.concatenate(tris) if tris else np.zeros((0, 3), np.uint32)
    tri_mat = np.concatenate(tri_mat) if tri_mat else np.zeros(0, int)
    tri_set = np.concatenate(tri_set) if tri_set else np.zeros(0, int)
    ok = (tris[:, 0] != tris[:, 1]) & (tris[:, 1] != tris[:, 2]) & (tris[:, 0] != tris[:, 2])
    tris = tris[ok].astype(np.int64)
    tri_mat = tri_mat[ok]
    tri_set = tri_set[ok]

    pos = conv_points(attrs[D.SLOT_POSITION])
    me = bpy.data.meshes.new(base)
    me.vertices.add(nv)
    me.vertices.foreach_set('co', pos.astype(np.float32).ravel())
    me.loops.add(len(tris) * 3)
    me.loops.foreach_set('vertex_index', tris.ravel().astype(np.int32))
    me.polygons.add(len(tris))
    me.polygons.foreach_set('loop_start', (np.arange(len(tris)) * 3).astype(np.int32))
    me.polygons.foreach_set('material_index', tri_mat.astype(np.int32))
    # remember which original triangle set every face came from; export rebuilds the same
    # sets (and bone palettes) from it
    sa = me.attributes.new('tt_set', 'INT', 'FACE')
    sa.data.foreach_set('value', tri_set.astype(np.int32))
    me.update()
    me.validate(clean_customdata=False)
    me.update()

    loop_v = np.zeros(len(me.loops), np.int32)
    me.loops.foreach_get('vertex_index', loop_v)

    # UVs (v flipped: Telltale stores DirectX-style top-left origin)
    from .blender_uv import UV_LAYER_NAMES
    uv_slots = D.uv_channel_slots(mesh.components)
    made = [None] * D.NUM_UV_CHANNELS
    per_ch = [None] * D.NUM_UV_CHANNELS
    for ch, slot in enumerate(uv_slots):
        if slot is None or slot not in attrs:
            continue
        uv = attrs[slot][:, :2] * np.array(D.uv_scale(mesh.uv_scales, ch))
        if ch == 0 and not np.any(uv):
            continue
        per_ch[ch] = np.stack([uv[:, 0], 1.0 - uv[:, 1]], 1)
    if per_ch[0] is not None:
        # always UV1, UV2, UV3, UV4 (in that order); channels the file does not have start as
        # copies of UV1 (they are only written on export if changed, see the exporter)
        for ch in (0, 2, 1, 3):
            if not _want_uv(ch, per_ch[ch] is not None, uv24):
                continue
            uv = per_ch[ch] if per_ch[ch] is not None else per_ch[0]
            layer = me.uv_layers.new(name=UV_LAYER_NAMES[ch], do_init=False)
            name = layer.name
            me.uv_layers[name].data.foreach_set('uv', uv[loop_v].astype(np.float32).ravel())
            made[ch] = name
    if made[0]:
        me.uv_layers.active = me.uv_layers[made[0]]
        me.uv_layers[made[0]].active_render = True
    for ch, name in enumerate(made):
        if name:
            setattr(me.ttwd2, 'uv%d_layer' % ch, name)

    # extra per-vertex attributes (preserved for export)
    if D.SLOT_VALUE in attrs:
        a = me.attributes.new('tt_value', 'FLOAT', 'POINT')
        a.data.foreach_set('value', attrs[D.SLOT_VALUE][:, 0].astype(np.float32))
    if D.SLOT_NORMAL2 in attrs:
        a = me.attributes.new('tt_normal2', 'FLOAT_VECTOR', 'POINT')
        a.data.foreach_set('vector', conv_points(attrs[D.SLOT_NORMAL2][:, :3]).astype(np.float32).ravel())
    known = {D.SLOT_POSITION, D.SLOT_UV0, D.SLOT_NORMAL, D.SLOT_WEIGHTS, D.SLOT_INDICES,
             D.SLOT_VALUE, D.SLOT_TANGENT, D.SLOT_NORMAL2, D.SLOT_UV1}
    known |= {sl for sl in uv_slots if sl is not None}
    for slot, arr in attrs.items():
        if slot in known:
            continue
        a = me.attributes.new('tt_slot%d' % slot, 'FLOAT_COLOR', 'POINT')
        c = np.zeros((nv, 4), np.float32)
        c[:, :min(4, arr.shape[1])] = arr[:, :4]
        a.data.foreach_set('color', c.ravel())

    # normals
    me.polygons.foreach_set('use_smooth', np.ones(len(me.polygons), bool))
    if D.SLOT_NORMAL in attrs:
        n = conv_points(attrs[D.SLOT_NORMAL][:, :3])
        ln = np.linalg.norm(n, axis=1, keepdims=True)
        n = np.where(ln > 1e-8, n / np.maximum(ln, 1e-8), [0, 0, 1])
        me.normals_split_custom_set_from_vertices([tuple(v) for v in n])
        # Blender cannot represent every custom normal (e.g. where the front and back faces
        # of a double-sided hair card share vertices). Remember the game normal for those
        # corners, together with what Blender shows now, so export can put it back.
        cn = np.zeros(len(me.loops) * 3, np.float32)
        me.corner_normals.foreach_get('vector', cn)
        cn = cn.reshape(-1, 3)
        want = n[loop_v]
        off = (cn * want).sum(1) < 0.9999
        if np.any(off):
            fix = np.zeros_like(cn)
            fix[off] = want[off]
            a = me.attributes.new('tt_normal_fix', 'FLOAT_VECTOR', 'CORNER')
            a.data.foreach_set('vector', fix.astype(np.float32).ravel())
            a = me.attributes.new('tt_normal_ref', 'FLOAT_VECTOR', 'CORNER')
            a.data.foreach_set('vector', cn.astype(np.float32).ravel())

    obj = bpy.data.objects.new(base, me)
    _link(context, obj)

    # materials
    missing_tex = []
    for mi, key in enumerate(mat_keys):
        flags, names, trailer, ua, ub, lx = key
        mname = names[0] if names and names[0] else '%s_mat%d' % (base, mi)
        mat = bpy.data.materials.new(mname)
        mat['tt_unk'] = [int(ua), int(ub)]
        mat['tt_local_xforms'] = lx.hex()
        mat.ttwd2.load(flags, trailer, list(names), texture_dir=folder)
        me.materials.append(mat)
        if load_textures:
            for t in build_nodes(mat):
                if t not in missing_tex:
                    missing_tex.append(t)

    # weights
    pal_names = [[resolver.bone(e['hash']) for e in pal] for pal in mesh.palettes]
    if D.SLOT_WEIGHTS in attrs and D.SLOT_INDICES in attrs and pal_names:
        bi = attrs[D.SLOT_INDICES]
        bw = attrs[D.SLOT_WEIGHTS]
        mul = 3 if np.all(bi % 3 == 0) else 1
        groups = {}
        for vi in range(nv):
            si = vert_set[vi]
            if si < 0:
                continue
            pal = pal_names[mesh.sets[si].palette] if mesh.sets[si].palette < len(pal_names) else []
            for k in range(min(4, bi.shape[1], bw.shape[1])):
                w = bw[vi, k]
                if w <= 0:
                    continue
                j = int(bi[vi, k]) // mul
                if j >= len(pal):
                    continue
                groups.setdefault((pal[j], round(float(w), 6)), []).append(vi)
        vgs = {}
        for (bn, w), vis in groups.items():
            vg = vgs.get(bn)
            if vg is None:
                vg = vgs[bn] = obj.vertex_groups.new(name=bn)
            vg.add(vis, w, 'ADD')
        obj['tt_bone_index_mul'] = mul

    # metadata needed to write the file back
    meta = make_meta(mesh, resolver)
    obj['tt_mesh_meta'] = json.dumps(meta)
    obj['tt_source_path'] = os.path.abspath(path)
    texmeta = {}
    for t, lst in enumerate(mesh.textures):
        for e, nm in zip(lst, tex_names[t]):
            texmeta['%d:%s' % (t, nm)] = [int(e['flags']), '%016x' % e['name_hash'], float(e['value'])]
    obj['tt_textures'] = json.dumps(texmeta)

    if merge_by_distance:
        import bmesh
        bm = bmesh.new()
        bm.from_mesh(me)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-5)
        bm.to_mesh(me)
        bm.free()

    if armature is not None:
        obj.parent = armature
        mod = obj.modifiers.new('Armature', 'ARMATURE')
        mod.object = armature
    obj['tt_missing_textures'] = ', '.join(missing_tex)
    if layer2:
        make_layer2_object(context, obj)
    if split in ('MATERIAL', 'SET'):
        if split == 'SET':
            order = {si: si for si in range(len(mesh.sets))}
        else:
            order = {}
            for si, mi in enumerate(mat_of_set):
                order.setdefault(mi, si)
        parts = split_object(context, obj, split, order)
        return parts[0]
    return obj


CORNER_ID = '_tt_corner_id'


def layer2_targets(o2, objects):
    """The mesh objects (split parts included) a Layer 2 object was copied from."""
    link = o2.get('tt_layer2_preview')
    return [o for o in objects if o.type == 'MESH' and o is not o2
            and not o.get('tt_layer2_preview') and link and o.get('tt_layer2_link') == link]


def merge_layer2(o2, objects):
    """Writes the Layer 2 object's layer-2 UVs (its active UV layer) back into UV3 (the mesh's
    UV layer 2) of the objects it was copied from, matching corners by id. Only UVs are
    merged. Returns (corners merged, corners of the targets not found in the copy, targets)."""
    targets = layer2_targets(o2, objects)
    m2 = o2.data
    ids2 = m2.attributes.get(CORNER_ID)
    lay2 = m2.uv_layers.active
    if not targets or ids2 is None or lay2 is None:
        return 0, 0, targets
    n2 = len(m2.loops)
    k2 = np.zeros(n2, np.int32)
    ids2.data.foreach_get('value', k2)
    uv2 = np.zeros(n2 * 2, np.float32)
    lay2.data.foreach_get('uv', uv2)
    uv2 = uv2.reshape(-1, 2)
    table = np.full(int(k2.max()) + 1 if n2 else 1, -1, np.int64)
    table[k2] = np.arange(n2)
    done = missing = 0
    for o in targets:
        me = o.data
        ids = me.attributes.get(CORNER_ID)
        if ids is None:
            missing += len(me.loops)
            continue
        p = getattr(me, 'ttwd2', None)
        name = p.uv1_layer if p and p.uv1_layer else 'UV3'
        lay = me.uv_layers.get(name)
        if lay is None:
            lay = me.uv_layers.new(name=name, do_init=True)
            if p is not None:
                p.uv1_layer = lay.name
        nl = len(me.loops)
        k = np.zeros(nl, np.int32)
        ids.data.foreach_get('value', k)
        cur = np.zeros(nl * 2, np.float32)
        lay.data.foreach_get('uv', cur)
        cur = cur.reshape(-1, 2)
        src = np.where((k >= 0) & (k < len(table)), table[np.clip(k, 0, len(table) - 1)], -1)
        ok = src >= 0
        cur[ok] = uv2[src[ok]]
        lay.data.foreach_set('uv', cur.ravel())
        me.update()
        done += int(ok.sum())
        missing += int((~ok).sum())
    return done, missing, targets


def make_layer2_object(context, obj):
    """Preview of the mesh's second UV layer, as the 3ds Max importer shows it: a hidden copy
    named '<name> (Layer 2)' whose materials read every texture through UV layer 2 (the
    Definitive Series' TexCoord[1], Season Two's slot 10 = UV3) instead of UV1.
    It is never exported (tt_layer2_preview). Returns the object or None."""
    me = obj.data
    p = getattr(me, 'ttwd2', None)
    l1 = p.uv0_layer if p and p.uv0_layer else 'UV1'
    l2 = p.uv1_layer if p and p.uv1_layer else 'UV3'
    if l2 not in me.uv_layers or l1 not in me.uv_layers:
        return None
    # every corner gets an id shared by the copy and (after splitting) the parts, so edits
    # made on the Layer 2 object can be merged back (merge_layer2)
    import uuid
    ids = me.attributes.get(CORNER_ID) or me.attributes.new(CORNER_ID, 'INT', 'CORNER')
    ids.data.foreach_set('value', np.arange(len(me.loops), dtype=np.int32))
    link = uuid.uuid4().hex[:12]
    obj['tt_layer2_link'] = link
    o2 = obj.copy()
    o2.data = me.copy()
    o2.name = '%s (Layer 2)' % obj.name
    o2.data.name = o2.name
    for k in [k for k in o2.keys() if k.startswith('tt_')]:
        del o2[k]
    o2['tt_layer2_preview'] = link
    # the copy shows layer 2 everywhere: active / render layer and every texture lookup
    o2.data.uv_layers.active = o2.data.uv_layers[l2]
    o2.data.uv_layers[l2].active_render = True
    copies = {}
    for slot in o2.material_slots:
        mat = slot.material
        if mat is None:
            continue
        if mat.name not in copies:
            m2 = bpy.data.materials.get('%s (Layer 2)' % mat.name)
            if m2 is None:
                m2 = mat.copy()
                m2.name = '%s (Layer 2)' % mat.name
                if m2.node_tree:
                    for n in m2.node_tree.nodes:
                        if n.type in ('UVMAP', 'NORMAL_MAP') and n.uv_map in ('', l1):
                            n.uv_map = l2
                        elif n.type == 'TEX_IMAGE' and not n.inputs['Vector'].is_linked:
                            uvn = m2.node_tree.nodes.new('ShaderNodeUVMap')
                            uvn.uv_map = l2
                            uvn.location = (n.location.x - 250, n.location.y)
                            m2.node_tree.links.new(uvn.outputs[0], n.inputs['Vector'])
            copies[mat.name] = m2
        slot.material = copies[mat.name]
    for col in obj.users_collection:
        col.objects.link(o2)
    o2.hide_set(True)
    o2.hide_render = True
    return o2


def split_object(context, obj, mode, order=None):
    """Splits an imported mesh object into one object per material or per triangle set.
    All parts keep the file data needed to export them back as one .d3dmesh."""
    import uuid
    me = obj.data
    group = uuid.uuid4().hex[:12]
    obj['tt_split_group'] = group
    if mode == 'SET':
        sv = np.zeros(len(me.polygons), np.int32)
        me.attributes['tt_set'].data.foreach_get('value', sv)
        keys = sv
    else:
        keys = np.zeros(len(me.polygons), np.int32)
        me.polygons.foreach_get('material_index', keys)
    uniq = [int(k) for k in np.unique(keys)]
    if len(uniq) <= 1:
        obj['tt_split_part'] = 0
        return [obj]


    # Remember the game normal of every corner: separating changes how Blender shows some
    # custom normals (e.g. on double-sided hair cards), so the fix-up data is rebuilt per part.
    nl = len(me.loops)
    cn = np.zeros(nl * 3, np.float32)
    me.corner_normals.foreach_get('vector', cn)
    game = cn.reshape(-1, 3).copy()
    if 'tt_normal_fix' in me.attributes:
        fix = np.zeros(nl * 3, np.float32)
        me.attributes['tt_normal_fix'].data.foreach_get('vector', fix)
        fix = fix.reshape(-1, 3)
        has = np.abs(fix).sum(1) > 0
        game[has] = fix[has]
    ga = me.attributes.new('_tt_game_n', 'FLOAT_VECTOR', 'CORNER')
    ga.data.foreach_set('vector', game.ravel())

    prev_active = context.view_layer.objects.active
    for o in context.view_layer.objects.selected:
        o.select_set(False)
    obj.hide_set(False)
    obj.select_set(True)
    context.view_layer.objects.active = obj
    parts = [obj]
    # peel off one key at a time (the last key stays in the original object)
    for k in uniq[:-1]:
        src = context.view_layer.objects.active
        sm = src.data
        if mode == 'SET':
            cur = np.zeros(len(sm.polygons), np.int32)
            sm.attributes['tt_set'].data.foreach_get('value', cur)
        else:
            cur = np.zeros(len(sm.polygons), np.int32)
            sm.polygons.foreach_get('material_index', cur)
        sm.polygons.foreach_set('select', cur == k)
        sm.vertices.foreach_set('select', np.zeros(len(sm.vertices), bool))
        sm.edges.foreach_set('select', np.zeros(len(sm.edges), bool))
        sm.update()
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_mode(type='FACE')
        bpy.ops.object.mode_set(mode='OBJECT')
        # make face selection flush to verts/edges
        sm.polygons.foreach_set('select', cur == k)
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.separate(type='SELECTED')
        bpy.ops.object.mode_set(mode='OBJECT')
        new = [o for o in context.view_layer.objects.selected if o is not src]
        for o in new:
            o['tt_set_order'] = (order or {}).get(k, k)
        parts += new
        for o in new:
            o.select_set(False)
        src.select_set(True)
        context.view_layer.objects.active = src

    base = obj.name
    for i, o in enumerate(parts):
        o['tt_split_group'] = group
        m = o.data
        _rebuild_normal_fix(m)
        # drop unused material slots and empty vertex groups
        used = set()
        mi = np.zeros(len(m.polygons), np.int32)
        m.polygons.foreach_get('material_index', mi)
        used = set(int(x) for x in np.unique(mi))
        for si in reversed(range(len(m.materials))):
            if si not in used:
                m.materials.pop(index=si)
        nonempty = set()
        for v in m.vertices:
            for g in v.groups:
                if g.weight > 0:
                    nonempty.add(g.group)
        # remove by name: indices shift as groups are removed
        empty = [vg.name for vg in o.vertex_groups if vg.index not in nonempty]
        for n in empty:
            o.vertex_groups.remove(o.vertex_groups[n])
        mat = m.materials[0] if len(m.materials) else None
        o.name = '%s_%s' % (base, _part_label(base, mat))
        o.data.name = o.name
    # keep original order of parts (by first set / material) for tidy outliner
    obj['tt_set_order'] = (order or {}).get(uniq[-1], uniq[-1])
    parts.sort(key=lambda o: o['tt_set_order'])
    for i, o in enumerate(parts):
        o['tt_split_part'] = i
        o.select_set(False)
    if prev_active is not None and prev_active.name in context.view_layer.objects:
        context.view_layer.objects.active = prev_active
    return parts


def _rebuild_normal_fix(m):
    """After a split: compare the part's corner normals with the stored game normals and
    rewrite tt_normal_fix / tt_normal_ref so export restores any that Blender changed."""
    if '_tt_game_n' not in m.attributes:
        return
    nl = len(m.loops)
    game = np.zeros(nl * 3, np.float32)
    m.attributes['_tt_game_n'].data.foreach_get('vector', game)
    game = game.reshape(-1, 3)
    m.attributes.remove(m.attributes['_tt_game_n'])
    cn = np.zeros(nl * 3, np.float32)
    m.corner_normals.foreach_get('vector', cn)
    cn = cn.reshape(-1, 3)
    cnu = cn / np.maximum(np.linalg.norm(cn, axis=1, keepdims=True), 1e-12)
    off = (cnu * game).sum(1) < 0.9999
    for n in ('tt_normal_fix', 'tt_normal_ref'):
        if n in m.attributes:
            m.attributes.remove(m.attributes[n])
    if np.any(off):
        fix = np.zeros_like(game)
        fix[off] = game[off]
        a = m.attributes.new('tt_normal_fix', 'FLOAT_VECTOR', 'CORNER')
        a.data.foreach_set('vector', fix.ravel())
        a = m.attributes.new('tt_normal_ref', 'FLOAT_VECTOR', 'CORNER')
        a.data.foreach_set('vector', cn.ravel())


def _part_label(base, mat):
    """Short name for a split part: 'sk54_kenny202_body' on sk54_kenny202 -> 'body',
    'sk54_luke_head' -> 'luke_head', 'sk_wdsharedparts_mouth' -> 'wdsharedparts_mouth'."""
    if mat is None:
        return 'part'
    name = ''
    p = getattr(mat, 'ttwd2', None)
    if p is not None and p.is_telltale and p.tex0:
        name = p.tex0
    if not name:
        name = re.sub(r'\.\d{3}$', '', mat.name)
    low = name.lower()
    if low.startswith(base.lower() + '_'):
        return name[len(base) + 1:]
    head = base.lower().split('_')[0]
    if low.startswith(head + '_'):
        return name[len(head) + 1:]
    return name


def split_parts(obj):
    """All objects that came from the same split import as `obj`."""
    g = obj.get('tt_split_group')
    if not g:
        return [obj]
    return [o for o in bpy.data.objects if o.get('tt_split_group') == g]
