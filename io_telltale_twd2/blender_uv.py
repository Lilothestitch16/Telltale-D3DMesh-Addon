"""UV layer assignment for Telltale TWD S2 meshes.

The mesh format has 4 UV channels (it stores 4 (u, v) scale pairs, in the order UV1, UV4,
UV2, UV3). Numbering below is the 3ds Max importer's ("Version 14" = TWD S2):
  UV1  (vertex slot 1,  scale pair 0) - diffuse and normal map; tangents are built from it
  UV2  (vertex slot 9,  scale pair 2) - empty in TWD S2 meshes
  UV3  (vertex slot 10, scale pair 3) - ink / detail texture
  UV4  (vertex slot 11, scale pair 1) - empty in TWD S2 meshes
Blender layers are named UV1..UV4. Internally channels are indexed [UV1, UV3, UV2, UV4]
(properties uv0_layer..uv3_layer). Older imports used 'UVMap' / 'UV_Detail'; still accepted.
Each channel is stored as snorm16 divided by its scale pair, so UVs outside 0..1
(tiling, e.g. the hair cards go up to u = 2) are supported.
"""
import os

import bpy
import numpy as np
from bpy.props import StringProperty

from . import d3dmesh as D

DEFAULT_UV0 = 'UV1'
DEFAULT_UV1 = 'UV3'
# Blender layer name per channel (channel order: UV1, UV3, UV2, UV4)
UV_LAYER_NAMES = ['UV1', 'UV3', 'UV2', 'UV4']
# names used by add-on versions before 1.14
LEGACY_LAYER_NAMES = [['UVMap'], ['UV_Detail'], [], []]
CHANNEL_LABELS = ['UV1 (diffuse)', 'UV3 (ink / detail)', 'UV2', 'UV4']
# channels in display order UV1, UV2, UV3, UV4
DISPLAY_ORDER = [0, 2, 1, 3]

# The Definitive Series numbers its layers in file order (TexCoord[0..3], the 3ds Max
# importer's "Layer 1", "Layer 2" ...): the ink layer (channel 1) is UV2 there, and file
# layer 2 is UV3. Channels (and so what is exported where) are the same in both games.
TDS_LAYER_NAMES = ['UV1', 'UV2', 'UV3', 'UV4']
TDS_CHANNEL_LABELS = ['UV1 (diffuse)', 'UV2 (ink / detail)', 'UV3', 'UV4']
TDS_DISPLAY_ORDER = [0, 1, 2, 3]


def is_tds_naming(me):
    return me is not None and me.get('tt_uv_naming') == 'DS'


def layer_names(me=None):
    """Blender layer name per channel for this mesh (Definitive Series or Season Two)."""
    return TDS_LAYER_NAMES if is_tds_naming(me) else UV_LAYER_NAMES


def channel_labels(me=None):
    return TDS_CHANNEL_LABELS if is_tds_naming(me) else CHANNEL_LABELS


def display_order(me=None):
    return TDS_DISPLAY_ORDER if is_tds_naming(me) else DISPLAY_ORDER


def default_layer(ch, names, me=None):
    """The layer that channel `ch` uses by default: its UVn name, else an old-style name."""
    for n in [layer_names(me)[ch]] + LEGACY_LAYER_NAMES[ch]:
        if n in names:
            return n
    return None


def _refresh_materials(self, context):
    me = self.id_data
    if not isinstance(me, bpy.types.Mesh):
        return
    from .blender_material import build_nodes
    for mat in me.materials:
        if mat is not None and getattr(mat, 'ttwd2', None) and mat.ttwd2.is_telltale \
                and mat.ttwd2.auto_update:
            try:
                build_nodes(mat)
            except Exception as ex:
                print('Telltale: node rebuild failed: %s' % ex)


class TTWD2_MeshProps(bpy.types.PropertyGroup):
    uv0_layer: StringProperty(
        name='UV1', description='UV layer exported as Telltale UV1 (vertex slot 1: diffuse / '
                                'normal map)',
        update=_refresh_materials)
    uv1_layer: StringProperty(
        name='UV3', description='UV layer exported as Telltale UV3 (vertex slot 10: ink / '
                                'detail map). If empty or missing, UV1 is used',
        update=_refresh_materials)
    uv2_layer: StringProperty(
        name='UV2', description='UV layer exported as Telltale UV2 (vertex slot 9). TWD S2 '
                                'meshes have no UV2 slot: written only with "Add missing UV '
                                'slots" on export, and only if it differs from UV1')
    uv3_layer: StringProperty(
        name='UV4', description='UV layer exported as Telltale UV4 (vertex slot 11). TWD S2 '
                                'meshes have no UV4 slot: written only with "Add missing UV '
                                'slots" on export, and only if it differs from UV1')


def layout_uv_channels(obj):
    """Which of the 4 channels the object's export layout can hold."""
    import json
    from . import d3dmesh as D
    comps = D.DEFAULT_COMPONENTS
    if obj is not None and 'tt_mesh_meta' in obj:
        try:
            comps = [tuple(c) for c in json.loads(obj['tt_mesh_meta'])['components']]
        except Exception:
            pass
    return [sl is not None for sl in D.uv_channel_slots(comps)]


def resolve_all_uv_layers(me, uv_names=None):
    """Returns ([name or None] * 4, notes) for UV channels 0-3."""
    uv0, uv1, notes = resolve_uv_layers(me, uv_names)
    names = list(uv_names) if uv_names is not None else [l.name for l in me.uv_layers]
    out = [uv0, uv1]
    p = getattr(me, 'ttwd2', None)
    for ch in (2, 3):
        want = getattr(p, 'uv%d_layer' % ch, '') if p else ''
        if want and want in names:
            out.append(want)
        else:
            if want:
                notes.append('%s layer "%s" not found' % (layer_names(me)[ch], want))
            out.append(default_layer(ch, names, me))
    return out, notes


def resolve_uv_layers(me, uv_names=None):
    """Returns (uv0_name, uv1_name, notes). Names refer to layers in `uv_names`
    (defaults to me.uv_layers). uv1 may be None (then UV 0 is reused)."""
    names = list(uv_names) if uv_names is not None else [l.name for l in me.uv_layers]
    notes = []
    p = getattr(me, 'ttwd2', None)
    want0 = p.uv0_layer if p else ''
    want1 = p.uv1_layer if p else ''
    if want0 and want0 in names:
        uv0 = want0
    else:
        if want0:
            notes.append('UV1 layer "%s" not found' % want0)
        if default_layer(0, names, me):
            uv0 = default_layer(0, names, me)
        else:
            active = None
            for l in me.uv_layers:
                if l.active_render and l.name in names:
                    active = l.name
            uv0 = active or (names[0] if names else None)
    if want1 and want1 in names:
        uv1 = want1
    else:
        if want1:
            notes.append('%s (ink) layer "%s" not found' % (layer_names(me)[1], want1))
        uv1 = default_layer(1, names, me)
    if uv1 == uv0:
        uv1 = None
    return uv0, uv1, notes


def uv_names_for_material(mat):
    """UV layer names to use in a material's preview nodes (from the first mesh using it)."""
    for me in bpy.data.meshes:
        if me.users and any(m == mat for m in me.materials):
            uv0, uv1, _ = resolve_uv_layers(me)
            return uv0 or DEFAULT_UV0, uv1 or uv0 or DEFAULT_UV0
    return DEFAULT_UV0, DEFAULT_UV1


# ------------------------------------------------------------------- operators
def _existing_detail_layer(me, uv0):
    p = me.ttwd2
    if p.uv1_layer and p.uv1_layer in me.uv_layers and p.uv1_layer != uv0:
        return p.uv1_layer
    d = default_layer(1, [l.name for l in me.uv_layers])
    if d and d != uv0:
        return d
    return None


class TTWD2_OT_uv_make_detail(bpy.types.Operator):
    """Create a UV3 (ink / detail) layer as a copy of UV1 and assign it. Does nothing if the
    mesh already has a detail layer (use Restore Detail Layer to recover the original)"""
    bl_idname = 'mesh.ttwd2_uv_make_detail'
    bl_label = 'Create UV3 (ink) from UV1'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        o = context.object
        return o is not None and o.type == 'MESH' and o.mode == 'OBJECT' and len(o.data.uv_layers)

    def execute(self, context):
        me = context.object.data
        uv0, _, _ = resolve_uv_layers(me)
        existing = _existing_detail_layer(me, uv0)
        if existing:
            me.ttwd2.uv1_layer = existing
            self.report({'INFO'}, 'Mesh already has a detail layer "%s" (assigned as UV3)'
                        % existing)
            return {'FINISHED'}
        if len(me.uv_layers) >= 8:
            self.report({'ERROR'}, 'Blender allows at most 8 UV layers')
            return {'CANCELLED'}
        new = me.uv_layers.new(name=layer_names(me)[1], do_init=False)
        name = new.name
        src = me.uv_layers[uv0]   # re-fetch: adding a layer invalidates references
        buf = [0.0] * (len(src.data) * 2)
        src.data.foreach_get('uv', buf)
        me.uv_layers[name].data.foreach_set('uv', buf)
        me.ttwd2.uv0_layer = uv0
        me.ttwd2.uv1_layer = name
        return {'FINISHED'}


class TTWD2_OT_uv_restore_detail(bpy.types.Operator):
    """Rebuild the UV3 (ink / detail) layer from the original .d3dmesh. Works after edits:
    vertices that no longer match the file take the UVs of the nearest original vertex"""
    bl_idname = 'mesh.ttwd2_uv_restore_detail'
    bl_label = 'Restore Detail Layer'
    bl_options = {'REGISTER', 'UNDO'}

    filepath: StringProperty(subtype='FILE_PATH', options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        o = context.object
        return o is not None and o.type == 'MESH' and o.mode == 'OBJECT'

    def invoke(self, context, event):
        src = context.object.get('tt_source_path', '')
        if src and os.path.isfile(bpy.path.abspath(src)):
            self.filepath = src
            return self.execute(context)
        # original file moved or unknown: ask for it
        self.filepath = src
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        obj = context.object
        path = bpy.path.abspath(self.filepath or obj.get('tt_source_path', ''))
        if not path or not os.path.isfile(path):
            self.report({'ERROR'}, 'Original .d3dmesh not found; choose it in the file browser')
            return {'CANCELLED'}
        try:
            n_exact, n_near = restore_detail_layer(obj, path)
        except Exception as ex:
            self.report({'ERROR'}, 'Could not restore detail layer: %s' % ex)
            return {'CANCELLED'}
        obj['tt_source_path'] = path
        msg = 'Detail layer restored from %s' % os.path.basename(path)
        if n_near:
            msg += ' (%d vertices matched by position)' % n_near
        self.report({'INFO'}, msg)
        return {'FINISHED'}


def restore_detail_layer(obj, path):
    """Recreates UV_Detail on obj from the UV 1 channel of `path`. Returns
    (vertices matched by index, vertices matched by nearest position)."""
    import numpy as np
    from mathutils import Vector
    from mathutils.kdtree import KDTree
    from . import d3dmesh as D
    me = obj.data
    m = D.D3DMesh.from_file(path)
    attrs = m.decode_vertices()
    if D.SLOT_UV1 not in attrs:
        raise ValueError('that mesh has no detail UV channel')
    uv = attrs[D.SLOT_UV1][:, :2] * np.array(D.uv_scale(m.uv_scales, 1))
    uv = np.stack([uv[:, 0], 1.0 - uv[:, 1]], 1)
    p = attrs[D.SLOT_POSITION]
    pos = np.stack([p[:, 0], -p[:, 2], p[:, 1]], 1)

    nv = len(me.vertices)
    co = np.zeros(nv * 3)
    me.vertices.foreach_get('co', co)
    co = co.reshape(-1, 3)
    loop_v = np.zeros(len(me.loops), np.int32)
    me.loops.foreach_get('vertex_index', loop_v)
    exact = np.zeros(nv, bool)
    if nv == m.num_verts:
        exact = np.linalg.norm(co - pos, axis=1) < 1e-4
    per_loop = np.zeros((len(loop_v), 2))
    lex = exact[loop_v]
    if nv == m.num_verts:
        per_loop[lex] = uv[loop_v[lex]]
    need = np.nonzero(~lex)[0]
    n_near = int((~exact).sum())
    if len(need):
        # match each face corner to the original vertex at the same position whose main UV
        # agrees best (seams have several original vertices at one position)
        uv0_file = None
        if D.SLOT_UV0 in attrs:
            u0 = attrs[D.SLOT_UV0][:, :2] * np.array(D.uv_scale(m.uv_scales, 0))
            uv0_file = np.stack([u0[:, 0], 1.0 - u0[:, 1]], 1)
        uv0_name, _, _ = resolve_uv_layers(me)
        uv0_loop = None
        if uv0_name and uv0_file is not None:
            b_ = np.zeros(len(loop_v) * 2)
            me.uv_layers[uv0_name].data.foreach_get('uv', b_)
            uv0_loop = b_.reshape(-1, 2)
        kd = KDTree(m.num_verts)
        for i, v in enumerate(pos):
            kd.insert(Vector(v), i)
        kd.balance()
        for li in need:
            c = Vector(co[loop_v[li]])
            cands = [h[1] for h in kd.find_range(c, 1e-4)]
            if not cands:
                cands = [h[1] for h in kd.find_n(c, 4)]
            if uv0_loop is not None and len(cands) > 1:
                d = np.abs(uv0_file[cands] - uv0_loop[li]).sum(1)
                best = cands[int(np.argmin(d))]
            else:
                best = cands[0]
            per_loop[li] = uv[best]

    old = default_layer(1, [l.name for l in me.uv_layers], me)
    if old:
        layer = me.uv_layers[old]
    else:
        if len(me.uv_layers) >= 8:
            raise ValueError('Blender allows at most 8 UV layers')
        layer = me.uv_layers.new(name=layer_names(me)[1], do_init=False)
    name = layer.name
    me.uv_layers[name].data.foreach_set('uv', per_loop.astype(np.float32).ravel())
    if not me.ttwd2.uv0_layer:
        uv0, _, _ = resolve_uv_layers(me)
        me.ttwd2.uv0_layer = uv0 or ''
    me.ttwd2.uv1_layer = name
    return int(exact.sum()), n_near


class TTWD2_OT_uv_assign_defaults(bpy.types.Operator):
    """Assign UV1 from the active render layer and UV3, UV2, UV4 from the other layers in order"""
    bl_idname = 'mesh.ttwd2_uv_auto'
    bl_label = 'Auto Assign'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        o = context.object
        return o is not None and o.type == 'MESH' and len(o.data.uv_layers)

    def execute(self, context):
        me = context.object.data
        names = [l.name for l in me.uv_layers]
        first = next((l.name for l in me.uv_layers if l.active_render), names[0])
        me.ttwd2.uv0_layer = first
        rest = [n for n in names if n != first]
        order = []
        for want in [layer_names(me)[c] for c in (1, 2, 3)]:
            if want in rest:
                order.append(want)
        order += [n for n in rest if n not in order]
        for ch in (1, 2, 3):
            setattr(me.ttwd2, 'uv%d_layer' % ch, order[ch - 1] if len(order) >= ch else '')
        return {'FINISHED'}


def add_all_layers(me):
    """Make sure the mesh has layers UV1..UV4 (renaming old 'UVMap' / 'UV_Detail' layers and
    creating missing ones as copies of UV1) and assign them. Returns the names created."""
    names = [l.name for l in me.uv_layers]
    assigned, _ = resolve_all_uv_layers(me, names)
    created = []
    if not me.uv_layers:
        return created
    src = assigned[0] or names[0]
    buf = np.zeros(len(me.loops) * 2, np.float32)
    me.uv_layers[src].data.foreach_get('uv', buf)
    for ch in display_order(me):
        want = layer_names(me)[ch]
        cur = assigned[ch]
        if cur and cur != want and want not in me.uv_layers and cur in LEGACY_LAYER_NAMES[ch]:
            me.uv_layers[cur].name = want          # old default name -> UVn
            cur = want
        if not cur:
            if want in me.uv_layers:
                cur = want
            elif len(me.uv_layers) < 8:
                lay = me.uv_layers.new(name=want, do_init=False)
                lay.data.foreach_set('uv', buf)
                cur = lay.name
                created.append(cur)
        if cur:
            setattr(me.ttwd2, 'uv%d_layer' % ch, cur)
    return created


class TTWD2_OT_uv_add_all(bpy.types.Operator):
    """Give the mesh the four Telltale UV layers UV1, UV2, UV3 and UV4. Old 'UVMap' /
    'UV_Detail' layers are renamed; missing layers are created as copies of UV1"""
    bl_idname = 'mesh.ttwd2_uv_add_all'
    bl_label = 'Add UV1-UV4 Layers'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return any(o.type == 'MESH' for o in context.selected_objects) or \
            (context.object is not None and context.object.type == 'MESH')

    def execute(self, context):
        objs = [o for o in context.selected_objects if o.type == 'MESH'] or [context.object]
        n = 0
        for me in {o.data for o in objs}:
            n += len(add_all_layers(me))
        self.report({'INFO'}, 'Created %d layer(s)' % n)
        return {'FINISHED'}


class TTWD2_OT_merge_layer2(bpy.types.Operator):
    """Merge the '(Layer 2)' object into the main object: its UVs become the mesh's UV layer 2
    (UV3) and the separate object is removed. Only UVs are merged"""
    bl_idname = 'ttwd2.merge_layer2'
    bl_label = 'Merge UV Layer 2'
    bl_options = {'REGISTER', 'UNDO'}

    delete_layer2: bpy.props.BoolProperty(
        name='Delete the Layer 2 object', default=True,
        description='Remove the (Layer 2) object (and its materials if unused) once merged')

    @classmethod
    def poll(cls, context):
        return any(o.get('tt_layer2_preview') or o.get('tt_layer2_link')
                   for o in (context.selected_objects or [context.object]) if o)

    def execute(self, context):
        from .blender_import import merge_layer2
        sel = [o for o in (context.selected_objects or [context.object]) if o]
        links = {o.get('tt_layer2_preview') or o.get('tt_layer2_link') for o in sel} - {None}
        previews = [o for o in context.scene.objects if o.get('tt_layer2_preview') in links]
        if not previews:
            self.report({'ERROR'}, 'No (Layer 2) object found for the selection')
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        msgs = []
        for o2 in previews:
            done, missing, targets = merge_layer2(o2, context.scene.objects)
            if not targets:
                self.report({'WARNING'}, '%s: the mesh it was copied from is gone' % o2.name)
                continue
            msgs.append('%s: %d corners into %d object(s)' % (o2.name, done, len(targets)))
            if missing:
                self.report({'WARNING'}, '%s: %d corners have no match (geometry changed '
                            'after import); their UV3 is kept' % (o2.name, missing))
            if self.delete_layer2:
                mats = [s.material for s in o2.material_slots if s.material]
                me = o2.data
                bpy.data.objects.remove(o2)
                if me.users == 0:
                    bpy.data.meshes.remove(me)
                for m in mats:
                    if m.users == 0:
                        bpy.data.materials.remove(m)
        if msgs:
            self.report({'INFO'}, 'Merged UV layer 2: ' + '; '.join(msgs))
        return {'FINISHED'}


class TTWD2_PT_uv(bpy.types.Panel):
    bl_label = 'Telltale TWD S2 UV Layers'
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'data'

    @classmethod
    def poll(cls, context):
        return context.mesh is not None

    def draw(self, context):
        me = context.mesh
        p = me.ttwd2
        lay = self.layout
        has = layout_uv_channels(context.object)
        names, notes = resolve_all_uv_layers(me)
        col = lay.column()
        for ch in display_order(me):
            row = col.row()
            row.prop_search(p, 'uv%d_layer' % ch, me, 'uv_layers', text=channel_labels(me)[ch],
                            icon='GROUP_UVS')
            if not has[ch]:
                row.label(text='', icon='INFO')
        box = lay.box()
        for ch in display_order(me):
            if not has[ch]:
                txt = ('no slot in this mesh: written only with "Add missing UV slots" (and if '
                       'it differs from UV1)' if names[ch] else 'not in this mesh layout')
            elif names[ch]:
                txt = names[ch]
            elif ch == 1 and names[0]:
                txt = 'copy of ' + names[0]
            else:
                txt = 'zeros'
            box.label(text='%s exports: %s' % (layer_names(me)[ch], txt))
        for n in notes:
            box.label(text=n, icon='ERROR')
        if not me.uv_layers:
            box.label(text='Mesh has no UV layers', icon='ERROR')
        col = lay.column(align=True)
        col.operator(TTWD2_OT_uv_add_all.bl_idname, icon='ADD')
        col.operator(TTWD2_OT_uv_restore_detail.bl_idname, icon='FILE_REFRESH')
        row = col.row(align=True)
        row.operator(TTWD2_OT_uv_assign_defaults.bl_idname)
        row.operator(TTWD2_OT_uv_make_detail.bl_idname)
        if context.object and (context.object.get('tt_layer2_preview')
                               or context.object.get('tt_layer2_link')):
            col.operator(TTWD2_OT_merge_layer2.bl_idname, icon='AUTOMERGE_ON')


classes = (TTWD2_MeshProps, TTWD2_OT_merge_layer2, TTWD2_OT_uv_add_all, TTWD2_OT_uv_make_detail, TTWD2_OT_uv_restore_detail, TTWD2_OT_uv_assign_defaults, TTWD2_PT_uv)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Mesh.ttwd2 = bpy.props.PointerProperty(type=TTWD2_MeshProps)


def unregister():
    del bpy.types.Mesh.ttwd2
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
