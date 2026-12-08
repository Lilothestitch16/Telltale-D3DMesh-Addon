"""Telltale .prop (PropertySet) editor, importer and exporter for Blender.

Import: reads the .prop, imports the skeleton ('Skeleton File') and every mesh in 'D3D Mesh' /
'D3D Mesh List' found next to it onto one armature, and stores all properties on the
armature (Object Properties > Telltale .prop). "Properties only" keeps them on an Empty.
Editor: list of every property; add, remove, duplicate, reorder, rename, change type, edit
values, parents, and name unknown key hashes.
Export: File > Export > Telltale TWD S2 Properties (.prop), or the button in the panel.
"""
import json
import os
import re

import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty,
                       FloatVectorProperty, IntProperty, StringProperty)

from . import prop as P
from .hashdb import crc64

_UPLOAD_PREFIX = re.compile(r'^[0-9a-f]{8}-')
_HEX16 = re.compile(r'(0x)?[0-9a-fA-F]{16}')


# ------------------------------------------------------------------ names
def _clean(fn):
    return _UPLOAD_PREFIX.sub('', fn)


KEY_NAMES = dict(P.KEY_BY_HASH)        # key hash -> name (built-in + PropKeys.txt)
FILE_NAMES = {}                        # file hash -> file name learned this session


def _user_keys_path():
    d = None
    try:
        d = bpy.utils.extension_path_user(__package__, create=True)
    except Exception:
        try:
            d = bpy.utils.user_resource('CONFIG', path='ttwd2_tools', create=True)
        except Exception:
            d = None
    return os.path.join(d, 'PropKeys.txt') if d else None


def load_key_names(extra_dirs=()):
    """Read PropKeys.txt (one property name per line) from the add-on's hashdb folder, the
    HashDB folder in the preferences, and the user file the editor writes to."""
    paths = [os.path.join(os.path.dirname(__file__), 'hashdb', 'PropKeys.txt')]
    paths += [os.path.join(d, 'PropKeys.txt') for d in extra_dirs if d]
    up = _user_keys_path()
    if up:
        paths.append(up)
    for p in paths:
        if p and os.path.isfile(p):
            try:
                with open(p, encoding='utf-8') as f:
                    for line in f:
                        n = line.strip()
                        if n and not n.startswith('#'):
                            KEY_NAMES[crc64(n)] = n
            except OSError:
                pass


def learn_key_name(name):
    h = crc64(name)
    if KEY_NAMES.get(h) == name:
        return h
    KEY_NAMES[h] = name
    if h in P.KEY_BY_HASH:
        return h
    up = _user_keys_path()
    if up:
        try:
            with open(up, 'a', encoding='utf-8') as f:
                f.write(name + '\n')
        except OSError:
            pass
    return h


def build_name_map(folder, resolver=None, stem=None):
    """hash -> file name for every file in `folder`, scene objects, texture names from
    HashDBs, and likely companions of `stem` (stem.skl, stem.ptable...)."""
    out = dict(FILE_NAMES)
    if resolver is not None:
        for h, n in resolver.textures.items():
            out[h] = n + '.d3dtx'
    for n in P.KNOWN_PARENTS:
        out[crc64(n)] = n
    if folder and os.path.isdir(folder):
        for fn in os.listdir(folder):
            c = _clean(fn)
            out[crc64(c)] = c
    for o in getattr(bpy.data, 'objects', []):
        for k in ('tt_source_path', 'tt_prop_name', 'tt_skl_name'):
            v = o.get(k)
            if isinstance(v, str) and v:
                c = _clean(os.path.basename(v))
                out[crc64(c)] = c
    if stem:
        for ext in ('.skl', '.ptable', '.d3dmesh', '.prop'):
            out[crc64(stem + ext)] = stem + ext
    return out


def find_file(folder, name):
    if not folder or not os.path.isdir(folder):
        return None
    low = name.lower()
    for fn in os.listdir(folder):
        if _clean(fn).lower() == low:
            return os.path.join(folder, fn)
    return None


def name_of(h, names):
    return names.get(h, '%016x' % h) if h else ''


def with_ext(text, type_name):
    """A handle typed without extension gets the one of its resource type."""
    t = text.strip()
    if not t or _HEX16.fullmatch(t):
        return t
    res = P.resource_of(type_name) if type_name else None
    ext = P.EXT_BY_RESOURCE.get(res)
    if ext and '.' not in os.path.basename(t):
        return t + ext
    return t


def hash_of(text, type_name=None):
    t = with_ext(text, type_name)
    if not t:
        return 0
    if _HEX16.fullmatch(t):
        return int(t[-16:], 16)
    FILE_NAMES[crc64(t)] = t
    return crc64(t)


# ------------------------------------------------------------- properties
def _materialdata_hex(v):
    from .binio import Writer
    w = Writer()
    P._write_value(w, 'T3MaterialData', v)
    return w.bytes().hex()


def _type_enum_items():
    # T3MaterialData can't be typed in: it comes from the game's materials
    return [(t, t, '') for t in P.type_names()
            if P._TYPES[t][0] not in ('materialdata', 'propsetmap')]


_TYPE_ITEMS = _type_enum_items()
# game data shown read-only: Definitive Series material data, character States
_READ_ONLY_KINDS = ('materialdata', 'propsetmap')

# export / new .prop format
GAME_ITEMS = [
    ('AUTO', 'Automatic', "Keep the imported .prop's game, or use the game of the meshes "
                          'when there is none'),
    ('S2', 'Season Two', 'The Walking Dead: Season Two (5VSM)'),
    ('TDS', 'Definitive Series', 'The Walking Dead: The Telltale Definitive Series (6VSM)'),
]


def _game_choice(choice):
    return {'TDS': 'TDS', 'DS': 'TDS', 'DEFINITIVE': 'TDS', 'S2': 'S2'}.get(
        str(choice or '').strip().upper(), 'AUTO')


def prop_game(o):
    """The game a .prop stored on `o` is in ('S2' / 'TDS'), or None."""
    if o is None or 'tt_prop_meta' not in o:
        return None
    try:
        meta = json.loads(o['tt_prop_meta'])
        g = meta.get('game')
        if g in ('S2', 'TDS'):
            return g
        return P.game_of_header(bytes.fromhex(meta.get('header') or ''))
    except (ValueError, TypeError, KeyError):
        return None


def object_game(o):
    """Best guess of the game an object came from, from its files and mesh metadata."""
    if o is None:
        return None
    try:
        meta = json.loads(o.get('tt_mesh_meta', '{}'))
        if meta.get('game') == 'tds':
            return 'TDS'
        if meta.get('game') in ('twd2', 's2'):
            return 'S2'
    except (ValueError, TypeError):
        pass
    for k in ('tt_source_path', 'tt_skl_path'):
        v = o.get(k)
        if isinstance(v, str) and v and os.path.isfile(bpy.path.abspath(v)):
            try:
                with open(bpy.path.abspath(v), 'rb') as f:
                    g = P.game_of_header(f.read(4))
                if g:
                    return g
            except OSError:
                pass
    return None


def detect_game(context, owner=None):
    """Automatic format: the stored .prop's game, else the game of the character's files.

    The active object and its descendants are checked first (an armature's meshes), then the
    rest of the selection and the scene. Defaults to Season Two.
    """
    if owner is not None:
        g = prop_game(owner)
        if g:
            return g
    objs = []
    if owner is not None:
        objs.append(owner)
        try:
            objs += list(owner.children_recursive)
        except AttributeError:
            objs += list(owner.children)
    objs += list(getattr(context, 'selected_objects', []) or [])
    if context.object is not None:
        objs.append(context.object)
    objs += list(getattr(context.scene, 'objects', []) or [])
    for o in objs:
        g = prop_game(o)
        if g:
            return g
    for o in objs:
        g = object_game(o)
        if g:
            return g
    return 'S2'


class TTWD2_PropListItem(bpy.types.PropertyGroup):
    value: StringProperty(name='Value', description='File name (extension optional) or '
                                                    '16-digit hash')


class TTWD2_PropItem(bpy.types.PropertyGroup):
    key: StringProperty(name='Key hash')
    label: StringProperty(name='Name')
    type_name: StringProperty(name='Type')
    kind: StringProperty()
    v_bool: BoolProperty(name='Value')
    v_float: FloatProperty(name='Value')
    v_int: IntProperty(name='Value')
    v_color: FloatVectorProperty(name='Value', subtype='COLOR', size=4, min=0.0, soft_max=1.0,
                                 default=(1.0, 1.0, 1.0, 1.0))
    v_vec: FloatVectorProperty(name='Value', size=4)
    v_text: StringProperty(name='Value', description='Text, or a file name (extension optional) '
                                                     '/ 16-digit hash for handles')
    v_text2: StringProperty(name='Chore')
    v_list: CollectionProperty(type=TTWD2_PropListItem)
    v_list_index: IntProperty()


def _kind(type_name):
    return P._TYPES[type_name][0]


def _vec_len(type_name):
    return {'Vector2': 2, 'Vector3': 3, 'Vector4': 4, 'Quaternion': 4,
            'T3MaterialEnlightenPrecomputeParams': 2}.get(type_name, 4)


def display_name(it):
    return it.label or KEY_NAMES.get(int(it.key, 16), '') or it.key


_SINGLE_HASH = ('handle', 'symbol', 'u64')
_LIST_HASH = ('handlelist', 'symbollist')


def set_type(it, type_name):
    """Set the item's type; keeps the value when the kinds are compatible."""
    old = it.kind
    new = _kind(type_name)
    it.type_name = type_name
    it.kind = new
    same = (old == new or (old in _SINGLE_HASH and new in _SINGLE_HASH)
            or (old in _LIST_HASH and new in _LIST_HASH)
            or (old in ('i32', 'u32') and new in ('i32', 'u32')))
    if same:
        return
    if old in ('i32', 'u32') and new == 'f32':
        it.v_float = float(it.v_int)
    elif old == 'f32' and new in ('i32', 'u32'):
        it.v_int = int(it.v_float)
    elif old in _SINGLE_HASH + ('string',) and new in _LIST_HASH + ('stringlist',):
        it.v_list.clear()
        if it.v_text:
            it.v_list.add().value = it.v_text
    elif old in _LIST_HASH + ('stringlist',) and new in _SINGLE_HASH + ('string',):
        it.v_text = it.v_list[0].value if len(it.v_list) else ''
    elif old in _SINGLE_HASH and new == 'string' or old == 'string' and new in _SINGLE_HASH:
        pass
    elif new == 'color':
        it.v_color = (1.0, 1.0, 1.0, 1.0)


def set_key(it, name):
    n = name.strip()
    if _HEX16.fullmatch(n):
        h = int(n[-16:], 16)
        it.key = '%016x' % h
        it.label = KEY_NAMES.get(h, '')
    else:
        h = learn_key_name(n)
        it.key = '%016x' % h
        it.label = n


def store_propertyset(obj, ps, names, source_path=''):
    coll = obj.ttwd2_props
    coll.clear()
    order = []
    for th, props in ps.groups:
        order.append('%016x' % th)
        for q in props:
            it = coll.add()
            it.key = '%016x' % q.key
            it.label = KEY_NAMES.get(q.key, '')
            it.type_name = q.type_name
            k = _kind(q.type_name)
            it.kind = k
            v = q.value
            if k == 'bool':
                it.v_bool = v
            elif k == 'f32':
                it.v_float = v
            elif k in ('i32', 'u32'):
                it.v_int = int(v) if abs(int(v)) < 2 ** 31 else 0
                if abs(int(v)) >= 2 ** 31:
                    it.v_text = str(v)
            elif k == 'color':
                it.v_color = v
            elif k == 'vec':
                it.v_vec = list(v) + [0.0] * (4 - len(v))
            elif k == 'string':
                it.v_text = v
            elif k in _SINGLE_HASH:
                it.v_text = name_of(v, names)
            elif k in _LIST_HASH:
                for x in v:
                    it.v_list.add().value = name_of(x, names)
            elif k in ('stringlist', 'floatlist', 'intlist'):
                for x in v:
                    it.v_list.add().value = str(x)
            elif k == 'animorchore':
                it.v_text = name_of(v[0], names)
                it.v_text2 = name_of(v[1], names)
            elif k == 'propsetmap':
                # character states (name -> overrides): kept whole, summarised
                from .binio import Writer
                w = Writer()
                P._write_value(w, q.type_name, v)
                it.v_text = w.bytes().hex()
                it.v_text2 = '%d state(s): %s' % (len(v), ', '.join(s.name for s in v))
            elif k == 'materialdata':
                # Definitive Series material: kept whole (names, shader data)
                it.v_text = _materialdata_hex(v)
                mname = names.get(v.name)
                if mname is None:
                    for n_ in names.values():
                        if n_.lower().endswith('.prop') and crc64(n_[:-5]) == v.name:
                            mname = n_[:-5]
                            break
                it.v_text2 = 'Material %s, %d runtime parameters' % (
                    mname or '%016x' % v.name, len(v.runtime))
    obj.ttwd2_prop_parents.clear()
    for x in ps.parents:
        obj.ttwd2_prop_parents.add().value = name_of(x, names)
    obj.ttwd2_props_index = 0
    obj['tt_prop_meta'] = json.dumps(dict(
        header=(ps.header or P.DEFAULT_HEADER).hex(), version=ps.version, flags=ps.flags,
        game=P.game_of_header(ps.header) or 'S2',
        parents=['%016x' % x for x in ps.parents], parents_in_list=True, type_order=order,
        raw_tail=ps.raw_tail.hex(), raw_tail_types=ps.raw_tail_types, tail=ps.tail.hex(),
        source=source_path))


def new_propertyset(obj, file_name, game='S2'):
    """Empty property set (parent character.prop) on `obj`, in the requested game's format."""
    ps = P.PropertySet.new(game)
    ps.parents = [crc64(n) for n in P.KNOWN_PARENTS]
    store_propertyset(obj, ps, build_name_map(None))
    obj['tt_prop_name'] = file_name


def build_propertyset(obj, notes=None):
    meta = json.loads(obj['tt_prop_meta'])
    ps = P.PropertySet()
    ps.header = bytes.fromhex(meta['header']) if meta.get('header') else P.DEFAULT_HEADER
    ps.version = meta['version']
    ps.flags = meta['flags']
    if meta.get('parents_in_list'):
        ps.parents = [hash_of(x.value, 'Handle<PropertySet>') for x in obj.ttwd2_prop_parents
                      if x.value.strip()]
    else:
        ps.parents = [int(x, 16) for x in meta['parents']]
    ps.raw_tail = bytes.fromhex(meta['raw_tail'])
    ps.raw_tail_types = meta['raw_tail_types']
    ps.tail = bytes.fromhex(meta['tail'])
    groups = {}
    seen = {}

    def _h(text, tn, what):
        t2 = with_ext(text, tn)
        if notes is not None and t2 != text.strip():
            notes.append('%s: "%s" written as "%s"' % (what, text.strip(), t2))
        return hash_of(text, tn)

    for it in obj.ttwd2_props:
        tn = it.type_name
        k = it.kind
        nm = display_name(it)
        if k == 'bool':
            v = it.v_bool
        elif k == 'f32':
            v = it.v_float
        elif k in ('i32', 'u32'):
            v = int(it.v_text) if it.v_text.strip().lstrip('-').isdigit() else it.v_int
            if k == 'u32':
                v &= 0xFFFFFFFF
        elif k == 'color':
            v = list(it.v_color)
        elif k == 'vec':
            v = list(it.v_vec)[:_vec_len(tn)]
        elif k == 'string':
            v = it.v_text
        elif k in _SINGLE_HASH:
            v = _h(it.v_text, tn if k == 'handle' else None, nm)
        elif k in _LIST_HASH:
            v = [_h(x.value, tn if k == 'handlelist' else None, nm)
                 for x in it.v_list if x.value.strip()]
        elif k == 'stringlist':
            v = [x.value for x in it.v_list]
        elif k == 'floatlist':
            v = [float(x.value) for x in it.v_list if x.value.strip()]
        elif k == 'intlist':
            v = [int(x.value) for x in it.v_list if x.value.strip()]
        elif k == 'animorchore':
            v = [_h(it.v_text, 'Handle<Animation>', nm), _h(it.v_text2, 'Handle<Chore>', nm)]
        elif k in ('materialdata', 'propsetmap'):
            from .binio import Reader
            v = P._read_value(Reader(bytes.fromhex(it.v_text), 0), tn)
        else:
            continue
        key = int(it.key, 16)
        if key in seen and notes is not None:
            notes.append('"%s" appears twice; the game will use one of them' % nm)
        seen[key] = True
        th = P.HASH_BY_TYPE[tn]
        groups.setdefault(th, []).append(P.Prop(key, tn, v))
    order = [int(x, 16) for x in meta['type_order']]
    for th in groups:
        if th not in order:
            order.append(th)
    ps.groups = [(th, groups[th]) for th in order if th in groups]
    return ps


# ----------------------------------------------------------------- import
def _part_roots(stems):
    """'sk54_kenny203_headOrbitDamageC' -> 'head', 'sk54_kenny203_body' -> 'body'."""
    from .blender_variants import part_root, part_vocabulary, texture_part
    vocab = part_vocabulary(stems)
    return {s: part_root(texture_part(s), vocab) for s in stems}


def import_prop(context, path, resolver, import_meshes=True, load_textures=True,
                show_all_variants=False, point_to_children=True, split='NONE',
                import_skeleton=True, uv24='COPY', layer2=False):
    from . import blender_import as BI
    folder = os.path.dirname(path)
    ps = P.PropertySet.from_file(path)
    base = os.path.splitext(_clean(os.path.basename(path)))[0]
    names = build_name_map(folder, resolver, stem=base)

    skl_name = None
    meshes = []
    for q in ps.all_props():
        k = P.KEY_BY_HASH.get(q.key)
        if k == 'Skeleton File':
            skl_name = names.get(q.value)
        elif k == 'D3D Mesh':
            meshes.append(names.get(q.value) or '%016x' % q.value)
        elif k == 'D3D Mesh List':
            meshes += [names.get(x) or '%016x' % x for x in q.value]

    report = []
    arm = None
    if skl_name and import_skeleton:
        sp = find_file(folder, skl_name)
        if sp:
            arm = BI.import_skl(context, sp, resolver, point_to_children=point_to_children)
        else:
            report.append('skeleton %s not found next to the .prop' % skl_name)
    if arm is None:
        # no skeleton: keep the properties on an empty
        arm = bpy.data.objects.new(base + '.prop', None)
        arm.empty_display_type = 'PLAIN_AXES'
        (context.collection or context.scene.collection).objects.link(arm)
    arm['tt_prop_name'] = os.path.basename(_clean(os.path.basename(path)))

    imported = []
    if import_meshes and import_skeleton:
        for mn in meshes:
            mp = find_file(folder, mn) if not re.fullmatch(r'[0-9a-f]{16}', mn) else None
            if not mp:
                report.append('mesh %s not found' % mn)
                continue
            obj = BI.import_d3dmesh(context, mp, resolver,
                                    armature=arm if arm.type == 'ARMATURE' else None,
                                    load_textures=load_textures, split=split, uv24=uv24,
                                    layer2=layer2)
            imported.append(obj)
        if not show_all_variants and len(imported) > 1:
            stems = [os.path.splitext(os.path.basename(o.get('tt_source_path', o.name)))[0]
                     for o in imported]
            roots = _part_roots(stems)
            seen = set()
            for o, st in zip(imported, stems):
                r = roots[st]
                if r in seen:
                    for part in BI.split_parts(o):
                        part.hide_set(True)
                        part.hide_render = True
                seen.add(r)
    store_propertyset(arm, ps, names, path)
    return arm, imported, report


# --------------------------------------------------------------- helpers
def _prop_owner(context):
    o = context.object
    while o is not None:
        if 'tt_prop_meta' in o:
            return o
        o = o.parent
    return None


def find_template_prop(file_name, out_path=None):
    """An existing .prop with this file name: at the export path, or in a folder something in
    the scene was imported from. Used instead of building a minimal one from scratch."""
    cands = []
    if out_path:
        cands.append(os.path.dirname(bpy.path.abspath(out_path)))
    for o in bpy.data.objects:
        for k in ('tt_skl_path', 'tt_source_path'):
            v = o.get(k)
            if isinstance(v, str) and v:
                d = os.path.dirname(bpy.path.abspath(v))
                if d not in cands:
                    cands.append(d)
    for d in cands:
        p = find_file(d, file_name)
        if p:
            try:
                P.PropertySet.from_file(p)
                return p
            except Exception:
                continue
    return None


def _any_owner(context):
    o = _prop_owner(context)
    if o is not None:
        return o
    for s in context.selected_objects:
        while s is not None:
            if 'tt_prop_meta' in s:
                return s
            s = s.parent
    owners = [x for x in context.scene.objects if 'tt_prop_meta' in x]
    return owners[0] if len(owners) == 1 else None


def _active_item(o):
    i = o.ttwd2_props_index
    return o.ttwd2_props[i] if 0 <= i < len(o.ttwd2_props) else None


def sync_references(o, notes=None):
    """Point 'Skeleton File', 'D3D Mesh' and 'D3D Mesh List' at the armature `o` and the meshes
    bound to it. Missing keys are added. Returns the number of keys changed."""
    meshes = [c for c in o.children_recursive if c.type == 'MESH'] \
        if hasattr(o, 'children_recursive') else [c for c in o.children if c.type == 'MESH']
    mesh_files = []
    for c in meshes:
        # the file the object was last exported into wins over the file it came from: Luke's
        # jeans exported into sk54_kenny202.d3dmesh belong to that mesh, not sk54_luke_body
        src = c.get('tt_export_file') or c.get('tt_source_path')
        stem = os.path.splitext(os.path.basename(_clean(src)))[0] if src else c.name
        stem = re.sub(r'\.\d{3}$', '', stem)
        if stem + '.d3dmesh' not in mesh_files:     # split parts share one file
            mesh_files.append(stem + '.d3dmesh')
    skl = o.get('tt_skl_name') or (re.sub(r'\.\d{3}$', '', o.data.name) + '.skl'
                                   if o.type == 'ARMATURE' else None)
    if skl:
        skl = _clean(skl)
    labels = {display_name(it): it for it in o.ttwd2_props}
    n = 0
    if skl:
        it = labels.get('Skeleton File')
        if it is None:
            it = o.ttwd2_props.add()
            set_key(it, 'Skeleton File')
            set_type(it, 'Handle<Skeleton>')
        it.v_text = skl
        n += 1
    if mesh_files:
        single = labels.get('D3D Mesh')
        lst = labels.get('D3D Mesh List')
        if single is not None and lst is None:
            single.v_text = mesh_files[0]
            n += 1
            if notes is not None and len(mesh_files) > 1:
                notes.append("This .prop has a single 'D3D Mesh' (%s); %s not referenced. Add "
                             "a 'D3D Mesh List' property to list several meshes"
                             % (mesh_files[0], ', '.join(mesh_files[1:])))
        else:
            if single is not None:
                single.v_text = mesh_files[0]
                n += 1
            if lst is None and single is None:
                lst = o.ttwd2_props.add()
                set_key(lst, 'D3D Mesh List')
                set_type(lst, 'DCArray<Handle<D3DMesh>>')
            if lst is not None:
                have = {f.lower(): f for f in mesh_files}
                keep = [e.value for e in lst.v_list if with_ext(e.value, lst.type_name).lower()
                        in have]
                kl = {with_ext(k, lst.type_name).lower() for k in keep}
                new = keep + [f for f in mesh_files if f.lower() not in kl]
                lst.v_list.clear()
                for f in new:
                    lst.v_list.add().value = f
                n += 1
    return n


# --------------------------------------------------------------- operators
class TTWD2_OT_prop_new(bpy.types.Operator):
    """Start a new, empty .prop on the active object (or on a new Empty)"""
    bl_idname = 'object.ttwd2_prop_new'
    bl_label = 'New .prop'
    bl_options = {'REGISTER', 'UNDO'}

    file_name: StringProperty(name='File name', default='new.prop')
    game: EnumProperty(name='Game', items=GAME_ITEMS, default='AUTO')
    fill_references: BoolProperty(
        name='Add skeleton and meshes',
        description="Add 'Skeleton File' and 'D3D Mesh List' pointing at this armature and "
                    'the meshes bound to it', default=True)

    def invoke(self, context, event):
        o = context.object
        if o is not None:
            stem = o.get('tt_skl_name')
            stem = os.path.splitext(stem)[0] if stem else re.sub(r'\.\d{3}$', '', o.name)
            self.file_name = stem + '.prop'
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        o = context.object
        if o is None or 'tt_prop_meta' in o:
            o = bpy.data.objects.new(self.file_name, None)
            (context.collection or context.scene.collection).objects.link(o)
            for s in context.selected_objects:
                s.select_set(False)
            o.select_set(True)
            context.view_layer.objects.active = o
        fn = bpy.path.ensure_ext(self.file_name.strip() or 'new', '.prop')
        game = detect_game(context, o) if _game_choice(self.game) == 'AUTO' \
            else _game_choice(self.game)
        new_propertyset(o, fn, game)
        if self.fill_references and o.type == 'ARMATURE':
            sync_references(o)
        self.report({'INFO'}, 'New %s property set %s on %s' % (
            'Definitive Series' if game == 'TDS' else 'Season Two', fn, o.name))
        return {'FINISHED'}


class TTWD2_OT_prop_add(bpy.types.Operator):
    """Add a property"""
    bl_idname = 'object.ttwd2_prop_add'
    bl_label = 'Add Property'
    bl_options = {'REGISTER', 'UNDO'}

    key_name: StringProperty(name='Name', description='Property name, or a 16-digit hash')
    type_name: EnumProperty(name='Type', items=_TYPE_ITEMS)

    @classmethod
    def poll(cls, context):
        return _prop_owner(context) is not None

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        o = _prop_owner(context)
        if not self.key_name.strip():
            self.report({'ERROR'}, 'Enter a property name')
            return {'CANCELLED'}
        it = o.ttwd2_props.add()
        set_key(it, self.key_name)
        it.kind = ''
        set_type(it, self.type_name)
        it.kind = _kind(self.type_name)
        # keep it next to the active item
        dst = min(o.ttwd2_props_index + 1, len(o.ttwd2_props) - 1)
        o.ttwd2_props.move(len(o.ttwd2_props) - 1, dst)
        o.ttwd2_props_index = dst
        it = o.ttwd2_props[dst]
        if sum(1 for x in o.ttwd2_props if x.key == it.key) > 1:
            self.report({'WARNING'}, '"%s" already exists' % display_name(it))
        return {'FINISHED'}


class TTWD2_OT_prop_remove(bpy.types.Operator):
    """Remove the selected property"""
    bl_idname = 'object.ttwd2_prop_remove'
    bl_label = 'Remove Property'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        o = _prop_owner(context)
        return o is not None and _active_item(o) is not None

    def execute(self, context):
        o = _prop_owner(context)
        o.ttwd2_props.remove(o.ttwd2_props_index)
        o.ttwd2_props_index = min(o.ttwd2_props_index, len(o.ttwd2_props) - 1)
        return {'FINISHED'}


class TTWD2_OT_prop_duplicate(bpy.types.Operator):
    """Duplicate the selected property (rename the copy afterwards)"""
    bl_idname = 'object.ttwd2_prop_duplicate'
    bl_label = 'Duplicate Property'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        o = _prop_owner(context)
        return o is not None and _active_item(o) is not None

    def execute(self, context):
        o = _prop_owner(context)
        src = _active_item(o)
        it = o.ttwd2_props.add()
        for k in ('key', 'label', 'type_name', 'kind', 'v_bool', 'v_float', 'v_int', 'v_color',
                  'v_vec', 'v_text', 'v_text2'):
            setattr(it, k, getattr(src, k))
        for e in src.v_list:
            it.v_list.add().value = e.value
        dst = o.ttwd2_props_index + 1
        o.ttwd2_props.move(len(o.ttwd2_props) - 1, dst)
        o.ttwd2_props_index = dst
        return {'FINISHED'}


class TTWD2_OT_prop_move(bpy.types.Operator):
    """Move the selected property up or down"""
    bl_idname = 'object.ttwd2_prop_move'
    bl_label = 'Move Property'
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}
    direction: EnumProperty(items=[('UP', 'Up', ''), ('DOWN', 'Down', '')])

    @classmethod
    def poll(cls, context):
        o = _prop_owner(context)
        return o is not None and _active_item(o) is not None

    def execute(self, context):
        o = _prop_owner(context)
        i = o.ttwd2_props_index
        j = i - 1 if self.direction == 'UP' else i + 1
        if 0 <= j < len(o.ttwd2_props):
            o.ttwd2_props.move(i, j)
            o.ttwd2_props_index = j
        return {'FINISHED'}


class TTWD2_OT_prop_rename(bpy.types.Operator):
    """Rename the selected property (this changes its key: the game will see a different
    property). To only put a name on an unknown hash, use Identify"""
    bl_idname = 'object.ttwd2_prop_rename'
    bl_label = 'Rename Property'
    bl_options = {'REGISTER', 'UNDO'}
    key_name: StringProperty(name='New name', description='Property name, or a 16-digit hash')

    @classmethod
    def poll(cls, context):
        o = _prop_owner(context)
        return o is not None and _active_item(o) is not None

    def invoke(self, context, event):
        it = _active_item(_prop_owner(context))
        self.key_name = it.label or it.key
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        it = _active_item(_prop_owner(context))
        if not self.key_name.strip():
            return {'CANCELLED'}
        set_key(it, self.key_name)
        return {'FINISHED'}


class TTWD2_OT_prop_identify(bpy.types.Operator):
    """Guess the name of a property whose key is only known as a hash. The name is accepted
    only if it hashes to the same key, so the file does not change. Correct names are saved
    and shown from then on"""
    bl_idname = 'object.ttwd2_prop_identify'
    bl_label = 'Identify Key'
    bl_options = {'REGISTER', 'UNDO'}
    guess: StringProperty(name='Name', description='Candidate name; several can be separated '
                                                   'with ";"')

    @classmethod
    def poll(cls, context):
        o = _prop_owner(context)
        return o is not None and _active_item(o) is not None

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        o = _prop_owner(context)
        it = _active_item(o)
        target = int(it.key, 16)
        for g in self.guess.split(';'):
            g = g.strip()
            if g and crc64(g) == target:
                learn_key_name(g)
                for ob in bpy.data.objects:
                    for x in getattr(ob, 'ttwd2_props', []):
                        if x.key == it.key:
                            x.label = g
                self.report({'INFO'}, 'Match: %s' % g)
                return {'FINISHED'}
        self.report({'WARNING'}, 'No match for %s (names are case-insensitive)' % it.key)
        return {'CANCELLED'}


class TTWD2_OT_prop_set_type(bpy.types.Operator):
    """Change the value type of the selected property"""
    bl_idname = 'object.ttwd2_prop_set_type'
    bl_label = 'Change Type'
    bl_options = {'REGISTER', 'UNDO'}
    type_name: EnumProperty(name='Type', items=_TYPE_ITEMS)

    @classmethod
    def poll(cls, context):
        o = _prop_owner(context)
        it = _active_item(o) if o is not None else None
        if it is None:
            return False
        if it.kind in _READ_ONLY_KINDS:
            cls.poll_message_set('%s values are kept as they are and cannot change type'
                                 % it.type_name)
            return False
        return True

    def invoke(self, context, event):
        it = _active_item(_prop_owner(context))
        if it.type_name in {t for t, _n, _d in _TYPE_ITEMS}:
            self.type_name = it.type_name
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        set_type(_active_item(_prop_owner(context)), self.type_name)
        return {'FINISHED'}


class TTWD2_OT_prop_parent_edit(bpy.types.Operator):
    """Add or remove a parent property set"""
    bl_idname = 'object.ttwd2_prop_parent_edit'
    bl_label = 'Edit Parents'
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}
    index: IntProperty(default=-1)

    def execute(self, context):
        o = _prop_owner(context)
        meta = json.loads(o['tt_prop_meta'])
        if not meta.get('parents_in_list'):
            # older import: move the parent hashes into the editable list
            o.ttwd2_prop_parents.clear()
            names = build_name_map(None)
            for x in meta['parents']:
                o.ttwd2_prop_parents.add().value = name_of(int(x, 16), names)
            meta['parents_in_list'] = True
            o['tt_prop_meta'] = json.dumps(meta)
        if self.index < 0:
            o.ttwd2_prop_parents.add().value = P.KNOWN_PARENTS[0]
        elif self.index < len(o.ttwd2_prop_parents):
            o.ttwd2_prop_parents.remove(self.index)
        return {'FINISHED'}


class TTWD2_OT_prop_list_edit(bpy.types.Operator):
    """Add, remove or move an entry of a list property"""
    bl_idname = 'object.ttwd2_prop_list_edit'
    bl_label = 'Edit List'
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}
    index: IntProperty()
    entry: IntProperty(default=-1)
    add: BoolProperty(default=True)
    action: EnumProperty(items=[('AUTO', '', ''), ('ADD', '', ''), ('REMOVE', '', ''),
                                ('UP', '', ''), ('DOWN', '', '')], default='AUTO')

    def execute(self, context):
        o = _prop_owner(context)
        it = o.ttwd2_props[self.index]
        act = self.action if self.action != 'AUTO' else ('ADD' if self.add else 'REMOVE')
        n = len(it.v_list)
        if act == 'ADD':
            it.v_list.add()
        elif act == 'REMOVE' and 0 <= self.entry < n:
            it.v_list.remove(self.entry)
        elif act == 'UP' and 1 <= self.entry < n:
            it.v_list.move(self.entry, self.entry - 1)
        elif act == 'DOWN' and 0 <= self.entry < n - 1:
            it.v_list.move(self.entry, self.entry + 1)
        return {'FINISHED'}


class TTWD2_OT_prop_sync(bpy.types.Operator):
    """Point 'Skeleton File', 'D3D Mesh' and 'D3D Mesh List' at this armature and the meshes
    bound to it (file names = imported file names or object names; hidden variants are
    included). Missing keys are added"""
    bl_idname = 'object.ttwd2_prop_sync'
    bl_label = 'Update File References'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return _prop_owner(context) is not None

    def execute(self, context):
        notes = []
        n = sync_references(_prop_owner(context), notes)
        for t in notes:
            self.report({'WARNING'}, t)
        self.report({'INFO'}, 'Updated %d reference(s)' % n)
        return {'FINISHED'}


def _material_items(self, context):
    out = [('', '(choose a material)', '')]
    for m in bpy.data.materials:
        if 'tt_tds_material' in m:
            out.append((m.name, m.name, 'Definitive Series material from a mesh'))
    return out


def merge_material(target, source, mode='MERGE', overwrite=False):
    """Copies a material PropertySet into another. mode 'DATA': the T3MaterialData only;
    'MERGE': every property (material data, texture slots, switches, values). A key the
    target already has is replaced only with overwrite. Returns (added, replaced, kept)."""
    added = replaced = kept = 0
    groups = {th: props for th, props in target.groups}
    for th, props in source.groups:
        for q in props:
            if mode == 'DATA' and q.type_name != 'T3MaterialData':
                continue
            hit = None
            for tth, tprops in target.groups:
                for i, tq in enumerate(tprops):
                    if tq.key == q.key:
                        hit = (tth, tprops, i)
                        break
                if hit:
                    break
            if hit is not None:
                if not overwrite:
                    kept += 1
                    continue
                tth, tprops, i = hit
                if tth == th:
                    tprops[i] = q
                else:                                   # type changes: move to its group
                    del tprops[i]
                    groups.setdefault(th, None)
                    if groups[th] is None:
                        groups[th] = []
                        target.groups.append((th, groups[th]))
                    groups[th].append(q)
                replaced += 1
                continue
            if groups.get(th) is None:
                groups[th] = []
                target.groups.append((th, groups[th]))
            groups[th].append(q)
            added += 1
    target.groups = [(th, props) for th, props in target.groups if props]
    return added, replaced, kept


class TTWD2_OT_prop_material(bpy.types.Operator):
    """Add a Definitive Series T3MaterialData to this .prop, or merge a whole material
    (material data, texture slots, switches, values) into it, from a material .prop file
    or a material imported from a Definitive Series mesh"""
    bl_idname = 'object.ttwd2_prop_material'
    bl_label = 'Add / Merge Material Data'
    bl_options = {'REGISTER', 'UNDO'}

    mode: EnumProperty(
        name='Mode',
        items=[('DATA', 'Add T3MaterialData', 'Copy only the material data (shader, '
                                              'parameter names)'),
               ('MERGE', 'Merge material', 'Copy every property of the material: material '
                                           'data, textures, switches, values')],
        default='MERGE')
    source: EnumProperty(
        name='From',
        items=[('FILE', 'Material .prop file', ''),
               ('MATERIAL', 'Blender material', 'A material imported from a Definitive '
                                                 'Series mesh')],
        default='FILE')
    filepath: StringProperty(name='Material .prop', subtype='FILE_PATH')
    material: EnumProperty(name='Material', items=_material_items)
    overwrite: BoolProperty(
        name='Replace existing', default=False,
        description='Properties this .prop already has are replaced (otherwise kept)')
    rename: BoolProperty(
        name="Rename to this .prop", default=True,
        description="Give the material data this .prop's name (its runtime parameter names "
                    "follow, e.g. '<name> - Diffuse Texture'), as the game expects of a "
                    "material .prop. Off: keep the source material's identity")

    @classmethod
    def poll(cls, context):
        return _prop_owner(context) is not None

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=420)

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'mode', expand=True)
        lay.prop(self, 'source', expand=True)
        if self.source == 'FILE':
            lay.prop(self, 'filepath')
        else:
            lay.prop(self, 'material')
        lay.prop(self, 'overwrite')
        lay.prop(self, 'rename')

    def _source_set(self):
        from . import tds_material as TM
        if self.source == 'FILE':
            path = bpy.path.abspath(self.filepath)
            if not os.path.isfile(path):
                raise ValueError('Choose a material .prop file')
            return P.PropertySet.from_file(path), os.path.splitext(os.path.basename(path))[0]
        m = bpy.data.materials.get(self.material)
        if m is None or 'tt_tds_material' not in m:
            raise ValueError('Choose a material imported from a Definitive Series mesh')
        name = m.name.rsplit('.', 1)[0] if m.name.rsplit('.', 1)[-1].isdigit() else m.name
        ps = P.PropertySet.from_body(bytes.fromhex(m['tt_tds_material']))
        # a mesh's embedded copy: undo the mesh's name prefix, as its own .prop file has it
        return TM.to_prop_file(ps, name), name

    def execute(self, context):
        from . import tds_material as TM
        o = _prop_owner(context)
        notes = []
        try:
            src, src_name = self._source_set()
            if src.material_data() is None:
                raise ValueError('%s has no T3MaterialData (not a Definitive Series material)'
                                 % src_name)
            target_name = os.path.splitext(o.get('tt_prop_name', '') or o.name)[0]
            if self.rename and target_name and target_name != src_name:
                TM.retarget(src, target_name, notes=notes)
            ps = build_propertyset(o, notes)
        except Exception as ex:
            self.report({'ERROR'}, str(ex))
            return {'CANCELLED'}
        empty = not any(props for _t, props in ps.groups)
        if empty:
            # a new / empty .prop becomes a material .prop: version 2, the material header
            ps.version, ps.flags = src.version, src.flags
            ps.header = src.header or P.MATERIAL_HEADER
            ps.parents = list(src.parents)
        elif ps.version < 2:
            notes.append('This is a version-1 (character) .prop; material data normally lives '
                         'in its own material .prop (version 2), which the game loads for the '
                         'mesh')
        added, replaced, kept = merge_material(ps, src, self.mode, self.overwrite)
        meta = json.loads(o['tt_prop_meta'])
        store_propertyset(o, ps, build_name_map(os.path.dirname(meta.get('source', '')) or None),
                          meta.get('source', ''))
        for t in notes:
            self.report({'WARNING'}, t)
        self.report({'INFO'}, '%s from %s: %d added, %d replaced, %d kept%s' % (
            'Material data' if self.mode == 'DATA' else 'Material', src_name, added, replaced,
            kept, (' (renamed to %s)' % target_name) if self.rename and target_name != src_name
            else ''))
        return {'FINISHED'}


TEXTURE_SLOTS = [('Material - Diffuse Texture', 'Diffuse', ''),
                 ('Material - Normal Map Texture', 'Normal Map', ''),
                 ('Material - Detail Texture', 'Detail (Ink)', ''),
                 ('Material - Specular Map Texture', 'Specular Map', ''),
                 ('Material - Ink Texture', 'Ink', ''),
                 ('OTHER', 'Other key…', 'Type the property name')]
# switch turned on with a texture slot
USE_SWITCH = {'Material - Specular Map Texture': 'Material - Use Specular Map'}
EMPTY_TEXTURE = 0x2ed7496ad9087e6d          # an empty Handle<T3Texture> slot
# Season Two Blender material slots -> Definitive Series keys
S2_SLOT_KEYS = {0: 'Material - Diffuse Texture', 2: 'Material - Normal Map Texture',
                4: 'Material - Detail Texture'}


def _texture_props_of_material(m):
    """[(key hash, texture hash)] of a Blender material: its Definitive Series material's
    Handle<T3Texture> slots, else its Season Two slots (diffuse / normal / detail)."""
    if 'tt_tds_material' in m:
        ps = P.PropertySet.from_body(bytes.fromhex(m['tt_tds_material']))
        return [(q.key, q.value) for q in ps.all_props() if q.type_name == 'Handle<T3Texture>']
    p = getattr(m, 'ttwd2', None)
    out = []
    if p is not None and p.is_telltale:
        for i, key in S2_SLOT_KEYS.items():
            name = getattr(p, 'tex%d' % i)
            if name:
                out.append((crc64(key), crc64(with_ext(name, 'Handle<T3Texture>'))))
    return out


def set_texture(ps, key_hash, tex_hash, overwrite=True):
    """Sets a Handle<T3Texture> property; returns 'added' / 'replaced' / 'kept'."""
    th = crc64('Handle<T3Texture>')
    for t, props in ps.groups:
        for q in props:
            if q.key == key_hash:
                if not overwrite and q.value != EMPTY_TEXTURE:
                    return 'kept'
                if q.type_name != 'Handle<T3Texture>':
                    props.remove(q)
                    break
                q.value = tex_hash
                return 'replaced'
    grp = next((props for t, props in ps.groups if t == th), None)
    if grp is None:
        grp = []
        ps.groups.append((th, grp))
    grp.append(P.Prop(key_hash, 'Handle<T3Texture>', tex_hash))
    ps.groups = [(t, props) for t, props in ps.groups if props]
    return 'added'


def _set_switch(ps, key_name, value=True):
    k = crc64(key_name)
    for t, props in ps.groups:
        for q in props:
            if q.key == k and q.type_name == 'bool':
                q.value = value
                return True
    return False


class TTWD2_OT_prop_texture(bpy.types.Operator):
    """Add a texture (Handle<T3Texture>) to a slot of this .prop, or merge every texture slot
    of a material .prop file or a Blender material into it"""
    bl_idname = 'object.ttwd2_prop_texture'
    bl_label = 'Add / Merge Textures'
    bl_options = {'REGISTER', 'UNDO'}

    mode: EnumProperty(
        name='Mode',
        items=[('ADD', 'Add texture', 'Set one texture slot'),
               ('MERGE', 'Merge textures', 'Copy every texture slot of another material')],
        default='ADD')
    slot: EnumProperty(name='Slot', items=TEXTURE_SLOTS)
    other_key: StringProperty(name='Property name',
                              description="e.g. 'Material - Emission Texture', or a 16-digit hash")
    texture: StringProperty(
        name='Texture', subtype='FILE_PATH',
        description='A .d3dtx file, or a texture name (extension optional) / 16-digit hash. '
                    'Empty: clear the slot')
    copy_file: BoolProperty(
        name='Copy texture next to the .prop', default=True,
        description='Copy the .d3dtx next to the .prop (a Season Two texture is converted to '
                    'the Definitive Series format for a material .prop)')
    source: EnumProperty(
        name='From',
        items=[('FILE', 'Material .prop file', ''), ('MATERIAL', 'Blender material', '')],
        default='FILE')
    filepath: StringProperty(name='Material .prop', subtype='FILE_PATH')
    material: EnumProperty(name='Material', items=lambda s, c: [('', '(choose a material)', '')]
                           + [(m.name, m.name, '') for m in bpy.data.materials
                              if 'tt_tds_material' in m or
                              (getattr(m, 'ttwd2', None) and m.ttwd2.is_telltale)])
    overwrite: BoolProperty(
        name='Replace existing', default=True,
        description='Replace textures already in the slot (empty slots are always filled)')

    @classmethod
    def poll(cls, context):
        return _prop_owner(context) is not None

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=440)

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'mode', expand=True)
        if self.mode == 'ADD':
            lay.prop(self, 'slot')
            if self.slot == 'OTHER':
                lay.prop(self, 'other_key')
            lay.prop(self, 'texture')
            lay.prop(self, 'copy_file')
        else:
            lay.prop(self, 'source', expand=True)
            lay.prop(self, 'filepath' if self.source == 'FILE' else 'material')
        lay.prop(self, 'overwrite')

    def execute(self, context):
        o = _prop_owner(context)
        notes = []
        ps = build_propertyset(o, notes)
        meta = json.loads(o['tt_prop_meta'])
        prop_dir = os.path.dirname(meta.get('source', '') or '')
        counts = {'added': 0, 'replaced': 0, 'kept': 0}
        if self.mode == 'ADD':
            key = self.slot if self.slot != 'OTHER' else self.other_key.strip()
            if not key:
                self.report({'ERROR'}, 'Type the property name of the slot')
                return {'CANCELLED'}
            is_hex = len(key) == 16 and all(c in '0123456789abcdefABCDEF' for c in key)
            khash = int(key, 16) if is_hex else crc64(key)
            if not is_hex and khash not in KEY_NAMES:
                learn_key_name(key)
            text = self.texture.strip()
            path = bpy.path.abspath(text) if text else ''
            if text and os.path.isfile(path):
                name = os.path.basename(path)
                if self.copy_file and prop_dir and os.path.isdir(prop_dir):
                    try:
                        name = os.path.basename(self._copy(path, prop_dir, ps.version >= 2))
                    except Exception as ex:
                        notes.append('Texture not copied: %s' % ex)
                elif self.copy_file:
                    notes.append('The .prop has no folder yet (export it first): texture not '
                                 'copied')
                thash = crc64(name)
            elif text:
                thash = hash_of(text, 'Handle<T3Texture>')
            else:
                thash = EMPTY_TEXTURE
            counts[set_texture(ps, khash, thash, self.overwrite)] += 1
            if thash != EMPTY_TEXTURE and key in USE_SWITCH and \
                    _set_switch(ps, USE_SWITCH[key], True):
                notes.append("'%s' turned on" % USE_SWITCH[key])
        else:
            try:
                if self.source == 'FILE':
                    src = P.PropertySet.from_file(bpy.path.abspath(self.filepath))
                    pairs = [(q.key, q.value) for q in src.all_props()
                             if q.type_name == 'Handle<T3Texture>']
                else:
                    m = bpy.data.materials.get(self.material)
                    if m is None:
                        raise ValueError('Choose a material')
                    pairs = _texture_props_of_material(m)
            except Exception as ex:
                self.report({'ERROR'}, str(ex))
                return {'CANCELLED'}
            if not pairs:
                self.report({'ERROR'}, 'The source has no texture slots')
                return {'CANCELLED'}
            for k, v in pairs:
                counts[set_texture(ps, k, v, self.overwrite)] += 1
                name = KEY_NAMES.get(k, '')
                if v != EMPTY_TEXTURE and name in USE_SWITCH:
                    _set_switch(ps, USE_SWITCH[name], True)
        store_propertyset(o, ps, build_name_map(prop_dir or None), meta.get('source', ''))
        for t in notes:
            self.report({'WARNING'}, t)
        self.report({'INFO'}, 'Textures: %(added)d added, %(replaced)d replaced, '
                              '%(kept)d kept' % counts)
        return {'FINISHED'}

    @staticmethod
    def _copy(path, folder, definitive):
        """Puts the texture in the .prop's folder; returns its new path."""
        import shutil
        from . import tds_texture as TT
        dst = os.path.join(folder, os.path.basename(path))
        if os.path.abspath(dst) == os.path.abspath(path):
            return dst
        if definitive and TT.is_season2_texture(path):
            return TT.convert_file(path, folder)[0]
        shutil.copyfile(path, dst)
        return dst


class TTWD2_OT_prop_export(bpy.types.Operator):
    """Write Telltale properties to a .prop file: those of the active object (or its armature),
    or a new set built from the selected armature. Season Two (5VSM) or Definitive Series
    (6VSM) format, including 6VSM character props for The Walking Dead: The Telltale
    Definitive Series"""
    bl_idname = 'export_scene.telltale_twd2_prop'
    bl_label = 'Export TWD S2 / Definitive (.prop)'
    bl_options = {'PRESET'}
    filename_ext = '.prop'
    filepath: StringProperty(subtype='FILE_PATH')
    filter_glob: StringProperty(default='*.prop', options={'HIDDEN'})

    target_game: EnumProperty(
        name='Game',
        items=GAME_ITEMS,
        default='AUTO',
        description='Format of the written .prop. Automatic keeps an imported .prop\'s game, '
                    'or follows the Definitive Series meshes of the character')

    update_references: BoolProperty(
        name='Update file references',
        description="Before writing, point 'Skeleton File' and 'D3D Mesh List' at the armature "
                    'and the meshes bound to it', default=False)
    create_if_missing: BoolProperty(
        name='Create from armature if needed',
        description='If the selection has no .prop data: use the existing .prop of that name '
                    '(at the export path or next to the imported files) with all its '
                    'properties, or else build a minimal one from the active armature '
                    "('Skeleton File' + 'D3D Mesh List'), which a game character is not "
                    'complete with', default=True)

    def invoke(self, context, event):
        o = _any_owner(context)
        if not self.filepath:
            if o is not None:
                self.filepath = o.get('tt_prop_name', o.name + '.prop')
            elif context.object is not None:
                stem = context.object.get('tt_skl_name')
                stem = os.path.splitext(stem)[0] if stem else context.object.name
                self.filepath = stem + '.prop'
            else:
                self.filepath = 'new.prop'
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        explicit = _game_choice(self.target_game)
        o = _any_owner(context)
        target = detect_game(context, o) if explicit == 'AUTO' else explicit
        created = False
        if o is None:
            a = context.object
            if a is not None and a.type != 'ARMATURE' and a.parent is not None \
                    and a.parent.type == 'ARMATURE':
                a = a.parent
            if not self.create_if_missing or a is None or a.type != 'ARMATURE':
                self.report({'ERROR'}, 'Nothing to export: import a .prop, or select an '
                                       'armature (Object Properties > Telltale .prop > New)')
                return {'CANCELLED'}
            fn = os.path.basename(bpy.path.ensure_ext(self.filepath, '.prop'))
            tpl = find_template_prop(fn, self.filepath)
            if tpl:
                # the character's real .prop exists: keep all of its properties
                tps = P.PropertySet.from_file(tpl)
                if explicit == 'AUTO':
                    target = P.game_of_header(tps.header) or target
                store_propertyset(a, tps,
                                  build_name_map(os.path.dirname(tpl), stem=fn[:-5]), tpl)
                a['tt_prop_name'] = fn
                self.report({'INFO'}, 'Based on the existing %s (all its properties kept)'
                            % tpl)
                if self.update_references:
                    notes0 = []
                    sync_references(a, notes0)
                    for t in notes0:
                        self.report({'WARNING'}, t)
            else:
                new_propertyset(a, fn, target)
                sync_references(a)
                created = True
            o = a
        notes = []
        if self.update_references and not created and o.type == 'ARMATURE':
            sync_references(o, notes)
        try:
            ps = build_propertyset(o, notes)
            before = ps.game
            if target == 'TDS':
                # 6VSM with the class table the property types call for. A file with property
                # groups the add-on cannot read keeps the class table it was imported with.
                if before != 'TDS' or not ps.raw_tail_types:
                    ps.set_game('TDS')
            elif ps.is_material:
                notes.append('A material .prop only exists in the Definitive Series; kept '
                             'as 6VSM')
            elif before != 'S2':
                ps.set_game('S2')
            if before and before != ps.game:
                notes.append('Written as %s, not %s' % (
                    'Definitive Series (6VSM)' if ps.game == 'TDS' else 'Season Two (5VSM)',
                    'Definitive Series (6VSM)' if before == 'TDS' else 'Season Two (5VSM)'))
            path = bpy.path.ensure_ext(self.filepath, '.prop')
            ps.save(path)
        except Exception as ex:
            self.report({'ERROR'}, 'Export failed: %s' % ex)
            return {'CANCELLED'}
        for n in notes:
            self.report({'INFO'}, n)
        o['tt_prop_name'] = os.path.basename(path)
        msg = 'Wrote %s (%d properties, %s)' % (
            os.path.basename(path), len(o.ttwd2_props),
            'Definitive Series' if ps.game == 'TDS' else 'Season Two')
        if created:
            msg += (' - NEW MINIMAL property set (only skeleton + meshes). A game character '
                    'needs its other properties (name, colour, animations, phoneme table): '
                    'import its original .prop and edit that instead')
            self.report({'WARNING'}, msg)
        else:
            self.report({'INFO'}, msg)
        return {'FINISHED'}

    def draw(self, context):
        self.layout.prop(self, 'target_game')
        self.layout.prop(self, 'update_references')
        self.layout.prop(self, 'create_if_missing')


# --------------------------------------------------------------------- UI
def _short_type(t):
    return t.replace('DCArray<Handle<', 'List<').replace('Handle<', 'H<')


def _value_summary(it):
    k = it.kind
    if k == 'f32':
        return '%g' % it.v_float
    if k in ('i32', 'u32'):
        return it.v_text or str(it.v_int)
    if k == 'color':
        return '(%s)' % ', '.join('%.2f' % c for c in it.v_color)
    if k == 'vec':
        return '(%s)' % ', '.join('%g' % round(c, 4) for c in list(it.v_vec)[:_vec_len(it.type_name)])
    if k == 'animorchore':
        return ' / '.join(x for x in (it.v_text, it.v_text2) if x) or '-'
    if k in ('materialdata', 'propsetmap'):
        return it.v_text2
    if k.endswith('list'):
        return '%d item(s)' % len(it.v_list)
    return it.v_text


class TTWD2_UL_props(bpy.types.UIList):
    bl_idname = 'TTWD2_UL_props'

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        sp = row.split(factor=0.42, align=True)
        nm = display_name(item)
        sp.label(text=nm, icon='DOT' if item.label or nm != item.key else 'QUESTION')
        sp2 = sp.split(factor=0.38, align=True)
        sp2.label(text=_short_type(item.type_name))
        k = item.kind
        if k == 'bool':
            sp2.prop(item, 'v_bool', text='')
        elif k == 'f32':
            sp2.prop(item, 'v_float', text='')
        elif k in ('string', 'handle', 'symbol', 'u64'):
            sp2.prop(item, 'v_text', text='')
        elif k == 'color':
            sp2.prop(item, 'v_color', text='')
        else:
            sp2.label(text=_value_summary(item))

    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        flt = [self.bitflag_filter_item] * len(items)
        f = self.filter_name.lower()
        if f:
            for i, it in enumerate(items):
                hay = ' '.join([display_name(it), it.key, it.type_name, _value_summary(it),
                                ' '.join(e.value for e in it.v_list)]).lower()
                if f not in hay:
                    flt[i] = 0
        return flt, []


def _draw_value(col, it, idx):
    k = it.kind
    if k == 'bool':
        col.prop(it, 'v_bool', text='Value')
    elif k == 'f32':
        col.prop(it, 'v_float', text='Value')
    elif k in ('i32', 'u32'):
        col.prop(it, 'v_int', text='Value')
    elif k == 'color':
        col.prop(it, 'v_color', text='Value')
    elif k == 'vec':
        row = col.row(align=True)
        for j in range(_vec_len(it.type_name)):
            row.prop(it, 'v_vec', index=j, text='XYZW'[j])
    elif k == 'string':
        col.prop(it, 'v_text', text='Text')
    elif k in _SINGLE_HASH:
        col.prop(it, 'v_text', text='File' if k == 'handle' else 'Value')
        if it.v_text.strip():
            t = with_ext(it.v_text, it.type_name if k == 'handle' else None)
            col.label(text='%s  =  %016x' % (t, hash_of(it.v_text, it.type_name
                                                        if k == 'handle' else None)))
    elif k == 'animorchore':
        col.prop(it, 'v_text', text='Animation')
        col.prop(it, 'v_text2', text='Chore')
    elif k == 'propsetmap':
        col.label(text=it.v_text2, icon='PRESET')
        col.label(text='Preview them in the Telltale States panel; kept as they are on export.')
    elif k == 'materialdata':
        col.label(text=it.v_text2, icon='MATERIAL')
        col.label(text='Compiled shader data: kept as it is (not editable).')
    elif k.endswith('list'):
        row = col.row()
        row.label(text='%d item(s)' % len(it.v_list))
        op = row.operator(TTWD2_OT_prop_list_edit.bl_idname, text='Add', icon='ADD')
        op.index = idx
        op.action = 'ADD'
        for j, e in enumerate(it.v_list):
            r = col.row(align=True)
            r.prop(e, 'value', text='')
            for act, ic in (('UP', 'TRIA_UP'), ('DOWN', 'TRIA_DOWN'), ('REMOVE', 'X')):
                op = r.operator(TTWD2_OT_prop_list_edit.bl_idname, text='', icon=ic)
                op.index = idx
                op.entry = j
                op.action = act


class TTWD2_PT_prop(bpy.types.Panel):
    bl_label = 'Telltale .prop'
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'object'

    @classmethod
    def poll(cls, context):
        return context.object is not None

    def draw(self, context):
        lay = self.layout
        o = _prop_owner(context)
        if o is None:
            lay.label(text='No .prop data on this object.')
            lay.operator(TTWD2_OT_prop_new.bl_idname, icon='ADD')
            lay.label(text='Or import a .prop (File > Import).', icon='INFO')
            return
        meta = json.loads(o['tt_prop_meta'])
        if o is not context.object:
            lay.label(text='Stored on %s' % o.name, icon='ARMATURE_DATA')
        if 'tt_prop_name' in o:
            lay.prop(o, '["tt_prop_name"]', text='File')
        g = prop_game(o)
        lay.label(text='Format: %s' % ('Definitive Series (6VSM)' if g == 'TDS'
                                       else 'Season Two (5VSM)' if g == 'S2' else 'unknown'),
                  icon='FILE')

        box = lay.box()
        row = box.row()
        row.label(text='Parents', icon='LINKED')
        row.operator(TTWD2_OT_prop_parent_edit.bl_idname, text='', icon='ADD').index = -1
        if meta.get('parents_in_list'):
            for j, e in enumerate(o.ttwd2_prop_parents):
                r = box.row(align=True)
                r.prop(e, 'value', text='')
                r.operator(TTWD2_OT_prop_parent_edit.bl_idname, text='', icon='X').index = j
        else:
            box.label(text=', '.join(meta['parents']) or '-')

        row = lay.row(align=True)
        row.operator(TTWD2_OT_prop_sync.bl_idname, icon='FILE_REFRESH')
        row.operator(TTWD2_OT_prop_export.bl_idname, text='Export .prop', icon='EXPORT')
        row = lay.row(align=True)
        row.operator(TTWD2_OT_prop_material.bl_idname, icon='MATERIAL')
        row.operator(TTWD2_OT_prop_texture.bl_idname, icon='TEXTURE')

        row = lay.row()
        row.template_list(TTWD2_UL_props.bl_idname, '', o, 'ttwd2_props', o, 'ttwd2_props_index',
                          rows=8)
        col = row.column(align=True)
        col.operator(TTWD2_OT_prop_add.bl_idname, text='', icon='ADD')
        col.operator(TTWD2_OT_prop_remove.bl_idname, text='', icon='REMOVE')
        col.operator(TTWD2_OT_prop_duplicate.bl_idname, text='', icon='DUPLICATE')
        col.separator()
        col.operator(TTWD2_OT_prop_move.bl_idname, text='', icon='TRIA_UP').direction = 'UP'
        col.operator(TTWD2_OT_prop_move.bl_idname, text='', icon='TRIA_DOWN').direction = 'DOWN'

        it = _active_item(o)
        if it is not None:
            box = lay.box()
            nm = display_name(it)
            r = box.row(align=True)
            r.label(text=nm, icon='PROPERTIES')
            r.operator(TTWD2_OT_prop_rename.bl_idname, text='', icon='GREASEPENCIL')
            if nm == it.key:
                r.operator(TTWD2_OT_prop_identify.bl_idname, text='', icon='VIEWZOOM')
            box.label(text='Key %s' % it.key)
            r = box.row(align=True)
            r.label(text='Type: %s' % it.type_name)
            r.operator(TTWD2_OT_prop_set_type.bl_idname, text='', icon='MODIFIER')
            _draw_value(box.column(), it, o.ttwd2_props_index)

        if meta['raw_tail_types']:
            lay.label(text='%d property group(s) of unknown type kept as-is'
                      % meta['raw_tail_types'], icon='INFO')


classes = (TTWD2_PropListItem, TTWD2_PropItem, TTWD2_UL_props, TTWD2_OT_prop_new,
           TTWD2_OT_prop_add, TTWD2_OT_prop_remove, TTWD2_OT_prop_duplicate, TTWD2_OT_prop_move,
           TTWD2_OT_prop_rename, TTWD2_OT_prop_identify, TTWD2_OT_prop_set_type,
           TTWD2_OT_prop_parent_edit, TTWD2_OT_prop_list_edit, TTWD2_OT_prop_sync,
           TTWD2_OT_prop_material, TTWD2_OT_prop_texture,
           TTWD2_OT_prop_export, TTWD2_PT_prop)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Object.ttwd2_props = CollectionProperty(type=TTWD2_PropItem)
    bpy.types.Object.ttwd2_props_index = IntProperty(default=0)
    bpy.types.Object.ttwd2_prop_parents = CollectionProperty(type=TTWD2_PropListItem)
    try:
        load_key_names()
    except Exception:
        pass


def unregister():
    del bpy.types.Object.ttwd2_prop_parents
    del bpy.types.Object.ttwd2_props_index
    del bpy.types.Object.ttwd2_props
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
