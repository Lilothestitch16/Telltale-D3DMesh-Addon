"""Character states ('States' in a character .prop, e.g. sk54_kenny203.prop): each state is a
set of overrides the game applies to the agent while it is in that state, e.g.

    guts -> 'sk54_kenny202_body - Diffuse Texture' = sk54_kenny203_bodyGuts.d3dtx

The key is the runtime name of a material parameter ('<material> - <parameter>'), which a
Definitive Series material lists in its T3MaterialData (parameter -> runtime name), so the
override finds its material and slot exactly; Season Two materials are matched by name.

Previewing a state only changes the image in the material's node (Diffuse / Normal / Ink);
the material's texture slots, and so what is exported, stay as they are. 'Default' puts the
images back."""

import os

import bpy

from . import prop as P
from .hashdb import crc64

PARAMS = {  # material parameter -> image node label in build_nodes
    'Material - Diffuse Texture': 'Diffuse',
    'Material - Normal Map Texture': 'Normal',
    'Material - Detail Texture': 'Ink (detail)',
    'Material - Ink Texture': 'Ink (detail)',
}
PARAM_BY_HASH = {crc64(k): k for k in PARAMS}
STATE_KEY = crc64('States')


# ------------------------------------------------------------------ reading
def states_of(owner):
    """[StateSet] from the .prop stored on an object (its 'States' property), or []."""
    coll = getattr(owner, 'ttwd2_props', None)
    if not coll:
        return []
    from .binio import Reader
    for it in coll:
        if it.kind == 'propsetmap' and it.v_text:
            try:
                return P._read_value(Reader(bytes.fromhex(it.v_text), 0), it.type_name)
            except Exception:
                return []
    return []


def prop_dir(owner):
    import json
    src = owner.get('tt_source_path', '') or ''
    if not src and 'tt_prop_meta' in owner:
        try:
            src = json.loads(owner['tt_prop_meta']).get('source', '')
        except Exception:
            src = ''
    return os.path.dirname(bpy.path.abspath(src)) if src else ''


def owner_of(obj):
    """The object holding the character .prop: the object itself, its armature, or the
    armature its Armature modifier uses."""
    if obj is None:
        return None
    cands = [obj, obj.parent]
    cands += [m.object for m in getattr(obj, 'modifiers', []) if m.type == 'ARMATURE']
    for c in cands:
        if c is not None and states_of(c):
            return c
    return None


def character_meshes(owner, scene):
    """Meshes of the character: parented to / deformed by the owner armature, else all."""
    out = []
    for o in scene.objects:
        if o.type != 'MESH':
            continue
        if o.parent is owner or any(m.type == 'ARMATURE' and m.object is owner
                                    for m in o.modifiers):
            out.append(o)
    return out or [o for o in scene.objects if o.type == 'MESH']


# ------------------------------------------------------------------ matching
def _base(name):
    b = name.rsplit('.', 1)
    return b[0] if len(b) == 2 and b[1].isdigit() else name


def _runtime_table(mat):
    """{runtime name CRC: parameter CRC} of a Definitive Series material."""
    body = mat.get('tt_tds_material')
    if not body:
        return {}
    try:
        md = P.PropertySet.from_body(bytes.fromhex(body)).material_data()
        return {rt: par for par, rt in md.runtime}
    except Exception:
        return {}


def _slot_of(mat, key):
    """The parameter of `mat` an override key names, or None."""
    par = _runtime_table(mat).get(key)
    if par is not None:
        return PARAM_BY_HASH.get(par, '0x%016x' % par)
    names = {_base(mat.name)}
    p = getattr(mat, 'ttwd2', None)
    if p is not None and p.is_telltale and p.tex0:
        names.add(os.path.splitext(p.tex0)[0])
    for n in names:
        for param in PARAMS:
            if crc64('%s - %s' % (n, param[len('Material - '):])) == key:
                return param
    return None


def _texture_name(h, folders, resolver):
    from .tt_meta import folder_names
    for f in folders:
        n = folder_names(f, ('.d3dtx',)).get(h)
        if n:
            return os.path.splitext(n)[0], f
    if resolver is not None:
        n = resolver.texture(h)
        if n and not n.startswith('0x'):
            return os.path.splitext(n)[0], None
    return None, None


# ------------------------------------------------------------------ apply
def apply_state(context, owner, state_name, resolver=None):
    """Shows `state_name` ('' = default) on the character's materials. Returns report
    lines."""
    from .blender_material import get_image
    states = {s.name: s for s in states_of(owner)}
    meshes = character_meshes(owner, context.scene)
    mats = []
    for o in meshes:
        for s in o.material_slots:
            if s.material is not None and s.material not in mats:
                mats.append(s.material)
    # back to default first
    for m in mats:
        if not m.node_tree:
            continue
        for n in m.node_tree.nodes:
            if n.type == 'TEX_IMAGE' and 'tt_state_orig' in n:
                img = bpy.data.images.get(n['tt_state_orig'])
                if img is not None:
                    n.image = img
                del n['tt_state_orig']
        if 'tt_state' in m:
            del m['tt_state']
    owner['tt_current_state'] = state_name
    if not state_name:
        return ['Default look restored']
    st = states.get(state_name)
    if st is None:
        return ['No state "%s"' % state_name]
    pdir = prop_dir(owner)
    lines, done, missing = [], 0, []
    for tname, key, value in st.overrides:
        if tname != 'Handle<T3Texture>':
            lines.append('%s: a %s override is not previewed' % (state_name, tname))
            continue
        hit = False
        for m in mats:
            param = _slot_of(m, key)
            if param is None:
                continue
            hit = True
            label = PARAMS.get(param)
            node = next((n for n in (m.node_tree.nodes if m.node_tree else [])
                         if n.type == 'TEX_IMAGE' and n.label == label), None) if label else None
            if node is None:
                lines.append('%s: %s has no %s preview node' % (m.name, param, label or ''))
                continue
            p = getattr(m, 'ttwd2', None)
            folders = [d for d in (bpy.path.abspath(p.texture_dir) if p and p.texture_dir
                                   else '', pdir) if d]
            tex, folder = _texture_name(value, folders, resolver)
            img = get_image(tex, folder or (folders[0] if folders else '')) if tex else None
            if img is None:
                missing.append(tex + '.d3dtx' if tex else '0x%016x' % value)
                continue
            node['tt_state_orig'] = node.image.name if node.image else ''
            node.image = img
            m['tt_state'] = state_name
            done += 1
        if not hit:
            lines.append('%s: no material of this character has the slot 0x%016x'
                         % (state_name, key))
    lines.insert(0, 'State "%s": %d texture(s) swapped' % (state_name, done))
    if missing:
        lines.append('Textures not found next to the materials: %s' % ', '.join(missing))
    return lines


# ------------------------------------------------------------------ UI
class TTWD2_OT_apply_state(bpy.types.Operator):
    """Preview a character state from its .prop (e.g. Kenny's 'guts'): swaps the textures the
    state overrides in the material preview. Export is not affected"""
    bl_idname = 'ttwd2.apply_state'
    bl_label = 'Show State'
    bl_options = {'REGISTER', 'UNDO'}

    state: bpy.props.StringProperty(name='State', default='')

    @classmethod
    def poll(cls, context):
        return owner_of(context.object) is not None

    def execute(self, context):
        owner = owner_of(context.object)
        from . import _resolver
        for ln in apply_state(context, owner, self.state, _resolver(context, prop_dir(owner))):
            self.report({'INFO'} if 'swapped' in ln or 'restored' in ln else {'WARNING'}, ln)
        return {'FINISHED'}


class TTWD2_PT_states(bpy.types.Panel):
    bl_label = 'Telltale States'
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'object'

    @classmethod
    def poll(cls, context):
        return owner_of(context.object) is not None

    def draw(self, context):
        owner = owner_of(context.object)
        cur = owner.get('tt_current_state', '')
        col = self.layout.column(align=True)
        col.label(text='%s: states from %s' % (owner.name, owner.get('tt_prop_name', '.prop')))
        row = col.row(align=True)
        op = row.operator(TTWD2_OT_apply_state.bl_idname, text='Default',
                          depress=not cur)
        op.state = ''
        for st in states_of(owner):
            row = col.row(align=True)
            op = row.operator(TTWD2_OT_apply_state.bl_idname, text=st.name,
                              depress=(cur == st.name))
            op.state = st.name
            what = ', '.join(sorted({PARAM_BY_HASH.get(k, t)[len('Material - '):]
                                     if k in PARAM_BY_HASH else t
                                     for t, k, _v in st.overrides}))
            row.label(text=what or '-')
        self.layout.label(text='Preview only: exported files keep the default textures.',
                          icon='INFO')


classes = (TTWD2_OT_apply_state, TTWD2_PT_states)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
