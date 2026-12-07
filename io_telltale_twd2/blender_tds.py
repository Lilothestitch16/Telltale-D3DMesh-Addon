"""Blender import / export of The Walking Dead: The Telltale Definitive Series meshes (MSV6).

Import: one object, materials from the materials embedded in the mesh (textures named by
their hashes: resolved from HashDB files and from the .d3dtx files next to the mesh), UV1 /
UV3 (the file's two UV layers; UV2 / UV4 start as copies of UV1), weights, normals, the
outline normal (tt_normal2) and the per-vertex colour (tt_color1).

Export: the original file (or one of the same name imported in this session) is the template.
Its materials, shadow settings and unknown blocks are kept; the geometry, batches,
adjacency, bounds and buffers are rebuilt. Materials from another Definitive Series mesh are
carried over with their game material; Season Two / plain materials get a copy of the
template's main material with their textures put in.
"""
import json
import os
import re

import bpy
import numpy as np

from . import tds_mesh as T
from .hashdb import crc64, texture_hash

GAME = 'tds'


def is_tds_file(path):
    try:
        with open(path, 'rb') as f:
            return f.read(4) == b'6VSM'
    except OSError:
        return False


def is_tds_object(o):
    try:
        return json.loads(o.get('tt_mesh_meta', '{}')).get('game') == GAME
    except (ValueError, TypeError):
        return False


def prop_name_map(folders, candidates=(), resolver=None):
    """hash("<name>.prop") -> name, from .prop files in the folders, HashDB entries and
    candidate names (material props are usually named like their diffuse texture)."""
    out = {}
    for d in folders:
        if d and os.path.isdir(d):
            for fn in os.listdir(d):
                if fn.lower().endswith('.prop'):
                    base = fn[:-5]
                    if '-' in base and not base.lower().startswith('sk'):
                        base = base.split('-', 1)[1]
                    out[crc64(base + '.prop')] = base
    if resolver is not None:
        for db in (resolver.bones, resolver.textures):
            for h, n in db.items():
                if n.lower().endswith('.prop'):
                    out[h] = n[:-5]
    for n in candidates:
        if n and not n.startswith('0x'):
            out.setdefault(crc64(n + '.prop'), n)
    return out


def _tex_names(folder, resolver):
    names = {}
    if folder and os.path.isdir(folder):
        for fn in os.listdir(folder):
            if fn.lower().endswith('.d3dtx'):
                base = fn[:-6]
                if '-' in base and not base.lower().startswith('sk'):
                    base = base.split('-', 1)[1]
                names[crc64(base + '.d3dtx')] = base

    def name(h):
        n = names.get(h)
        if n is None:
            n = resolver.texture(h)
        return n
    return name


def _ink_inverted(folder, name):
    """Definitive Series detail maps are white lines on black; a mostly white one (shared
    textures, Season Two style) is black on white and is not inverted."""
    from .blender_prop import find_file
    from .bake import Tex
    path = find_file(folder, name + '.d3dtx') if (folder and name) else None
    if path is None:
        return True
    try:
        t = Tex(path)
        m = 0
        while m + 1 < t.mips and (t.w >> m) > 128:
            m += 1
        img = t.level(m)
        lum = img[..., :3].mean() if img.ndim == 3 else img.mean()
        return bool(lum < 128)
    except Exception:
        return True


def _set_alpha(p, folder, diffuse):
    """Transparency from the diffuse texture: the Definitive Series keeps it there (T3Texture
    alpha mode: 1 = alpha test, 2 = blended), not in the material."""
    from . import tds_texture as TX
    from .blender_prop import find_file
    p.alpha_mode = '0'
    if not diffuse:
        return
    path = find_file(folder, diffuse + '.d3dtx') if folder else None
    if path is None:
        # texture not here: guess from the name, so cards don't show as solid quads
        if any(w in diffuse.lower() for w in ('alpha', 'cover', 'lash')):
            p.alpha_mode = '3'
            p.alpha_threshold = 0.0
        return
    mode = TX.alpha_mode(path)
    try:
        cov, _mid = TX.alpha_coverage(path)
    except Exception:
        cov = 0.0
    if cov < 0.002 or mode == TX.ALPHA_NONE:
        return
    p.alpha_mode = '3'
    p.alpha_threshold = 0.5 if mode == TX.ALPHA_TEST else 0.0


# ---------------------------------------------------------------------- import
def import_tds_mesh(context, path, resolver, armature=None, load_textures=True, split='NONE',
                    uv24='COPY', layer2=False):
    from .blender_import import conv_points, _link, split_object, make_layer2_object
    from .blender_material import build_nodes
    from .blender_uv import TDS_LAYER_NAMES as UV_LAYER_NAMES

    m = T.TDSMesh.from_file(path)
    folder = os.path.dirname(path)
    base = os.path.splitext(os.path.basename(path))[0]
    v = m.decode_vertices()
    nv = m.num_verts
    tname = _tex_names(folder, resolver)
    L = m.lods[0]

    tris, tri_group, tri_batch = [], [], []
    for bi, (g, fl, t) in enumerate(m.triangles()):
        tris.append(t)
        tri_group.append(np.full(len(t), g))
        tri_batch.append(np.full(len(t), bi))
    tris = np.concatenate(tris) if tris else np.zeros((0, 3), np.int64)
    tri_group = np.concatenate(tri_group) if tri_group else np.zeros(0, int)
    tri_batch = np.concatenate(tri_batch) if tri_batch else np.zeros(0, int)
    ok = (tris[:, 0] != tris[:, 1]) & (tris[:, 1] != tris[:, 2]) & (tris[:, 0] != tris[:, 2])
    tris, tri_group, tri_batch = tris[ok], tri_group[ok], tri_batch[ok]
    groups_used = sorted(set(int(g) for g in tri_group))
    slot_of_group = {g: i for i, g in enumerate(groups_used)}

    me = bpy.data.meshes.new(base)
    me.vertices.add(nv)
    me.vertices.foreach_set('co', conv_points(v['position']).astype(np.float32).ravel())
    me.loops.add(len(tris) * 3)
    me.loops.foreach_set('vertex_index', tris.ravel().astype(np.int32))
    me.polygons.add(len(tris))
    me.polygons.foreach_set('loop_start', (np.arange(len(tris)) * 3).astype(np.int32))
    me.polygons.foreach_set('material_index',
                            np.array([slot_of_group[int(g)] for g in tri_group], np.int32))
    a = me.attributes.new('tt_set', 'INT', 'FACE')
    a.data.foreach_set('value', tri_batch.astype(np.int32))
    me.update()
    me.validate(clean_customdata=False)
    me.update()
    loop_v = np.zeros(len(me.loops), np.int32)
    me.loops.foreach_get('vertex_index', loop_v)

    # UVs: the file's UV layer k is the add-on's channel k: 0 = UV1 (colour, normal map),
    # 1 = UV3 (ink: TexCoord[1], the Max importer's "Layer 2"), 2 = UV2, 3 = UV4. A missing
    # UV2 starts as a copy of the ink layer (it shows layer 2 too; written only if changed),
    # a missing UV4 as a copy of UV1
    me['tt_uv_naming'] = 'DS'
    uv1 = v.get('uv0')
    if uv1 is not None:
        per = {k: v.get('uv%d' % k, uv1) for k in range(4)}
        if 'uv2' not in v:
            per[2] = v.get('uv1', uv1)
        obj_uv_layers = sorted(k for k in range(4) if 'uv%d' % k in v)
        from .blender_import import _want_uv
        for ch in (0, 2, 1, 3):
            if not _want_uv(ch, 'uv%d' % ch in v, uv24):
                continue
            uv = per[ch]
            uv = np.stack([uv[:, 0], 1.0 - uv[:, 1]], 1)
            layer = me.uv_layers.new(name=UV_LAYER_NAMES[ch], do_init=False)
            layer.data.foreach_set('uv', uv[loop_v].astype(np.float32).ravel())
            setattr(me.ttwd2, 'uv%d_layer' % ch, layer.name)
        me.uv_layers.active = me.uv_layers[UV_LAYER_NAMES[0]]
        me.uv_layers[UV_LAYER_NAMES[0]].active_render = True

    if 'normal2' in v:
        a = me.attributes.new('tt_normal2', 'FLOAT_VECTOR', 'POINT')
        a.data.foreach_set('vector', conv_points(v['normal2'][:, :3]).astype(np.float32).ravel())
    if 'color1' in v:
        a = me.attributes.new('tt_color1', 'FLOAT_COLOR', 'POINT')
        a.data.foreach_set('color', v['color1'].astype(np.float32).ravel())

    me.polygons.foreach_set('use_smooth', np.ones(len(me.polygons), bool))
    me['tt_file_uv_layers'] = ','.join(UV_LAYER_NAMES[k] for k in obj_uv_layers) \
        if uv1 is not None else ''
    if 'normal' in v:
        n = conv_points(v['normal'][:, :3])
        ln = np.linalg.norm(n, axis=1, keepdims=True)
        n = np.where(ln > 1e-8, n / np.maximum(ln, 1e-8), [0, 0, 1])
        me.normals_split_custom_set_from_vertices([tuple(x) for x in n])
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
    from . import prop as P
    from . import tds_material as TM
    shadow = set(m.shadow_groups())
    missing = []
    cand = []
    for mm in m.materials:
        cand += [tname(h) for h in mm.textures().values()]
    pnames = prop_name_map([folder], cand, resolver)
    for g in groups_used:
        grp = m.groups[g]
        mi = m.material_of_group(g)
        mat_data = m.materials[mi] if mi >= 0 else None
        tex = mat_data.textures() if mat_data else {}
        names = {k: tname(h) for k, h in tex.items() if isinstance(k, str)}
        prop_name = ''
        if mat_data is not None:
            try:
                sp = TM.source_prop(P.PropertySet.from_body(mat_data.body))
                prop_name = pnames.get(sp, '') if sp is not None else ''
            except Exception:
                prop_name = ''
        mname = prop_name or names.get('diffuse') or '%s_mat%d' % (base, g)
        mat = bpy.data.materials.new(mname)
        mat['tt_tds_prop'] = prop_name
        mat['tt_tds_prop_orig'] = prop_name
        p = mat.ttwd2
        p.auto_update = False
        p.is_telltale = True
        p.tex0 = names.get('diffuse', '')
        p.tex2 = names.get('normal', '')
        p.tex4 = names.get('detail', '') or names.get('ink', '')
        p.ink_inverted = _ink_inverted(folder, p.tex4)
        _set_alpha(p, folder, names.get('diffuse', ''))
        p.use_specular = 'specular' in names
        p.texture_dir = folder
        p.orig_textures = json.dumps([getattr(p, 'tex%d' % i) for i in range(11)])
        if mat_data is not None:
            mat['tt_tds_material'] = mat_data.body.hex()
            mat['tt_tds_hash'] = '%016x' % mat_data.hash
            mat['tt_tds_type'] = '%016x' % mat_data.type_hash
        mat['tt_tds_hash2'] = '%016x' % grp.hash2
        mat['tt_tds_shadow'] = g in shadow
        mat['tt_tds_textures'] = json.dumps(names)
        if 'specular' in names:
            mat['tt_tds_spec'] = names['specular']
        p.auto_update = True
        me.materials.append(mat)
        if load_textures:
            for t in build_nodes(mat):
                if t not in missing:
                    missing.append(t)

    # weights: vertex bone indices point into the LOD's bone list
    if 'weights' in v and 'bones' in v and L.bones:
        bn = [resolver.bone(h) for h in L.bones]
        W = v['weights']
        B = v['bones']
        groups = {}
        for k in range(4):
            sel = W[:, k] > 0
            for bi in np.unique(B[sel, k]):
                if bi >= len(bn):
                    continue
                idx = np.nonzero(sel & (B[:, k] == bi))[0]
                for w in np.unique(np.round(W[idx, k], 6)):
                    vis = idx[np.round(W[idx, k], 6) == w]
                    groups.setdefault((bn[bi], float(w)), []).extend(vis.tolist())
        vgs = {}
        for (name, w), vis in groups.items():
            vg = vgs.get(name)
            if vg is None:
                vg = vgs[name] = obj.vertex_groups.new(name=name)
            vg.add(vis, w, 'ADD')

    meta = dict(game=GAME, name=m.name, num_tris=int(len(tris)),
                bones=[resolver.bone(h) for h in L.bones])
    obj['tt_mesh_meta'] = json.dumps(meta)
    obj['tt_source_path'] = os.path.abspath(path)
    obj['tt_missing_textures'] = ', '.join(missing)

    if armature is not None:
        obj.parent = armature
        mod = obj.modifiers.new('Armature', 'ARMATURE')
        mod.object = armature
    if layer2:
        make_layer2_object(context, obj)
    if split in ('MATERIAL', 'SET'):
        parts = split_object(context, obj, split)
        return parts[0]
    return obj


# ---------------------------------------------------------------------- export
def _find_template(objects, path):
    target = os.path.basename(path).lower()
    cands = []
    for o in list(objects) + list(bpy.data.objects):
        if not is_tds_object(o):
            continue
        src = bpy.path.abspath(o.get('tt_source_path', ''))
        if src and os.path.isfile(src):
            name = json.loads(o['tt_mesh_meta']).get('name', '').lower()
            cands.append((name != target, o not in objects, src))
    if not cands:
        return None
    cands.sort()
    return cands[0][2]


def export_tds_mesh(context, objects, path, arm_obj=None, apply_modifiers=True,
                    template_path=None, report=print, add_uv_slots=False,
                    all_uv_layers=False):
    from .blender_export import _gather_object, _to_tt

    objects = [o for o in objects if o.type == 'MESH']
    if not objects:
        raise ValueError('No mesh objects to export.')
    template_path = template_path or _find_template(objects, path)
    if not template_path:
        raise ValueError('No Definitive Series mesh to use as a template: import the '
                         'original .d3dmesh first.')
    m = T.TDSMesh.from_file(template_path)
    m.name = os.path.basename(path)
    depsgraph = context.evaluated_depsgraph_get()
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

    # ---- materials -> groups
    orig_groups = list(m.groups)
    orig_mats = list(m.materials)
    tpl_mats = list(m.materials)        # as in the template (orig_mats gets edits)

    def m_orig_index(gi_):
        for i_, mm_ in enumerate(orig_mats):
            if mm_.hash == orig_groups[gi_].mat_hash:
                return i_
        return -1
    orig_shadow = set(m.shadow_groups())
    by_hash = {g.mat_hash: gi for gi, g in enumerate(orig_groups)}
    # main material of the template (most triangles) for materials without a game material
    counts = {}
    for b in m.lods[0].batches:
        counts[b.group] = counts.get(b.group, 0) + b.ntri
    main_g = max(counts, key=counts.get) if counts else 0
    main_mat = orig_mats[m.material_of_group(main_g)]
    new_groups = []      # (Group, Material or None if already in the list, shadow)
    group_of_mat = {}
    added_mats = {}
    new_textures = []
    notes = []
    props_out = {}       # mesh material hash -> .prop name to write
    all_names = []
    slot_of_name = {}

    def textures_of(mat):
        p = getattr(mat, 'ttwd2', None)
        if p is None or not p.is_telltale:
            return {}
        t = {'diffuse': p.tex0, 'normal': p.tex2, 'detail': p.tex4}
        if 'tt_tds_spec' in mat:
            t['specular'] = mat['tt_tds_spec']
        return {k: n for k, n in t.items() if n}

    # names of the template's materials (their .prop files): one known name lets new
    # materials get the names this mesh would give them
    from . import prop as P
    from . import tds_material as TM
    folders = {os.path.dirname(template_path), os.path.dirname(path)}
    cand = []
    for mt in bpy.data.materials:
        cand += [mt.get('tt_tds_prop', '')] + list(textures_of(mt).values())
    pnames = prop_name_map(folders, cand)
    tpl_name = {}
    ref = ref_hash = None
    for mm in orig_mats:
        try:
            ps_ = P.PropertySet.from_body(mm.body)
        except Exception:
            continue
        sp = TM.source_prop(ps_)
        nm = pnames.get(sp) if sp is not None else None
        if nm:
            tpl_name[mm.hash] = nm
            if ref is None and ps_.material_data() is not None:
                ref = (ps_.material_data().name, nm)
                ref_hash = (mm.hash, nm)
    stem = os.path.splitext(os.path.basename(path))[0]
    used_names = set(tpl_name.values())

    def _unique(n):
        base_, k = n, 2
        while n.lower() in {x.lower() for x in used_names}:
            n = '%s_%d' % (base_, k)
            k += 1
        used_names.add(n)
        return n

    def _identity(body_mat, new_name):
        """Material renamed to new_name, as this mesh would hold it."""
        ps_ = P.PropertySet.from_body(body_mat.body)
        if ps_.material_data() is None:
            return body_mat, False
        TM.retarget(ps_, new_name, ref, notes)
        h = (TM.mesh_material_hash(ref_hash[0], ref_hash[1], new_name) if ref_hash
             else crc64('%s_%s.prop' % (stem, new_name)))
        return T.Material(h, body_mat.type_hash, ps_.body()), True

    def group_for(mat):
        key = mat.name if mat else None
        if key in group_of_mat:
            return group_of_mat[key]
        hh = int(mat['tt_tds_hash'], 16) if mat is not None and 'tt_tds_hash' in mat else None
        want = textures_of(mat) if mat is not None else {}
        for sl_, nm_ in want.items():
            if nm_ not in all_names:
                all_names.append(nm_)
            slot_of_name.setdefault(nm_, sl_)
        if (hh is None and mat is not None and 'tt_tds_material' not in mat
                and want.get('diffuse')):
            # a Season Two / plain material with the colour map of one of the template's
            # materials (e.g. Season Two Kenny written over Definitive Kenny): that material
            dh = texture_hash(want['diffuse'])
            for mm_ in tpl_mats:
                if mm_.textures().get('diffuse') == dh and mm_.hash in by_hash:
                    hh = mm_.hash
                    break
        own = hh is not None and hh in by_hash          # one of the template's materials
        carried = not own and mat is not None and 'tt_tds_material' in mat
        if own:
            gi = by_hash[hh]
            body_mat = orig_mats[m.material_of_group(gi)]
            g = orig_groups[gi]
            shadow = gi in orig_shadow
            src_name = tpl_name.get(hh, '')
        elif carried:
            body_mat = T.Material(hh, int(mat.get('tt_tds_type', '%016x' % main_mat.type_hash), 16),
                                  bytes.fromhex(mat['tt_tds_material']))
            hash2 = int(mat.get('tt_tds_hash2', '0'), 16)
            src_name = mat.get('tt_tds_prop_orig', '')
        else:
            body_mat = T.Material(main_mat.hash, main_mat.type_hash, main_mat.body)
            hash2 = orig_groups[main_g].hash2
            src_name = ''
            report('Material "%s" has no Definitive Series material: it uses a copy of '
                   'the mesh\'s main material with its own textures.' % key)
        # textures edited in the panel (or a Season Two material): put them in
        cur = body_mat.textures()
        body_mat = T.Material(body_mat.hash, body_mat.type_hash, body_mat.body)
        changed = False
        for slot, name in want.items():
            h = texture_hash(name)
            if cur.get(slot) != h:
                if body_mat.set_texture(slot, h):
                    changed = True
                    if name not in new_textures:
                        new_textures.append(name)
                else:
                    report('Material "%s": the game material has no %s texture, %s left out'
                           % (key, slot, name))
        # the material's name (its .prop file): the one asked for in the material panel,
        # else its own; a changed copy of another character's material, or a new one, gets
        # a name of this mesh's own
        asked = (mat.get('tt_tds_prop', '') if mat is not None else '').strip()
        if asked.lower().endswith('.prop'):
            asked = asked[:-5]
        if own and not changed and (not asked or asked == src_name):
            name = src_name
            rename = False
        elif own and (not asked or asked == src_name) and \
                src_name.lower().startswith(stem.lower()):
            name = src_name                     # this mesh's own material, other textures
            rename = False
        elif carried and not changed and (not asked or asked == src_name) and src_name:
            name = src_name                     # e.g. Luke's material as Luke's mesh has it
            rename = True
        elif carried and not changed and not asked and not src_name:
            name = ''                           # name unknown: kept exactly as it was
            rename = False
        else:
            if asked and asked != src_name:
                name = asked
            else:
                base_ = src_name or want.get('diffuse') or re.sub(r'\.\d{3}$', '', key or 'material')
                base_ = re.sub(r'[^A-Za-z0-9_\-]+', '_', base_)
                if not base_.lower().startswith(stem.lower()):
                    base_ = '%s_%s' % (stem, base_)
                name = _unique(base_)
            rename = True
        if rename and name:
            body_mat, ok_ = _identity(body_mat, name)
            if ref is None:
                notes.append('Material "%s": the names of this mesh\'s materials are unknown '
                             '(no .prop files next to it), so its name follows the .prop form'
                             % name)
        if (changed or rename) and name and not (carried and not changed and name == src_name):
            props_out[body_mat.hash] = name
        if own and not rename:
            if changed:
                # same material with other textures: replaces the original in place
                i_ = next(i for i, x in enumerate(orig_mats) if x.hash == hh)
                orig_mats[i_] = body_mat
        else:
            if body_mat.hash in by_hash and not changed:
                # the mesh already has this material (e.g. Luke's head material on Kenny)
                gi = by_hash[body_mat.hash]
                props_out.pop(body_mat.hash, None)
                group_of_mat[key] = gi
                return gi
            if body_mat.hash in added_mats:
                gi = added_mats[body_mat.hash]
                group_of_mat[key] = gi
                return gi
            g0 = orig_groups[by_hash[hh]] if own else None
            g = T.Group()
            g.mat_hash = body_mat.hash
            # the game sets this to the hash of the material's name
            g.hash2 = crc64(name) if name else (g0.hash2 if own else hash2)
            g.zero = 0
            g.bbox = [0.0] * 6
            g.sphere = [0.0] * 4
            g.tail = orig_groups[main_g].tail
            if own:
                shadow = by_hash[hh] in orig_shadow
            else:
                shadow = bool(mat.get('tt_tds_shadow', True)) if mat is not None else True
            gi = len(orig_groups) + len(new_groups)
            new_groups.append((g, body_mat, shadow))
            added_mats[body_mat.hash] = gi
            group_of_mat[key] = gi
            return gi
        gi = by_hash[hh]
        group_of_mat[key] = gi
        return gi

    # ---- gather corners
    C_vid, C_pos, C_n, C_tan, C_grp = [], [], [], [], []
    C_uv = [[] for _ in range(4)]          # channels UV1, UV3, UV2, UV4 = file layers 0-3
    has_uv = [False] * 4
    V_w, V_n2, V_col = [], [], []
    voff = 0
    for o in objects:
        g = _gather_object(o, depsgraph, arm_obj, bone_names, apply_modifiers)
        for n in g['uv_notes']:
            report(n)
        local = [group_for(mo) for mo in (g['mat_objs'] or [None])]
        pm = np.clip(g['pmat'], 0, len(local) - 1)
        C_grp.append(np.repeat(np.array(local, np.int64)[pm], 3) if len(pm) else np.zeros(0, np.int64))
        nl = len(g['loop_v'])
        C_vid.append(g['loop_v'].astype(np.int64) + voff)
        C_pos.append(g['co'][g['loop_v']])
        C_n.append(g['cn'])
        C_tan.append(np.concatenate([g['tan'], g['tsign'][:, None]], 1))
        u0 = g['uvs'][0] if g['uvs'][0] is not None else np.zeros((nl, 2), np.float32)
        for k in range(4):
            uk = g['uvs'][k] if k < len(g['uvs']) else None
            if uk is not None and k:
                ink = g['uvs'][1] if len(g['uvs']) > 1 else None
                same_ink = k >= 2 and ink is not None and np.allclose(uk, ink, atol=1e-6)
                has_uv[k] = has_uv[k] or not (np.allclose(uk, u0, atol=1e-6) or same_ink)
            C_uv[k].append(uk if uk is not None else u0)
        nvx = len(g['co'])
        V_w += g['weights']
        V_n2.append(g['normal2'] if g['normal2'] is not None else np.full((nvx, 3), np.nan, np.float32))
        col = g.get('colors', {}).get('tt_color1')
        if col is None:
            # Season Two's per-vertex value (tt_value) is this colour's alpha
            col = np.zeros((nvx, 4), np.float32)
            col[:, 3] = g['value']
        V_col.append(col)
        voff += nvx
    C_vid = np.concatenate(C_vid)
    if len(C_vid) == 0:
        raise ValueError('Nothing to export (no faces).')
    C_pos = np.concatenate(C_pos).astype(np.float64)
    C_n = np.concatenate(C_n).astype(np.float64)
    C_tan = np.concatenate(C_tan).astype(np.float64)
    C_uv = [np.concatenate(c).astype(np.float64) for c in C_uv]
    # UV layers to write: the template's, plus UV2 / UV4 when asked for and used
    L0 = set(a[2] for a in m.attrs if a[0] == T.A_UV)
    if all_uv_layers:
        write_uv = [0, 1, 2, 3]
    else:
        write_uv = sorted(L0 | ({k for k in (2, 3) if has_uv[k]} if add_uv_slots else set()))
    for k in write_uv:
        if k not in L0:
            m.add_uv_layer(k)
            report('Added UV layer %d (%s) to the mesh' % (k, ('UV1', 'UV3', 'UV2', 'UV4')[k]))
    for k in (2, 3):
        if has_uv[k] and k not in write_uv:
            report('%s differs from UV1 but the mesh has no UV layer for it (turn on "Add '
                   'missing UV slots" to add one): not written' % ('UV1', 'UV3', 'UV2', 'UV4')[k])
    C_grp = np.concatenate(C_grp)
    V_n2 = np.concatenate(V_n2)
    V_col = np.concatenate(V_col)

    # ---- weld corners into vertices
    key = np.concatenate([
        C_vid[:, None],
        np.round(C_n * 254).astype(np.int64),     # file normals are 8-bit
        ] + [np.round(C_uv[k] * 65536).astype(np.int64) for k in write_uv], 1)
    _, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
    inv = inv.ravel()
    # keep first-use order
    order = np.argsort(first)
    rank = np.empty_like(order)
    rank[order] = np.arange(len(order))
    vert_of_corner = rank[inv]
    src = first[order]
    nv = len(src)
    if nv > 0xFFFF:
        raise ValueError('Mesh has %d vertices after splitting; Definitive Series meshes use '
                         '16-bit indices (65535 max).' % nv)
    vid = C_vid[src]
    pos = _to_tt(C_pos[src])
    n = _to_tt(C_n[src])
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-8)
    t = _to_tt(C_tan[src, :3])
    t /= np.maximum(np.linalg.norm(t, axis=1, keepdims=True), 1e-8)
    tw = np.sign(C_tan[src, 3])
    tw[tw == 0] = 1
    n2 = V_n2[vid]
    n2 = np.where(np.isnan(n2), C_n[src], n2)
    n2 = _to_tt(n2)
    n2 /= np.maximum(np.linalg.norm(n2, axis=1, keepdims=True), 1e-8)
    verts = dict(position=pos,
                 normal=np.concatenate([n, np.zeros((nv, 1))], 1),
                 tangent=np.concatenate([t, tw[:, None]], 1),
                 normal2=np.concatenate([n2, np.zeros((nv, 1))], 1),
                 color1=V_col[vid].astype(np.float64),
                 )
    for k in write_uv:
        verts['uv%d' % k] = np.stack([C_uv[k][src, 0], 1.0 - C_uv[k][src, 1]], 1)

    # ---- skin
    L = m.lods[0]
    bone_list = list(L.bones)
    index_of = {h: i for i, h in enumerate(bone_list)}
    W = np.zeros((nv, 4))
    B = np.zeros((nv, 4), np.int64)
    root = None
    if arm_obj:
        roots = [b for b in arm_obj.data.bones if b.parent is None]
        root = roots[0].name if roots else None
    no_w = 0
    added_bones = []
    for i in range(nv):
        infl = V_w[vid[i]]
        if not infl:
            if root is None:
                continue
            infl = [(1.0, root)]
            no_w += 1
        tot = sum(w for w, _ in infl) or 1.0
        for k, (w, name) in enumerate(infl[:4]):
            h = int(name[2:], 16) if name.startswith('0x') and len(name) == 18 else crc64(name)
            j = index_of.get(h)
            if j is None:
                j = index_of[h] = len(bone_list)
                bone_list.append(h)
                added_bones.append(name)
            W[i, k] = w / tot
            B[i, k] = j
    if no_w:
        report('%d vertices had no weights; bound to "%s".' % (no_w, root))
    if added_bones:
        report('Added %d bone(s) to the mesh\'s bone list: %s' % (
            len(added_bones), ', '.join(added_bones[:8]) + (' ...' if len(added_bones) > 8 else '')))
    if len(bone_list) > 256:
        raise ValueError('The mesh uses %d bones; at most 256 are possible.' % len(bone_list))
    verts['weights'] = W
    verts['bones'] = B

    # ---- groups: keep the used ones, in the original order, new ones after
    tri_v = vert_of_corner.reshape(-1, 3)
    tri_g = C_grp[0::3]
    ok = (tri_v[:, 0] != tri_v[:, 1]) & (tri_v[:, 1] != tri_v[:, 2]) & (tri_v[:, 0] != tri_v[:, 2])
    tri_v, tri_g = tri_v[ok], tri_g[ok]
    all_groups = orig_groups + [g for g, _, _ in new_groups]
    used = sorted(set(int(x) for x in tri_g))
    remap = {g: i for i, g in enumerate(used)}
    groups = [all_groups[g] for g in used]
    shadow_new = set()
    mats_needed = []
    for gi in used:
        if gi < len(orig_groups):
            if gi in orig_shadow:
                shadow_new.add(remap[gi])
        else:
            _, mat_, sh = new_groups[gi - len(orig_groups)]
            if sh:
                shadow_new.add(remap[gi])
    for g in groups:
        mats_needed.append(g.mat_hash)
    mat_by_hash = {mm.hash: mm for mm in orig_mats}
    for g_, mat_, _ in new_groups:
        mat_by_hash[mat_.hash] = mat_
    materials = []
    for h in dict.fromkeys(mats_needed):
        materials.append(mat_by_hash[h])
    m.materials = materials
    # the mesh's effect preload (mMeshPreload) lists the compiled shaders of its materials; a
    # material whose shader none of the template's materials use is not in it
    tpl_shaders = set()
    for mm in tpl_mats:
        try:
            tpl_shaders.add(P.PropertySet.from_body(mm.body).material_data().compiled)
        except Exception:
            pass
    for mm in materials:
        try:
            comp = P.PropertySet.from_body(mm.body).material_data().compiled
        except Exception:
            continue
        if comp not in tpl_shaders:
            report('A material uses a shader this mesh does not preload (mMeshPreload): '
                   'the game may compile it on first use, or not draw it. Prefer a '
                   'material of the same kind as the mesh\'s own.')
            break
    m.groups = groups
    group_tris = {}
    for gi in used:
        group_tris[remap[gi]] = tri_v[tri_g == gi]
    m.rebuild(verts, group_tris, shadow_new, bone_list)
    m.save(path)
    orig_tex = set()
    for mm in tpl_mats:
        orig_tex.update(h for h in mm.textures().values())
    new_tex = [nm_ for nm_ in all_names if texture_hash(nm_) not in orig_tex]
    # the template's own texture per slot (what converted Season Two textures copy)
    folder = os.path.dirname(template_path)
    files = {}
    for fn in os.listdir(folder):
        if fn.lower().endswith('.d3dtx'):
            files[crc64(fn)] = os.path.join(folder, fn)
            if '-' in fn:
                files[crc64(fn.split('-', 1)[1])] = os.path.join(folder, fn)
    slot_templates = {}
    for gi_ in [main_g] + list(range(len(orig_groups))):
        mi_ = m_orig_index(gi_)
        if mi_ < 0:
            continue
        for sl_, h in tpl_mats[mi_].textures().items():
            if isinstance(sl_, str) and sl_ not in slot_templates and h in files:
                slot_templates[sl_] = files[h]
    orig_diffuse = ['%016x' % mm.textures()['diffuse'] for mm in tpl_mats
                    if 'diffuse' in mm.textures()]
    for n_ in notes:
        report(n_)
    return dict(material_props={'%016x' % h: n for h, n in props_out.items()},
                orig_texture_order=[orig_diffuse], texture_slots=slot_of_name, slot_templates=slot_templates, verts=nv, tris=int(len(tri_v)), sets=len(m.lods[0].batches), palettes=1,
                new_textures=new_tex, all_textures=all_names, template=template_path)
