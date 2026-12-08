# The Walking Dead: Season Two / The Telltale Definitive Series – .d3dmesh / .skl / .prop / .d3dtx / .anm / .chore / .scene (Blender Add-on)

Imports and exports Telltale character files from *The Walking Dead: Season Two* ("5VSM") and *The Walking Dead: The Telltale Definitive Series* ("6VSM") straight in Blender – no other tools needed.

- Meshes (`.d3dmesh`) with normals, all four UV channels (UV1–UV4), bone weights and materials
- Skeletons (`.skl`), written back byte for byte when unchanged
- Character and material properties (`.prop`) with a full editor, Definitive Series **6VSM character props** as well as Season Two 5VSM, and **character states** (`guts`, `bloody`, `headDamageA` …) previewed in Blender
- Textures (`.d3dtx`) for the material preview, saved as **DDS / PNG / TGA** on request
- Meshes **split by triangle set** by default (or by material, or not at all)
- **Either game's format on export**, and a **Season Two → Definitive Series `.d3dtx` converter**
- **Baking**: parts that use another character's textures are moved into the target's own textures, so they don't render black in game
- **Animations** (`.anm`) on the imported skeleton, and **chores** (`.chore`) as NLA strips at their block times
- **Scenes** (`.scene`): every agent placed at its scene position, with its model when the file is next to the scene
- **Phoneme tables** (`.ptable`) and **style guides** (`.style`): their animations imported as actions
- **JSON dump** of meshes, skeletons, animations, chores, scenes, style guides and phoneme tables with the engine's field names, for inspecting and comparing files
- **Definitive Series meshes parsed field by field** with the engine's own names (`TelltaleD3DMeshHeaderV55`, `T3MeshLOD`, `T3MeshBatch`, `T3MeshEffectPreload` …) and every vertex format (`GFXPlatformFormat`) read and written generically

Package: `io_telltale_twd2.zip` (Blender 4.2+, developed and tested against Blender 5.1). Needs only numpy, which Blender ships.

---

## Installation

1. Blender → **Edit → Preferences → Get Extensions** (or **Add-ons**) → the drop-down arrow → *Install from Disk…*
2. Pick `io_telltale_twd2.zip` and enable **Telltale TWD Season Two / Definitive Series**.
3. Entries appear under **File → Import** and **File → Export**:
   - **Import → Telltale TWD S2 / Definitive Series (.d3dmesh/.skl/.prop)** – meshes, skeletons, characters
   - **Export → Telltale TWD S2 / Definitive Mesh (.d3dmesh)**
   - **Export → Telltale TWD S2 / Definitive Skeleton (.skl)**
   - **Export → Telltale TWD S2 / Definitive Properties (.prop)**
   - **Export → Telltale .d3dtx: Season Two to Definitive Series** – the texture converter

`.d3dmesh`, `.skl` and `.prop` files can also be dragged into the 3D view.

## What you need

The add-on reads the game files you extracted. Keep a character's files together:

| You provide | Used for |
|---|---|
| The `.d3dmesh` and a `.skl` in the same folder | Geometry and skeleton. The `.skl` is imported automatically: the one with the mesh's name, or the character's (`sk54_kenny202.skl` for `sk54_kenny202_head`), or otherwise the one whose bones the mesh uses (`sk54_kenny203_*` meshes get `sk54_kenny203.skl`, or `sk54_kenny202.skl` when that is the only Kenny skeleton). Meshes imported together each get their own character's skeleton |
| `.d3dtx` textures in the same folder | Material preview, baking, texture saving / conversion. Without them materials are plain |
| `.prop` files (optional) | Characters (skeleton + all meshes in one go); in the Definitive Series, material names |
| HashDB files (optional) | Bone, texture and key names. Some are bundled; more can sit next to the mesh or in the folder set in the add-on preferences |

Unknown names show as `0x<hash>`; leave them as they are and they export back to the same hash.

## Usage

### Characters and meshes
1. *File → Import → Telltale TWD S2 / Definitive Series*.
2. Select one or more `.d3dmesh` files (or a character `.prop`) and import.

You get the mesh, an armature, vertex groups with the bone weights, materials with the textures, and UV layers **UV1–UV4**. If an armature is active, meshes bind to it instead (select a body and a head together to load both onto one skeleton).

**Split the mesh:** by default each mesh is split **By Triangle Set** (one object per piece the game draws). Set **Split** to *By Material* for one object per material (body, head, hair cap, eyes, mouth…) or *None* for a single object. Parts keep their weights, UVs, normals and materials and stay bound to the skeleton. Selecting any part on export brings the others along.

### Exporting meshes
*File → Export → Telltale TWD S2 / Definitive Mesh*. Name the file after the mesh you are replacing (e.g. `sk54_kenny202.d3dmesh`): every visible part imported from that mesh is included, so selecting only a new piece can't drop the rest. Hide a part to leave it out.

An unedited mesh exports with the game's own layout, sets, palettes and bounds. Faces from the game file go back into their original sets; new objects get new ones.

### Putting one character's parts on another (e.g. Luke's jeans on Kenny)
1. Import both meshes; delete what you replace (Kenny's legs), move the new part in place, bind it to the target's armature.
2. Export over the target mesh name.

With **Move new textures into the mesh's own** (off by default; turn it on in the export options) the part is baked into the target's textures: placed in the free space, its colour, ink and normal-map pixels copied in, and the edited textures (e.g. `sk54_kenny202_body.d3dtx`, `_detail`, `_nm`) written next to the mesh. **Ship them with the mesh.** If a part can't be baked (no room, tiling UVs, textures not found) it keeps its own material, and its textures are copied (Definitive Series: converted) next to the mesh.

### The Definitive Series
Files are recognised automatically. Materials come from the copies stored in the mesh and are named after their material `.prop`; transparency (hair cards, the eye cover) comes from the colour texture; ink maps are white on black and the preview inverts them. On export the original mesh is the template: its materials and unknown data are kept, and geometry, draw batches, edge adjacency, bounds and bone list are rebuilt. A new material, or a game material whose textures you changed, gets its material `.prop` written next to the mesh (*Write material .prop files*): ship it too.

### Writing the other game's format
Set **Game** to *Season Two* or *Definitive Series* and **Template .d3dmesh** to a mesh of that game (e.g. the Definitive Series `sk54_kenny202.d3dmesh`). Materials whose colour texture matches one of the template's become that material. Season Two can't read Definitive Series textures; Season Two textures are converted on Definitive Series export.

### Inspecting files (JSON)
**Export → Telltale file contents (.json)** writes `<file>.json` next to each selected file (multi-select works). It uses the engine's field names and the same layout as the C++ tool's JSON: `metaHeader`, then `d3dmeshHeader` or `skeleton`. `.anm` files list every bone track's keys, and `.chore` / `.scene` / `.style` / `.ptable` files list their resources, agents, entries and the files they refer to. Bone, texture and type names are resolved where the HashDB or a known type name gives one. **Include vertex data** adds `d3dmeshData`, which holds the index buffers and the decoded positions, normals, weights, colours and UVs. `bytesLeftInFile` is 0 when every byte was accounted for. Meshes must be Definitive Series; skeletons can be from either game.

### Animations, chores, scenes, phoneme tables, style guides
- **`.anm`**: import it with the character's skeleton (or mesh) in the same selection, or with the armature selected. It becomes an Action on that armature; otherwise it goes on the scene armature sharing the most bones with it. Timing follows the scene's frame rate, and the frame range is set to the animation. Bones the skeleton lacks are listed.
- **`.chore`**: each Animation resource whose `.anm` is next to the chore is put on its agent's armature as an NLA strip. Strips start at the resource block's start time and keep its scale and looping. Animations that aren't there are listed by hash.
- **`.scene`**: a collection named after the scene with one empty per agent (cameras, lights, props, characters) at its *Scene: Location Info* transform; attached agents are parented. With *Scene: import agent models* (on), an agent whose `<agent>.prop`, parent `.prop` or `<agent>.d3dmesh` is next to the scene gets that model, skeleton included, under its empty.
- **`.ptable` / `.style`**: the animations they use (phonemes; idles, talking idles and acting resources) are imported as Actions with a fake user, named `<file> <phoneme or entry>`, when the `.anm` files are next to them.
- Handles are named by CRC from the files in the same folder, so keep a character's `.anm` / `.chore` files together.

### Adding and merging material data (T3MaterialData)
In the `.prop` editor, **Add / Merge Material Data** copies a Definitive Series material into the `.prop`. The source is a material `.prop` file or a Blender material imported from a Definitive Series mesh; a mesh's embedded copy is converted back to its `.prop` form first. There are two modes:
- **Add T3MaterialData** copies only the material data: shader, parameter names and runtime names.
- **Merge material** copies every property: material data, texture slots, *Use …* switches and values.

Properties the `.prop` already has are kept, unless you tick **Replace existing**. **Rename to this .prop** (on by default) gives the material data the target `.prop`'s name. Its runtime names follow, so `<name> - Diffuse Texture` is what a state or mesh refers to. Merging into a new, empty `.prop` makes it a material `.prop`: version 2, with the source's header and parents. Merging `sk54_kenny202_body.prop` into an empty `sk54_kenny202_body.prop` writes the original back byte for byte. T3MaterialData can't be typed in by hand or retyped; this tool is how it gets into a `.prop`.

### Adding and merging textures (T3Texture)
**Add / Merge Textures** in the `.prop` editor sets `Handle<T3Texture>` slots:
- **Add texture**: pick a slot (Diffuse, Normal Map, Detail (Ink), Specular Map, Ink, or *Other key…*) and a `.d3dtx` file or texture name. An empty texture clears the slot. With *Copy texture next to the .prop* the file is copied beside the `.prop`; a Season Two texture is converted to the Definitive Series format when the `.prop` is a material `.prop`. Setting the Specular Map also turns on *Material - Use Specular Map*.
- **Merge textures**: copies every texture slot of a material `.prop` file or a Blender material (Definitive Series: its material's slots; Season Two: its Diffuse / Normal Map / Detail textures). With *Replace existing* off, only empty slots are filled.

### Character states (blood, guts, damage)
The game changes a character's look without changing the mesh. The character `.prop` (e.g. `sk54_kenny203.prop`) has a **`States`** property, and each state overrides material slots while the agent is in that state. For example, `guts` sets *`sk54_kenny202_body - Diffuse Texture`* to `sk54_kenny203_bodyGuts.d3dtx`. The key is the runtime name of the body material's *Diffuse Texture* parameter, so the material stays the same and only that texture is replaced.

**Making or fixing a state**: in the Telltale States panel, **Edit State** adds a state, or sets or removes one of its texture overrides. Pick the state name, the material (any Telltale material in the scene, or type one such as `sk54_luke_body`), the slot and the texture. The key is computed for you: from the material's own parameter table for a Definitive Series material, else as `crc64("<material> - <slot>")`. Each override is listed under its state as `<material> - <slot> = <texture>`, with a ✗ to remove it. A key that matches no material in the scene is flagged with its hash.

**Add Texture State** builds a whole state of `Handle<T3Texture>` overrides in one go. Type the state name and a **texture suffix**, and every material of the character gets the texture `<material><suffix>.d3dtx`, or `<its diffuse texture><suffix>`. For example, the suffix `Guts` maps `sk54_luke_body` to `sk54_luke_bodyGuts.d3dtx` and `sk54_luke_head` to `sk54_luke_headGuts.d3dtx`.
- Textures are looked for next to the `.prop`, in the materials' texture folders, and in an optional extra folder.
- With *Names from the HashDB*, a texture that is only in the game's archives also counts.
- *Materials not in the scene* adds the character's other materials known to the HashDB, e.g. `sk54_luke_bodyMacheteHarness`.
- *Only materials* limits it to the materials you name. *Whole texture set* adds the `_nm` / `_detail` / `_spec` files. *Replace existing overrides* off keeps what the state already has.
- The dialog lists every override it will add before you confirm, with ✓ for a material in the scene and ? for one that isn't.

Each state row has a **+** to add one override to that state with Edit State. **Edit State** and **Add Texture State** can also write to **the .prop itself** instead of a state, which sets the character's look before any state. These top-level overrides are listed above the states, each with its own ✗.

With the Diffuse slot, **Whole texture set** (on by default) also sets Normal Map, Detail and Specular Map to the texture's `_nm`, `_detail` and `_spec` files when they are next to it or the `.prop`.

**Merge States** copies the states of another `.prop`, from a file or from an object holding one:
- You get all of its states, or only the ones you name (e.g. `guts`).
- A state with the same name has the incoming overrides added (*Merge overrides*; *Replace existing overrides* lets them win), or is swapped whole (*Replace state*).
- **Move to another material** re-keys every slot of one material onto another, so Kenny's `guts` on `sk54_kenny202_body` becomes `sk54_luke_body - Diffuse Texture` for Luke while keeping its texture.

**The `.prop`'s own overrides**: a character `.prop` can also hold texture overrides outside `States`, at the top level. These give the character's look before any state. For example, `sk54_luke.prop` sets `sk54_luke_body - Diffuse Texture` to `sk54_luke_bodyTired.d3dtx`. The preview applies them under Default and under every state, and a state wins on the same slot. The checkbox next to *texture override(s) of the .prop itself* turns this off.

Keys are named from the scene's materials, and also from the HashDB's texture names of the same character, since a material is named like its diffuse texture. A key whose material isn't in the scene shows **?** and *(not in the scene)*, e.g. `sk54_luke_bodyMacheteHarness - Diffuse Texture`. Import that mesh to see it. A key that names nothing shows ⚠.

Import the character `.prop`, then open **Object Properties → Telltale States** (on the armature or any of its meshes) and click a state to preview it. **Default** goes back. Overrides find their material through its parameter table (Definitive Series) or by name (Season Two). The state textures must be next to the `.prop` or the materials' textures. This is a **preview only**: the materials' texture slots, and so exported meshes, keep the default textures, and the `.prop` (with its `States`) exports byte for byte. The `.prop` editor lists `States` read-only.

### Character and material properties (.prop)
Import a character `.prop` to get its skeleton and every mesh it lists, or tick *Properties only*. Edit it in **Object Properties → Telltale .prop**: add, remove, rename, retype and reorder properties, edit values (numbers, colours, vectors, file names, animation/chore, lists), set parents, and **Update File References** to point the `.prop` at the armature and meshes. Definitive Series material props open with named texture keys (*Material - Diffuse Texture* …); their compiled shader data is kept as it is. Export with **Export → Telltale TWD S2 / Definitive Properties**; an unedited `.prop` is written back byte for byte.

**Game format.** The export dialog has a **Game** option: *Automatic* (default), *Season Two* or *Definitive Series*. Automatic keeps an imported `.prop`'s own game and otherwise follows the character's meshes, so a Definitive Series character gets a 6VSM `.prop` and a Season Two one gets 5VSM. Choosing *Definitive Series* converts an existing Season Two character `.prop` to the Definitive Series container (6VSM, version 2, the class table the game expects) without changing its properties; *Season Two* converts the other way. New `.prop` sets made with **New** have the same **Game** choice, and the panel shows the current file's format. Definitive Series material `.prop` files (with `T3MaterialData`) stay 6VSM, since Season Two has no such material format.

### Textures on their own
**Export → Telltale .d3dtx: Season Two to Definitive Series** converts one or more Season Two textures (multi-select works) into the Definitive Series format with mip maps, by default into a `definitive` folder next to them.

| Option | Default | Meaning |
|---|---|---|
| Texture kind | Automatic | From the name: `_nm` normal map, `_detail` ink, `_spec` specular, else colour (DXT5 with transparency if the picture has any) |
| Invert ink maps | on | Season Two ink is black on white, the Definitive Series white on black |
| Output folder | – | Empty = `definitive` next to the textures |
| Template .d3dtx | – | A Definitive Series texture to copy settings from instead of the built-in ones |

Textures already in the Definitive Series format are skipped.

## Options

### Import

| Option | Default | Meaning |
|---|---|---|
| Import matching skeleton | on | Import the `.skl` with the mesh's name and bind to it |
| Bind to selected armature | on | Use the active armature instead |
| Point bones at children | on | Bones face their children for posing; the game axes are restored on export |
| Split | By Triangle Set | None / By Material / By Triangle Set |
| Show all mesh variants (.prop) | off | Show every mesh variant a `.prop` lists (otherwise one per part) |
| Properties only (.prop) | off | Load just the properties onto an Empty |
| Extra UV layers | Always | UV2 and UV4, the layers the game meshes don't use. *Always*: make them (copies of UV1 where the file has none); *Only if in the file*: only when the mesh stores them; *Never*: UV1 and the ink layer only |
| UV Layer 2 | Merged into the mesh | *Merged into the mesh*: layer 2 (the ink layer) stays the UV3 layer of the main object. *Separate object*: also make a hidden `<name> (Layer 2)` copy that shows the textures through layer 2, like the 3ds Max importer (never exported) |
| Load textures | on | Build material previews from the `.d3dtx` files |
| Save textures as | none | Also write the textures as **DDS** (game compression and mips), **PNG** and/or **TGA** (full size, with alpha) |
| Texture folder | – | Where saved textures go; empty = `textures` next to the imported file |

### Mesh export

| Option | Default | Meaning |
|---|---|---|
| Selected only | on | Export the selected meshes (plus the parts below) |
| Include all parts of the target mesh | on | Also export visible parts of the mesh you are writing over |
| Merge UV Layer 2 | on | Merge the UVs of the mesh's `(Layer 2)` object into UV3 before writing, so UV edits made on it are exported |
| Include split parts | on | Also export the other parts of a split import |
| Keep objects separate | on | New objects get their own triangle sets |
| Apply modifiers | on | Except Armature |
| Max bones per palette | 64 | Season Two skinning palettes |
| Game | Automatic | Automatic / Season Two / Definitive Series |
| Template .d3dmesh | – | A mesh of the chosen game, for writing the other game's objects |
| Write UV1-UV4 | off | Always write all four UV channels, adding the slots / layers the mesh lacks |
| Add missing UV slots | off | Write an edited UV2 / UV4 even if the mesh has no slot for it |
| Move new textures into the mesh's own | off | Bake parts with new textures into the target's textures |
| Write material .prop files | on | Definitive Series: write the `.prop` of new / changed materials |
| Copy textures | New ones | Copy (or convert) textures next to the mesh: New ones / All / None |
| Texture folder | – | Extra folder to search for `.d3dtx` files |

### Skeleton export
Exports the active armature in the game of the imported `.skl`. An untouched skeleton is written back byte for byte; new bones get groups and limits copied from their parent.

## UV layers

Every mesh gets **UV1** and **UV3** (the ink layer), and by default **UV2** and **UV4** too (import option *Extra UV layers*). They are listed in Object Data Properties → *Telltale TWD S2 UV Layers*:

| Channel | Use | Season Two | Definitive Series |
|---|---|---|---|
| UV1 | colour and normal map | vertex slot 1 | layer 0 (`TexCoord[0]`) |
| UV3 | ink (detail): the material's **UV3 (ink)** node | vertex slot 10 | layer 1 (`TexCoord[1]`, the 3ds Max importer's "Layer 2") |
| UV2 | not used by the game meshes | vertex slot 9 | layer 2 |
| UV4 | not used by the game meshes | vertex slot 11 | layer 3 |

For Definitive Series meshes without a layer 2 (all the game's), **UV2 starts as a copy of the ink layer**, so it shows layer 2 too. That copy is never written to the file unless you change it, and the same goes for a UV2 or UV4 that is a copy of UV1.

**UV Layer 2.** By default layer 2 (the Definitive Series' `TexCoord[1]`, Season Two's slot 10) is **merged into the mesh**: it is the main object's UV3 layer, and there is no extra object.

With the import option **UV Layer 2: Separate object** you also get a hidden `<name> (Layer 2)` object, like the 3ds Max importer. Show it from the Outliner.
- Its `(Layer 2)` materials read every texture through layer 2, so you can see what the ink layer covers. On `sk54_kenny203_bodyNoLeftEyeballSlashed` the slash differs; on `sk54_kenny202` the two layers are identical.
- It is rigged like the mesh but is never exported.
- UV edits on it are merged back into the mesh's UV3 on export (export option **Merge UV Layer 2**, on by default).
- **Merge UV Layer 2** in the UV panel folds it into the main object at any time: its UVs become UV3 and the separate object is deleted.

Corners are matched exactly across split parts. Only UVs are merged; corners whose geometry changed after import keep their own ink-layer UVs, and you get a warning.

Channels a file doesn't have start as copies of UV1 (with *Extra UV layers: Always*); with *Only if in the file* or *Never* they are left out, and **Add UV1-UV4 Layers** in the panel adds them later. On export UV1 and UV3 are always written; UV2 / UV4 only when the mesh has their slot, when edited with *Add missing UV slots*, or always with *Write UV1-UV4*. In the panel you can pick which Blender layer exports as each channel, **Restore Detail Layer** (rebuild UV3 from the original file), **Create UV3 (ink) from UV1** and **Auto Assign**. Tiling UVs are fine.

## Materials

Each Blender material is one game material; **Material Properties → Telltale TWD S2** edits it:

| Setting | Game data |
|---|---|
| Diffuse / Normal Map / Detail (Ink) | the material's textures (names without `.d3dtx`); **Swap texture…** lists alternatives of the same kind (bloody, tears, other eye colours…) |
| Tint, Normal Strength, Specular | Season Two material parameters |
| Alpha: Opaque / Blended, Alpha Threshold | transparency (Season Two: in the material; Definitive Series: read from the texture) |
| Material .prop | Definitive Series: the material's name; change it to export as a new material |
| Inverted ink | Definitive Series ink maps (white on black) |

The node tree is a Principled-BSDF **preview** (colour × tint × ink, Telltale normal maps unpacked, alpha for hair cards). It is not the game's cel shader, and editing nodes by hand has no effect on export. **Ink Preview** (Show Ink, Strength, Boldness) applies to all materials.

## Limitations

- **Material preview is approximate** – not the game's toon shading.
- **Baking needs free texture space** – delete the part being replaced first; shared textures (`sk_wdSharedParts_*`) and tiling UVs are never used as hosts. Edited host textures replace the originals for every mesh that uses them.
- **UV2 / UV4** can be written, but whether either game reads them is untested.
- **Definitive Series meshes with several LODs** were not seen; only LOD 0 is exported.
- **65535 vertices** per mesh (16-bit indices). Every vertex of a skinned mesh needs a bone weight (unweighted ones go to the root bone, with a warning).
- **Bones missing from the target skeleton** (e.g. Luke's 34 face bones on Kenny) are dropped from a part's weights.
- **Animations import only** (no `.anm` / `.chore` export). Keys are linear; the game's own interpolation is not reproduced.
- **Scenes**: agents are placed and their models imported, but lights, cameras and the other agent properties are not turned into Blender lights / cameras.
- **Style guides** are read as named entries with their animations; weights, ranges and transitions are not decoded.

## Troubleshooting

| Symptom | Fix |
|---|---|
| A part from another character is black in game (Season Two) | Turn on *Move new textures into the mesh's own*, delete the replaced part first, ship the edited textures |
| Export says the part could not be baked | Free some texture space (delete what it replaces) or keep its own textures (*Copy textures*) |
| Materials are plain / names show as `0x…` | Put the `.d3dtx` files and HashDB files next to the mesh |
| Hair or eyes black (Definitive Series) | Re-import with the current version and the textures next to the mesh (`*_hair_alpha`, `sk_wdSharedParts_eyesCover`, `env_generic_detail`) |
| Definitive Series export: "No Definitive Series mesh to use as a template" | Import the original mesh first, or set *Template .d3dmesh* |
| "The template is a Season Two mesh" (or the reverse) | Pick a template of the game set in *Game* |
| "A material uses a shader this mesh does not preload" (Definitive Series) | Use a material of the same kind as the mesh's own (e.g. skin on a body mesh); the eye material only works on meshes that already have eyes |
| An animation imports onto the wrong armature, or "No armature for this animation" | Select the character's armature (or its mesh) before importing, or import the `.skl` in the same selection |
| Chore / style / ptable: animations "not found" | Put the referenced `.anm` files in the same folder |
| A state says "no material has the slot 0x…" | The override's key isn't `<material> - <slot>` of a material in the scene. Remove it (✗) and set it again with **Edit State**, picking the material and slot |
| A state shows "Textures not found" | Put the state's `.d3dtx` (e.g. `sk54_kenny203_bodyGuts.d3dtx`) next to the character `.prop` or the material's textures |
| Exported file much smaller than the original | A part was hidden or not selected; check the report's object list |

Messages appear in the status bar and in Window → Toggle System Console.

## Notes

Reverse-engineering notes (container, hashes, Definitive Series header fields by their engine names, both games' mesh / skeleton / texture / `.prop` layouts, animations, chores, scenes, style guides, phoneme tables, UV channels, material names, transparency, ink, baking) are in `FORMAT_NOTES.md`.

Credits: the compressed animation decoding (`CompressedSkeletonPoseKeys2`) follows [TelltaleChimera](https://github.com/asilz/TelltaleChimera) by Asil Zogby (MIT), corrected here for the rotation component order and delta order. Field names and member order of the chore, scene, style guide and phoneme table types come from Lucas Saragosa's [TelltaleToolLib](https://github.com/LucasSaragosa/TelltaleToolLib).

Animations, chores, scenes, style guides and phoneme tables: `sk54_idle_kenny200.anm`, `sk54_idle_kenny200AngryA.chore`, `adv_hardwareStoreExterior.scene`, `KENNY-BODY.style`, `sk54_kenny202.ptable` (Definitive Series).

Tested on: `sk54_kenny202`, all `sk54_kenny203` body/head variants, `sk54_luke_body`, their skeletons and `.prop` files (Season Two), and `sk54_kenny202`, `sk54_luke_body`, `sk54_kenny203_bodyNoLeftEyeballSlashed`, their skeletons and seven `.prop` files (Definitive Series). Round trips are checked in Blender; in-game results depend on your mod setup.

This is a community tool for personal/modding use. It is not affiliated with Telltale Games or Skybound Games; you must supply your own legally obtained game files.
