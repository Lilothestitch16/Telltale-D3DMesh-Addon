"""Texture variants: pick alternate game textures (e.g. sk54_kenny_headBloodyHand for the
head, sk_wdSharedParts_eye_blueHazel200 for the eyes) from the .d3dtx files next to the mesh.

The game swaps these textures at runtime; here they are chosen per material slot. A swap is
written into the exported .d3dmesh (the triangle set then references the new texture).
"""
import json
import os
import re

import bpy

SLOT_KIND = {0: 'diffuse', 2: 'normal', 4: 'detail'}
KEEP = '__keep__'

_dir_cache = {}
_items_cache = {}   # keeps enum item strings alive (Blender requirement for dynamic enums)


def texture_kind(name):
    n = name.lower()
    if n.endswith('_nm'):
        return 'normal'
    if n.endswith('_detail'):
        return 'detail'
    return 'diffuse'


def texture_family(name):
    """'sk54_kenny202_head' -> 'sk54_kenny'; 'sk_wdsharedparts_eye_brown200' -> 'sk_wdsharedparts'."""
    t = name.lower().split('_')
    if len(t) < 2:
        return name.lower()
    m = re.match(r'[a-z]+', t[1])
    return t[0] + '_' + (m.group(0) if m else t[1])


def texture_part(name):
    """The part a texture is for: 'sk54_kenny202_head' -> 'head',
    'sk54_kenny_headBloodyHand' -> 'headbloodyhand', 'sk54_kenny202_hair_alpha' -> 'hairalpha'."""
    t = name.lower().split('_')
    rest = t[2:] if len(t) > 2 else t[-1:]
    if rest and rest[-1] in ('nm', 'detail'):
        rest = rest[:-1]
    return ''.join(rest)


def part_root(part, vocabulary):
    """Shortest known part that `part` starts with: 'headbandage' -> 'head',
    'haircapnohat' -> 'haircap', 'bodykilled' -> 'body'."""
    best = part
    for v in vocabulary:
        if len(v) >= 3 and part.startswith(v) and len(v) < len(best):
            best = v
    return best


def same_part(a, b, vocabulary=()):
    pa, pb = texture_part(a), texture_part(b)
    if not pa or not pb:
        return False
    if vocabulary:
        return part_root(pa, vocabulary) == part_root(pb, vocabulary)
    return pa.startswith(pb) or pb.startswith(pa)


def part_vocabulary(names):
    return {texture_part(n) for n in names if texture_part(n)}


def list_folder_textures(folder):
    folder = bpy.path.abspath(folder) if folder else ''
    if not folder or not os.path.isdir(folder):
        return []
    try:
        mt = os.path.getmtime(folder)
    except OSError:
        return []
    hit = _dir_cache.get(folder)
    if hit and hit[0] == mt:
        return hit[1]
    names = []
    for fn in os.listdir(folder):
        if fn.lower().endswith('.d3dtx'):
            base = fn[:-6]
            # uploaded copies may carry a "<id>-" prefix
            if re.match(r'^[0-9a-f]{8}-', base):
                base = base[9:]
            names.append(base)
    names = sorted(set(names), key=str.lower)
    _dir_cache[folder] = (mt, names)
    return names


def variant_names(mat, slot, show_all=False):
    p = mat.ttwd2
    cur = getattr(p, 'tex%d' % slot)
    kind = SLOT_KIND.get(slot, 'diffuse')
    orig = original_textures(mat)
    ref = cur or (orig[slot] if slot < len(orig) else '') or (p.tex0 if slot else '')
    fam = texture_family(ref) if ref else ''
    out = []
    for n in list_folder_textures(p.texture_dir):
        if texture_kind(n) != kind:
            continue
        if not show_all and fam and texture_family(n) != fam:
            continue
        if n.lower() == cur.lower():
            continue
        out.append(n)
    if ref:
        vocab = part_vocabulary(list_folder_textures(p.texture_dir) + [ref])
        out.sort(key=lambda n: (not same_part(n, ref, vocab), n.lower()))
    return out


def original_textures(mat):
    try:
        return json.loads(mat.ttwd2.orig_textures) if mat.ttwd2.orig_textures else []
    except ValueError:
        return []


def apply_swap(context, mat, slot, new_name):
    """Set texture slot `slot` of `mat` to new_name; optionally in every material that used
    the same texture in that slot."""
    old = getattr(mat.ttwd2, 'tex%d' % slot)
    targets = [mat]
    sc = getattr(context, 'scene', None)
    if sc is not None and getattr(sc, 'ttwd2_swap_all', True) and old:
        for m in bpy.data.materials:
            p = getattr(m, 'ttwd2', None)
            if m is not mat and p is not None and p.is_telltale and \
                    getattr(p, 'tex%d' % slot).lower() == old.lower():
                targets.append(m)
    for m in targets:
        setattr(m.ttwd2, 'tex%d' % slot, new_name)
    return len(targets)


def _make_items(slot):
    def items(self, context):
        mat = self.id_data
        if not isinstance(mat, bpy.types.Material):
            return [(KEEP, '-', '')]
        cur = getattr(self, 'tex%d' % slot) or '(none)'
        show_all = getattr(getattr(context, 'scene', None), 'ttwd2_variants_all', False)
        lst = [(KEEP, 'Swap texture…', 'Current: %s' % cur)]
        names = variant_names(mat, slot, show_all)
        ref = getattr(self, 'tex%d' % slot)
        vocab = part_vocabulary(list_folder_textures(self.texture_dir) + [ref])
        sep = False
        for n in names:
            if ref and not sep and not same_part(n, ref, vocab):
                lst.append(None)          # separator: other parts below
                sep = True
            lst.append((n, n, 'Use %s.d3dtx' % n))
        _items_cache[(mat.name, slot)] = lst
        return lst
    return items


def _make_update(slot):
    def update(self, context):
        val = getattr(self, 'variant%d' % slot)
        if val == KEEP:
            return
        mat = self.id_data
        apply_swap(context, mat, slot, val)
        setattr(self, 'variant%d' % slot, KEEP)
    return update


def variant_annotations():
    ann = {}
    for slot in SLOT_KIND:
        ann['variant%d' % slot] = bpy.props.EnumProperty(
            name='Variant', items=_make_items(slot), update=_make_update(slot),
            description='Pick another texture of the same kind from the texture folder')
    ann['orig_textures'] = bpy.props.StringProperty(name='Original textures', default='')
    return ann


class TTWD2_OT_reset_textures(bpy.types.Operator):
    """Restore the textures this material had when it was imported"""
    bl_idname = 'material.ttwd2_reset_textures'
    bl_label = 'Reset to Original Textures'
    bl_options = {'REGISTER', 'UNDO'}

    all_materials: bpy.props.BoolProperty(
        name='All materials', default=False,
        description='Reset every Telltale material, not just this one')

    @classmethod
    def poll(cls, context):
        return context.material is not None and bool(context.material.ttwd2.orig_textures)

    def execute(self, context):
        mats = [m for m in bpy.data.materials if getattr(m, 'ttwd2', None) and m.ttwd2.is_telltale] \
            if self.all_materials else [context.material]
        n = 0
        for m in mats:
            orig = original_textures(m)
            if not orig:
                continue
            changed = False
            for i, name in enumerate(orig):
                if getattr(m.ttwd2, 'tex%d' % i, None) is not None and getattr(m.ttwd2, 'tex%d' % i) != name:
                    m.ttwd2.auto_update = False
                    setattr(m.ttwd2, 'tex%d' % i, name)
                    changed = True
            m.ttwd2.auto_update = True
            if changed:
                from .blender_material import build_nodes
                build_nodes(m)
                n += 1
        self.report({'INFO'}, 'Reset %d material(s)' % n)
        return {'FINISHED'}


def draw_variant_row(layout, p, slot):
    row = layout.row(align=True)
    row.prop(p, 'tex%d' % slot)
    sub = row.row(align=True)
    sub.ui_units_x = 6
    sub.prop(p, 'variant%d' % slot, text='')


def register():
    bpy.utils.register_class(TTWD2_OT_reset_textures)
    bpy.types.Scene.ttwd2_swap_all = bpy.props.BoolProperty(
        name='Swap in all materials', default=True,
        description='When picking a variant, also change every other material that used the '
                    'same texture (e.g. the face on both the body and the head mesh)')
    bpy.types.Scene.ttwd2_variants_all = bpy.props.BoolProperty(
        name='Show all textures', default=False,
        description='List every texture of the right kind in the folder, not only the same '
                    'character family')


def unregister():
    del bpy.types.Scene.ttwd2_variants_all
    del bpy.types.Scene.ttwd2_swap_all
    bpy.utils.unregister_class(TTWD2_OT_reset_textures)
