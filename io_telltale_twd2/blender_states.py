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


def _states_item(owner, create=False):
    for it in owner.ttwd2_props:
        if it.kind == 'propsetmap':
            return it
    if not create:
        return None
    it = owner.ttwd2_props.add()
    it.key = '%016x' % STATE_KEY
    it.label = 'States'
    it.type_name = 'Map<String,PropertySet,less<String>>'
    it.kind = 'propsetmap'
    return it


def state_set_bytes(overrides):
    """A state's nested PropertySet (version 2, no parents): overrides grouped by type."""
    import struct
    groups = {}
    for tname, key, value in overrides:
        groups.setdefault(tname, []).append((key, value))
    from .binio import Writer
    body = Writer()
    body.u32(0)                                     # parents
    body.u32(len(groups))
    for tname, items in groups.items():
        body.u64(crc64(tname))
        body.u32(len(items))
        for key, value in items:
            body.u64(key)
            P._write_value(body, tname, value)
    b = body.bytes()
    return struct.pack('<II', 2, 0) + struct.pack('<I', len(b) + 4) + b


def write_states(owner, states):
    """Stores [StateSet] back on the owner's 'States' property (created if needed; removed
    when no state is left)."""
    from .binio import Writer
    it = _states_item(owner, create=bool(states))
    if it is None:
        return
    if not states:
        coll = owner.ttwd2_props
        coll.remove(list(coll).index(it))
        return
    w = Writer()
    P._write_value(w, it.type_name, states)
    it.v_text = w.bytes().hex()
    it.v_text2 = '%d state(s): %s' % (len(states), ', '.join(s.name for s in states))


def set_override(owner, state_name, key, tname, value):
    """Adds / replaces one override of a state (the state is created if needed)."""
    states = states_of(owner)
    st = next((s for s in states if s.name == state_name), None)
    ov = [] if st is None else [o for o in st.overrides if o[1] != key]
    ov.append((tname, key, value))
    new = P.StateSet(state_name, state_set_bytes(ov))
    if st is None:
        states.append(new)
    else:
        states[states.index(st)] = new
    write_states(owner, states)


def remove_override(owner, state_name, key=None):
    """Removes one override (key) or, with key None, the whole state."""
    states = states_of(owner)
    out = []
    for s in states:
        if s.name != state_name:
            out.append(s)
        elif key is not None:
            ov = [o for o in s.overrides if o[1] != key]
            if ov:
                out.append(P.StateSet(s.name, state_set_bytes(ov)))
    write_states(owner, out)


def merge_states(owner, incoming, only=None, mode='MERGE', overwrite=False, retarget=None):
    """Merges [StateSet] into the owner's States. only: state names to take (None = all);
    mode 'MERGE' combines overrides into a same-named state, 'REPLACE' swaps the whole state;
    overwrite: in MERGE, replace overrides with the same key; retarget: {old key: new key}.
    Returns (states added, states replaced, overrides added, overrides replaced, kept)."""
    states = states_of(owner)
    by_name = {s.name: s for s in states}
    na = nr = oa = orr = kept = 0
    for inc in incoming:
        if only and inc.name not in only:
            continue
        ov = [(t, (retarget or {}).get(k, k), v) for t, k, v in inc.overrides]
        cur = by_name.get(inc.name)
        if cur is None:
            new = P.StateSet(inc.name, state_set_bytes(ov))
            states.append(new)
            by_name[inc.name] = new
            na += 1
            oa += len(ov)
            continue
        if mode == 'REPLACE':
            new = P.StateSet(inc.name, state_set_bytes(ov))
            nr += 1
        else:
            merged = list(cur.overrides)
            keys = {k: i for i, (_t, k, _v) in enumerate(merged)}
            for t, k, v in ov:
                if k in keys:
                    if overwrite:
                        merged[keys[k]] = (t, k, v)
                        orr += 1
                    else:
                        kept += 1
                else:
                    keys[k] = len(merged)
                    merged.append((t, k, v))
                    oa += 1
            new = P.StateSet(inc.name, state_set_bytes(merged))
        states[states.index(cur)] = new
        by_name[inc.name] = new
    write_states(owner, states)
    return na, nr, oa, orr, kept


def retarget_map(old_mat, new_mat, mats=()):
    """{old key: new key} for every texture slot, material old_mat -> new_mat."""
    old_m = next((m for m in mats if _base(m.name) == old_mat), None)
    new_m = next((m for m in mats if _base(m.name) == new_mat), None)
    return {slot_key(old_mat, p, old_m): slot_key(new_mat, p, new_m) for p in PARAMS}


SIBLINGS = {'Material - Normal Map Texture': '_nm', 'Material - Detail Texture': '_detail',
            'Material - Specular Map Texture': '_spec'}


def slot_key(mat_name, param, mat=None):
    """Override key of a material slot: the material's own runtime name for the parameter
    (Definitive Series), else crc64('<material> - <parameter without Material - >')."""
    if mat is not None:
        for rt, par in _runtime_table(mat).items():
            if par == crc64(param):
                return rt
    return crc64('%s - %s' % (mat_name, param[len('Material - '):]))


_NAME_CACHE = {}
SLOT_WORDS = [p[len('Material - '):] for p in PARAMS]


def key_names(owner, mats, resolver=None):
    """{override key: '<material> - <slot>'} from the scene's materials and, through the
    HashDB, from texture names of this character (materials are usually named like their
    diffuse texture, e.g. sk54_luke_bodyMacheteHarness)."""
    stem = os.path.splitext(owner.get('tt_prop_name', '') or owner.name)[0].lower()
    cache_key = (stem, tuple(sorted(_base(m.name) for m in mats)), resolver is not None)
    if cache_key in _NAME_CACHE:
        return _NAME_CACHE[cache_key]
    out = {}
    bases = {_base(m.name) for m in mats}
    if resolver is not None and stem:
        for n in getattr(resolver, 'textures', {}).values():
            b = os.path.splitext(n)[0]
            if b.lower().startswith(stem):
                bases.add(b)
    for b in bases:
        for w in SLOT_WORDS:
            out.setdefault(crc64('%s - %s' % (b, w)), '%s - %s' % (b, w))
    for m in mats:                                  # exact names from Definitive materials
        for rt, par in _runtime_table(m).items():
            if par in PARAM_BY_HASH:
                out[rt] = '%s - %s' % (_base(m.name), PARAM_BY_HASH[par][len('Material - '):])
    _NAME_CACHE[cache_key] = out
    return out


def base_overrides(owner):
    """The .prop's own (top-level) texture overrides: [(key, texture hash)] whose keys are
    '<material> - <slot>' names, e.g. Luke's 'sk54_luke_body - Diffuse Texture' =
    sk54_luke_bodyTired.d3dtx - the character's look before any state."""
    out = []
    for it in getattr(owner, 'ttwd2_props', []):
        if it.type_name == 'Handle<T3Texture>' and not it.label.startswith('Material - '):
            try:
                k = int(it.key, 16)
            except ValueError:
                continue
            if k in PARAM_BY_HASH:
                continue
            from . import blender_prop as BPr
            try:
                v = BPr.hash_of(it.v_text, 'Handle<T3Texture>') if it.v_text else 0
            except Exception:
                continue
            if v:
                out.append((k, v))
    return out


def remember_texture(owner, name):
    """Keeps a texture name the user picked, so the panel can name its hash later."""
    import json
    try:
        d = json.loads(owner.get('tt_tex_names', '{}'))
    except Exception:
        d = {}
    d['%016x' % crc64(name)] = name
    owner['tt_tex_names'] = json.dumps(d)


def set_base_override(owner, key, tex_hash, key_name=None, overwrite=True):
    """Adds / replaces a texture override of the .prop itself (outside States): the
    character's look before any state. Returns 'added' / 'replaced' / 'kept'."""
    import json
    from . import blender_prop as BPr
    if key_name:
        BPr.learn_key_name(key_name)
    ps = BPr.build_propertyset(owner, [])
    r = BPr.set_texture(ps, key, tex_hash, overwrite)
    meta = json.loads(owner['tt_prop_meta'])
    BPr.store_propertyset(owner, ps, BPr.build_name_map(prop_dir(owner) or None),
                          meta.get('source', ''))
    return r


def remove_base_override(owner, key):
    coll = owner.ttwd2_props
    for i, it in enumerate(coll):
        if it.type_name == 'Handle<T3Texture>' and it.key == '%016x' % key:
            coll.remove(i)
            return True
    return False


def character_bases(owner, mats, resolver=None, unloaded=True):
    """Material names of the character: the scene's, and (unloaded) the HashDB's materials
    of the same character that have slot keys (e.g. sk54_luke_bodyMacheteHarness)."""
    out = {}
    for m in mats:
        out.setdefault(_base(m.name).lower(), (_base(m.name), m))
    if unloaded:
        for name in key_names(owner, mats, resolver).values():
            b = name.split(' - ')[0]
            out.setdefault(b.lower(), (b, None))
    return sorted(out.values(), key=lambda x: x[0].lower())


def _diffuse_stem(m):
    """The file stem of the material's own diffuse texture (its image node), if any."""
    if m is None or not m.node_tree:
        return None
    for n in m.node_tree.nodes:
        if n.type == 'TEX_IMAGE' and n.label == 'Diffuse' and n.image is not None \
                and not n.get('tt_state_temp'):
            nm = n.get('tt_state_orig') or n.image.name
            return os.path.splitext(os.path.basename(nm))[0]
    return None


def find_state_textures(owner, mats, suffix, folders=(), resolver=None, use_hashdb=True,
                        unloaded=True, only=(), siblings=True):
    """For every material of the character, the texture '<material><suffix>.d3dtx' (or
    '<its diffuse texture><suffix>') found in the folders or, with use_hashdb, among the
    HashDB's names. Returns [(material, mat or None, param, texture name, where)]."""
    from .tt_meta import folder_names
    found = {}
    for d in folders:
        if d and os.path.isdir(d):
            for n in folder_names(d, ('.d3dtx',)).values():
                found.setdefault(n.lower(), (n, 'folder'))
    if use_hashdb and resolver is not None:
        for n in getattr(resolver, 'textures', {}).values():
            n = n if n.lower().endswith('.d3dtx') else n + '.d3dtx'
            found.setdefault(n.lower(), (n, 'HashDB'))
    only = {o.strip().lower() for o in only if o.strip()}
    out = []
    suffix = suffix.strip()
    if not suffix:
        return out
    for base, m in character_bases(owner, mats, resolver, unloaded):
        if only and base.lower() not in only:
            continue
        stems = [base]
        ds = _diffuse_stem(m)
        if ds and ds.lower() != base.lower():
            stems.append(ds)
        for st in stems:
            hit = found.get((st + suffix + '.d3dtx').lower())
            if hit is None:
                continue
            out.append((base, m, 'Material - Diffuse Texture', hit[0], hit[1]))
            if siblings:
                stem = hit[0][:-6]
                for par, suf in SIBLINGS.items():
                    sib = found.get((stem + suf + '.d3dtx').lower())
                    if sib is not None:
                        out.append((base, m, par, sib[0], sib[1]))
            break
    return out


def slot_name(key, scene_mats):
    """'<material> - <parameter>' for a key, from the scene's materials, or None."""
    for m in scene_mats:
        par = _slot_of(m, key)
        if par is not None:
            return '%s - %s' % (_base(m.name), par.replace('Material - ', ''))
    return None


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


def _temp_diffuse(m):
    """A temporary 'Diffuse' image node on the shader's Base Color, for a material built
    without its textures; the old Base Color link is remembered and put back."""
    nt = m.node_tree
    bsdf = next((n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED'), None)
    if bsdf is None:
        return None
    sock = bsdf.inputs['Base Color']
    old = sock.links[0] if sock.links else None
    node = nt.nodes.new('ShaderNodeTexImage')
    node.label = 'Diffuse'
    node['tt_state_temp'] = True
    node['tt_state_orig'] = ''
    if old is not None:
        node['tt_old_from'] = [old.from_node.name, old.from_socket.identifier]
    node.location = (bsdf.location.x - 400, bsdf.location.y + 300)
    uv = next((n for n in nt.nodes if n.type == 'UVMAP' and n.label == 'UV1'), None)
    if uv is not None:
        nt.links.new(uv.outputs[0], node.inputs['Vector'])
    nt.links.new(node.outputs['Color'], sock)
    return node


def _remove_temp(m):
    nt = m.node_tree
    for n in [n for n in nt.nodes if n.get('tt_state_temp')]:
        old = n.get('tt_old_from')
        nt.nodes.remove(n)
        bsdf = next((x for x in nt.nodes if x.type == 'BSDF_PRINCIPLED'), None)
        if old and bsdf is not None and old[0] in nt.nodes:
            src = nt.nodes[old[0]]
            out = next((o for o in src.outputs if o.identifier == old[1]), None)
            if out is not None:
                nt.links.new(out, bsdf.inputs['Base Color'])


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
        _remove_temp(m)
        for n in m.node_tree.nodes:
            if n.type == 'TEX_IMAGE' and 'tt_state_orig' in n:
                img = bpy.data.images.get(n['tt_state_orig'])
                if img is not None:
                    n.image = img
                del n['tt_state_orig']
        if 'tt_state' in m:
            del m['tt_state']
    owner['tt_current_state'] = state_name
    use_base = owner.get('tt_states_base', True)
    base = [('Handle<T3Texture>', k, v) for k, v in base_overrides(owner)] if use_base else []
    if not state_name and not base:
        return ['Default look restored']
    st = states.get(state_name) if state_name else None
    if state_name and st is None:
        return ['No state "%s"' % state_name]
    if resolver is None:
        try:
            from . import _resolver
            resolver = _resolver(context, prop_dir(owner))
        except Exception:
            resolver = None
    names = key_names(owner, mats, resolver)
    pdir = prop_dir(owner)
    lines, done, missing = [], 0, []
    # the .prop's own overrides first, then the state's (a state wins on the same slot)
    todo = {}
    for tname, key, value in base + (list(st.overrides) if st else []):
        todo[key] = (tname, key, value)
    label_of = state_name or 'Default'
    for tname, key, value in todo.values():
        if tname != 'Handle<T3Texture>':
            lines.append('%s: a %s override is not previewed' % (label_of, tname))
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
            if node is None and label == 'Diffuse' and m.node_tree:
                node = _temp_diffuse(m)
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
            if 'tt_state_orig' not in node:
                node['tt_state_orig'] = node.image.name if node.image else ''
            node.image = img
            m['tt_state'] = label_of
            done += 1
        if not hit:
            if key in names:
                lines.append('%s: %s - material %s is not in the scene (import its mesh to '
                             'see it)' % (label_of, names[key], names[key].split(' - ')[0]))
            else:
                here = sorted({_base(m.name) for m in mats})[:6]
                lines.append('%s: no material has the slot 0x%016x (a slot key is the runtime '
                             'name "<material> - <slot>"; set it with Edit State). Materials '
                             'here: %s' % (label_of, key, ', '.join(here)))
    lines.insert(0, '%s: %d texture(s) swapped%s' % (
        'State "%s"' % state_name if state_name else 'Default look', done,
        ' (with the .prop\'s own overrides)' if base else ''))
    if missing:
        lines.append('Textures not found next to the materials: %s' % ', '.join(missing))
    return lines


# ------------------------------------------------------------------ UI
def _tex_label(v, owner):
    if not isinstance(v, int):
        return str(v)
    from .tt_meta import folder_names
    n = folder_names(prop_dir(owner), ('.d3dtx',)).get(v)
    if n:
        return n
    try:
        import json
        n = json.loads(owner.get('tt_tex_names', '{}')).get('%016x' % v)
        if n:
            return n
    except Exception:
        pass
    from . import blender_prop as BPr
    try:
        n = BPr.name_of(v, BPr.build_name_map(prop_dir(owner) or None))
    except Exception:
        n = None
    if not n or n.startswith('0x') or n == '%016x' % v:
        try:
            from . import _resolver
            r = _resolver(bpy.context, prop_dir(owner)).texture(v)
            if r and not r.startswith('0x'):
                return r
        except Exception:
            pass
    return n or '%016x' % v


class TTWD2_OT_toggle_base(bpy.types.Operator):
    """Apply the .prop's own texture overrides (the character's look before any state, e.g.
    Luke's 'Tired' textures) under every state and Default"""
    bl_idname = 'ttwd2.toggle_state_base'
    bl_label = 'Use the .prop\'s own overrides'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        owner = owner_of(context.object) or context.object
        owner['tt_states_base'] = not owner.get('tt_states_base', True)
        from . import _resolver
        apply_state(context, owner, owner.get('tt_current_state', ''),
                    _resolver(context, prop_dir(owner)))
        return {'FINISHED'}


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


def _mat_items(self, context):
    seen, out = set(), []
    for m in bpy.data.materials:
        p = getattr(m, 'ttwd2', None)
        if 'tt_tds_material' in m or (p is not None and p.is_telltale):
            b = _base(m.name)
            if b not in seen:
                seen.add(b)
                out.append((b, b, 'Definitive Series material' if 'tt_tds_material' in m
                            else 'Season Two material'))
    return out + [('__TYPED__', 'Type a material name…', '')]


class TTWD2_OT_edit_state(bpy.types.Operator):
    """Add a state, or set / remove one of its overrides: pick the material and the slot, and
    the key is computed ('<material> - <parameter>', from the material itself for the
    Definitive Series)"""
    bl_idname = 'ttwd2.edit_state'
    bl_label = 'Edit State'
    bl_options = {'REGISTER', 'UNDO'}

    action: bpy.props.EnumProperty(
        name='Action', items=[('SET', 'Set texture', 'Add or replace a texture override'),
                              ('REMOVE_KEY', 'Remove override', 'Remove one override'),
                              ('REMOVE_STATE', 'Remove state', 'Remove the whole state')],
        default='SET')
    where: bpy.props.EnumProperty(
        name='Where', items=[('STATE', 'A state', 'Override used while the agent is in the state'),
                             ('BASE', 'The .prop itself', 'Override outside States: the look '
                              'before any state (like Luke\'s Tired textures)')],
        default='STATE')
    state: bpy.props.StringProperty(name='State', default='guts')
    material: bpy.props.EnumProperty(name='Material', items=_mat_items)
    typed_material: bpy.props.StringProperty(name='Material name',
                                             description='e.g. sk54_luke_body')
    param: bpy.props.EnumProperty(name='Slot', items=[(k, v, '') for k, v in PARAMS.items()
                                                      if k != 'Material - Ink Texture'] +
                                  [('Material - Ink Texture', 'Ink', '')])
    texture: bpy.props.StringProperty(name='Texture', subtype='FILE_PATH',
                                      description='.d3dtx file or texture name')
    key: bpy.props.StringProperty(name='Override key', description='16-digit hash to remove')
    siblings: bpy.props.BoolProperty(
        name='Whole texture set', default=True,
        description="With the Diffuse slot: also set Normal Map / Detail / Specular Map to the "
                    "texture's _nm / _detail / _spec files when they are next to it or the .prop")

    @classmethod
    def poll(cls, context):
        o = context.object
        return o is not None and hasattr(o, 'ttwd2_props') and 'tt_prop_meta' in o \
            or owner_of(context.object) is not None

    def _owner(self, context):
        o = owner_of(context.object)
        return o if o is not None else context.object

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=420)

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'action', expand=True)
        if self.action != 'REMOVE_STATE':
            lay.prop(self, 'where', expand=True)
        if self.where == 'STATE' or self.action == 'REMOVE_STATE':
            lay.prop(self, 'state')
        if self.action == 'SET':
            lay.prop(self, 'material')
            if self.material == '__TYPED__':
                lay.prop(self, 'typed_material')
            lay.prop(self, 'param')
            lay.prop(self, 'texture')
            if self.param == 'Material - Diffuse Texture':
                lay.prop(self, 'siblings')
            mname = self.typed_material if self.material == '__TYPED__' else self.material
            if mname:
                m = next((x for x in bpy.data.materials if _base(x.name) == mname), None)
                lay.label(text='Key: %s - %s = %016x' % (
                    mname, self.param.replace('Material - ', ''),
                    slot_key(mname, self.param, m)))
        elif self.action == 'REMOVE_KEY':
            lay.prop(self, 'key')

    def execute(self, context):
        owner = self._owner(context)
        if 'tt_prop_meta' not in owner:
            self.report({'ERROR'}, 'Select the object holding the .prop')
            return {'CANCELLED'}
        base = self.where == 'BASE' and self.action != 'REMOVE_STATE'
        name = self.state.strip()
        if not name and not base:
            self.report({'ERROR'}, 'Type a state name')
            return {'CANCELLED'}
        if self.action == 'REMOVE_STATE':
            remove_override(owner, name)
            self.report({'INFO'}, 'State "%s" removed' % name)
            return {'FINISHED'}
        if self.action == 'REMOVE_KEY':
            try:
                k = int(self.key.strip(), 16)
            except ValueError:
                self.report({'ERROR'}, 'Type the 16-digit key to remove')
                return {'CANCELLED'}
            if base:
                ok = remove_base_override(owner, k)
                self.report({'INFO'} if ok else {'WARNING'},
                            ('Override %016x removed from the .prop' if ok else
                             'The .prop has no texture override %016x') % k)
                return {'FINISHED'}
            remove_override(owner, name, k)
            self.report({'INFO'}, 'Override %016x removed from "%s"' % (k, name))
            return {'FINISHED'}
        mname = (self.typed_material if self.material == '__TYPED__' else self.material).strip()
        if mname.lower().endswith('.prop'):
            mname = mname[:-5]
        if not mname:
            self.report({'ERROR'}, 'Choose or type the material')
            return {'CANCELLED'}
        m = next((x for x in bpy.data.materials if _base(x.name) == mname), None)
        key = slot_key(mname, self.param, m)
        t = self.texture.strip()
        if not t:
            self.report({'ERROR'}, 'Choose the texture')
            return {'CANCELLED'}
        tname = os.path.basename(bpy.path.abspath(t)) if os.path.sep in t or '/' in t else t
        if not tname.lower().endswith('.d3dtx'):
            tname += '.d3dtx'
        def put(k, par, tn):
            remember_texture(owner, tn)
            if base:
                set_base_override(owner, k, crc64(tn),
                                  '%s - %s' % (mname, par.replace('Material - ', '')))
            else:
                set_override(owner, name, k, 'Handle<T3Texture>', crc64(tn))
        put(key, self.param, tname)
        done = ['%s = %s' % (self.param.replace('Material - ', ''), tname)]
        if self.siblings and self.param == 'Material - Diffuse Texture':
            stem = tname[:-6]
            dirs = [d for d in (os.path.dirname(bpy.path.abspath(t)) if os.path.sep in t or
                                '/' in t else '', prop_dir(owner)) if d]
            for par, suf in SIBLINGS.items():
                sib = stem + suf + '.d3dtx'
                if any(os.path.isfile(os.path.join(d, sib)) for d in dirs):
                    put(slot_key(mname, par, m), par, sib)
                    done.append('%s = %s' % (par.replace('Material - ', ''), sib))
        self.report({'INFO'}, '%s, %s: %s' % ('The .prop itself' if base else 'State "%s"' % name,
                                              mname, '; '.join(done)))
        return {'FINISHED'}


class TTWD2_OT_add_texture_state(bpy.types.Operator):
    """Add a state made of Handle<T3Texture> overrides for the whole character at once: for
    every material, the texture named '<material><suffix>' (e.g. Guts: sk54_luke_body ->
    sk54_luke_bodyGuts.d3dtx, sk54_luke_head -> sk54_luke_headGuts.d3dtx) found next to the
    .prop, in a folder or in the HashDB"""
    bl_idname = 'ttwd2.add_texture_state'
    bl_label = 'Add Texture State'
    bl_options = {'REGISTER', 'UNDO'}

    where: bpy.props.EnumProperty(
        name='Where', items=[('STATE', 'A state', ''),
                             ('BASE', 'The .prop itself', 'The look before any state')],
        default='STATE')
    state: bpy.props.StringProperty(name='State', default='guts')
    suffix: bpy.props.StringProperty(
        name='Texture suffix', default='Guts',
        description="Added to each material's name: Guts, Bloody, Tired, CarverBlood ...")
    folder: bpy.props.StringProperty(
        name='Also look in', subtype='DIR_PATH',
        description='A folder of .d3dtx files (the .prop\'s folder and the materials\' texture '
                    'folders are always searched)')
    use_hashdb: bpy.props.BoolProperty(
        name='Names from the HashDB', default=True,
        description='Also take textures that are not on disk but whose names the HashDB '
                    'knows (they must be in the game\'s archives)')
    unloaded: bpy.props.BoolProperty(
        name='Materials not in the scene', default=True,
        description='Also materials of this character known to the HashDB, e.g. '
                    'sk54_luke_bodyMacheteHarness')
    only: bpy.props.StringProperty(
        name='Only materials', description='Comma-separated material names; empty: all')
    siblings: bpy.props.BoolProperty(name='Whole texture set', default=True,
                                     description='Also the _nm / _detail / _spec textures')
    overwrite: bpy.props.BoolProperty(name='Replace existing overrides', default=True)

    @classmethod
    def poll(cls, context):
        return TTWD2_OT_edit_state.poll(context)

    def _owner(self, context):
        o = owner_of(context.object)
        return o if o is not None else context.object

    def _matches(self, context):
        owner = self._owner(context)
        mats = []
        for o in character_meshes(owner, context.scene):
            for sl in o.material_slots:
                if sl.material is not None and sl.material not in mats:
                    mats.append(sl.material)
        folders = [prop_dir(owner), bpy.path.abspath(self.folder) if self.folder else '']
        for m in mats:
            p = getattr(m, 'ttwd2', None)
            if p is not None and p.texture_dir:
                folders.append(bpy.path.abspath(p.texture_dir))
        try:
            from . import _resolver
            res = _resolver(context, prop_dir(owner))
        except Exception:
            res = None
        return owner, find_state_textures(owner, mats, self.suffix, folders, res,
                                          self.use_hashdb, self.unloaded,
                                          self.only.split(','), self.siblings)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=520)

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'where', expand=True)
        if self.where == 'STATE':
            lay.prop(self, 'state')
        lay.prop(self, 'suffix')
        lay.prop(self, 'folder')
        lay.prop(self, 'only')
        row = lay.row()
        row.prop(self, 'use_hashdb')
        row.prop(self, 'unloaded')
        row = lay.row()
        row.prop(self, 'siblings')
        row.prop(self, 'overwrite')
        _o, hits = self._matches(context)
        box = lay.box()
        if not hits:
            box.label(text='No texture "<material>%s.d3dtx" found' % self.suffix.strip(),
                      icon='ERROR')
        for base, m, par, tn, where in hits[:14]:
            box.label(text='%s - %s = %s%s' % (base, par.replace('Material - ', ''), tn,
                                               '' if where == 'folder' else '  (HashDB)'),
                      icon='CHECKMARK' if m is not None else 'QUESTION')
        if len(hits) > 14:
            box.label(text='... and %d more' % (len(hits) - 14))

    def execute(self, context):
        owner, hits = self._matches(context)
        if 'tt_prop_meta' not in owner:
            self.report({'ERROR'}, 'Select the object holding the .prop')
            return {'CANCELLED'}
        name = self.state.strip()
        if self.where == 'STATE' and not name:
            self.report({'ERROR'}, 'Type a state name')
            return {'CANCELLED'}
        if not hits:
            self.report({'ERROR'}, 'No texture "<material>%s.d3dtx" found for this character'
                        % self.suffix.strip())
            return {'CANCELLED'}
        have = set()
        if self.where == 'STATE':
            st = next((x for x in states_of(owner) if x.name == name), None)
            have = {k for _t, k, _v in st.overrides} if st else set()
        else:
            have = {k for k, _v in base_overrides(owner)}
        n = kept = 0
        for base, m, par, tn, _w in hits:
            k = slot_key(base, par, m)
            if k in have and not self.overwrite:
                kept += 1
                continue
            remember_texture(owner, tn)
            if self.where == 'STATE':
                set_override(owner, name, k, 'Handle<T3Texture>', crc64(tn))
            else:
                set_base_override(owner, k, crc64(tn),
                                  '%s - %s' % (base, par.replace('Material - ', '')))
            n += 1
        self.report({'INFO'}, '%s: %d texture override(s) set%s' % (
            'State "%s"' % name if self.where == 'STATE' else 'The .prop itself', n,
            ', %d kept' % kept if kept else ''))
        return {'FINISHED'}


def _holder_items(self, context):
    out = [('', '(choose an object)', '')]
    for o in context.scene.objects:
        if 'tt_prop_meta' in o and states_of(o):
            out.append((o.name, o.name, ', '.join(s.name for s in states_of(o))))
    return out


class TTWD2_OT_merge_states(bpy.types.Operator):
    """Add the states of another .prop (a file or an object holding one) to this one: all of
    them or the ones named, merged into same-named states or replacing them, optionally moved
    to another material (e.g. Kenny's 'guts' on sk54_kenny202_body -> sk54_luke_body)"""
    bl_idname = 'ttwd2.merge_states'
    bl_label = 'Merge States'
    bl_options = {'REGISTER', 'UNDO'}

    source: bpy.props.EnumProperty(
        name='From', items=[('FILE', '.prop file', ''), ('OBJECT', 'Object in the scene', '')],
        default='FILE')
    filepath: bpy.props.StringProperty(name='.prop file', subtype='FILE_PATH')
    holder: bpy.props.EnumProperty(name='Object', items=_holder_items)
    names: bpy.props.StringProperty(
        name='States', description='Comma-separated state names to take; empty: all')
    mode: bpy.props.EnumProperty(
        name='Same-named states',
        items=[('MERGE', 'Merge overrides', 'Add the incoming overrides to the state'),
               ('REPLACE', 'Replace state', 'The incoming state replaces it')],
        default='MERGE')
    overwrite: bpy.props.BoolProperty(
        name='Replace existing overrides', default=False,
        description='Merge: an incoming override replaces one with the same slot')
    retarget: bpy.props.BoolProperty(
        name='Move to another material', default=False,
        description="Re-key overrides of one material onto another (its slot keys are "
                    "'<material> - <slot>')")
    from_material: bpy.props.StringProperty(name='From material',
                                            default='sk54_kenny202_body')
    to_material: bpy.props.StringProperty(name='To material', default='sk54_luke_body')

    @classmethod
    def poll(cls, context):
        o = context.object
        return owner_of(o) is not None or (o is not None and 'tt_prop_meta' in o)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=440)

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'source', expand=True)
        lay.prop(self, 'filepath' if self.source == 'FILE' else 'holder')
        lay.prop(self, 'names')
        lay.prop(self, 'mode')
        if self.mode == 'MERGE':
            lay.prop(self, 'overwrite')
        lay.prop(self, 'retarget')
        if self.retarget:
            lay.prop(self, 'from_material')
            lay.prop(self, 'to_material')

    def execute(self, context):
        owner = owner_of(context.object) or context.object
        try:
            if self.source == 'FILE':
                ps = P.PropertySet.from_file(bpy.path.abspath(self.filepath))
                incoming = [s for q in ps.all_props() if q.type_name.startswith('Map<String,'
                                                                                'PropertySet')
                            for s in q.value]
            else:
                src = context.scene.objects.get(self.holder)
                if src is None:
                    raise ValueError('Choose the object holding the states')
                incoming = states_of(src)
        except Exception as ex:
            self.report({'ERROR'}, str(ex))
            return {'CANCELLED'}
        if not incoming:
            self.report({'ERROR'}, 'The source has no states')
            return {'CANCELLED'}
        only = {n.strip() for n in self.names.split(',') if n.strip()} or None
        if only:
            missing = only - {s.name for s in incoming}
            if missing:
                self.report({'WARNING'}, 'Not in the source: %s' % ', '.join(sorted(missing)))
        rt = None
        if self.retarget:
            fm = self.from_material.strip().removesuffix('.prop')
            tm = self.to_material.strip().removesuffix('.prop')
            rt = retarget_map(fm, tm, list(bpy.data.materials))
            hits = sum(1 for s in incoming for _t, k, _v in s.overrides if k in rt)
            if not hits:
                self.report({'WARNING'}, 'No incoming override is a slot of %s: nothing moved'
                            % fm)
        na, nr, oa, orr, kept = merge_states(owner, incoming, only, self.mode,
                                             self.overwrite, rt)
        self.report({'INFO'}, 'States: %d added, %d replaced; overrides: %d added, '
                              '%d replaced, %d kept' % (na, nr, oa, orr, kept))
        return {'FINISHED'}


class TTWD2_PT_states(bpy.types.Panel):
    bl_label = 'Telltale States'
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'object'

    @classmethod
    def poll(cls, context):
        o = context.object
        return owner_of(o) is not None or (o is not None and 'tt_prop_meta' in o)

    def draw(self, context):
        owner = owner_of(context.object) or context.object
        if not states_of(owner) and not base_overrides(owner):
            self.layout.label(text='No states in this .prop')
            row = self.layout.row(align=True)
            row.operator(TTWD2_OT_add_texture_state.bl_idname, icon='ADD')
            row.operator(TTWD2_OT_edit_state.bl_idname, text='Edit State', icon='GREASEPENCIL')
            row.operator(TTWD2_OT_merge_states.bl_idname, icon='AUTOMERGE_ON')
            return
        cur = owner.get('tt_current_state', '')
        mats = []
        for o in character_meshes(owner, context.scene):
            for s in o.material_slots:
                if s.material is not None and s.material not in mats:
                    mats.append(s.material)
        from . import _resolver
        names = key_names(owner, mats, _resolver(context, prop_dir(owner)))
        col = self.layout.column(align=True)
        col.label(text='%s: states from %s' % (owner.name, owner.get('tt_prop_name', '.prop')))
        nb = len(base_overrides(owner))
        if nb:
            row = col.row()
            row.label(text="%d texture override(s) of the .prop itself%s" % (
                nb, ' - applied with every state' if owner.get('tt_states_base', True)
                else ' - not applied'), icon='TEXTURE')
            row.operator(TTWD2_OT_toggle_base.bl_idname, text='',
                         icon='CHECKBOX_HLT' if owner.get('tt_states_base', True)
                         else 'CHECKBOX_DEHLT')
            ad = row.operator(TTWD2_OT_edit_state.bl_idname, text='', icon='ADD')
            ad.action, ad.where = 'SET', 'BASE'
            for k, v in base_overrides(owner):
                sub = col.row(align=True)
                sub.separator(factor=2.0)
                where = slot_name(k, mats)
                known = names.get(k)
                txt = where or (known + ' (not in the scene)' if known else '0x%016x' % k)
                sub.label(text='%s = %s' % (txt, _tex_label(v, owner)),
                          icon='CHECKMARK' if where else ('QUESTION' if known else 'ERROR'))
                rm = sub.operator(TTWD2_OT_edit_state.bl_idname, text='', icon='X')
                rm.action, rm.where, rm.key = 'REMOVE_KEY', 'BASE', '%016x' % k
        row = col.row(align=True)
        op = row.operator(TTWD2_OT_apply_state.bl_idname, text='Default',
                          depress=not cur)
        op.state = ''
        for st in states_of(owner):
            row = col.row(align=True)
            op = row.operator(TTWD2_OT_apply_state.bl_idname, text=st.name,
                              depress=(cur == st.name))
            op.state = st.name
            row.label(text='%d override(s)' % len(st.overrides))
            ad = row.operator(TTWD2_OT_edit_state.bl_idname, text='', icon='ADD')
            ad.action, ad.where, ad.state = 'SET', 'STATE', st.name
            for t, k, v in st.overrides:
                sub = col.row(align=True)
                sub.separator(factor=2.0)
                where = slot_name(k, mats)
                known = names.get(k)
                if where:
                    txt, ic = where, 'CHECKMARK'
                elif known:
                    txt, ic = known + ' (not in the scene)', 'QUESTION'
                else:
                    txt, ic = '0x%016x (unknown slot)' % k, 'ERROR'
                sub.label(text='%s = %s' % (txt, _tex_label(v, owner)), icon=ic)
                rm = sub.operator(TTWD2_OT_edit_state.bl_idname, text='', icon='X')
                rm.action, rm.where, rm.state, rm.key = 'REMOVE_KEY', 'STATE', st.name, \
                    '%016x' % k
        row = self.layout.row(align=True)
        row.operator(TTWD2_OT_add_texture_state.bl_idname, icon='ADD')
        row.operator(TTWD2_OT_edit_state.bl_idname, text='Edit State', icon='GREASEPENCIL')
        row.operator(TTWD2_OT_merge_states.bl_idname, icon='AUTOMERGE_ON')
        self.layout.label(text='Preview only: exported files keep the default textures.',
                          icon='INFO')


classes = (TTWD2_OT_toggle_base, TTWD2_OT_apply_state, TTWD2_OT_edit_state,
           TTWD2_OT_add_texture_state, TTWD2_OT_merge_states,
           TTWD2_PT_states)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
