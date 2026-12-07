"""Telltale TWD S2 material properties, UI panel and preview shader graph."""
import os
import tempfile

import bpy
from bpy.props import (BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty,
                       IntProperty, StringProperty)

from . import materials as M
from .d3dtx import d3dtx_to_dds
from .blender_variants import variant_annotations

NUM_SLOTS = 11
SLOT_LABELS = {0: 'Diffuse', 2: 'Normal Map', 4: 'Detail (Ink)'}


def _update_nodes(self, context):
    mat = self.id_data
    if isinstance(mat, bpy.types.Material) and self.auto_update:
        try:
            build_nodes(mat)
        except Exception as ex:
            print('Telltale: node rebuild failed: %s' % ex)


def _tex_props():
    ann = {}
    for i in range(NUM_SLOTS):
        ann['tex%d' % i] = StringProperty(
            name=SLOT_LABELS.get(i, 'Slot %d' % i),
            description='Game texture name (without .d3dtx) for texture slot %d' % i,
            update=_update_nodes)
    return ann


def _update_all_materials(self, context):
    for mat in bpy.data.materials:
        p = getattr(mat, 'ttwd2', None)
        if p is not None and p.is_telltale and p.auto_update and p.tex4:
            try:
                build_nodes(mat)
            except Exception as ex:
                print('Telltale: node rebuild failed: %s' % ex)


class TTWD2_InkSettings(bpy.types.PropertyGroup):
    """Preview-only settings for the ink (detail) textures of all Telltale materials."""
    show: BoolProperty(name='Show Ink', default=True, update=_update_all_materials,
                       description='Show the ink-line detail textures in the preview')
    strength: FloatProperty(name='Strength', default=1.0, min=0.0, max=1.0,
                            subtype='FACTOR', update=_update_all_materials,
                            description='How dark the ink lines are')
    boldness: FloatProperty(name='Boldness', default=0.5, min=0.0, max=1.0,
                            subtype='FACTOR', update=_update_all_materials,
                            description='Push thin, filtered-out ink lines back to black so they '
                                        'stay readable at a distance (0 = texture as-is)')


def ink_settings():
    sc = getattr(bpy.context, 'scene', None)
    return getattr(sc, 'ttwd2_ink', None) if sc is not None else None


class TTWD2_MaterialProps(bpy.types.PropertyGroup):
    __annotations__ = dict(_tex_props())
    __annotations__.update(
        is_telltale=BoolProperty(name='Telltale material', default=False),
        auto_update=BoolProperty(
            name='Live preview', default=True,
            description='Rebuild the preview shader whenever a setting changes'),
        texture_dir=StringProperty(
            name='Texture folder', subtype='DIR_PATH',
            description='Folder searched for .d3dtx files when building the preview',
            update=_update_nodes),
        use_specular=BoolProperty(name='Specular', update=_update_nodes,
                                  description='Flag 0x00300000'),
        spec_intensity=FloatProperty(name='Intensity', default=0.15, min=0.0, soft_max=2.0,
                                     update=_update_nodes),
        spec_power=FloatProperty(name='Exponent', default=13.0, min=0.0, soft_max=256.0,
                                 update=_update_nodes),
        spec_extra=FloatProperty(name='Extra', default=0.25,
                                 description='Third specular value (0.25 in all samples; '
                                             'probably Fresnel/rim)'),
        bump_strength=FloatProperty(name='Normal Strength', default=M.DEFAULT_BUMP, min=0.0,
                                    soft_max=2.0, update=_update_nodes),
        param2=FloatProperty(name='Unknown [2]', default=0.229416,
                             description='0.229416 on skin, cloth and hair; 1.0 on eyes, mouth '
                                         'and some hair cards. Meaning unknown'),
        alpha_mode=EnumProperty(
            name='Alpha', update=_update_nodes,
            items=[('0', 'Opaque', 'Alpha mode 0'),
                   ('3', 'Blended', 'Alpha mode 3 (hair cards)'),
                   ('OTHER', 'Other', 'Another alpha mode value (see Alpha Mode Value)')],
            default='0'),
        alpha_mode_value=IntProperty(name='Alpha Mode Value', default=0),
        alpha_threshold=FloatProperty(name='Alpha Threshold', default=0.5, min=0.0, max=1.0,
                                      update=_update_nodes),
        tint=FloatVectorProperty(name='Tint', subtype='COLOR', size=4, default=(1, 1, 1, 1),
                                 min=0.0, soft_max=1.0, update=_update_nodes),
        extra_flags=IntProperty(name='Other Flags', default=M.FLAG_BASE,
                                description='Flag bits not controlled above (kept as-is)'),
        raw_trailer=StringProperty(name='Raw parameters', default=''),
        **variant_annotations(),
        ink_inverted=BoolProperty(
            name='Inverted ink (Definitive Series)', default=False, update=_update_nodes,
            description='The detail texture has white lines on black, as in The Telltale '
                        'Definitive Series'),
        cull_backfaces=BoolProperty(
            name='Hide back faces (preview)', default=True, update=_update_nodes,
            description='Hide back-facing polygons like the game does (needed e.g. for the '
                        'inward-facing eye discs). Preview only, not exported'),
    )

    # --------------------------------------------------------------
    def alpha_value(self):
        if self.alpha_mode == 'OTHER':
            return int(self.alpha_mode_value)
        return int(self.alpha_mode)

    def to_dict(self):
        return dict(extra_flags=self.extra_flags, use_normal=bool(self.tex2),
                    use_specular=self.use_specular, use_detail=bool(self.tex4),
                    bump_strength=self.bump_strength, param2=self.param2,
                    spec_intensity=self.spec_intensity, spec_power=self.spec_power,
                    spec_extra=self.spec_extra, alpha_mode=self.alpha_value(),
                    alpha_threshold=self.alpha_threshold, tint=tuple(self.tint))

    def load(self, flags, trailer, tex_names, texture_dir=''):
        self.auto_update = False
        p = M.decode(flags, trailer)
        self.is_telltale = True
        self.extra_flags = p['extra_flags'] & 0x7FFFFFFF
        self.use_specular = p['use_specular']
        if p['use_specular']:
            self.spec_intensity, self.spec_power, self.spec_extra = \
                p['spec_intensity'], p['spec_power'], p['spec_extra']
        if p['use_normal']:
            self.bump_strength = p['bump_strength']
        self.param2 = p['param2']
        if p['alpha_mode'] in (0, 3):
            self.alpha_mode = str(p['alpha_mode'])
        else:
            self.alpha_mode = 'OTHER'
            self.alpha_mode_value = p['alpha_mode']
        self.alpha_threshold = min(1.0, max(0.0, p['alpha_threshold']))
        self.tint = p['tint']
        self.raw_trailer = trailer.hex()
        for i in range(NUM_SLOTS):
            setattr(self, 'tex%d' % i, tex_names[i] if i < len(tex_names) else '')
        self.texture_dir = texture_dir
        import json as _json
        self.orig_textures = _json.dumps([getattr(self, 'tex%d' % i) for i in range(NUM_SLOTS)])
        self.auto_update = True

    def encode(self):
        base = bytes.fromhex(self.raw_trailer) if self.raw_trailer else None
        return M.encode(self.to_dict(), base)

    def textures(self):
        return [getattr(self, 'tex%d' % i) for i in range(NUM_SLOTS)]


# ------------------------------------------------------------------ images
def find_texture_file(folder, name):
    if not folder or not os.path.isdir(folder):
        return None
    low = name.lower() + '.d3dtx'
    for fn in os.listdir(folder):
        fl = fn.lower()
        if fl == low or fl.endswith('-' + low):
            return os.path.join(folder, fn)
    return None


def get_image(name, folder):
    """Image for a game texture: already loaded, or converted from <folder>/<name>.d3dtx."""
    if not name:
        return None
    key = name + '.dds'
    img = bpy.data.images.get(key)
    if img is not None:
        return img
    src = find_texture_file(bpy.path.abspath(folder) if folder else '', name)
    if not src:
        return None
    try:
        tmp = os.path.join(tempfile.gettempdir(), 'tt_twd2_textures')
        os.makedirs(tmp, exist_ok=True)
        dst = os.path.join(tmp, key)
        d3dtx_to_dds(src, dst)
        img = bpy.data.images.load(dst)
        img.name = key
        img.pack()
        return img
    except Exception as ex:
        print('Telltale: could not convert %s: %s' % (src, ex))
        return None


# --------------------------------------------------------------- node group
NM_GROUP = 'TTWD2 Normal Unpack'


def _normal_unpack_group():
    """Telltale DXT5 normal map: X in blue, Y in alpha; rebuild Z."""
    g = bpy.data.node_groups.get(NM_GROUP)
    if g is not None:
        return g
    g = bpy.data.node_groups.new(NM_GROUP, 'ShaderNodeTree')
    g.interface.new_socket('Color', in_out='INPUT', socket_type='NodeSocketColor')
    g.interface.new_socket('Alpha', in_out='INPUT', socket_type='NodeSocketFloat')
    g.interface.new_socket('Normal Color', in_out='OUTPUT', socket_type='NodeSocketColor')
    g.interface.new_socket('Mask', in_out='OUTPUT', socket_type='NodeSocketFloat')
    N = g.nodes
    L = g.links
    gi = N.new('NodeGroupInput')
    gi.location = (-800, 0)
    go = N.new('NodeGroupOutput')
    go.location = (600, 0)
    sep = N.new('ShaderNodeSeparateColor')
    sep.location = (-600, 100)
    L.new(gi.outputs['Color'], sep.inputs[0])

    def math(op, a, b=None, loc=(0, 0), v=None):
        n = N.new('ShaderNodeMath')
        n.operation = op
        n.location = loc
        n.use_clamp = False
        for k, src in enumerate((a, b)):
            if src is None:
                continue
            if isinstance(src, (int, float)):
                n.inputs[k].default_value = src
            else:
                L.new(src, n.inputs[k])
        return n.outputs[0]
    x = math('MULTIPLY_ADD', sep.outputs[2], 2.0, (-400, 150))
    x.node.inputs[2].default_value = -1.0
    y = math('MULTIPLY_ADD', gi.outputs['Alpha'], 2.0, (-400, -50))
    y.node.inputs[2].default_value = -1.0
    xx = math('MULTIPLY', x, x, (-200, 150))
    yy = math('MULTIPLY', y, y, (-200, -50))
    s = math('ADD', xx, yy, (0, 50))
    r = math('SUBTRACT', 1.0, s, (150, 50))
    r = math('MAXIMUM', r, 0.0, (300, 50))
    z = math('SQRT', r, None, (300, -100))
    zc = math('MULTIPLY_ADD', z, 0.5, (450, -100))
    zc.node.inputs[2].default_value = 0.5
    comb = N.new('ShaderNodeCombineColor')
    comb.location = (450, 100)
    L.new(sep.outputs[2], comb.inputs[0])
    L.new(gi.outputs['Alpha'], comb.inputs[1])
    L.new(zc, comb.inputs[2])
    L.new(comb.outputs[0], go.inputs['Normal Color'])
    L.new(sep.outputs[1], go.inputs['Mask'])
    return g


def _single_channel(img):
    try:
        return img.channels == 1 or img.depth == 8
    except Exception:
        return False


def _sock(sockets, identifier):
    for so in sockets:
        if so.identifier == identifier:
            return so
    raise KeyError(identifier)


def _set_nc(img):
    try:
        img.colorspace_settings.name = 'Non-Color'
    except Exception:
        pass


def build_nodes(mat):
    """(Re)builds an approximate Principled-BSDF preview of the Telltale material.
    Returns the names of textures that could not be found."""
    p = mat.ttwd2
    missing = []
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    N = nt.nodes
    L = nt.links
    out = N.new('ShaderNodeOutputMaterial')
    out.location = (900, 0)
    bsdf = N.new('ShaderNodeBsdfPrincipled')
    bsdf.location = (550, 0)
    if p.cull_backfaces:
        # game renders single-sided: make back faces transparent (works in Cycles and EEVEE)
        geo = N.new('ShaderNodeNewGeometry')
        geo.location = (550, 350)
        tr = N.new('ShaderNodeBsdfTransparent')
        tr.location = (550, -650)
        mixs = N.new('ShaderNodeMixShader')
        mixs.location = (800, 0)
        # shadow rays travel towards the light, so for them the culled side is the
        # front side: transparent = Backfacing XOR IsShadowRay
        lp = N.new('ShaderNodeLightPath')
        lp.location = (350, 500)
        sub = N.new('ShaderNodeMath')
        sub.operation = 'SUBTRACT'
        sub.location = (600, 450)
        L.new(geo.outputs['Backfacing'], sub.inputs[0])
        L.new(lp.outputs['Is Shadow Ray'], sub.inputs[1])
        ab = N.new('ShaderNodeMath')
        ab.operation = 'ABSOLUTE'
        ab.location = (750, 450)
        L.new(sub.outputs[0], ab.inputs[0])
        L.new(ab.outputs[0], mixs.inputs['Fac'])
        L.new(bsdf.outputs[0], mixs.inputs[1])
        L.new(tr.outputs[0], mixs.inputs[2])
        L.new(mixs.outputs[0], out.inputs['Surface'])
        out.location = (1050, 0)
    else:
        L.new(bsdf.outputs[0], out.inputs['Surface'])
    mat.use_backface_culling = p.cull_backfaces
    folder = p.texture_dir

    from .blender_uv import uv_names_for_material
    uv0_name, uv1_name = uv_names_for_material(mat)
    uv0 = N.new('ShaderNodeUVMap')
    uv0.uv_map = uv0_name
    uv0.label = 'UV1'
    uv0.location = (-1100, 200)
    uv1 = N.new('ShaderNodeUVMap')
    uv1.uv_map = uv1_name
    uv1.label = 'UV3 (ink)'
    uv1.location = (-1100, -150)

    tint = N.new('ShaderNodeRGB')
    tint.location = (-500, 450)
    tint.outputs[0].default_value = tuple(p.tint)
    tint.label = 'Tint'

    color = tint.outputs[0]
    alpha = None
    dimg = get_image(p.tex0, folder)
    if dimg is None and p.tex0:
        missing.append(p.tex0)
    if dimg is not None:
        dt = N.new('ShaderNodeTexImage')
        dt.image = dimg
        dt.label = 'Diffuse'
        dt.location = (-800, 300)
        L.new(uv0.outputs[0], dt.inputs['Vector'])
        mix = N.new('ShaderNodeMix')
        mix.data_type = 'RGBA'
        mix.blend_type = 'MULTIPLY'
        mix.inputs['Factor'].default_value = 1.0
        mix.location = (-250, 300)
        if _single_channel(dimg):
            # one-channel textures (e.g. eyelash cards) are coverage masks: colour = tint,
            # mask = alpha
            _sock(mix.inputs, 'A_Color').default_value = (1, 1, 1, 1)
            alpha = dt.outputs['Color']
        else:
            L.new(dt.outputs['Color'], _sock(mix.inputs, 'A_Color'))
            alpha = dt.outputs['Alpha']
        L.new(tint.outputs[0], _sock(mix.inputs, 'B_Color'))
        color = _sock(mix.outputs, 'Result_Color')
    else:
        color = tint.outputs[0]

    timg = get_image(p.tex4, folder)
    if timg is None and p.tex4:
        missing.append(p.tex4)
    ink = ink_settings()
    show_ink = ink.show if ink is not None else True
    if timg is not None:
        _set_nc(timg)
        tt = N.new('ShaderNodeTexImage')
        tt.image = timg
        tt.label = 'Ink (detail)'
        tt.location = (-800, -150)
        L.new(uv1.outputs[0], tt.inputs['Vector'])
        strength = ink.strength if ink is not None else 1.0
        bold = ink.boldness if ink is not None else 0.5
        # boldness: remap [lo, 1] -> [0, 1] so grey (filtered) lines turn black again
        mr = N.new('ShaderNodeMapRange')
        mr.label = 'Ink boldness'
        mr.location = (-500, -150)
        mr.clamp = True
        mr.inputs['From Min'].default_value = 0.85 * bold
        mr.inputs['From Max'].default_value = 1.0
        ink_src = tt.outputs['Color']
        if p.ink_inverted:
            inv = N.new('ShaderNodeInvert')
            inv.label = 'Inverted ink'
            inv.location = (-650, -300)
            L.new(ink_src, inv.inputs['Color'])
            ink_src = inv.outputs['Color']
        L.new(ink_src, mr.inputs['Value'])
        # strength: blend between no ink (white) and the ink
        st = N.new('ShaderNodeMix')
        st.data_type = 'RGBA'
        st.blend_type = 'MIX'
        st.label = 'Ink strength'
        st.location = (-250, -150)
        st.inputs['Factor'].default_value = strength if show_ink else 0.0
        _sock(st.inputs, 'A_Color').default_value = (1, 1, 1, 1)
        L.new(mr.outputs['Result'], _sock(st.inputs, 'B_Color'))
        mix = N.new('ShaderNodeMix')
        mix.data_type = 'RGBA'
        mix.blend_type = 'MULTIPLY'
        mix.inputs['Factor'].default_value = 1.0
        mix.label = 'Apply ink'
        mix.location = (0, 200)
        L.new(color, _sock(mix.inputs, 'A_Color'))
        L.new(_sock(st.outputs, 'Result_Color'), _sock(mix.inputs, 'B_Color'))
        color = _sock(mix.outputs, 'Result_Color')
        if not show_ink:
            tt.mute = True
    L.new(color, bsdf.inputs['Base Color'])

    # specular (Blinn-Phong exponent -> roughness)
    mask = None
    nimg = get_image(p.tex2, folder)
    if nimg is None and p.tex2:
        missing.append(p.tex2)
    if nimg is not None:
        _set_nc(nimg)
        nt_ = N.new('ShaderNodeTexImage')
        nt_.image = nimg
        nt_.label = 'Normal'
        nt_.location = (-800, -450)
        L.new(uv0.outputs[0], nt_.inputs['Vector'])
        grp = N.new('ShaderNodeGroup')
        grp.node_tree = _normal_unpack_group()
        grp.location = (-500, -450)
        L.new(nt_.outputs['Color'], grp.inputs['Color'])
        L.new(nt_.outputs['Alpha'], grp.inputs['Alpha'])
        nm = N.new('ShaderNodeNormalMap')
        nm.uv_map = uv0_name
        nm.inputs['Strength'].default_value = p.bump_strength
        nm.location = (200, -450)
        L.new(grp.outputs['Normal Color'], nm.inputs['Color'])
        L.new(nm.outputs['Normal'], bsdf.inputs['Normal'])
        mask = grp.outputs['Mask']

    spec_in = bsdf.inputs.get('Specular IOR Level') or bsdf.inputs.get('Specular')
    if p.use_specular:
        level = min(1.0, p.spec_intensity * 2.0)
        bsdf.inputs['Roughness'].default_value = min(1.0, (2.0 / (p.spec_power + 2.0)) ** 0.5)
        if mask is not None:
            mm = N.new('ShaderNodeMath')
            mm.operation = 'MULTIPLY'
            mm.location = (250, -200)
            mm.inputs[1].default_value = level
            L.new(mask, mm.inputs[0])
            L.new(mm.outputs[0], spec_in)
        else:
            spec_in.default_value = level
    else:
        spec_in.default_value = 0.0
        bsdf.inputs['Roughness'].default_value = 0.9

    # alpha
    if p.alpha_value() != M.ALPHA_OPAQUE and alpha is not None:
        am = N.new('ShaderNodeMath')
        am.operation = 'MULTIPLY'
        am.location = (250, 50)
        am.inputs[1].default_value = p.tint[3]
        L.new(alpha, am.inputs[0])
        a = am.outputs[0]
        if p.alpha_threshold > 0.0:
            # alpha-tested: hard cut at the threshold
            gt = N.new('ShaderNodeMath')
            gt.operation = 'GREATER_THAN'
            gt.location = (400, 50)
            gt.inputs[1].default_value = p.alpha_threshold - 1e-4
            L.new(a, gt.inputs[0])
            a = gt.outputs[0]
        L.new(a, bsdf.inputs['Alpha'])
        _set_blend(mat, blended=p.alpha_threshold <= 0.0)
    elif p.alpha_value() != M.ALPHA_OPAQUE:
        # alpha-card material whose texture is missing: show the cards faintly instead of
        # as solid quads
        bsdf.inputs['Alpha'].default_value = 0.25
        _set_blend(mat, blended=True)
    else:
        _set_blend(mat, blended=False)
    return missing


def _set_blend(mat, blended):
    if hasattr(mat, 'surface_render_method'):
        try:
            mat.surface_render_method = 'BLENDED' if blended else 'DITHERED'
        except Exception:
            pass
    elif hasattr(mat, 'blend_method'):
        try:
            mat.blend_method = 'BLEND' if blended else 'HASHED'
        except Exception:
            pass


# ----------------------------------------------------------------------- UI
class TTWD2_OT_material_rebuild(bpy.types.Operator):
    """Rebuild the preview shader nodes from the Telltale settings"""
    bl_idname = 'material.ttwd2_rebuild'
    bl_label = 'Rebuild Preview Nodes'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        mat = context.material
        if mat is None:
            return {'CANCELLED'}
        build_nodes(mat)
        return {'FINISHED'}


class TTWD2_OT_material_init(bpy.types.Operator):
    """Turn this material into a Telltale TWD S2 material with default settings"""
    bl_idname = 'material.ttwd2_init'
    bl_label = 'Make Telltale Material'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        mat = context.material
        if mat is None:
            return {'CANCELLED'}
        p = mat.ttwd2
        name = ''
        if mat.use_nodes and mat.node_tree:
            for n in mat.node_tree.nodes:
                if n.type == 'TEX_IMAGE' and n.image:
                    name = os.path.splitext(n.image.name)[0]
                    break
        p.load(M.FLAG_BASE, M.DEFAULT_TRAILER, [name or mat.name])
        return {'FINISHED'}


class TTWD2_PT_material(bpy.types.Panel):
    bl_label = 'Telltale TWD S2'
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'material'

    @classmethod
    def poll(cls, context):
        return context.material is not None

    def draw(self, context):
        lay = self.layout
        p = context.material.ttwd2
        if not p.is_telltale:
            lay.label(text='Not a Telltale material (exported with defaults).')
            lay.operator(TTWD2_OT_material_init.bl_idname)
            return
        col = lay.column()
        col.label(text='Textures (game names, no extension)')
        from .blender_variants import draw_variant_row, TTWD2_OT_reset_textures
        for slot in (0, 2, 4):
            draw_variant_row(col, p, slot)
        col.prop(p, 'texture_dir')
        row = col.row(align=True)
        row.prop(context.scene, 'ttwd2_swap_all', toggle=True)
        row.prop(context.scene, 'ttwd2_variants_all', toggle=True)
        row = col.row(align=True)
        row.operator(TTWD2_OT_reset_textures.bl_idname, icon='LOOP_BACK').all_materials = False
        row.operator(TTWD2_OT_reset_textures.bl_idname, text='Reset All Materials').all_materials = True
        mat = context.material
        if 'tt_tds_material' in mat:
            box = lay.box()
            box.label(text='Definitive Series material', icon='INFO')
            if 'tt_tds_prop' in mat:
                box.prop(mat, '["tt_tds_prop"]', text='Material .prop')
                if mat.get('tt_tds_prop', '') != mat.get('tt_tds_prop_orig', ''):
                    box.label(text='Exported as a new material under this name',
                              icon='FILE_NEW')
            if 'tt_tds_spec' in mat:
                box.prop(mat, '["tt_tds_spec"]', text='Specular')
            box.prop(p, 'ink_inverted')
            box.label(text='Shader values come from the game material; the settings')
            box.label(text='below only change the preview.')
        ink = context.scene.ttwd2_ink
        box = lay.box()
        box.label(text='Ink Preview (all materials)', icon='BRUSH_DATA')
        box.prop(ink, 'show')
        sub = box.column(align=True)
        sub.enabled = ink.show
        sub.prop(ink, 'strength')
        sub.prop(ink, 'boldness')
        box = lay.box()
        box.prop(p, 'tint')
        row = box.row()
        row.prop(p, 'bump_strength')
        row.enabled = bool(p.tex2)
        box.prop(p, 'use_specular')
        sub = box.column(align=True)
        sub.enabled = p.use_specular
        sub.prop(p, 'spec_intensity')
        sub.prop(p, 'spec_power')
        sub.prop(p, 'spec_extra')
        box = lay.box()
        box.prop(p, 'alpha_mode')
        if p.alpha_mode == 'OTHER':
            box.prop(p, 'alpha_mode_value')
        box.prop(p, 'alpha_threshold')
        adv = lay.box()
        adv.label(text='Advanced')
        adv.prop(p, 'param2')
        adv.prop(p, 'extra_flags')
        for i in range(NUM_SLOTS):
            if i not in (0, 2, 4):
                adv.prop(p, 'tex%d' % i)
        lay.prop(p, 'cull_backfaces')
        row = lay.row()
        row.prop(p, 'auto_update')
        row.operator(TTWD2_OT_material_rebuild.bl_idname, icon='NODETREE')


classes = (TTWD2_InkSettings, TTWD2_MaterialProps, TTWD2_OT_material_rebuild, TTWD2_OT_material_init,
           TTWD2_PT_material)


def register():
    from . import blender_variants
    blender_variants.register()
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Material.ttwd2 = bpy.props.PointerProperty(type=TTWD2_MaterialProps)
    bpy.types.Scene.ttwd2_ink = bpy.props.PointerProperty(type=TTWD2_InkSettings)


def unregister():
    from . import blender_variants
    blender_variants.unregister()
    del bpy.types.Scene.ttwd2_ink
    del bpy.types.Material.ttwd2
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
