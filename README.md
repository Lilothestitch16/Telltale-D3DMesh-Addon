# The Walking Dead: Season Two / The Telltale Definitive Series – .d3dmesh / .skl / .prop / .d3dtx (Blender Add-on)

Imports and exports Telltale character files from *The Walking Dead: Season Two* ("5VSM") and *The Walking Dead: The Telltale Definitive Series* ("6VSM") straight in Blender – no other tools needed.

- Meshes (`.d3dmesh`) with normals, all four UV channels (UV1–UV4), bone weights and materials
- Skeletons (`.skl`), written back byte for byte when unchanged
- Character and material properties (`.prop`) with a full editor
- Textures (`.d3dtx`) for the material preview, saved as **DDS / PNG / TGA** on request
- Meshes **split by triangle set** by default (or by material, or not at all)
- **Either game's format on export**, and a **Season Two → Definitive Series `.d3dtx` converter**
- **Baking**: parts that use another character's textures are moved into the target's own textures, so they don't render black in game
- **JSON dump** of Definitive Series `.d3dmesh` and both games' `.skl` with the engine's field names, for inspecting and comparing files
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
   - **Export → Telltale TWD S2 Properties (.prop)**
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

With **Move new textures into the mesh's own** (on by default) the part is baked into the target's textures: placed in the free space, its colour, ink and normal-map pixels copied in, and the edited textures (e.g. `sk54_kenny202_body.d3dtx`, `_detail`, `_nm`) written next to the mesh. **Ship them with the mesh.** If a part can't be baked (no room, tiling UVs, textures not found) it keeps its own material, and its textures are copied (Definitive Series: converted) next to the mesh.

### The Definitive Series
Files are recognised automatically. Materials come from the copies stored in the mesh and are named after their material `.prop`; transparency (hair cards, the eye cover) comes from the colour texture; ink maps are white on black and the preview inverts them. On export the original mesh is the template: its materials and unknown data are kept, and geometry, draw batches, edge adjacency, bounds and bone list are rebuilt. A new material, or a game material whose textures you changed, gets its material `.prop` written next to the mesh (*Write material .prop files*): ship it too.

### Writing the other game's format
Set **Game** to *Season Two* or *Definitive Series* and **Template .d3dmesh** to a mesh of that game (e.g. the Definitive Series `sk54_kenny202.d3dmesh`). Materials whose colour texture matches one of the template's become that material. Season Two can't read Definitive Series textures; Season Two textures are converted on Definitive Series export.

### Inspecting files (JSON)
**Export → Telltale Definitive .d3dmesh / .skl header (.json)** writes `<file>.json` next to each selected file (multi-select works). It uses the engine's field names and the same layout as the C++ tool's JSON: `metaHeader`, then `d3dmeshHeader` or `skeleton`. Bone, texture and type names are resolved where the HashDB or a known type name gives one. **Include vertex data** adds `d3dmeshData`, which holds the index buffers and the decoded positions, normals, weights, colours and UVs. `bytesLeftInFile` is 0 when every byte was accounted for. Meshes must be Definitive Series; skeletons can be from either game.

### Character and material properties (.prop)
Import a character `.prop` to get its skeleton and every mesh it lists, or tick *Properties only*. Edit it in **Object Properties → Telltale .prop**: add, remove, rename, retype and reorder properties, edit values (numbers, colours, vectors, file names, animation/chore, lists), set parents, and **Update File References** to point the `.prop` at the armature and meshes. Definitive Series material props open with named texture keys (*Material - Diffuse Texture* …); their compiled shader data is kept as it is. Export with **Export → Telltale TWD S2 Properties**; an unedited `.prop` is written back byte for byte.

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
| Extra UV layers | Always | The two layers the game meshes don't use (Season Two UV2 / UV4, Definitive Series UV3 / UV4). *Always*: make them (copies of UV1 where the file has none); *Only if in the file*: only when the mesh stores them; *Never*: UV1 and the ink layer only |
| UV Layer 2 | Merged into the mesh | *Merged into the mesh*: layer 2 (the ink layer) stays a UV layer of the main object (UV2 for the Definitive Series, UV3 for Season Two). *Separate object*: also make a hidden `<name> (Layer 2)` copy that shows the textures through layer 2, like the 3ds Max importer (never exported) |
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
| Move new textures into the mesh's own | on | Bake parts with new textures into the target's textures |
| Write material .prop files | on | Definitive Series: write the `.prop` of new / changed materials |
| Copy textures | New ones | Copy (or convert) textures next to the mesh: New ones / All / None |
| Texture folder | – | Extra folder to search for `.d3dtx` files |

### Skeleton export
Exports the active armature in the game of the imported `.skl`. An untouched skeleton is written back byte for byte; new bones get groups and limits copied from their parent.

## UV layers

Every mesh gets **UV1** and its ink layer, and by default the two unused layers too (import option *Extra UV layers*). They are listed in Object Data Properties → *Telltale TWD S2 UV Layers*.

Each game is numbered its own way. Season Two follows Random Talking Bush's 3ds Max importer. The Definitive Series follows the file's layer order, which is also the 3ds Max importer's "Layer 1", "Layer 2" and so on. So the **ink layer is UV3 in Season Two and UV2 in the Definitive Series**:

| Use | Season Two | Definitive Series |
|---|---|---|
| colour and normal map | **UV1** = vertex slot 1 | **UV1** = layer 0 (`TexCoord[0]`) |
| ink (detail) | **UV3** = vertex slot 10 | **UV2** = layer 1 (`TexCoord[1]`) |
| not used by the game meshes | **UV2** = vertex slot 9 | **UV3** = layer 2 |
| not used by the game meshes | **UV4** = vertex slot 11 | **UV4** = layer 3 |

Converting between the games keeps the *use*: a Definitive Series mesh's UV2 (ink) is written to Season Two's slot 10, and the other way round. Meshes imported with versions before 1.29 keep their layer names; what each layer exports as is stored on the mesh.

**UV Layer 2.** By default layer 2 (the Definitive Series' `TexCoord[1]`, Season Two's slot 10) is **merged into the mesh**: it is the main object's UV3 layer, and there is no extra object.

With the import option **UV Layer 2: Separate object** you also get a hidden `<name> (Layer 2)` object, like the 3ds Max importer. Show it from the Outliner.
- Its `(Layer 2)` materials read every texture through layer 2, so you can see what the ink layer covers. On `sk54_kenny203_bodyNoLeftEyeballSlashed` the slash differs; on `sk54_kenny202` the two layers are identical.
- It is rigged like the mesh but is never exported.
- UV edits on it are merged back into the mesh's ink layer on export (export option **Merge UV Layer 2**, on by default).
- **Merge UV Layer 2** in the UV panel folds it into the main object at any time: its UVs become the ink layer and the separate object is deleted.

Corners are matched exactly across split parts. Only UVs are merged; corners whose geometry changed after import keep their own ink-layer UVs, and you get a warning.

Channels a file doesn't have start as copies of UV1 (with *Extra UV layers: Always*); with *Only if in the file* or *Never* they are left out, and **Add UV1-UV4 Layers** in the panel adds them later. On export UV1 and the ink layer are always written; the other two only when the mesh has their slot, when edited with *Add missing UV slots*, or always with *Write UV1-UV4*. In the panel you can pick which Blender layer exports as each channel, **Restore Detail Layer** (rebuild the ink layer from the original file), **Create ink layer from UV1** and **Auto Assign**. Tiling UVs are fine.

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
- No animations (`.anm`, `.chore`) and no scenes.

## Troubleshooting

| Symptom | Fix |
|---|---|
| A part from another character is black in game (Season Two) | Keep *Move new textures into the mesh's own* on, delete the replaced part first, ship the edited textures |
| Export says the part could not be baked | Free some texture space (delete what it replaces) or keep its own textures (*Copy textures*) |
| Materials are plain / names show as `0x…` | Put the `.d3dtx` files and HashDB files next to the mesh |
| Hair or eyes black (Definitive Series) | Re-import with the current version and the textures next to the mesh (`*_hair_alpha`, `sk_wdSharedParts_eyesCover`, `env_generic_detail`) |
| Definitive Series export: "No Definitive Series mesh to use as a template" | Import the original mesh first, or set *Template .d3dmesh* |
| "The template is a Season Two mesh" (or the reverse) | Pick a template of the game set in *Game* |
| "A material uses a shader this mesh does not preload" (Definitive Series) | Use a material of the same kind as the mesh's own (e.g. skin on a body mesh); the eye material only works on meshes that already have eyes |
| Exported file much smaller than the original | A part was hidden or not selected; check the report's object list |

Messages appear in the status bar and in Window → Toggle System Console.

## Notes

Reverse-engineering notes (container, hashes, Definitive Series header fields by their engine names, both games' mesh / skeleton / texture / `.prop` layouts, UV channels, material names, transparency, ink, baking) are in `FORMAT_NOTES.md`.

Tested on: `sk54_kenny202`, all `sk54_kenny203` body/head variants, `sk54_luke_body`, their skeletons and `.prop` files (Season Two), and `sk54_kenny202`, `sk54_luke_body`, `sk54_kenny203_bodyNoLeftEyeballSlashed`, their skeletons and seven `.prop` files (Definitive Series). Round trips are checked in Blender; in-game results depend on your mod setup.

This is a community tool for personal/modding use. It is not affiliated with Telltale Games or Skybound Games; you must supply your own legally obtained game files.

## In Game Previews

<img width="1920" height="1080" alt="20261207004847_1" src="https://github.com/user-attachments/assets/a601a4c6-ba4c-40d0-8d4f-2ceb25f70f4a" />
<img width="1920" height="1080" alt="20261207010533_1" src="https://github.com/user-attachments/assets/f0cb9b2a-9b9a-4db0-9c5a-ab6d4bac735d" />
<img width="1920" height="1080" alt="20261207011122_1" src="https://github.com/user-attachments/assets/0252f1dc-03fb-4343-a029-336ff1c67fd2" />
<img width="1920" height="1080" alt="20261207015144_3" src="https://github.com/user-attachments/assets/6623e26f-dbfc-4b35-9fb5-09fb539411df" />
<img width="1920" height="1080" alt="20261207020011_1" src="https://github.com/user-attachments/assets/d20ca738-7ff7-44de-9295-4e27ab807789" />
<img width="1920" height="1080" alt="20261207020040_1" src="https://github.com/user-attachments/assets/042d302b-2037-434d-a0c7-f8cc66297332" />
<img width="1920" height="1080" alt="20261207020940_2" src="https://github.com/user-attachments/assets/d03546c0-5a23-4bd1-b70c-a5f98c45017a" />

## Blender Previews

<img width="1920" height="1080" alt="image" src="https://github.com/user-attachments/assets/70b2b85a-d57a-4b02-8b1b-c4ba8bd61bcc" />

## Contributors

Special thanks to everyone who helped with this project:

- **TelltaleGames_D3DMesh** by [RandomTBush](https://github.com/RandomTBush)
