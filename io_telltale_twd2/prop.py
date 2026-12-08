"""Reader/writer for Telltale .prop files (PropertySet): The Walking Dead: Season Two (MSV5)
and The Telltale Definitive Series (MSV6).

  MSV5 / MSV6 header
  u32   version (Season Two character props = 1; Definitive Series = 2)
  u32   flags (0x100 character props / 0x04000000 Definitive Series materials)
  version 1:
    block parents: u32 count, count x u64 hash(parent .prop file name)
    block properties: u32 numTypes,
          numTypes x ( u64 hash(type name), u32 count, count x ( u64 hash(key name), value ) )
  version 2: one block: u32 parent count, parents, u32 numTypes, the type groups

The Definitive Series uses the 6VSM container and version-2 body for both character props
(e.g. sk54_kenny203.prop, flags 0x100, parent character.prop) and material props (flags
0x04000000).  Character props have a three- to five-entry class table (three fixed entries
plus Color and AnimOrChore when those types are used); material props have the twelve-entry
table in MATERIAL_HEADER below, plus Color / AnimOrChore when the material uses them.  `PropertySet.set_game()` writes either game's container, so a prop
can be converted on export without rebuilding its properties.

Definitive Series material props (e.g. sk54_kenny202_body.prop; the meshes embed copies with
two names changed, see tds_material.py) hold:
  bool              Material - Use Specular Map / Use Gloss Map / ...
  Symbol            hash of the material's own .prop file name
  Handle<T3Texture> Material - Diffuse Texture / Normal Map Texture / Detail Texture /
                    Specular Map Texture / Ink Texture / ... (empty = hash 2ed7496ad9087e6d)
  T3MaterialData    Symbol name (= hash of the material name), Symbol runtime-properties name,
                    2 Symbols, u32 domain, block (u32 count, count x (Symbol parameter,
                    Symbol runtime name = hash("<material> - <parameter without 'Material - '>"))),
                    u32 flags, u32 version, block compiled shader data (kept as-is)
  T3MaterialEnlightenPrecomputeParams  2 f32

Value encodings seen in TWD S2 character props:
  bool            1 byte '0' / '1'
  Color           4 f32 (r, g, b, a)
  Vector3         3 f32
  String          u32 length + bytes
  Handle<T>       u64 hash(file name), e.g. Handle<D3DMesh> -> crc64("sk54_kenny202.d3dmesh")
  AnimOrChore     block Handle<Animation> + block Handle<Chore>  (each: u32 12 + u64)
  DCArray<Handle<T>>  u32 count + count x u64   (e.g. 'D3D Mesh List': head/body variants)
  Map<String,PropertySet,less<String>>  u32 count, count x (String name, nested PropertySet:
                  u32 version 2, u32 flags, block(u32 parent count, parents, u32 type count,
                  type groups)). Character props use it as 'States' (see StateSet).
Type and key names are CRC-64 hashes; unknown value types stop structured parsing and the
rest of the property block is kept as raw bytes so the file still round-trips exactly.
"""
import struct

from .binio import Reader, Writer, read_msv_header, build_msv5_header
from .hashdb import crc64

_RESOURCE_TYPES = [
    'D3DMesh', 'Skeleton', 'PropertySet', 'D3DTexture', 'T3Texture', 'Chore', 'Animation',
    'PhonemeTable', 'Rules', 'Font', 'WalkBoxes', 'Scene', 'Dlg', 'LanguageResource',
    'AudioData', 'SoundData', 'ParticleProperties', 'Style', 'StyleGuide', 'LuaScript',
    'InverseKinematics', 'BlendGraph', 'BlendGraphManager', 'LanguageDB', 'D3DMeshList',
    'LightProbeData', 'SoundBankWaveMap', 'ActorAgentMapper', 'InputMapper', 'Cursor',
    'EventStorage', 'SoundEventSnapshotData', 'SoundReverbDefinition', 'DialogResource',
    'StyleIdleTransitionsRes', 'TransitionMap', 'PhysicsData', 'Agent', 'T3OverlayData',
    'FootSteps', 'LipSync', 'LipSync2', 'ChoreAnimation', 'SkeletonPoseValue',
]

# value type name -> (kind, fixed size)
_TYPES = {
    'bool': ('bool', 1),
    'float': ('f32', 4),
    'int': ('i32', 4),
    'long': ('i32', 4),
    'uint': ('u32', 4),
    'unsigned int': ('u32', 4),
    'unsigned __int64': ('u64', 8),
    'Symbol': ('symbol', 8),
    'Color': ('color', 16),
    'Vector2': ('vec', 8),
    'Vector3': ('vec', 12),
    'Vector4': ('vec', 16),
    'Quaternion': ('vec', 16),
    'String': ('string', None),
    'AnimOrChore': ('animorchore', None),
    'T3MaterialData': ('materialdata', None),
    'T3MaterialEnlightenPrecomputeParams': ('vec', 8),
}
for _r in _RESOURCE_TYPES:
    _TYPES['Handle<%s>' % _r] = ('handle', 8)
    _TYPES['DCArray<Handle<%s>>' % _r] = ('handlelist', None)
_TYPES['DCArray<Symbol>'] = ('symbollist', None)
# 'States' in character props (e.g. sk54_kenny203.prop): state name -> a small PropertySet of
# overrides applied while the agent is in that state, e.g. 'guts' ->
# {'sk54_kenny202_body - Diffuse Texture': Handle<T3Texture> sk54_kenny203_bodyGuts.d3dtx}
_TYPES['Map<String,PropertySet,less<String>>'] = ('propsetmap', None)
_TYPES['DCArray<String>'] = ('stringlist', None)
_TYPES['DCArray<float>'] = ('floatlist', None)
_TYPES['DCArray<int>'] = ('intlist', None)

TYPE_BY_HASH = {crc64(name): name for name in _TYPES}
HASH_BY_TYPE = {name: crc64(name) for name in _TYPES}

# Property names recovered so far (the rest are shown as hashes; users can add more in the
# editor, which saves them to PropKeys.txt)
KNOWN_KEYS = ['D3D Mesh', 'D3D Mesh List', 'Skeleton File', 'States', 'Current State', 'Phoneme Table', 'Extents Max',
              'Extents Min',
              # Definitive Series materials
              'Material - Diffuse Texture', 'Material - Normal Map Texture',
              'Material - Detail Texture', 'Material - Specular Map Texture',
              'Material - Ink Texture', 'Material - Use Specular Map',
              'Material - Use Gloss Map', 'Material - Enlighten Precompute']
KEY_BY_HASH = {crc64(k): k for k in KNOWN_KEYS}

# Parent property sets seen in TWD S2 character props
KNOWN_PARENTS = ['character.prop']

# File extension of each resource type, used to hash a handle typed without one
EXT_BY_RESOURCE = {
    'D3DMesh': '.d3dmesh', 'Skeleton': '.skl', 'PropertySet': '.prop', 'D3DTexture': '.d3dtx',
    'T3Texture': '.d3dtx', 'Chore': '.chore', 'Animation': '.anm', 'PhonemeTable': '.ptable',
    'Scene': '.scene', 'Dlg': '.dlog', 'LuaScript': '.lua', 'Font': '.font',
    'WalkBoxes': '.wbox', 'Rules': '.rules', 'Style': '.style', 'StyleGuide': '.sg',
    'AudioData': '.wav', 'LanguageResource': '.lang', 'LanguageDB': '.langdb',
    'D3DMeshList': '.d3dmeshlist', 'LightProbeData': '.lpd', 'InverseKinematics': '.ik',
    'BlendGraph': '.bgh', 'BlendGraphManager': '.bgm', 'Agent': '.agent',
    'SkeletonPoseValue': '.spv', 'ParticleProperties': '.particle',
}

# Header of a TWD S2 .prop (class table is the same for every character prop); used when a
# property set is created from scratch
DEFAULT_HEADER = bytes.fromhex(
    '3556534d41010000000000000000000005000000d2159f6b4fdc75cd2a08efe24116d779b93c2884'
    'ad4e39dab09fd86334024f00d3f37284ab623d76f76267c19a5364565427029a52e0b4a5548662cd')


def resource_of(type_name):
    """'Handle<D3DMesh>' / 'DCArray<Handle<D3DMesh>>' -> 'D3DMesh', else None."""
    t = type_name
    if t.startswith('DCArray<') and t.endswith('>'):
        t = t[8:-1]
    if t.startswith('Handle<') and t.endswith('>'):
        return t[7:-1]
    return None


def type_names():
    """All value types the reader/writer understand, simple types first."""
    simple = [t for t in _TYPES if not t.startswith(('Handle<', 'DCArray<'))]
    handles = sorted(t for t in _TYPES if t.startswith('Handle<'))
    lists = sorted(t for t in _TYPES if t.startswith('DCArray<'))
    return simple + handles + lists


class MaterialData:
    """T3MaterialData value of a Definitive Series material (compiled shaders kept raw)."""

    def __repr__(self):
        return 'MaterialData(%016x, %d runtime properties)' % (self.name, len(self.runtime))

    def copy(self):
        m = MaterialData()
        m.__dict__.update(self.__dict__)
        m.runtime = [list(x) for x in self.runtime]
        return m


class StateSet:
    """One entry of a Map<String, PropertySet>: a name and its nested PropertySet, kept as
    the exact bytes (written back unchanged) with its properties decoded where the types are
    known: overrides = [(type name or hash, key hash, value)]."""

    def __init__(self, name, raw):
        self.name = name
        self.raw = raw
        self.parents = []
        self.overrides = []
        try:
            r = Reader(raw, 0)
            r.u32()
            r.u32()
            bend = r.p + r.u32()
            self.parents = [r.u64() for _ in range(r.u32())]
            for _ in range(r.u32()):
                th = r.u64()
                tname = TYPE_BY_HASH.get(th)
                n = r.u32()
                if tname is None:
                    break
                for _ in range(n):
                    k = r.u64()
                    self.overrides.append((tname, k, _read_value(r, tname)))
        except Exception:
            pass

    def __repr__(self):
        return 'StateSet(%r, %d overrides)' % (self.name, len(self.overrides))


class Prop:
    """One property: key hash, type name (or None if unknown), python value."""

    def __init__(self, key, type_name, value):
        self.key = key
        self.type_name = type_name
        self.value = value

    def __repr__(self):
        return 'Prop(%016x, %s, %r)' % (self.key, self.type_name, self.value)


def _read_value(r, type_name):
    kind, size = _TYPES[type_name]
    if kind == 'bool':
        return r.u8() == 0x31
    if kind == 'f32':
        return r.f32()
    if kind == 'i32':
        return r.i32()
    if kind == 'u32':
        return r.u32()
    if kind in ('u64', 'symbol', 'handle'):
        return r.u64()
    if kind in ('color', 'vec'):
        return r.fs(size // 4)
    if kind == 'string':
        return r.string()
    if kind in ('handlelist', 'symbollist'):
        n = r.u32()
        return [r.u64() for _ in range(n)]
    if kind == 'stringlist':
        n = r.u32()
        return [r.string() for _ in range(n)]
    if kind == 'floatlist':
        n = r.u32()
        return [r.f32() for _ in range(n)]
    if kind == 'intlist':
        n = r.u32()
        return [r.i32() for _ in range(n)]
    if kind == 'animorchore':
        a = r.block()
        c = r.block()
        return [struct.unpack_from('<Q', a, 0)[0] if len(a) >= 8 else 0,
                struct.unpack_from('<Q', c, 0)[0] if len(c) >= 8 else 0]
    if kind == 'propsetmap':
        out = []
        for _ in range(r.u32()):
            name = r.string()
            start = r.p
            r.u32()                                  # version
            r.u32()                                  # flags
            r.p += r.peek_u32()                      # block
            out.append(StateSet(name, bytes(r.d[start:r.p])))
        return out
    if kind == 'materialdata':
        v = MaterialData()
        v.name, v.runtime_name, v.legacy_texture, v.legacy_blend = [r.u64() for _ in range(4)]
        v.domain = r.u32()
        b = r.block()
        n = struct.unpack_from('<I', b, 0)[0]
        v.runtime = [list(struct.unpack_from('<QQ', b, 4 + 16 * i)) for i in range(n)]
        v.flags = r.u32()
        v.version = r.u32()
        v.compiled = r.raw(r.peek_u32())
        return v
    raise ValueError(type_name)


def _write_value(w, type_name, v):
    kind, size = _TYPES[type_name]
    if kind == 'bool':
        w.u8(0x31 if v else 0x30)
    elif kind == 'f32':
        w.f32(v)
    elif kind == 'i32':
        w.i32(int(v))
    elif kind == 'u32':
        w.u32(int(v))
    elif kind in ('u64', 'symbol', 'handle'):
        w.u64(int(v))
    elif kind in ('color', 'vec'):
        w.fs([float(x) for x in v][:size // 4])
    elif kind == 'string':
        w.string(v)
    elif kind in ('handlelist', 'symbollist'):
        w.u32(len(v))
        for x in v:
            w.u64(int(x))
    elif kind == 'stringlist':
        w.u32(len(v))
        for x in v:
            w.string(x)
    elif kind == 'floatlist':
        w.u32(len(v))
        for x in v:
            w.f32(x)
    elif kind == 'intlist':
        w.u32(len(v))
        for x in v:
            w.i32(int(x))
    elif kind == 'animorchore':
        w.block(struct.pack('<Q', int(v[0])))
        w.block(struct.pack('<Q', int(v[1])))
    elif kind == 'propsetmap':
        w.u32(len(v))
        for st in v:
            w.string(st.name)
            w.raw(st.raw)
    elif kind == 'materialdata':
        for x in (v.name, v.runtime_name, v.legacy_texture, v.legacy_blend):
            w.u64(x)
        w.u32(v.domain)
        w.block(struct.pack('<I', len(v.runtime)) +
                b''.join(struct.pack('<QQ', a, b) for a, b in v.runtime))
        w.u32(v.flags)
        w.u32(v.version)
        w.raw(v.compiled)
    else:
        raise ValueError(type_name)


class PropertySet:
    def __init__(self):
        self.header = DEFAULT_HEADER
        self.version = 1
        self.flags = 0x100
        self.parents = []          # u64 hashes of parent .prop files
        self.groups = []           # [(type_hash, [Prop, ...])]
        self.raw_tail = b''        # unparsed remainder of the property block (unknown types)
        self.raw_tail_types = 0    # how many type groups the raw tail holds
        self.tail = b''            # bytes after the property block

    @property
    def game(self):
        """'S2' or 'TDS' (None when the header is missing)."""
        return game_of_header(self.header)

    @property
    def is_material(self):
        return (self.material_data() is not None
                or bool(self.flags & TDS_MATERIAL_FLAGS))

    @classmethod
    def new(cls, game='S2'):
        """An empty property set in either game's container format."""
        ps = cls()
        ps.set_game(game)
        return ps

    def set_game(self, game):
        """Write this property set in Season Two or Definitive Series format.

        Character props become a 6VSM / version-2 property set for the Definitive Series and
        a 5VSM / version-1 one for Season Two. Material property sets (T3MaterialData) only
        exist in the Definitive Series and keep their material header. Returns the new game.
        """
        tds = str(game or '').strip().lower() in ('tds', 'ds', 'definitive',
                                                  'definitive series', '6vsm')
        if self.is_material:
            self.version = 2
            self.flags = TDS_MATERIAL_FLAGS
            self.header = tds_material_header(self.groups)
            return 'TDS'
        if tds:
            self.version = TDS_CHARACTER_VERSION
            self.flags = TDS_CHARACTER_FLAGS
            self.header = tds_character_header(self.groups)
            return 'TDS'
        self.version = 1
        self.flags = 0x100
        self.header = DEFAULT_HEADER
        return 'S2'

    @classmethod
    def from_file(cls, path):
        with open(path, 'rb') as f:
            return cls.from_bytes(f.read())

    @classmethod
    def from_bytes(cls, data):
        ps = cls()
        hdr, start, ds, dbg, asz, _ver = read_msv_header(data)
        ps.header = hdr
        r = Reader(data, start)
        ps.version = r.u32()
        ps.flags = r.u32()
        if ps.version >= 2:
            # one block: parents, then the property groups
            bstart = r.p
            bend = bstart + r.u32()
            n = r.u32()
            ps.parents = [r.u64() for _ in range(n)]
        else:
            pb = r.block()
            n = struct.unpack_from('<I', pb, 0)[0]
            ps.parents = list(struct.unpack_from('<%dQ' % n, pb, 4))
            bstart = r.p
            bsize = r.u32()
            bend = bstart + bsize
        ntypes = r.u32()
        for ti in range(ntypes):
            gstart = r.p
            th = r.u64()
            cnt = r.u32()
            tname = TYPE_BY_HASH.get(th)
            if tname is None:
                # unknown value encoding: keep everything from here raw
                r.p = gstart
                ps.raw_tail = bytes(data[gstart:bend])
                ps.raw_tail_types = ntypes - ti
                r.p = bend
                break
            props = []
            for _ in range(cnt):
                k = r.u64()
                props.append(Prop(k, tname, _read_value(r, tname)))
            ps.groups.append((th, props))
        if r.p != bend:
            raise ValueError('PropertySet block did not parse cleanly')
        ps.tail = bytes(data[r.p:])
        return ps

    def all_props(self):
        for th, props in self.groups:
            for p in props:
                yield p

    def to_bytes(self):
        w = Writer()
        w.u32(self.version)
        w.u32(self.flags)
        if self.version >= 2:
            b = w.begin_block()
            w.u32(len(self.parents))
            for x in self.parents:
                w.u64(x)
        else:
            w.block(struct.pack('<I%dQ' % len(self.parents), len(self.parents), *self.parents))
            b = w.begin_block()
        groups = [(th, props) for th, props in self.groups if props]
        w.u32(len(groups) + self.raw_tail_types)
        for th, props in groups:
            w.u64(th)
            w.u32(len(props))
            for p in props:
                w.u64(p.key)
                _write_value(w, p.type_name, p.value)
        w.raw(self.raw_tail)
        w.end_block(b)
        w.raw(self.tail)
        body = w.bytes()
        if self.header is None:
            raise ValueError('No MSV5 header available (import a .prop first)')
        return build_msv5_header(self.header, len(body)) + body

    def save(self, path):
        with open(path, 'wb') as f:
            f.write(self.to_bytes())

    # -------------------------------------------------- Definitive Series materials
    @classmethod
    def from_body(cls, body, header=None):
        """A material embedded in a Definitive Series mesh (u32 size + property set)."""
        ps = cls.from_bytes(_wrap(header, bytes(body[4:])))
        return ps

    def body(self):
        """The property set as a mesh embeds it (u32 size + data)."""
        d = self.to_bytes()
        nc = struct.unpack_from('<I', d, 16)[0]
        data = d[20 + nc * 12:]
        return struct.pack('<I', len(data) + 4) + data

    def material_data(self):
        for p in self.all_props():
            if p.type_name == 'T3MaterialData':
                return p.value
        return None

    def get(self, key_name):
        h = crc64(key_name)
        for p in self.all_props():
            if p.key == h:
                return p
        return None


# Header of a Definitive Series material .prop (its class table)
MATERIAL_HEADER = bytes.fromhex(
    '3656534d0000000000000000000000000c000000d2159f6b4fdc75cdc9bcf2214116d779'
    'b93c2884bfd62705b09fd86334024f00ffb039b538932f953e74bae2494cdf7d019e621c'
    '6e8ed6bfb717e2b8189f40e2b112fa81d9278367ab7c3e12ff2f30df0c6b781c1fdd24bb'
    'f287f1e0ed180f4a6a0b71a717a161c5fa0c79fad4c148fbf230753d10333510ecacd2f6'
    '88ee2464daa2ab25ed7e909df6ebd0cf7890f6de')

# Definitive Series character .prop class table (from the game's own character props).
# The first three entries are always present; Color and AnimOrChore are added when the file
# uses them (the game's props list between three and five entries this way).
TDS_CLASS_CORE = (
    (0xcd75DC4F6B9F15D2, 0x21F2BCC9),       # PropertySet
    (0x84283CB979D71641, 0x0527D6BF),
    (0x004F023463D89FB0, 0xB539B0FF),       # Symbol
)
TDS_CLASS_BY_TYPE = {
    'Color': (0xC16762F7763D62AB, 0x3514876C),
    'AnimOrChore': (0xA5B4E0529A022754, 0xDC82A3DC),
}
TDS_CHARACTER_VERSION = 2
TDS_CHARACTER_FLAGS = 0x100
TDS_MATERIAL_FLAGS = 0x04000000


def game_of_header(header):
    """'S2' for a 5VSM header, 'TDS' for a 6VSM header, else None."""
    magic = bytes(header or b'')[:4]
    if magic == b'6VSM':
        return 'TDS'
    if magic == b'5VSM':
        return 'S2'
    return None


def is_tds_header(header):
    return game_of_header(header) == 'TDS'


def make_header(magic, classes):
    """MSV/SKV header: magic, three size fields, class count and (hash, u32) classes."""
    h = bytearray(struct.pack('<4sIII', magic, 0, 0, 0))
    h += struct.pack('<I', len(classes))
    for th, aux in classes:
        h += struct.pack('<QI', th, aux)
    return bytes(h)


def _header_classes(header):
    """[(type hash, u32)] of an MSV header's class table."""
    nc = struct.unpack_from('<I', header, 16)[0]
    return [struct.unpack_from('<QI', header, 20 + 12 * i) for i in range(nc)]


def _with_value_classes(classes, groups, at=3):
    """Insert Color / AnimOrChore class entries when the property groups use those types."""
    used = {TYPE_BY_HASH.get(th) for th, _props in groups}
    extra = [TDS_CLASS_BY_TYPE[n] for n in ('Color', 'AnimOrChore') if n in used]
    if extra:
        classes = list(classes[:at]) + extra + list(classes[at:])
    return classes


def tds_character_header(groups=()):
    """The 6VSM character header with a class table matching the property groups."""
    return make_header(b'6VSM', _with_value_classes(TDS_CLASS_CORE, groups))


# Header of an empty Definitive Series character .prop (three-entry class table)
TDS_CHARACTER_HEADER = tds_character_header()

# The material class table is the game's twelve entries, plus Color / AnimOrChore when the
# material uses them (the game's sk54_johnny_hairAlpha.prop has thirteen entries).
TDS_MATERIAL_CLASSES = _header_classes(MATERIAL_HEADER)


def tds_material_header(groups=()):
    return make_header(b'6VSM', _with_value_classes(TDS_MATERIAL_CLASSES, groups))


TDS_MATERIAL_HEADER = tds_material_header()


def _wrap(header, data):
    h = bytearray(header or MATERIAL_HEADER)
    struct.pack_into('<III', h, 4, len(data), 0, 0)
    return bytes(h) + data
