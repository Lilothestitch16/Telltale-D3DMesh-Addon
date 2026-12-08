bl_info = {
    "name": "Telltale TWD Season Two / Definitive Series (.d3dmesh / .skl)",
    "author": "Claude",
    "version": (1, 39, 0),
    "blender": (4, 2, 0),
    "location": "File > Import / Export",
    "description": "Import and export meshes, skeletons and .prop files from Telltale's The Walking Dead: Season Two and The Telltale Definitive Series",
    "category": "Import-Export",
}

import os
import traceback

import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, IntProperty,
                       StringProperty)
from bpy.types import AddonPreferences, Operator, OperatorFileListElement
from bpy_extras.io_utils import ExportHelper, ImportHelper

from .hashdb import NameResolver

ADDON_DIR = os.path.dirname(os.path.abspath(__file__))


def _prefs(context):
    try:
        return context.preferences.addons[__package__].preferences
    except (KeyError, AttributeError):
        return None


def _resolver(context, folder):
    p = _prefs(context)
    dirs = [os.path.join(ADDON_DIR, 'hashdb')]
    if p and p.hashdb_folder:
        dirs.append(bpy.path.abspath(p.hashdb_folder))
    dirs.append(folder)
    return NameResolver(dirs)


class TTWD2_Preferences(AddonPreferences):
    bl_idname = __package__

    hashdb_folder: StringProperty(
        name="HashDB folder",
        description="Extra folder with BoneNames.HashDB / TexNames.HashDB files used to turn "
                    "hashes back into bone and texture names (the add-on's own 'hashdb' folder "
                    "and the folder of the imported file are always searched)",
        subtype='DIR_PATH', default='')

    def draw(self, context):
        self.layout.prop(self, 'hashdb_folder')


def _find_skl_for(mesh_path):
    folder = os.path.dirname(mesh_path)
    base = os.path.splitext(os.path.basename(mesh_path))[0]
    cands = []
    for fn in os.listdir(folder):
        if fn.lower().endswith('.skl'):
            cands.append(fn)
    for fn in cands:
        stem = os.path.splitext(fn)[0]
        if stem.lower() == base.lower() or stem.lower().endswith('-' + base.lower()):
            return os.path.join(folder, fn)
    # meshes like name_head.d3dmesh share name.skl
    best = None
    for fn in cands:
        stem = os.path.splitext(fn)[0].lower().split('-')[-1]
        if base.lower().startswith(stem) and (best is None or len(stem) > len(best[0])):
            best = (stem, fn)
    if best:
        return os.path.join(folder, best[1])
    if len(cands) == 1:
        return os.path.join(folder, cands[0])
    # no name match (sk54_kenny203_*.d3dmesh next to sk54_kenny202.skl): the skeleton whose
    # bones cover the mesh's bones, the longest shared name prefix breaking ties
    return _skl_by_bones(mesh_path, folder, base, cands)


def _mesh_bone_hashes(mesh_path):
    with open(mesh_path, 'rb') as f:
        data = f.read()
    if data[:4] == b'6VSM':
        from .tds_mesh import TDSMesh
        m = TDSMesh.from_bytes(data)
        return {h for L in m.lods for h in L.bones}
    from . import d3dmesh as D
    m = D.D3DMesh.from_bytes(data)
    return {e['hash'] for pal in m.palettes for e in pal}


def _skl_by_bones(mesh_path, folder, base, cands):
    from .skl import Skeleton
    try:
        need = _mesh_bone_hashes(mesh_path)
    except Exception:
        return None
    if not need:
        return None
    with open(mesh_path, 'rb') as f:
        magic = f.read(4)
    scored = []
    for fn in cands:
        p = os.path.join(folder, fn)
        try:
            with open(p, 'rb') as f:
                if f.read(4) != magic:          # same game as the mesh
                    continue
            have = {b.hash for b in Skeleton.from_file(p).bones}
        except Exception:
            continue
        cover = len(need & have) / len(need)
        prefix = len(os.path.commonprefix([base.lower(), os.path.splitext(fn)[0].lower()]))
        scored.append((cover, prefix, -len(have), fn))
    if not scored:
        return None
    scored.sort(reverse=True)
    cover, _, _, fn = scored[0]
    return os.path.join(folder, fn) if cover >= 0.9 else None


class TTWD2_OT_import(Operator, ImportHelper):
    """Import Telltale The Walking Dead: Season Two / Definitive Series meshes (.d3dmesh), skeletons (.skl), .prop files, animations (.anm, .chore), scenes (.scene), phoneme tables (.ptable) and style guides (.style)"""
    bl_idname = "import_scene.telltale_twd2"
    bl_label = "Import TWD S2 / Definitive (.d3dmesh/.skl/.prop/.anm/.chore/.scene)"
    bl_options = {'REGISTER', 'UNDO', 'PRESET'}

    filter_glob: StringProperty(default="*.d3dmesh;*.skl;*.prop;*.anm;*.chore;*.scene;*.ptable;*.style",
                                options={'HIDDEN'})
    scene_models: BoolProperty(
        name="Scene: import agent models", default=True,
        description="For a .scene, also import each agent's model when its .prop or "
                    ".d3dmesh is in the scene's folder (placed at the agent)")
    anim_to_selected: BoolProperty(
        name="Animations on the selected armature", default=True,
        description="Put .anm / .chore animations on the active armature (or the active "
                    "mesh's); otherwise on the armature sharing the most bones with them")
    files: CollectionProperty(type=OperatorFileListElement, options={'HIDDEN', 'SKIP_SAVE'})
    directory: StringProperty(subtype='DIR_PATH', options={'HIDDEN', 'SKIP_SAVE'})

    auto_skeleton: BoolProperty(
        name="Import matching skeleton",
        description="When importing a .d3dmesh, also import the .skl next to it "
                    "(same name) unless an armature is already selected",
        default=True)
    use_selected_armature: BoolProperty(
        name="Bind to selected armature",
        description="Parent imported meshes to the active armature, if there is one",
        default=True)
    bones_to_children: BoolProperty(
        name="Point bones at children",
        description="Orient bones towards their child joints so the rig is easy to pose. The "
                    "original Telltale axes are stored on each bone and restored on export",
        default=True)
    split: EnumProperty(
        name="Split",
        description="Import each mesh as one object, or split it into several objects. "
                    "Split parts export back together as one .d3dmesh",
        items=[('NONE', "None", "One object per mesh"),
               ('MATERIAL', "By Material", "One object per material (head, hair, eyes...)"),
               ('SET', "By Triangle Set", "One object per triangle set, as the game draws them "
                                          "(a material can span several sets)")],
        default='SET')
    prop_all_variants: BoolProperty(
        name="Show all mesh variants (.prop)",
        description="When importing a .prop, keep every mesh in its 'D3D Mesh List' visible. "
                    "Otherwise only the first mesh per part (head, body...) is shown and the "
                    "alternates are hidden",
        default=False)
    prop_only: BoolProperty(
        name="Properties only (.prop)",
        description="When importing a .prop, only load its properties (onto an Empty) for "
                    "editing, without the skeleton and meshes",
        default=False)
    import_uv24: EnumProperty(
        name="Extra UV layers",
        description="Whether to make UV2 and UV4, the UV layers the game meshes don't use "
                    "(the ink layer is UV3 in both games). They hold data only in meshes made "
                    "with them",
        items=[('COPY', "Always", "Make them; where the mesh has none they start as "
                                  "copies of UV1 (not written on export unless changed)"),
               ('FILE', "Only if in the file", "Make them only when the mesh has them"),
               ('NONE', "Never", "Only UV1 and the ink layer")],
        default='COPY')
    layer2: EnumProperty(
        name="UV Layer 2",
        description="Where the mesh's second UV layer (the ink layer, UV3) goes",
        items=[('MERGE', "Merged into the mesh", "Keep layer 2 as the UV3 layer of the main "
                                                "object; no extra object"),
               ('SEPARATE', "Separate object", "Also make a hidden '<name> (Layer 2)' copy of "
                                               "each mesh showing the textures through layer "
                                               "2, like the 3ds Max importer (never exported; "
                                               "its UV edits merge back on export)")],
        default='MERGE')
    load_textures: BoolProperty(
        name="Load textures",
        description="Convert .d3dtx textures found next to the mesh and set up materials",
        default=True)
    save_textures: EnumProperty(
        name="Save textures as",
        description="Also save the textures of the imported meshes as image files (choose "
                    "any; none = off). DDS keeps the game's compression and mip maps; PNG and "
                    "TGA hold the full-size picture",
        items=[('DDS', "DDS", "Compressed, with mip maps, as the game has them"),
               ('PNG', "PNG", "Full-size image with alpha"),
               ('TGA', "TGA", "Full-size image with alpha")],
        options={'ENUM_FLAG'}, default=set())
    texture_save_folder: StringProperty(
        name="Texture folder",
        description="Where the saved textures go. Empty: a 'textures' folder next to the "
                    "imported file", subtype='DIR_PATH', default="")

    def invoke(self, context, event):
        # drag & drop (FileHandler) arrives with the path already set
        if hasattr(ImportHelper, 'invoke_popup'):
            return self.invoke_popup(context)
        return ImportHelper.invoke(self, context, event)

    def execute(self, context):
        paths = [os.path.join(self.directory, f.name) for f in self.files if f.name] \
            or [self.filepath]
        props = [p for p in paths if p.lower().endswith('.prop')]
        skls = [p for p in paths if p.lower().endswith('.skl')]
        meshes = [p for p in paths if p.lower().endswith('.d3dmesh')]
        ends = lambda e: [p for p in paths if p.lower().endswith(e)]
        scenes, anms, chores = ends('.scene'), ends('.anm'), ends('.chore')
        tables, styles = ends('.ptable'), ends('.style')
        from . import blender_import as BI
        arm = None
        act = context.view_layer.objects.active
        if self.use_selected_armature and act is not None and act.type == 'ARMATURE':
            arm = act
        before = set(bpy.data.objects)
        try:
            from . import blender_prop as BP
            for p in props:
                arm_p, objs, notes = BP.import_prop(
                    context, p, _resolver(context, os.path.dirname(p)),
                    load_textures=self.load_textures, show_all_variants=self.prop_all_variants,
                    split=self.split, uv24=self.import_uv24,
                    layer2=(self.layer2 == 'SEPARATE'),
                    point_to_children=self.bones_to_children,
                    import_skeleton=not self.prop_only, import_meshes=not self.prop_only)
                for n in notes:
                    self.report({'WARNING'}, n)
                if arm_p.type == 'ARMATURE':
                    arm = arm_p
            for p in skls:
                arm = BI.import_skl(context, p, _resolver(context, os.path.dirname(p)),
                                    point_to_children=self.bones_to_children)
            # each mesh gets its own character's skeleton (sk54_kenny203_*.d3dmesh ->
            # sk54_kenny203.skl even when imported together with sk54_kenny202); a skeleton
            # chosen by the user (selected armature, a .skl or .prop in the selection) is
            # used for every mesh
            chosen = arm
            by_skl = {}
            for p in meshes:
                res = _resolver(context, os.path.dirname(p))
                a = chosen
                if a is None and self.auto_skeleton:
                    sp = _find_skl_for(p)
                    if sp:
                        key = os.path.normcase(os.path.abspath(sp))
                        if key not in by_skl:
                            by_skl[key] = BI.import_skl(
                                context, sp, res, point_to_children=self.bones_to_children)
                        a = arm = by_skl[key]
                obj = BI.import_d3dmesh(context, p, res, armature=a,
                                        load_textures=self.load_textures, split=self.split,
                                        uv24=self.import_uv24,
                                        layer2=(self.layer2 == 'SEPARATE'))
                miss = obj.get('tt_missing_textures', '')
                if miss:
                    self.report({'WARNING'}, 'Textures not found next to the mesh: %s' % miss)
                unnamed = [g.name for g in obj.vertex_groups if g.name.startswith('0x')]
                if unnamed:
                    self.report({'WARNING'}, '%d bone names unresolved (HashDB missing?)' % len(unnamed))
            self._import_more(context, scenes, anms, chores, tables, styles, arm, act)
        except Exception as ex:
            traceback.print_exc()
            self.report({'ERROR'}, 'Import failed: %s' % ex)
            return {'CANCELLED'}
        if self.save_textures:
            new = [o for o in bpy.data.objects if o not in before and o.type == 'MESH']
            self._save_textures(new, paths[0] if paths else self.filepath)
        return {'FINISHED'}

    def _import_more(self, context, scenes, anms, chores, tables, styles, arm, act):
        """Scenes, then animations (.anm, .chore) and the animations of phoneme tables /
        style guides."""
        from . import blender_anim as BA
        from . import blender_scene as BS
        for p in scenes:
            _c, lines = BS.import_scene(
                context, p, _resolver(context, os.path.dirname(p)),
                import_models=self.scene_models,
                model_kwargs=dict(load_textures=self.load_textures, split=self.split,
                                  uv24=self.import_uv24))
            for ln in lines:
                self.report({'INFO'}, ln)
        target = arm
        if target is None and self.anim_to_selected and act is not None:
            if act.type == 'ARMATURE':
                target = act
            elif act.type == 'MESH' and act.parent and act.parent.type == 'ARMATURE':
                target = act.parent
        for p in anms:
            res = _resolver(context, os.path.dirname(p))
            _a, lines = BA.import_anm(context, p, target, res)
            for ln in lines:
                self.report({'INFO'}, ln)
        for p in chores:
            for ln in BA.import_chore(context, p, target, _resolver(context, os.path.dirname(p))):
                self.report({'INFO'}, ln)
        from . import tt_formats as TF
        for p in tables:
            t = TF.PhonemeTable.from_file(p)
            items = [(TF.PHONEME_NAMES.get(e['phoneme'], '%016x' % e['phoneme']), e['anim'])
                     for e in t.entries if e['anim']]
            for ln in BA.import_anim_list(context, p, items, target,
                                          _resolver(context, os.path.dirname(p))):
                self.report({'INFO'}, ln)
        for p in styles:
            sg = TF.StyleGuide.from_file(p)
            items, seen = [], set()
            for name, hs in sg.entries:
                for a_, _c in hs:
                    if a_ and a_ not in seen:
                        seen.add(a_)
                        items.append((name, a_))
            for ln in BA.import_anim_list(context, p, items, target,
                                          _resolver(context, os.path.dirname(p))):
                self.report({'INFO'}, ln)

    def _save_textures(self, objs, first_path):
        from . import texexport as TE
        from .blender_prop import find_file, _clean
        fmts = [f for f in TE.FORMATS if f in self.save_textures]
        out_dir = bpy.path.abspath(self.texture_save_folder) if self.texture_save_folder \
            else os.path.join(os.path.dirname(first_path), 'textures')
        names, dirs = [], []
        for o in objs:
            src = o.get('tt_source_path')
            if isinstance(src, str) and src:
                d = os.path.dirname(bpy.path.abspath(src))
                if d not in dirs:
                    dirs.append(d)
            for m in o.data.materials:
                p = getattr(m, 'ttwd2', None) if m else None
                if p is None or not p.is_telltale:
                    continue
                d = bpy.path.abspath(p.texture_dir) if p.texture_dir else ''
                if d and d not in dirs:
                    dirs.append(d)
                for n in [getattr(p, 'tex%d' % i) for i in range(11)] + [m.get('tt_tds_spec', '')]:
                    if n and not n.startswith('0x') and n not in names:
                        names.append(n)
        saved, missing, failed = 0, [], []
        for n in names:
            src = None
            for d in dirs:
                src = find_file(d, n + '.d3dtx')
                if src:
                    break
            if src is None:
                missing.append(n)
                continue
            try:
                TE.save_texture(src, out_dir, fmts,
                                 name=os.path.splitext(_clean(os.path.basename(src)))[0])
                saved += 1
            except Exception as ex:
                traceback.print_exc()
                failed.append('%s (%s)' % (n, ex))
        if saved:
            self.report({'INFO'}, 'Saved %d texture(s) as %s in %s'
                        % (saved, '/'.join(fmts), out_dir))
        if failed:
            self.report({'WARNING'}, 'Could not save: %s' % ', '.join(failed))
        if missing and not saved:
            self.report({'WARNING'}, 'No textures found to save')


def _texture_dirs(objs, out_path, extra=''):
    dirs = []

    def add(d):
        if d and os.path.isdir(d) and d not in dirs:
            dirs.append(d)
    add(os.path.dirname(bpy.path.abspath(out_path)))
    for o in list(objs) + list(bpy.data.objects):
        for k in ('tt_source_path', 'tt_skl_path'):
            v = o.get(k)
            if isinstance(v, str) and v:
                add(os.path.dirname(bpy.path.abspath(v)))
    for m in bpy.data.materials:
        p = getattr(m, 'ttwd2', None)
        if p is not None and getattr(p, 'texture_dir', ''):
            add(bpy.path.abspath(p.texture_dir))
    for im in bpy.data.images:              # wherever loaded textures came from
        if im.filepath:
            add(os.path.dirname(bpy.path.abspath(im.filepath)))
    if bpy.data.filepath:
        add(os.path.dirname(bpy.data.filepath))
    if extra:
        add(bpy.path.abspath(extra))
    return dirs


def _copy_textures(names, objs, out_path, extra=''):
    """Copy <name>.d3dtx for each name from the folders the objects were imported from
    into the folder of out_path. Returns (copied file names, names not found)."""
    import shutil
    from .blender_prop import find_file, _clean
    out_dir = os.path.dirname(bpy.path.abspath(out_path))
    dirs = [d for d in _texture_dirs(objs, out_path, extra) if d != out_dir]
    copied, missing = [], []
    for n in names:
        fn = n + '.d3dtx'
        if find_file(out_dir, fn):
            copied.append(fn + ' (already there)')
            continue
        src = None
        for d in dirs:
            src = find_file(d, fn)
            if src:
                break
        if src:
            fn = _clean(os.path.basename(src))
            shutil.copyfile(src, os.path.join(out_dir, fn))
            copied.append(fn)
        else:
            missing.append(n)
    return copied, missing


class TTWD2_OT_export_mesh(Operator, ExportHelper):
    """Export selected meshes to a Telltale TWD .d3dmesh (Season Two, or Definitive Series when the objects came from a Definitive Series mesh)"""
    bl_idname = "export_scene.telltale_twd2_d3dmesh"
    bl_label = "Export TWD S2 / Definitive (.d3dmesh)"
    filename_ext = ".d3dmesh"
    filter_glob: StringProperty(default="*.d3dmesh", options={'HIDDEN'})

    use_selection: BoolProperty(name="Selected only", default=True)
    apply_modifiers: BoolProperty(name="Apply modifiers",
                                  description="Apply modifiers (except Armature) before export",
                                  default=True)
    max_bones: IntProperty(name="Max bones per palette", default=64, min=4, max=85,
                           description="Bones per skinning palette (TWD S2 meshes use up to 64)")
    keep_objects_separate: BoolProperty(
        name="Keep objects separate", default=True,
        description="Write every object as its own triangle set(s), in object order (split "
                    "parts in their original game order). Off: objects that share a material "
                    "are merged into one set")
    include_target_parts: BoolProperty(
        name="Include all parts of the target mesh", default=True,
        description="When the file name matches a mesh you imported (e.g. "
                    "sk54_kenny202.d3dmesh), also export every visible object that came from "
                    "it, so selecting only a new or edited piece cannot drop the rest. Hide a "
                    "part to leave it out")
    all_uv_layers: BoolProperty(
        name="Write UV1-UV4", default=False,
        description="Always write all four UV channels (UV1, UV2, UV3, UV4), adding the UV2 / "
                    "UV4 slots (Season Two) or layers (Definitive Series) the mesh lacks; a "
                    "channel with no Blender layer is a copy of UV1. Off: only the channels the "
                    "mesh has, plus edited ones with 'Add missing UV slots'")
    target_game: EnumProperty(
        name="Game",
        description="Which game's .d3dmesh to write",
        items=[('AUTO', "Automatic", "Definitive Series if the objects (or the template) come "
                                     "from a Definitive Series mesh, else Season Two"),
               ('S2', "Season Two", "The Walking Dead: Season Two (MSV5)"),
               ('DS', "Definitive Series", "The Walking Dead: The Telltale Definitive Series "
                                           "(MSV6)")],
        default='AUTO')
    template_mesh: StringProperty(
        name="Template .d3dmesh",
        description="Optional: a game mesh of the chosen game to take the file layout, "
                    "materials and settings from - needed to write objects of one game as the "
                    "other (e.g. the Definitive Series sk54_kenny202.d3dmesh for a Season Two "
                    "part). Empty: an imported mesh of that game in this scene, if any",
        subtype='FILE_PATH', default="")
    add_uv_slots: BoolProperty(
        name="Add missing UV slots", default=False,
        description="Write UV2 / UV4 (and UV3) even if the mesh has no vertex slot for them: "
                    "Season Two adds the slot to the vertex layout (4 more bytes per vertex), "
                    "the Definitive Series adds a UV layer (its own buffer, 8 bytes per vertex). "
                    "Only layers that differ from UV1 are written. The game meshes only use UV1 "
                    "and UV3, so whether the games read UV2 / UV4 is untested")
    bake_new_textures: BoolProperty(
        name="Move new textures into the mesh's own", default=False,
        description="Parts that use textures the original mesh did not (e.g. Luke's jeans on "
                    "Kenny) are moved onto the mesh's own textures, in space no longer used "
                    "(e.g. Kenny's deleted legs): their pixels are copied into edited copies of "
                    "those textures, written next to the mesh. The game may not load textures "
                    "the original mesh did not use, and those parts then render black. Note: "
                    "the edited textures replace the originals for every mesh that uses them")
    write_material_props: BoolProperty(
        name="Write material .prop files (Definitive Series)", default=True,
        description="Definitive Series: for each new material, or one whose textures changed, "
                    "write its material .prop (e.g. sk54_kenny202_sk54_luke_body.prop) next to "
                    "the mesh, matching the copy inside the mesh")
    texture_folder: StringProperty(
        name="Texture folder", subtype='DIR_PATH', default='',
        description="Extra folder with .d3dtx files (besides the folders the meshes were "
                    "imported from and the materials' texture folders)")
    copy_textures: EnumProperty(
        name="Copy textures",
        description="Copy .d3dtx files from the folders the meshes were imported from into the "
                    "export folder, so they can be shipped with the mod. The game only finds a "
                    "texture if it is in an archive loaded for that episode/scene",
        items=[('NEW', "New ones", "Only textures the original mesh did not use (e.g. another "
                                   "character's)"),
               ('ALL', "All", "Every texture the mesh uses - for a character used in an episode "
                              "or scene it does not normally appear in"),
               ('NONE', "None", "Copy nothing")],
        default='NEW')
    merge_layer2: BoolProperty(
        name="Merge UV Layer 2", default=True,
        description="Before writing, merge the UVs of each exported mesh's '(Layer 2)' "
                    "object into its UV layer 2 (UV3), so UV edits made on the Layer 2 object "
                    "are exported. Only UVs are merged")
    include_split_parts: BoolProperty(
        name="Include split parts", default=True,
        description="Also export the other visible parts of a mesh that was split on import, "
                    "so the whole .d3dmesh is written even if only one part is selected. Hide a "
                    "part to leave it out")

    def execute(self, context):
        from . import blender_export as BE
        objs = context.selected_objects if self.use_selection else context.scene.objects
        objs = [o for o in objs if o.type == 'MESH' and not o.get('tt_layer2_preview')]
        if not objs and context.active_object and context.active_object.type == 'MESH' \
                and not context.active_object.get('tt_layer2_preview'):
            objs = [context.active_object]
        target = os.path.basename(bpy.path.ensure_ext(self.filepath, '.d3dmesh')).lower()
        if self.include_target_parts:
            import json as _json
            # only parts of the game being written (a scene may hold both games' Kenny)
            want_tds = {'DS': True, 'S2': False}.get(self.target_game)
            if want_tds is None:
                from . import blender_tds as _BT
                want_tds = any(_BT.is_tds_object(o) for o in objs)
            for o in context.scene.objects:
                if o.type != 'MESH' or o in objs or 'tt_mesh_meta' not in o:
                    continue
                try:
                    mm_ = _json.loads(o['tt_mesh_meta'])
                except ValueError:
                    continue
                src = mm_.get('name', '').lower()
                if (mm_.get('game') == 'tds') != want_tds:
                    continue
                if src == target and o.visible_get():
                    objs.append(o)
        if self.include_split_parts:
            groups = {o.get('tt_split_group') for o in objs if o.get('tt_split_group')}
            if groups:
                extra = [o for o in context.scene.objects if o.type == 'MESH'
                         and o.get('tt_split_group') in groups and o not in objs
                         and o.visible_get()]
                objs = objs + extra
            objs.sort(key=lambda o: (o.get('tt_split_group', ''), o.get('tt_set_order', 0),
                                     o.get('tt_split_part', 0)))
        if not objs:
            self.report({'ERROR'}, 'Select at least one mesh object')
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        if self.merge_layer2:
            from .blender_import import merge_layer2 as _merge_l2
            links = {o.get('tt_layer2_link') for o in objs} - {None}
            for o2 in context.scene.objects:
                if o2.get('tt_layer2_preview') in links:
                    done, missing, _t = _merge_l2(o2, objs)
                    if missing:
                        self.report({'WARNING'}, '%s: %d corners could not be matched to the '
                                    'mesh; their UV3 is kept' % (o2.name, missing))
        from . import blender_tds as BT
        tpl = bpy.path.abspath(self.template_mesh) if self.template_mesh else ''
        if tpl and not os.path.isfile(tpl):
            self.report({'ERROR'}, 'Template not found: %s' % tpl)
            return {'CANCELLED'}
        game = self.target_game
        if game == 'AUTO':
            game = 'DS' if (any(BT.is_tds_object(o) for o in objs) or
                            (tpl and BT.is_tds_file(tpl))) else 'S2'
        if game == 'DS':
            if tpl and not BT.is_tds_file(tpl):
                self.report({'ERROR'}, 'The template is a Season Two mesh; pick a Definitive '
                            'Series one (or none to use one imported in this scene)')
                return {'CANCELLED'}
            return self._export_tds(context, objs, tpl)
        template_meta = None
        if tpl:
            if BT.is_tds_file(tpl):
                self.report({'ERROR'}, 'The template is a Definitive Series mesh; pick a '
                            'Season Two one')
                return {'CANCELLED'}
            from . import blender_import as BI
            from . import d3dmesh as D
            template_meta = BI.make_meta(D.D3DMesh.from_file(tpl),
                                         _resolver(context, os.path.dirname(tpl)))
        elif not any(BE._s2_meta(o) for o in objs):
            self.report({'WARNING'}, 'No Season Two mesh to follow (none imported and no '
                        'template): writing a generic Season Two layout. Set a Template '
                        '.d3dmesh for a game-safe file')
        if any(BT.is_tds_object(o) for o in objs):
            self.report({'WARNING'}, 'Writing Definitive Series objects as Season Two: their '
                        'textures must be Season Two .d3dtx files (Definitive Series ones '
                        "can't be read by Season Two)")
        try:
            st = BE.export_d3dmesh(context, objs, self.filepath, apply_modifiers=self.apply_modifiers,
                                   max_bones=self.max_bones,
                                   keep_objects_separate=self.keep_objects_separate,
                                   add_uv_slots=self.add_uv_slots,
                                   all_uv_layers=self.all_uv_layers,
                                   report=lambda s: self.report({'WARNING'}, s),
                                   template_meta=template_meta)
        except Exception as ex:
            traceback.print_exc()
            self.report({'ERROR'}, 'Export failed: %s' % ex)
            return {'CANCELLED'}
        for o in objs:
            # which game file each object now lives in (used by the .prop reference update)
            o['tt_export_file'] = os.path.basename(bpy.path.ensure_ext(self.filepath, '.d3dmesh'))
        self.report({'INFO'}, 'Exported %(verts)d vertices, %(tris)d triangles, %(sets)d sets, '
                              '%(palettes)d bone palettes' % st + ' from %d object(s): %s'
                    % (len(objs), ', '.join(o.name for o in objs[:6]) +
                       (' ...' if len(objs) > 6 else '')))
        # warn when the file ends up much smaller than the game mesh it replaces
        import json as _json
        orig_tris = 0
        for o in bpy.data.objects:
            if o.type == 'MESH' and 'tt_mesh_meta' in o:
                try:
                    mm = _json.loads(o['tt_mesh_meta'])
                except ValueError:
                    continue
                if mm.get('name', '').lower() == target and mm.get('num_tris'):
                    orig_tris = mm['num_tris']
                    break
        baked = []
        if self.bake_new_textures and st.get('new_textures'):
            from . import bake as BK
            dirs = _texture_dirs(objs, self.filepath, self.texture_folder)
            from .blender_prop import find_file

            def _find(n):
                for d in dirs:
                    p = find_file(d, n + '.d3dtx')
                    if p:
                        return p
                return None
            notes = []
            try:
                baked = BK.bake_new_textures(
                    bpy.path.abspath(bpy.path.ensure_ext(self.filepath, '.d3dmesh')),
                    st.get('orig_texture_order'), st.get('all_textures', []), _find,
                    os.path.dirname(bpy.path.abspath(self.filepath)), notes.append,
                    own_prefix=os.path.splitext(target)[0])
            except Exception as ex:
                traceback.print_exc()
                notes.append('Moving new textures failed: %s' % ex)
            for n in notes:
                self.report({'ERROR'} if n.startswith(('Could not', 'Moving')) else {'INFO'}, n)
        new_left = [n for n in st.get('new_textures', []) if n not in baked]
        want = [n for n in st.get('all_textures', []) if n not in baked] \
            if self.copy_textures == 'ALL' else new_left
        if want:
            copied, missing = [], list(want)
            if self.copy_textures != 'NONE':
                copied, missing = _copy_textures(want, objs, self.filepath, self.texture_folder)
            if copied:
                self.report({'INFO'}, 'Copied next to the mesh: %s' % ', '.join(copied))
            if missing and self.copy_textures != 'NONE':
                # a real problem: the files are not in any folder the meshes came from
                self.report({'WARNING'}, 'Not found next to the imported meshes, so not '
                            'copied: %s' % ', '.join(n + '.d3dtx' for n in missing))
            elif missing:
                self.report({'INFO'}, 'Textures not in the original mesh: %s'
                            % ', '.join(n + '.d3dtx' for n in missing))
        if orig_tris and st['tris'] < 0.5 * orig_tris:
            self.report({'WARNING'}, '%s now has %d triangles; the original had %d. If parts '
                        'are missing in game, check which objects were exported.'
                        % (os.path.basename(self.filepath), st['tris'], orig_tris))
        return {'FINISHED'}


    def _export_tds(self, context, objs, template=''):
        """The Walking Dead: The Telltale Definitive Series mesh."""
        from . import blender_tds as BT
        from . import tds_texture as TX
        from .blender_prop import find_file, _clean
        path = bpy.path.abspath(bpy.path.ensure_ext(self.filepath, '.d3dmesh'))
        try:
            st = BT.export_tds_mesh(context, objs, path, apply_modifiers=self.apply_modifiers,
                                    template_path=template or None,
                                    add_uv_slots=self.add_uv_slots,
                                    all_uv_layers=self.all_uv_layers,
                                    report=lambda s: self.report({'WARNING'}, s))
        except Exception as ex:
            traceback.print_exc()
            self.report({'ERROR'}, 'Export failed: %s' % ex)
            return {'CANCELLED'}
        for o in objs:
            o['tt_export_file'] = os.path.basename(path)
        self.report({'INFO'}, 'Exported (Definitive Series) %(verts)d vertices, %(tris)d '
                              'triangles, %(sets)d batches' % st + ' from %d object(s)' % len(objs))
        out_dir = os.path.dirname(path)
        gone = []
        if self.bake_new_textures and st['new_textures']:
            # move parts with new textures into the mesh's own textures (as for Season Two)
            from . import bake as BK
            from .bake_tds import TDSModel
            all_dirs = _texture_dirs(objs, path, self.texture_folder)

            def _find(n):
                for d in all_dirs:
                    p = find_file(d, n + '.d3dtx')
                    if p:
                        return p
                return None
            notes = []
            try:
                gone = BK.bake_new_textures(
                    path, st['orig_texture_order'], st['all_textures'], _find, out_dir,
                    notes.append, own_prefix=os.path.splitext(os.path.basename(path))[0],
                    model=TDSModel(path))
            except Exception as ex:
                traceback.print_exc()
                notes.append('Moving new textures failed: %s' % ex)
            for n in notes:
                if n.startswith(('Could not', 'Moving')):
                    n += ' - the part keeps its own textures instead'
                    self.report({'WARNING'}, n)
                else:
                    self.report({'INFO'}, n)
        if self.write_material_props and st.get('material_props'):
            from . import prop as PP
            from . import tds_material as TM
            from .tds_mesh import TDSMesh
            written = []
            try:
                final = TDSMesh.from_file(path)
                for mm in final.materials:
                    nm = st['material_props'].get('%016x' % mm.hash)
                    if not nm:
                        continue
                    q = TM.to_prop_file(PP.PropertySet.from_body(mm.body), nm)
                    q.save(os.path.join(out_dir, nm + '.prop'))
                    written.append(nm + '.prop')
            except Exception as ex:
                traceback.print_exc()
                self.report({'ERROR'}, 'Writing material .prop files failed: %s' % ex)
            if written:
                self.report({'INFO'}, 'Wrote material .prop: %s - ship with the mod'
                            % ', '.join(written))
        want = st['all_textures'] if self.copy_textures == 'ALL' else st['new_textures']
        want = [n for n in want if n not in gone]
        if self.copy_textures == 'NONE' or not want:
            return {'FINISHED'}
        import shutil
        dirs = [d for d in _texture_dirs(objs, path, self.texture_folder) if d != out_dir]
        done, converted, missing, failed = [], [], [], []
        for n in want:
            fn = n + '.d3dtx'
            have = find_file(out_dir, fn)
            src = have
            if src is None:
                for d in dirs:
                    src = find_file(d, fn)
                    if src:
                        break
            if src is None:
                missing.append(fn)
                continue
            if TX.is_season2_texture(src):
                # Season Two texture: the Definitive Series can't read it - convert it
                slot = st['texture_slots'].get(n, 'diffuse')
                tpl = st['slot_templates'].get(slot)
                if not tpl:
                    # none of the target's own: the built-in header of that kind
                    tpl = {'normal': 'normal', 'detail': 'detail', 'ink': 'detail',
                           'specular': 'specular'}.get(slot) or TX.kind_of(n, src)
                try:
                    if have:
                        tmp = have + '.s2'
                        shutil.copyfile(have, tmp)
                        src = tmp
                    TX.convert(src, tpl, os.path.join(out_dir, fn), n,
                               invert=(slot in ('detail', 'ink')))
                    converted.append(fn)
                    if have:
                        os.remove(src)
                except Exception as ex:
                    traceback.print_exc()
                    failed.append('%s (%s)' % (fn, ex))
                continue
            if have:
                done.append(fn + ' (already there)')
            else:
                dst = _clean(os.path.basename(src))
                shutil.copyfile(src, os.path.join(out_dir, dst))
                done.append(dst)
        if done:
            self.report({'INFO'}, 'Copied next to the mesh: %s' % ', '.join(done))
        if converted:
            self.report({'INFO'}, 'Converted Season Two textures for the Definitive Series: %s'
                        % ', '.join(converted))
        if failed:
            self.report({'ERROR'}, 'Could not convert: %s' % ', '.join(failed))
        if missing:
            self.report({'WARNING'}, 'Not found next to the imported meshes, so not copied: %s'
                        % ', '.join(missing))
        return {'FINISHED'}


class TTWD2_OT_export_skl(Operator, ExportHelper):
    """Export the active armature to a Telltale TWD .skl (same game as the imported .skl)"""
    bl_idname = "export_scene.telltale_twd2_skl"
    bl_label = "Export TWD S2 / Definitive (.skl)"
    filename_ext = ".skl"
    filter_glob: StringProperty(default="*.skl", options={'HIDDEN'})

    def execute(self, context):
        from . import blender_export as BE
        arm = context.active_object
        if arm is None or arm.type != 'ARMATURE':
            for o in context.selected_objects:
                if o.type == 'ARMATURE':
                    arm = o
                    break
                if o.parent and o.parent.type == 'ARMATURE':
                    arm = o.parent
                    break
        if arm is None or arm.type != 'ARMATURE':
            self.report({'ERROR'}, 'Select an armature')
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        try:
            n = BE.export_skl(arm, self.filepath)
        except Exception as ex:
            traceback.print_exc()
            self.report({'ERROR'}, 'Export failed: %s' % ex)
            return {'CANCELLED'}
        self.report({'INFO'}, 'Exported %d bones' % n)
        return {'FINISHED'}


class TTWD2_OT_convert_d3dtx(Operator, ImportHelper):
    """Convert Season Two .d3dtx textures to The Telltale Definitive Series format"""
    bl_idname = "telltale_twd2.convert_d3dtx"
    bl_label = "Convert to Definitive Series"
    bl_options = {'REGISTER'}
    filename_ext = ".d3dtx"
    filter_glob: StringProperty(default="*.d3dtx", options={'HIDDEN'})
    files: CollectionProperty(type=OperatorFileListElement, options={'HIDDEN', 'SKIP_SAVE'})
    directory: StringProperty(subtype='DIR_PATH', options={'HIDDEN', 'SKIP_SAVE'})

    kind: EnumProperty(
        name="Texture kind",
        description="Which Definitive Series texture settings to use",
        items=[('AUTO', "Automatic", "From the name: _nm normal map, _detail ink map, _spec "
                                     "specular, else colour (with transparency if it has any)"),
               ('diffuse', "Colour", "Opaque colour map (DXT1)"),
               ('diffuse_alpha', "Colour with transparency", "Hair cards, eye covers (DXT5)"),
               ('normal', "Normal map", "DXT5 normal map"),
               ('detail', "Detail (ink)", "Ink map"),
               ('specular', "Specular", "Specular map")],
        default='AUTO')
    invert_ink: BoolProperty(
        name="Invert ink maps", default=True,
        description="Season Two ink is black lines on white, the Definitive Series white on "
                    "black: invert detail maps")
    output_folder: StringProperty(
        name="Output folder", subtype='DIR_PATH', default="",
        description="Where the converted textures go. Empty: a 'definitive' folder next to "
                    "the textures")
    template: StringProperty(
        name="Template .d3dtx", subtype='FILE_PATH', default="",
        description="Optional: a Definitive Series texture to copy the settings from instead "
                    "of the built-in ones")

    def execute(self, context):
        from . import tds_texture as TX
        paths = [os.path.join(self.directory, f.name) for f in self.files if f.name] \
            or [self.filepath]
        paths = [p for p in paths if p.lower().endswith('.d3dtx') and os.path.isfile(p)]
        if not paths:
            self.report({'ERROR'}, 'No .d3dtx files selected')
            return {'CANCELLED'}
        tpl = bpy.path.abspath(self.template) if self.template else None
        if tpl and not os.path.isfile(tpl):
            self.report({'ERROR'}, 'Template not found: %s' % tpl)
            return {'CANCELLED'}
        done, skipped, failed = [], [], []
        for p in paths:
            out = bpy.path.abspath(self.output_folder) if self.output_folder else \
                os.path.join(os.path.dirname(p), 'definitive')
            with open(p, 'rb') as f:
                magic = f.read(4)
            if magic == b'6VSM':
                skipped.append(os.path.basename(p))
                continue
            try:
                kind = self.kind if self.kind != 'AUTO' else TX.kind_of(p, p)
                dst, kind = TX.convert_file(p, out, kind=kind, template=tpl,
                                            invert=(kind == 'detail' and self.invert_ink))
                done.append('%s (%s)' % (os.path.basename(dst), kind))
            except Exception as ex:
                traceback.print_exc()
                failed.append('%s: %s' % (os.path.basename(p), ex))
        if done:
            self.report({'INFO'}, 'Converted %d: %s' % (len(done), ', '.join(done)))
        if skipped:
            self.report({'WARNING'}, 'Already Definitive Series, skipped: %s' % ', '.join(skipped))
        if failed:
            self.report({'ERROR'}, 'Failed: %s' % '; '.join(failed))
        return {'FINISHED'} if done else {'CANCELLED'}


class TTWD2_OT_dump_json(Operator, ImportHelper):
    """Write the header of Definitive Series .d3dmesh / .skl files to .json with the engine's
    field names (TelltaleD3DMeshHeaderV55, Skeleton::Entry, TelltaleMetaHeaderVersion6)"""
    bl_idname = "telltale_twd2.dump_json"
    bl_label = "Dump to JSON"
    bl_options = {'REGISTER'}
    filename_ext = ".d3dmesh"
    filter_glob: StringProperty(default="*.d3dmesh;*.skl;*.anm;*.chore;*.scene;*.style;*.ptable",
                                options={'HIDDEN'})
    files: CollectionProperty(type=OperatorFileListElement, options={'HIDDEN', 'SKIP_SAVE'})
    directory: StringProperty(subtype='DIR_PATH', options={'HIDDEN', 'SKIP_SAVE'})

    include_vertex_data: BoolProperty(
        name="Include vertex data", default=False,
        description="Also write index buffers and decoded vertices (d3dmeshData). Files get "
                    "large (about 1 MB per 1000 vertices)")

    def execute(self, context):
        from . import tds_json
        paths = [os.path.join(self.directory, f.name) for f in self.files if f.name] \
            or [self.filepath]
        paths = [p for p in paths if os.path.isfile(p)]
        done, failed = [], []
        for p in paths:
            try:
                out = tds_json.dump(p, resolver=_resolver(context, os.path.dirname(p)),
                                    include_data=self.include_vertex_data)
                done.append(os.path.basename(out))
            except Exception as ex:
                traceback.print_exc()
                failed.append('%s: %s' % (os.path.basename(p), ex))
        if done:
            self.report({'INFO'}, 'Wrote %s (next to the source files)' % ', '.join(done))
        if failed:
            self.report({'ERROR'}, 'Failed: %s' % '; '.join(failed))
        return {'FINISHED'} if done else {'CANCELLED'}


def menu_import(self, context):
    self.layout.operator(TTWD2_OT_import.bl_idname, text="Telltale TWD S2 / Definitive Series (.d3dmesh/.skl/.prop)")


def menu_export(self, context):
    self.layout.operator(TTWD2_OT_export_mesh.bl_idname, text="Telltale TWD S2 / Definitive Mesh (.d3dmesh)")
    self.layout.operator(TTWD2_OT_export_skl.bl_idname, text="Telltale TWD S2 / Definitive Skeleton (.skl)")
    self.layout.operator("export_scene.telltale_twd2_prop",
                         text="Telltale TWD S2 / Definitive Properties (.prop)")
    self.layout.operator(TTWD2_OT_convert_d3dtx.bl_idname,
                         text="Telltale .d3dtx: Season Two to Definitive Series")
    self.layout.operator(TTWD2_OT_dump_json.bl_idname,
                         text="Telltale file contents (.json): mesh, skeleton, anm, chore, scene, style, ptable")


classes = [TTWD2_Preferences, TTWD2_OT_import, TTWD2_OT_export_mesh, TTWD2_OT_export_skl,
           TTWD2_OT_convert_d3dtx, TTWD2_OT_dump_json]

if hasattr(bpy.types, 'FileHandler'):
    class TTWD2_FH_import(bpy.types.FileHandler):
        bl_idname = "TTWD2_FH_import"
        bl_label = "Telltale TWD S2"
        bl_import_operator = "import_scene.telltale_twd2"
        bl_file_extensions = ".d3dmesh;.skl;.prop;.anm;.chore;.scene;.ptable;.style"

        @classmethod
        def poll_drop(cls, context):
            return context.area is not None and context.area.type == 'VIEW_3D'

    classes.append(TTWD2_FH_import)


def register():
    from . import blender_material, blender_uv, blender_prop, blender_states
    blender_material.register()
    blender_uv.register()
    blender_prop.register()
    blender_states.register()
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.TOPBAR_MT_file_import.append(menu_import)
    bpy.types.TOPBAR_MT_file_export.append(menu_export)


def unregister():
    bpy.types.TOPBAR_MT_file_export.remove(menu_export)
    bpy.types.TOPBAR_MT_file_import.remove(menu_import)
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
    from . import blender_material, blender_uv, blender_prop, blender_states
    blender_states.unregister()
    blender_prop.unregister()
    blender_uv.unregister()
    blender_material.unregister()
