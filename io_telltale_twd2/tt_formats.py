"""Readers for The Walking Dead (Season Two / Definitive Series) .ptable, .chore, .scene and
.style files. Field names are the engine's (as in TelltaleToolLib's type definitions); the
byte layouts were checked against sk54_kenny202.ptable, sk54_idle_kenny200AngryA.chore,
adv_hardwareStoreExterior.scene and KENNY-BODY.style (Definitive Series, MSV6).

PhonemeTable (.ptable), complete:
    String mName, f32 mContributionScaler,
    block Map<Symbol, PhonemeEntry>: u32 count, count x (Symbol phoneme,
        AnimOrChore mAnimation = block(block Handle<Animation> u64, block Handle<Chore> u64),
        f32 mContributionScalar, f32 mTimeScalar)

Chore (.chore): every field below is read; the resource / agent sub-blocks listed as kept are
skipped by their block sizes:
    String mName, Flags mFlags, f32 mLength, i32 mNumResources, i32 mNumAgents,
    block PropertySet mEditorProps, String mChoreSceneFile, i32 mRenderDelay,
    block LocalizeInfo, block DependencyLoader, char mToolProps, block Map mWalkPaths,
    mNumResources x ChoreResource:
        i32 mVersion, Symbol mResName, f32 mResLength, i32 mPriority, Flags mFlags,
        String mResourceGroup, block Handle mhObject (u64 name, u64 type),
        block Animation mControlAnimation (the resource's weight / time curves),
        block DCArray<Block> mBlocks (f32 start, f32 end, char looping, f32 scale),
        8 chars (mbNoPose, mbEmbedded, mbEnabled, mbIsAgentResource, mbViewGraphs,
                 mbViewEmptyGraphs, mbViewProperties, mbViewResourceGroups),
        block PropertySet mResourceProperties, block Map mResourceGroupInclude,
        block AutoActStatus  (kept)
    mNumAgents x ChoreAgent:
        String mAgentName, Flags mFlags, block DCArray<int> mResources,
        block Attachment, block ActorAgentBinding, block Rule mAgentEnabledRule (kept)

Scene (.scene): char mbActive?, String mName, block DCArray<HandleLock<Scene>>
    mReferencedScenes (u64 name, u64 type), block (u32 agent count, agents): each
    AgentInfo = String mAgentName + block PropertySet mAgentSceneProps. From each agent's
    properties the reader takes the parents (property files: the agent's own <name>.prop for
    objects, module_*.prop for cameras / lights ...) and, by key, 'Scene: Location Info'
    (String attached agent, Symbol attached node, block Transform mInitialLocalTransform),
    'Scene Start Visibility' (bool) and 'Scene Transient' (bool). The other properties are
    engine settings (lights, cameras, ...) and are not decoded.

StyleGuide (.style): read as the ordered list of named entries (palette classes, palettes,
    palette groups; String blocks) with the animations / chores each refers to (AnimOrChore
    blocks: idle, talking idle, mumble mouth, transitions, acting resources). Weights,
    ranges and flags are not decoded.
"""

import os
import struct

from .hashdb import crc64
from .tt_meta import R, default_section, folder_names, name_of

T_ANIMATION = 0x774cfa08ca715d06
T_CHORE = 0x72b05ee52ab65857
T_SCENE = 0xf5302008e0012d0a
TYPE_NAMES = {T_ANIMATION: 'Animation', T_CHORE: 'Chore', T_SCENE: 'Scene',
              0xbc6b9f28cc33a947: 'Procedural_LookAt'}

KEY_LOCATION_INFO = 0xCDAB21B527F20135      # 'Scene: Location Info'
KEY_START_POS = 0xA1FB3B4404D8C439          # 'Scene Start Pos'
KEY_START_ROT = 0x53F29BE330D2D613          # 'Scene Start Rot'
KEY_START_VISIBLE = 0x2AA2DE83FB51649C      # 'Scene Start Visibility'
KEY_TRANSIENT = 0xC120B5E7442846DA          # 'Scene Transient'

MODULE_PROPS = ['module_camera.prop', 'module_env_light.prop']


def _read(path):
    with open(path, 'rb') as f:
        return f.read()


# ------------------------------------------------------------------ PhonemeTable
class PhonemeTable:
    def __init__(self):
        self.name = ''
        self.contribution = 1.0
        self.entries = []     # dicts: phoneme, anim, chore, contribution, time_scale

    @classmethod
    def from_file(cls, path):
        return cls.from_bytes(_read(path))

    @classmethod
    def from_bytes(cls, data):
        t = cls()
        s, e = default_section(data)
        r = R(data, s, e)
        t.name = r.string_block()
        t.contribution = r.f32()
        bs, be = r.block()
        m = r.sub(bs, be)
        for _ in range(m.u32()):
            ph = m.u64()
            a0, a1 = m.block()
            a = m.sub(a0, a1)
            h0, h1 = a.block()
            c0, c1 = a.block()
            anim = struct.unpack_from('<Q', data, h0)[0] if h1 - h0 >= 8 else 0
            chore = struct.unpack_from('<Q', data, c0)[0] if c1 - c0 >= 8 else 0
            t.entries.append({'phoneme': ph, 'anim': anim, 'chore': chore,
                              'contribution': m.f32(), 'time_scale': m.f32()})
        return t


# Phoneme names used by Telltale lip sync (resolved by CRC; unknown ones stay as hashes)
PHONEMES = ['AI', 'E', 'O', 'U', 'WQ', 'MBP', 'FV', 'L', 'etc', 'rest', 'CDGKNRSThYZ',
            'ShChJ', 'Th', 'CDGKNRSYZ', 'ShCh', 'Sh', 'R', 'W', 'OO', 'EE', 'Ah', 'Oh',
            'Ee', 'Oo', 'Mbp', 'Fv', 'Ai', 'Wq', 'L_Th', 'Ch_J_Sh', 'C_D_G_K_N_R_S_Th_Y_Z',
            'M_B_P', 'F_V', 'W_Q', 'A_I', 'Rest', 'Etc', 'CDGKNRSTHYZ', 'CHJSH', 'Thdlnr',
            'kg', 'sz', 'ee', 'oo', 'ah', 'oh', 'mbp', 'fv', 'l', 'u', 'o', 'e', 'ai', 'wq']
PHONEME_NAMES = {}
for _n in PHONEMES:
    PHONEME_NAMES.setdefault(crc64(_n), _n)


# ------------------------------------------------------------------ Chore
class Chore:
    def __init__(self):
        self.name = ''
        self.flags = 0
        self.length = 0.0
        self.scene_file = ''
        self.render_delay = 0
        self.resources = []
        self.agents = []

    @classmethod
    def from_file(cls, path):
        return cls.from_bytes(_read(path))

    @classmethod
    def from_bytes(cls, data):
        from .anm import Animation
        c = cls()
        s, e = default_section(data)
        r = R(data, s, e)
        c.name = r.string_block()
        c.flags = r.u32()
        c.length = r.f32()
        nres = r.i32()
        nag = r.i32()
        r.block()                                   # mEditorProps
        c.scene_file = r.string_block()
        c.render_delay = r.i32()
        r.block()                                   # mSynchronizedToLocalization
        r.block()                                   # mDependencies
        r.u8()                                      # mToolProps
        r.block()                                   # mWalkPaths
        for _ in range(nres):
            res = {'version': r.i32(), 'name': r.u64(), 'length': r.f32(),
                   'priority': r.i32(), 'flags': r.u32(), 'group': r.string_block()}
            h0, h1 = r.block()
            res['object'] = struct.unpack_from('<Q', data, h0)[0] if h1 - h0 >= 8 else 0
            res['type'] = struct.unpack_from('<Q', data, h0 + 8)[0] if h1 - h0 >= 16 else 0
            a0, a1 = r.block()                      # mControlAnimation
            try:
                res['control'] = Animation.parse_body(data, a0, a1)
            except Exception:
                res['control'] = None
            b0, b1 = r.block()
            b = r.sub(b0, b1)
            res['blocks'] = []
            for _ in range(b.u32()):
                st, en = b.f32(), b.f32()
                loop = b.bool()
                res['blocks'].append({'start': st, 'end': en, 'looping': loop,
                                      'scale': b.f32()})
            names = ('no_pose', 'embedded', 'enabled', 'agent_resource', 'view_graphs',
                     'view_empty_graphs', 'view_properties', 'view_resource_groups')
            for nm in names:
                res[nm] = r.bool()
            r.block()                               # mResourceProperties
            r.block()                               # mResourceGroupInclude
            r.block()                               # mAAStatus
            if res['embedded']:
                # the embedded object follows: its type CRC, then its data (a
                # Procedural_LookAt is 8 more bytes); other kinds: up to the next resource /
                # agent
                res['embedded_type'] = r.u64()
                if res['embedded_type'] == 0xbc6b9f28cc33a947:
                    r.p += 8
                else:
                    r.p = _next_record(data, r.p, e, len(c.resources) + 1 < nres)
            c.resources.append(res)
        for _ in range(nag):
            ag = {'name': r.string_block(), 'flags': r.u32()}
            i0, i1 = r.block()
            n = struct.unpack_from('<I', data, i0)[0]
            ag['resources'] = list(struct.unpack_from('<%di' % n, data, i0 + 4))
            r.block()                               # mAttachment
            r.block()                               # mAABinding
            r.block()                               # mAgentEnabledRule
            c.agents.append(ag)
        if r.p != e:
            raise ValueError('Chore did not parse to the end (%d bytes left)' % (e - r.p))
        return c


def _next_record(data, p, e, resource_next):
    """Offset of the next chore resource (i32 version 1-9, Symbol, f32 length) or agent
    (String block) after an embedded object of unknown layout."""
    while p + 16 <= e:
        if resource_next:
            v = struct.unpack_from('<i', data, p)[0]
            ln = struct.unpack_from('<f', data, p + 12)[0]
            if 1 <= v <= 9 and 0.0 <= ln < 1e5:
                return p
        else:
            size, n = struct.unpack_from('<II', data, p)
            if size == 8 + n and 0 < n < 80 and \
                    all(32 <= ch < 127 for ch in data[p + 8:p + 8 + n]):
                return p
        p += 1
    return e


# ------------------------------------------------------------------ Scene
class SceneAgent:
    def __init__(self, name):
        self.name = name
        self.parents = []
        self.attach_to = ''
        self.attach_node = 0
        self.rot = (0.0, 0.0, 0.0, 1.0)     # x, y, z, w (Telltale space)
        self.pos = (0.0, 0.0, 0.0)
        self.visible = True
        self.transient = False


class Scene:
    def __init__(self):
        self.name = ''
        self.referenced = []        # (name CRC, type CRC)
        self.agents = []

    @classmethod
    def from_file(cls, path):
        return cls.from_bytes(_read(path))

    @classmethod
    def from_bytes(cls, data):
        sc = cls()
        s, e = default_section(data)
        r = R(data, s, e)
        r.u8()                                      # mbActive ('0')
        sc.name = r.string_block()
        b0, b1 = r.block()
        b = r.sub(b0, b1)
        for _ in range(b.u32()):
            sc.referenced.append((b.u64(), b.u64()))
        a0, a1 = r.block()
        a = r.sub(a0, a1)
        for _ in range(a.u32()):
            ag = SceneAgent(a.string_block())
            p0, p1 = a.block()
            _agent_props(data, p0, p1, ag)
            sc.agents.append(ag)
        return sc

    def agent(self, name):
        for ag in self.agents:
            if ag.name == name:
                return ag
        return None


def _agent_props(data, p0, p1, ag):
    """Parents and the placement keys of an agent's PropertySet (version 2: u32 version,
    u32 flags, block(u32 parent count, parents, u32 type count, type groups))."""
    body = data[p0:p1]
    n = struct.unpack_from('<I', body, 12)[0]
    ag.parents = list(struct.unpack_from('<%dQ' % n, body, 16))

    def find(key):
        i = body.find(struct.pack('<Q', key), 16 + 8 * n)
        return -1 if i < 0 else i + 8

    i = find(KEY_LOCATION_INFO)
    if i >= 0:
        r = R(body, i)
        ag.attach_to = r.string_block()
        ag.attach_node = r.u64()
        t0, t1 = r.block()                          # Transform: quaternion, position
        ag.rot = tuple(struct.unpack_from('<4f', body, t0))
        ag.pos = tuple(struct.unpack_from('<3f', body, t0 + 16))
    i = find(KEY_START_VISIBLE)
    if i >= 0:
        ag.visible = body[i] == 0x31
    i = find(KEY_TRANSIENT)
    if i >= 0:
        ag.transient = body[i] == 0x31


# ------------------------------------------------------------------ StyleGuide
class StyleGuide:
    def __init__(self):
        self.entries = []       # (name, [(anim CRC, chore CRC)])

    @classmethod
    def from_file(cls, path):
        return cls.from_bytes(_read(path))

    @classmethod
    def from_bytes(cls, data):
        sg = cls()
        s, e = default_section(data)
        p = s
        cur = None
        while p + 12 <= e:
            size, n = struct.unpack_from('<II', data, p)
            # String block: size = 8 + length, printable text
            if size == 8 + n and 0 < n < 80 and p + size <= e:
                txt = data[p + 8:p + 8 + n]
                if all(32 <= c < 127 for c in txt):
                    cur = [txt.decode('ascii'), []]
                    sg.entries.append(cur)
                    p += size
                    continue
            # AnimOrChore: block 28 = block 12 Handle<Animation> + block 12 Handle<Chore>
            if size == 28 and n == 12 and p + 28 <= e and \
                    struct.unpack_from('<I', data, p + 16)[0] == 12:
                anim, chore = struct.unpack_from('<Q', data, p + 8)[0], \
                    struct.unpack_from('<Q', data, p + 20)[0]
                if (anim or chore) and cur is not None:
                    cur[1].append((anim, chore))
                p += 28
                continue
            p += 1
        return sg


# ------------------------------------------------------------------ JSON dumps
def describe(path, resolver=None):
    """dict for any of the four formats, names resolved from the file's folder."""
    folder = os.path.dirname(os.path.abspath(path))
    files = folder_names(folder)
    nm = lambda h: name_of(h, files, resolver=resolver)
    low = path.lower()
    if low.endswith('.ptable'):
        t = PhonemeTable.from_file(path)
        return {'type': 'PhonemeTable', 'mName': t.name,
                'mContributionScaler': t.contribution,
                'mAnimations': [{'phoneme': PHONEME_NAMES.get(x['phoneme'],
                                                              '0x%016x' % x['phoneme']),
                                 'mhAnim': nm(x['anim']), 'mhChore': nm(x['chore']),
                                 'mContributionScalar': x['contribution'],
                                 'mTimeScalar': x['time_scale']} for x in t.entries]}
    if low.endswith('.chore'):
        c = Chore.from_file(path)
        return {'type': 'Chore', 'mName': c.name, 'mFlags': c.flags, 'mLength': c.length,
                'mChoreSceneFile': c.scene_file,
                'resources': [{'mResName': nm(x['name']),
                               'mhObject': nm(x['object']),
                               'type': TYPE_NAMES.get(x['type'], '0x%016x' % x['type']),
                               'mResLength': x['length'], 'mPriority': x['priority'],
                               'mbEnabled': x['enabled'], 'mBlocks': x['blocks'],
                               'controlTracks': len(x['control'].values) if x['control']
                               else None} for x in c.resources],
                'agents': [{'mAgentName': a['name'], 'mResources': a['resources']}
                           for a in c.agents]}
    if low.endswith('.scene'):
        sc = Scene.from_file(path)
        mods = {crc64(m): m for m in MODULE_PROPS}
        return {'type': 'Scene', 'mName': sc.name,
                'mReferencedScenes': [nm(h) for h, _t in sc.referenced],
                'agents': [{'mAgentName': a.name,
                            'parents': [name_of(h, files, mods, {crc64(a.name + '.prop'):
                                                                 a.name + '.prop'})
                                        for h in a.parents],
                            'attachedTo': a.attach_to, 'position': a.pos,
                            'rotation': a.rot, 'visible': a.visible,
                            'transient': a.transient} for a in sc.agents]}
    if low.endswith('.style'):
        sg = StyleGuide.from_file(path)
        return {'type': 'StyleGuide',
                'entries': [{'name': n, 'animations': [nm(a) for a, _c in h if a],
                             'chores': [nm(c) for _a, c in h if c]}
                            for n, h in sg.entries]}
    raise ValueError('Not a .ptable / .chore / .scene / .style file')
