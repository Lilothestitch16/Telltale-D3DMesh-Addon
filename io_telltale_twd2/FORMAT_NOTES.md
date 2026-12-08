# The Walking Dead: Season Two / The Telltale Definitive Series – format notes

Reverse-engineering notes behind this add-on. Season Two ("5VSM", MSV5) sections were worked out from
`sk54_kenny202`, the sixteen `sk54_kenny203_*` body/head variants, `sk54_luke_body`, their `.skl`, `.prop` and
`.d3dtx` files. Definitive Series ("6VSM", MSV6) sections come from `sk54_kenny202`, `sk54_luke_body`,
`sk54_kenny203_bodyNoLeftEyeballSlashed`, their skeletons, seven `.prop` files and the textures listed where they
are used. Everything is little-endian. Fields marked *kept* are not understood and are written back as they were
read; items that are guesses rather than checked against game data say so.

**Contents:** container · hashes · Season Two mesh · Season Two UV channels · Season Two textures · skeletons ·
`.prop` · Definitive Series mesh · Definitive Series UV layers and vertex data · Definitive Series materials and
material `.prop` · name derivation (CRC-64 arithmetic) · Definitive Series textures · transparency · ink maps ·
why parts render black (baking) · cross-game mapping · what is still unknown.

## Container (MSV5 / MSV6)

Engine names from `TelltaleMetaHeaderVersion6`:

| Field | Layout |
|---|---|
| mMetaStreamVersion | `5VSM` (Season Two) or `6VSM` (Definitive Series) |
| mDefaultSectionChunkSize | u32 |
| mDebugSectionChunkSize | u32 (0) |
| mAsyncSectionChunkSize | u32 (mesh buffers / texture pixels) |
| mClassNamesLength | u32 N |
| mClassNames | N x (u64 CRC-64 of the type name, u32 version CRC) |

The default section follows the class table; the async section follows the default section; meta header + the three
sizes = the file length (the add-on's JSON dump reports any difference as `bytesLeftInFile`, always 0 for the
samples). Type names are hashed case-insensitively as the bare name: `crc64("D3DMesh")`, `crc64("PropertySet")`,
`crc64("T3MeshData")`, `crc64("Skeleton::Entry")`, `crc64("TRange<float>")`, `crc64("GFXPlatformAttributeParams")`,
`crc64("T3MaterialPassData")` ... 30 of the 32 types in the sample meshes and skeletons are identified this way;
two (`baf342c1fc31c370` in meshes, `86dd6fdd80394ab3` in skeletons) are not. A *block* below is a u32 byte count that
includes itself, then the data.

## Hashes

Telltale symbols are **CRC-64/ECMA-182, non-reflected, initial value 0, no final XOR**, of the lower-cased name
(latin-1). Bone names, texture names (`name.d3dtx`), mesh names, `.prop` keys and type names are all stored this way.
Names are recovered from HashDB files; unknown ones stay as `0x<16 hex digits>` and hash back to themselves.
Because there is no final XOR the hash is affine, which matters for material names (see *Name derivation*).

## Season Two mesh (.d3dmesh, mesh version 14)

| Field | Layout |
|---|---|
| name | block String |
| version | u32 (14) |
| mesh flags | u32 (*kept*) |
| bounds | 6 f32 box + block sphere (centre xyz, radius) |
| triangle sets | block DCArray, see below |
| (unknown blocks) | *kept* |
| bone palettes | block: u32 n, n x (u32 count, count x PaletteEntry) |
| textures | block: per texture slot, u32 count, count x TextureEntry |
| UV scales | 8 f32: one (u, v) pair per UV channel |
| index buffer | u8 `'0'`, u32 format (101 = u16), u32 count, 8 bytes, indices |
| vertex buffer | u32 count, u32 stride, 16 bytes, 12 x (u32 offset, u32 count, u32 type), interleaved data |

**TriangleSet:** u32 flags, u32 palette index, 2 i32, u32 min vertex, u32 max vertex, u32 start index, u32 triangle
count, 6 f32 bbox, block sphere, block int[texture slots] (texture index per slot, -1 = none), block local transforms
(*kept*), u32 index count, 140 bytes of material parameters. In those 140 bytes the add-on reads tint (RGBA), normal
strength, specular flag and parameters, and the alpha mode at offset 96 (0 = opaque, 3 = blended hair cards); the
rest is *kept*.

**PaletteEntry:** u64 bone hash, 6 f32 bbox, block sphere, u32 count. Bounds and count follow the game's rule:
vertices weighted above 0.1, count = triangle corners. Vertex bone indices are **palette slot x 3**.

**TextureEntry:** block u64 hash(`name.d3dtx`), u32 flags, u64 hash(`name`), 6 f32 bbox, block sphere, f32 value.
Texture slots used: 0 = colour, 2 = normal map, 4 = ink (detail).

**Vertex components** (slot: count x type). Types: 1 = f32, 4 = snorm16 (/32767), 5 = unorm16, 8 = u8.

| Slot | Data | Seen as |
|---|---|---|
| 0 | position | 3 x f32 |
| 1 | **UV1** | 2 x snorm16, times the UV scale pair |
| 2 | normal | 3 x snorm16 |
| 3 | bone weights | 4 x unorm16 |
| 4 | bone indices | 4 x u8 (palette slot x 3) |
| 6 | one value 0..1 (= the Definitive Series' colour alpha, see *Cross-game mapping*) | 1 x f32 |
| 7 | tangent (w = handedness) | 4 x snorm16 |
| 8 | second normal (smoothed; outline extrusion) | 3 x snorm16 |
| 9 | **UV2** | 2 x snorm16 (not used by the game meshes) |
| 10 | **UV3** (ink) | 2 x snorm16 |
| 11 | **UV4** | 2 x snorm16 (not used by the game meshes) |

`sk54_kenny203_bodyNoLeftEyeballSlashed`: stride 60, slots 0 1 2 3 4 6 7 8 10. Some kenny203 meshes use a 52-byte
layout without slot 8.

## Season Two UV channels

UV channels are numbered as in Random Talking Bush's 3ds Max importer ("Version 14"). The four (u, v) scale pairs are
stored in the order **UV1, UV4, UV2, UV3**:

| Channel | Vertex slot | Scale pair | Use |
|---|---|---|---|
| UV1 | 1 | 0 | colour and normal map; tangents follow it |
| UV2 | 9 | 2 | empty in the game meshes |
| UV3 | 10 | 3 | ink (detail) texture |
| UV4 | 11 | 1 | empty in the game meshes |

Confirmed: `sk54_kenny203_headNoHatBandaged` has pair 3 = (1.982, 1) and its bandage ink UVs only line up with that
scale. The pairs for UV2 / UV4 are inferred from the order. A UV value is `snorm16 / 32767 x scale`, so tiling UVs
(outside 0..1) get a larger scale; the exporter computes each channel's scale like the game files do.

## Season Two textures (.d3dtx)

After the texture name (`name.d3dtx`): import-name block, f32 import scale, bool, then u32 mip count, width, height,
format. The mip table (16 bytes per mip: u32 mip index, u32 1, u32 size, u32 pitch; smallest mip first) sits before
the async section, which holds the mips in the same order, in standard BCn block layout.

| Format | Meaning |
|---|---|
| 0x10 | 8-bit single channel: ink maps (black lines on white), eyelash masks |
| 0x40 / 0x42 | DXT1 / DXT5 (colour; normal maps are DXT5 with X in blue, Y in alpha, green = specular mask) |
| 0x43 / 0x44 | BC4 / BC5 |

## Skeletons (.skl)

Season Two bone: u64 name hash, u64 parent hash, i32 parent index, 3 f32 local position, 4 f32 local rotation
(x, y, z, w), block transform (identity), 9 f32 translation scales, block resource groups (u32 n, n x (String,
f32)), block bone constraints (below), u32 flags. Positions are parent-relative, Y-up, metres.

The Definitive Series adds, after the parent index, **u64 mirror-bone hash and i32 mirror-bone index**, and stores
resource groups as (u64 hash, f32) instead of (String, f32); `crc64("AG_Root")` matches. Engine names (`SkeletonEntry`):
mJointName, mParentName, mParentIndex, mMirrorBoneName, mMirrorBoneIndex, mLocalPos, mLocalQuat, mRestXform,
mGlobalTranslationScale, mLocalTranslationScale, mAnimTranslationScale, mResourceGroupMembership,
mBoneConstraints, mFlags.

**mBoneConstraints** (48 bytes, identical in every bone seen): block size 48, u32 mBoneType (1), Vector3
mHingeAxis (0, 1, 0), then a block (28) of three `TRange<float>` mAxisRange (min, max per axis, radians; all
-pi..pi). A `Transform` (mRestXform) is a block of 32: quaternion mRot, Vector3 mTrans. Both versions round-trip
byte for byte for every skeleton tested.

## .prop (PropertySet)

| Field | Season Two character props | Definitive Series character props | Definitive Series material props |
|---|---|---|---|
| container | `5VSM` | `6VSM` | `6VSM` |
| version, flags | u32 1, u32 0x100 | u32 2, u32 0x100 | u32 2, u32 0x04000000 |
| parents | block: u32 n, n x u64 | inside the single block below | inside the single block below |
| groups | block: u32 type count, groups | one block: u32 n, n parents, u32 type count, groups | one block: u32 n, n parents, u32 type count, groups |

The 6VSM class table is part of the header: character props use three fixed entries
(`PropertySet`, an internal base class and `Symbol`) plus `Color` and `AnimOrChore` when those
types occur (game props therefore have three to five entries); material props use the
twelve-entry table (`MATERIAL_HEADER` in `prop.py`). The add-on writes the matching table when
it converts a character `.prop` for either game.

A group is u64 type hash, u32 count, count x (u64 key hash, value). Value encodings: bool (1 byte `'0'`/`'1'`),
float, int, Color, Vector2/3/4, Quaternion, String, Symbol (u64), `Handle<...>` (u64 file-name hash),
`DCArray<...>`, AnimOrChore (two blocks), and for materials `T3MaterialData` and
`T3MaterialEnlightenPrecomputeParams` (2 f32). A group of a type the add-on cannot size is kept as raw bytes with
everything after it, so every file still round-trips.

Recovered key names: `D3D Mesh`, `D3D Mesh List`, `Skeleton File`, `Phoneme Table`, `Extents Max`, `Extents Min`,
and for materials `Material - Diffuse Texture`, `Material - Normal Map Texture`, `Material - Detail Texture`,
`Material - Specular Map Texture`, `Material - Ink Texture`, `Material - Use Specular Map`, `Material - Use Gloss
Map`, `Material - Enlighten Precompute`. Character props have the parent `character.prop`.

### Copying material data between .prop files

A material .prop's identity is in three places, all derived from its name (see Name derivation): the Symbol
`crc64("<name>.prop")`, the T3MaterialData name `crc64("<name>")` and runtime-properties name, and each runtime
parameter name `crc64("<name> - <parameter>")`. Copying material data to another .prop renames all three (the add-on's
*Rename to this .prop*); the compiled shader block and parameter list are copied as they are. A mesh's embedded copy
carries the mesh's name prefix in its T3MaterialData name, which is undone first (as for writing a material .prop from
a mesh).

### Character states (`States`)

Character props carry a property **`States`** of type `Map<String,PropertySet,less<String>>`: u32 count, then per
entry a String (u32 length + characters) and a nested PropertySet (u32 version 2, u32 flags, block of parents and type
groups). `sk54_kenny203.prop` (Definitive Series):

| State | Override key (type Handle<T3Texture>) | Texture |
|---|---|---|
| `bloody` | `sk54_kenny202_body - Diffuse Texture` (`7cc26ed2f9a7e88a`) | `sk54_kenny203_bodyCarverBlood.d3dtx` |
| `guts` | `sk54_kenny202_body - Diffuse Texture` | `sk54_kenny203_bodyGuts.d3dtx` |
| `headDamageA` | `sk54_kenny202_head - Diffuse Texture` (`3f3b854f737437af`) | `sk54_kenny203_headOrbitDamageA.d3dtx` |
| `headDamageB` | `sk54_kenny202_head - Diffuse Texture` | `6f656c8ef1644850` (not resolved) |

The override key is the **runtime name** of a material parameter: `sk54_kenny202_body.prop`'s T3MaterialData maps
`Material - Diffuse Texture` (`8648fa82d1dbee1a`) to `7cc26ed2f9a7e88a`. So a state replaces the texture of one slot of
an existing material while the agent is in it, with no change to the mesh. The game's scripts switch states; the
compiled `Episode.lua` of 203 sets a `Current State` property (to `beatUpCarver`) with `AgentSetProperty`, and swaps
whole meshes with `Mesh <name> - Visible` properties (`sk54_kenny203_head` / `sk54_kenny203_headBandaged`).

## Definitive Series mesh (.d3dmesh, mesh version 55)

Field names below are the engine's (`TelltaleD3DMeshHeaderV55`, `T3MeshLOD`, `T3MeshBatch`, `T3MeshMaterial`,
`T3MeshEffectPreload`, `T3GFXBuffer` ...). Every field is parsed and written by name; all sample meshes round-trip
byte for byte.

Default section (`TelltaleD3DMeshHeaderV55`):

| Field | Layout |
|---|---|
| mName | block (u32 length, string) |
| mVersion | u32 55 |
| mToolProps | char `'0'` |
| mLightmapGlobalScale | f32 (1.0) |
| mLightmapTexCoordVersion | u32 |
| mLODParamCRC | u64 |
| mInternalResources | u32 count, count x (u64 resource hash, u64 type hash, block PropertySet version 2): the embedded materials |
| mToolProps | u32 (0) |
| mHasOcclusionData | char `'0'` / `'1'`; `'1'` is followed by a block (*kept*) |
| mT3MeshDataBlockSize | u32, from this field to the start of the async section |
| mLODs | block: u32 count, count x T3MeshLOD |
| mTextures | block: u32 count (empty in every mesh seen) |
| mMaterials | block: u32 count, count x T3MeshMaterial |
| mMaterialOverrides | block: u32 count (empty) |
| mBones | block: u32 count, count x T3MeshBoneEntry (u64 bone hash, 6 f32 bbox, sphere, u32 num verts) |
| mLocalTransforms | block: u32 count, count x (Transform block of 32 bytes, u32 camera-facing type) (empty) |
| mMaterialRequirements | block: [u32 40, u32 8, mPasses, u32 12, channels x2, u32 16, inputs x3] |
| mVertexStreams | block: u32 bitmask, one bit per attribute stream present |
| mBoundingBox, mBoundingSphere | 6 f32, sphere |
| mEndianType | u32 |
| mPositionScale | **3 f32** |
| mPositionWScale | 3 f32 (0 for UN16x4 positions; used by UN10x3_UN2 positions) |
| mPositionOffset | **3 f32** |
| mLightmapTexelAreaPerSurfaceArea | f32 |
| mPropertyKeyBase | u64 |
| mVertexCount | u32 |
| mFlags | u32 (0x21) |
| mMeshPreload | u32 count, count x T3MeshEffectPreload (below) |
| (unknown), (unknown), mVertexCountPerInstance | u32 0, u32 1, u32 0 |
| mIndexBufferCount, mVertexBufferCount, mAttributeCount | u32 each, **in this order** |
| attributes | 5 u32 each: attribute type, GFXPlatformFormat, layer, buffer index, offset in the vertex |
| index buffers, vertex buffers | T3GFXBuffer each: resource usage, format, buffer usage, count, stride |

A sphere is a block of 4 f32 (centre xyz, radius).

Every block size (name, mToolProps, occlusion data, internal resources, mT3MeshDataBlockSize) counts its own 4
bytes; that is the "4 bytes off" noted in the C++ tool's `GetT3MeshDataByteSize`.

**T3MeshLOD:** block of batches (`mBatches[0]`, drawn), block of batches (`mBatches[1]`, shadow), block
mVertexStreams, bbox, sphere, then mFlags, mVertexStateIndex, **mNumPrimitives** (main + shadow triangles),
**mNumBatches** (main + shadow), mVertexStart, **mVertexCount**, lightmap atlas width, atlas height, f32 mPixelSize,
f32 mDistance; then block mBones (u32 count, u64 bone hashes). Vertex bone indices point straight into mBones (no
palettes).

**T3MeshBatch** (one draw call): bbox, sphere, **mBatchUsage** (flags: 1 deformable, 2 deformable single, 4 double
sided, 8 triangle strip; the game files use **3 = every vertex on one bone, 1 = skinned**, so each material is split
into a rigid batch and a skinned batch), mMinVertIndex, mMaxVertIndex, mBaseIndex (0), mStartIndex, mNumPrimitives,
mNumIndices, mTextureIndices (block: up to two i32, -1 ends; empty in the samples), mMaterialIndex,
mAdjacencyStartIndex. Shadow batches repeat the batches of the materials that cast shadows (the eye cover does not),
with their own start indices and adjacency 0.

**T3MeshMaterial** (one per material used): block HandlePropertySet (u64 = mInternalResources hash),
**mBaseMaterialName** (u64 = `crc64` of the material's name, e.g. `crc64("sk54_kenny202_body")`),
mLegacyRenderTextureProperty (u64 0), bbox grown from the origin (min(0, ...), max(0, ...), as the game files have
it), sphere of the material's first batch, mFlags (1).

**T3MeshEffectPreload** (two in each mesh, quality 0 and 1): u32 mEffectQuality, block of entries, u32
mTotalEffectCount. Entry: i32 mEffectType, block mStaticEffectFeatures (3 u32), u64 **mMaterialCRC**, block of
dynamic features (each: block of a u32 feature bit set + u32 priority). The CRCs are those of the **compiled shaders
inside the materials** (the main skin shader and the eye shader in the samples), so a material carrying a shader the
template's own materials do not have is not preloaded; the exporter warns about it.

**GFXPlatformFormat** (attribute and buffer formats, 0-42): None, F32, F32x2, F32x3, F32x4, F16x2, F16x4, S32, U32,
S32x2, U32x2, S32x3, U32x3, S32x4, U32x4, S16, U16, S16x2, U16x2, S16x4, U16x4, SN16, UN16, SN16x2, UN16x2, SN16x4,
UN16x4, S8, U8, S8x2, U8x2, S8x4, U8x4, SN8, UN8, SN8x2, UN8x2, SN8x4, UN8x4, SN10_SN11_SN11, SN10x3_SN2,
UN10x3_UN2, D3DCOLOR. The add-on reads and writes every plain integer / float format generically (SN/UN are
normalised), plus UN10x3_UN2; the samples use UN16x4, UN10x3_UN2, U8x4, SN8x4, UN8x4, F32x2 and U16 (indices).

Async section: index buffer 0 (u16: every batch's triangles, then **6 indices per triangle of edge adjacency**),
index buffer 1 (u16: shadow triangles), then each vertex buffer in turn.

**Adjacency:** for each triangle (a, b, c) the six values are a, x, b, y, c, z, where x is the opposite vertex of the
neighbouring triangle across edge a-b (matched by position over the whole mesh, each edge paired once), or the
triangle's own third vertex on an open edge. This rule reproduces 99% of the game's rows on `sk54_kenny202`.

## Definitive Series UV layers and vertex data

Each vertex attribute has its own buffer.

| Type | Format | Layer | Data |
|---|---|---|---|
| 0 position | 26 UN16x4 | 0 | `value / 65535 x mPositionScale + mPositionOffset` |
| 3 weights | 41 UN10x3_UN2 | 0 | w2 = (bits 0-9 / 1023) / 8 + bits 30-31 / 8, w3 = (bits 10-19 / 1023) / 3, w4 = (bits 20-29 / 1023) / 4, w1 = 1 - the rest; weights largest first |
| 4 bone indices | 32 U8x4 | 0 | index into the LOD's bone list |
| 1 normal | 37 SN8x4 | 0 | /127 |
| 2 tangent | 37 | 0 | w = handedness |
| 1 normal | 37 | 1 | second (smoothed) normal, as Season Two slot 8 |
| 5 colour | 38 UN8x4 | 1 | RGB 0, alpha = per-vertex value |
| 6 UV | 2 F32x2 | 0 | **UV1** |
| 6 UV | 2 F32x2 | 1 | **UV3** (ink) |

UV layers are attribute type 6 with a layer index, stored as plain floats (no scale pair). The game meshes have two;
the add-on uses the Season Two names for both games: layer 0 = UV1, 1 = **UV3 (ink)** (the 3ds Max importer's "Layer 2"),
2 = UV2, 3 = UV4. Without a layer 2 in the file, UV2 starts as a copy of the ink layer and is not written unless
changed. It reads layers 2 and 3 and can write them (an extra buffer of 8 bytes per vertex
each) and sets their mVertexStreams bits (layer k = bit 28 + k, inferred from layers 0 and 1 = bits 28 and 29),
but whether the game reads them is untested. Checked on `sk54_kenny203_bodyNoLeftEyeballSlashed` from both
games: the same two channels (Season Two slots 1 / 10, Definitive layers 0 / 1, both UV1 / UV3); the ink
layer differs from UV1 only on the body; an unchanged re-export keeps every (position, UV1, ink) combination.

## Definitive Series materials and material .prop

Each material in a mesh is a **copy of a material `.prop`** (e.g. `sk54_kenny202_body.prop`), stored as u32 size +
the property set. The copy differs from the `.prop` file only in the two names inside `T3MaterialData` (16 bytes).
A material property set holds:

| Group | Contents |
|---|---|
| bool | `Material - Use Specular Map`, `Material - Use Gloss Map`, two unknown keys |
| Symbol | key `65e66df14691371e`: hash of the material's own `.prop` file name |
| `Handle<T3Texture>` | `Material - Diffuse / Normal Map / Detail / Specular Map / Ink Texture` and four unknown slots; an empty slot is `2ed7496ad9087e6d` |
| `T3MaterialData` | u64 name, u64 runtime-properties name, 2 u64 (0), u32 domain, block (u32 n, n x (u64 parameter key, u64 runtime name)), u32 flags, u32 version, block compiled shader data (*kept*) |
| `T3MaterialEnlightenPrecomputeParams` | 2 f32 (1.0, 0.0) |

The 6207-byte character material has 56 runtime parameters; the eye cover uses a different 3571-byte material with
14. `sk54_kenny202_body.prop` and `sk54_kenny202_hair_alpha.prop` are identical apart from names and textures: the
material does not say whether it is transparent (see *Transparency*).

## Name derivation (CRC-64 arithmetic)

Every name in a material is a hash of text appended to the material's name:

| Stored value | Hash of |
|---|---|
| `.prop` symbol | `"<name>.prop"` |
| `T3MaterialData` name in the `.prop` | `"<name>"` |
| same, in a mesh's copy | `P + "<name>"` (P = a prefix the mesh adds) |
| runtime-properties name | that name's text + 13 characters |
| runtime name of each parameter | `"<name> - <parameter without 'Material - '>"`, e.g. `"sk54_kenny202_body - Diffuse Texture"` |
| mesh material hash | `P' + "<name>.prop"` |
| group's second hash | `"<name>"` |

The prefixes and the 13 characters were not recovered and do not need to be: since the CRC is affine, for any text x
of length L, `crc(A + x) ^ crc(B + x) = crc(A) ^ crc(B)` run through L zero bytes. And the CRC state before a known
ending can be found by running the CRC backwards (each step is invertible: the low byte of the table entry identifies
it). So:

- `crc64(name) = back(.prop symbol, ".prop")` – the material's name hash without knowing the name;
- a mesh's prefix state = `back(copy's name hash, "<name>")` from any one of its materials whose name is known;
- the appended lengths of the 56 runtime parameters were measured by comparing two materials.

Checked: renaming `sk54_kenny202_body.prop` to `sk54_kenny202_head` reproduces `sk54_kenny202_head.prop`'s names;
turning a mesh's copy back into a `.prop` gives `sk54_kenny202_body.prop` and `sk54_luke_body.prop` byte for byte; and
**Luke's head material taken from Luke's mesh and given Kenny's prefix is byte-identical to the copy in Kenny's mesh**,
material hash included.

## Definitive Series textures (.d3dtx, T3Texture version 9)

| Field | Layout |
|---|---|
| version | u32 9 |
| sampler state, platform | 2 blocks |
| name, import name | 2 String blocks |
| import scale, bool | f32, u8 |
| size | u32 mips, width, height, depth, array size, format |
| (fields) | u32 multisample, resource usage, type, 2 u32, swizzle block, f32 specular exponent (8), f32 HDR lightmap scale (6), f32 toon cutoff (-1), **u32 alpha mode**, u32 colour mode, UV offset 2 f32, UV scale 2 f32, 2 empty arrays |
| stream header | u32 region count, u32 0, u32 total size, then per region 6 u32 (face, mip, mip count, size, pitch, slice pitch), smallest mip first |

Mips go down to 4x4 (1024 -> 9 mips). Formats seen: 0x40 DXT1 (opaque colour), 0x42 DXT5 (normal maps, detail maps,
specular, colour with transparency), 0x10 single channel (shared "no ink" detail maps, all 255), 0x44 BC5 (the eye
cover's detail map, all 0). Normal maps keep the Season Two layout (X in blue, Y in alpha); the Definitive Series ones
are half size (512 for a 1024 colour map).

## Transparency

The Definitive Series keeps it in the colour texture, not the material: **alpha mode 0 = none, 1 = alpha test,
2 = blended**. `sk54_kenny202_hair_alpha.d3dtx` is DXT5, mode 2, 87% of pixels partly transparent;
`sk_wdSharedParts_eyesCover.d3dtx` is DXT5, mode 2, alpha 6/255 everywhere (a near-invisible film over the eyes, skin
coloured). Detail, normal and specular maps are also marked 2 but are fully opaque, so the add-on also checks the
pixels. The eyeball (`sk_wdSharedParts_eye_brown200`) is DXT1, mode 0, opaque.

## Ink maps

Season Two ink is **black lines on white** (single channel). The Definitive Series' own ink maps are **white lines on
black** (DXT5, greyscale, 2048x2048 for Kenny's body); converting between them inverts. Shared "no ink" maps
(`env_generic_detail`, `sk_wdSharedParts_eye_brown200_detail`) are single-channel 255 and the eye cover's is BC5
zero: none of them is meant to draw lines, so the add-on only inverts a detail map that is mostly dark.

## Why parts render black (baking)

Season Two may not load a texture the original mesh did not reference: Luke's jeans exported into
`sk54_kenny202.d3dmesh` rendered black or unlit in game even with Luke's `.d3dtx` shipped; the same jeans using Kenny's
textures were lit. The add-on therefore **bakes** such parts into the target's own textures: it finds free space in a
host texture of the target (by FFT placement, moving small host islands with their pixels, then placing islands one
by one, then shrinking to 50%), copies colour, ink and normal-map pixels in (resampling across sizes and inverting ink
between games), and gives the part the host material. The Definitive Series names each material's textures in the
mesh, so baking there is optional and new materials work too. DXT1/DXT5/BC4/BC5 are decoded and DXT1/DXT5 encoded in
numpy (Blender has no Pillow).

## Cross-game mapping

| Season Two | Definitive Series |
|---|---|
| slots 1 / 10 / 9 / 11 (UV1 / UV3 / UV2 / UV4) | UV layers 0 / 1 / 2 / 3 (UV1 / UV3 / UV2 / UV4) |
| slot 6 value | colour layer 1 alpha (averages 0.914 / 0.908 on the same mesh) |
| slot 8 second normal | normal layer 1 |
| triangle sets on bone palettes | batches per material (rigid / skinned), one bone list |
| texture indices per set + 140 material bytes | embedded material `.prop` copies |
| ink black on white, 8-bit | ink white on black, DXT5 |

## Animations (.anm, Animation version 5)

Default section (`Animation::SerializeAsync`):

| Field | Layout |
|---|---|
| mVersion, mFlags, mName, mLength, mAdditiveMask | u32 5, u32, u64 (crc64 of the file name), f32 seconds, f32 |
| mToolProps | char `'0'` |
| | u32 block size, u32 number of value interfaces, u32 value data buffer size, u32 number of value types |
| value types | per type: u64 type CRC, u16 count, u16 version |
| values | each interface's data, grouped by type in the order above |
| | u32 mFlags per interface, u16 (names follow), u64 name per interface |

`sk54_idle_kenny200` has one `CompressedSkeletonPoseKeys2` (type `59d13f814fd13b69`, every animated body bone) and
three `KeyframedValue<Transform>`.

**KeyframedValue<T>**: block (AnimatedValueInterface: block (u64 bone name CRC, u32 flags)), mMinVal, mMaxVal, block
DCArray of samples: f32 mTime, char mbInterpolateToNextKey, u32 mTangentMode (1 stepped, 2 knot, 3 smooth, 4 flat), T
mValue. A Transform is a block of 32: quaternion (x, y, z, w), Vector3. Values are the bone's local (parent-relative)
transform.

**CompressedSkeletonPoseKeys2**: u32 data size, then:

| Offset | Content |
|---|---|
| 0 | 6 x Vector3: min / range of delta translations, delta rotations, absolute translations |
| 72 | f32 time range (2184.5 = 65535 / 30), i32 bone count, i32 sample data size, 4 bytes |
| 88 | 8 bytes |
| 96 | packed samples (u32 words), sample data size bytes |
| | bone count x u64 bone name CRC |
| | one u32 per key to the end, in time order |

Key word: bit 31 delta, bit 30 rotation (else translation), bits 28-29 the dropped quaternion component
(0 = w, 1 = x, 2 = y, 3 = z), bits 16-27 bone, bits 0-15 time (x range / 65535 seconds). Samples are taken from one
shared stream in batches of four per kind: delta translation and delta rotation 4 words (10-11-11 bits), absolute
translation and absolute rotation 8 words (20-22-22 bits, the high bits in the second four). Ranges are scaled by
1/1023, 1/2047, 1/2047 (deltas) and 1/(2^20 - 1), 1/(2^22 - 1), 1/(2^22 - 1) (absolute); absolute rotation components
are `value x sqrt(2) / (2^n - 1) - 1/sqrt(2)` with the dropped one rebuilt as `sqrt(1 - x^2 - y^2 - z^2)` (the
"smallest three"). Delta translations add to the bone's previous key; delta rotations apply as previous x delta.
**Translations are in units of the bone's rest length** (multiply by the length of the skeleton's local position).

Checked against `sk54_kenny202.skl`: every animated bone is in the skeleton; frame 0 of the idle equals the rest pose
on the bones it does not move (arms and shoulders differ: idle vs T-pose); key-to-key rotation steps are at most
0.026. Decoding follows TelltaleChimera (Asil Zogby, MIT); its component swizzle for absolute rotations and its delta
order were found wrong here and corrected by key-to-key continuity.

## Chores (.chore)

`Chore` members, as serialized (non-intrinsic values in blocks):

| Field | Layout |
|---|---|
| mName | String block (`sk54_idle_kenny200AngryA.chore`) |
| mFlags, mLength, mNumResources, mNumAgents | u32, f32 seconds, i32, i32 |
| mEditorProps | block PropertySet |
| mChoreSceneFile | String block (`adv_skunkapeShipBridge.scene`) |
| mRenderDelay | i32 |
| mSynchronizedToLocalization, mDependencies | blocks |
| mToolProps | char |
| mWalkPaths | block Map |
| resources | mNumResources x ChoreResource |
| agents | mNumAgents x ChoreAgent |

**ChoreResource**: i32 mVersion (2), Symbol mResName, f32 mResLength, i32 mPriority, Flags mFlags, String
mResourceGroup, block Handle mhObject (u64 file name CRC, u64 type CRC: Animation `774cfa08ca715d06`, Chore
`72b05ee52ab65857`, Procedural_LookAt `bc6b9f28cc33a947`), block Animation mControlAnimation (an Animation as above:
the resource's contribution / time curves as KeyframedValue<float>), block DCArray<Block> mBlocks (f32 mStartTime, f32
mEndTime, char mbLoopingBlock, f32 mScale), 8 chars (mbNoPose, mbEmbedded, mbEnabled, mbIsAgentResource,
mbViewGraphs, mbViewEmptyGraphs, mbViewProperties, mbViewResourceGroups), block PropertySet mResourceProperties, block
Map mResourceGroupInclude, block AutoActStatus. An embedded resource (mbEmbedded) is followed by its object's type CRC
and data (a Procedural_LookAt: 8 more bytes).

**ChoreAgent**: String mAgentName, Flags, block DCArray<int> mResources (indices into the resources), block
Attachment, block ActorAgentBinding, block Rule.

In the sample: resource 0 is the chore itself, resource 1 the agent (`crc64("Kenny")`), resource 2 the animation
`sk54_idle_kenny200AngryA.anm` (0.7 s), resource 3 a look-at; agents `Kenny` (all four) and `obj_lookAtKenny`.

## Scenes (.scene)

char ('0'), String mName, block DCArray<HandleLock<Scene>> mReferencedScenes (u64 name, u64 type), block: u32 agent
count, then per agent String mAgentName + block PropertySet mAgentSceneProps (version-2 layout, as `.prop`).

The PropertySet's parents name the agent's property file: its own `<agent>.prop` for objects (78 of 408 in the
sample), `module_camera.prop` / `module_env_light.prop` and other module files for cameras and lights, a character
`.prop` for characters. Placement is under fixed keys:

| Key | CRC | Value |
|---|---|---|
| Scene: Location Info | `cdab21b527f20135` | String block attached agent, Symbol attached node, block Transform (quaternion x y z w, position) |
| Scene Start Visibility | `2aa2de83fb51649c` | bool |
| Scene Transient | `c120b5e7442846da` | bool |
| Scene Start Pos / Rot | `a1fb3b4404d8c439` / `53f29be330d2d613` | Vector3 / Quaternion (not in this scene) |

The rest are engine settings (light environments, cameras, render masks …) in types such as LocationInfo, Color and
enums; in PropertySets these are not uniformly block-wrapped (LocationInfo is a String block, a raw Symbol and a
Transform block; Color is four raw floats), so they are not decoded generically.

## Style guides (.style)

`StyleGuide` (UID generator, overridable-property owner, mDefPaletteClassID, mbGeneratesLookAts, mFlags, …) followed by
its `ActingPaletteClass`es: name, palettes (each with ActingResources), accent palettes and palette groups (idle,
talking idle, mumble mouth, transitions in / out). Overridable-property owner blocks carry the flag `0xBEEFF00D`. The
add-on reads the file as the ordered named entries (String blocks) and the `AnimOrChore` blocks (block 28 = block 12
Handle<Animation> + block 12 Handle<Chore>) that follow each; `KENNY-BODY.style` gives 88 entries (`sit`, `Default`,
`handsHips`, `leanRight`, `crouch`, `kneel`, `sitCouch` …).

## Phoneme tables (.ptable)

String mName, f32 mContributionScaler, block Map<Symbol, PhonemeEntry>: u32 count, per entry Symbol phoneme (crc64 of
its name, e.g. `EE`), AnimOrChore mAnimation, f32 mContributionScalar, f32 mTimeScalar. `sk54_kenny202.ptable` has 12.

## Still unknown

- The prefix a mesh adds to material names, and the 13 characters of the runtime-properties name (handled by the
  arithmetic above, not needed).
- Definitive mesh: the two u32 before mVertexCountPerInstance, the meaning of each dynamic-effect feature bit, and
  the occlusion-data layout (no sample has it). Season Two: the four unknown texture slots and two unknown bools.
- The bounding-sphere algorithm (the add-on uses box centre + farthest vertex).
- Whether either game reads UV2 / UV4.
- Animations: the 8 bytes after the CompressedSkeletonPoseKeys2 header, the game's key interpolation, Season Two
  (MSV5) animations (not sampled), and value types other than CompressedSkeletonPoseKeys2 / KeyframedValue.
- Which script or chore switches Kenny to `guts` / `bloody` / `headDamage*` (not in 203's `Episode.lua`).
- Scenes: most agent property types; which `module_*.prop` the other parent CRCs are.
- Style guides: palette weights, ranges, flags and transition maps. Phoneme names other than those that match a
  guess (`EE` …).
- Meshes with more than one LOD were not seen; only LOD 0 is exported. Positions in UN10x3_UN2 (with
  mPositionWScale) are decoded from the headers but untested.
