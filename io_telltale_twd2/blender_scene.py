"""Import Telltale .scene files: one empty per agent at its 'Scene: Location Info' transform
(attached agents parented), in a collection named after the scene. Optionally imports each
agent's model: its own <agent>.prop (or the parent .prop the scene names, or <agent>.d3dmesh)
when that file is next to the scene."""

import os

import bpy
from mathutils import Matrix, Quaternion, Vector

from .blender_import import CONV, CONV_INV
from .hashdb import crc64
from .tt_formats import Scene
from .tt_meta import folder_names


def _matrix(ag):
    x, y, z, w = ag.rot
    m = Matrix.Translation(Vector(ag.pos)) @ Quaternion((w, x, y, z)).normalized() \
        .to_matrix().to_4x4()
    return CONV @ m @ CONV_INV


def import_scene(context, path, resolver, import_models=True, model_kwargs=None,
                 include_hidden=True):
    sc = Scene.from_file(path)
    folder = os.path.dirname(os.path.abspath(path))
    coll = bpy.data.collections.new(sc.name or os.path.basename(path))
    context.scene.collection.children.link(coll)
    empties = {}
    for ag in sc.agents:
        if not include_hidden and not ag.visible:
            continue
        e = bpy.data.objects.new(ag.name, None)
        e.empty_display_type = 'ARROWS'
        e.empty_display_size = 0.25
        e['tt_agent'] = ag.name
        e['tt_parents'] = ['%016x' % h for h in ag.parents]
        if ag.attach_to:
            e['tt_attached_to'] = ag.attach_to
        coll.objects.link(e)
        e.matrix_world = _matrix(ag)
        if not ag.visible:
            e.hide_render = True
        empties[ag.name] = e
    for ag in sc.agents:
        e = empties.get(ag.name)
        if e is not None and ag.attach_to in empties:
            mw = e.matrix_world.copy()
            e.parent = empties[ag.attach_to]
            # the stored transform is local to the attached agent
            e.matrix_world = empties[ag.attach_to].matrix_world @ mw
    lines = ['%s: %d agents' % (sc.name, len(empties))]
    if not import_models:
        return coll, lines
    files = folder_names(folder, ('.prop', '.d3dmesh'))
    from . import blender_prop as BP
    from . import blender_import as BI
    kw = dict(model_kwargs or {})
    found = 0
    for ag in sc.agents:
        e = empties.get(ag.name)
        if e is None:
            continue
        cands = [crc64(ag.name + '.prop')] + list(ag.parents) + [crc64(ag.name + '.d3dmesh')]
        p = next((os.path.join(folder, files[h]) for h in cands if h in files), None)
        if p is None:
            continue
        before = set(bpy.data.objects)
        try:
            if p.lower().endswith('.prop'):
                BP.import_prop(context, p, resolver, **kw)
            else:
                from . import _find_skl_for
                sp = _find_skl_for(p)
                arm = BI.import_skl(context, sp, resolver) if sp else None
                BI.import_d3dmesh(context, p, resolver, armature=arm,
                                  **{k: v for k, v in kw.items()
                                     if k in ('load_textures', 'split', 'uv24', 'layer2')})
        except Exception as ex:
            lines.append('%s: %s' % (ag.name, ex))
            continue
        new = [o for o in bpy.data.objects if o not in before]
        for o in new:
            for c in list(o.users_collection):
                c.objects.unlink(o)
            coll.objects.link(o)
            if o.parent is None:
                o.parent = e
                o.matrix_parent_inverse = Matrix()
        found += 1
    lines.append('%d agent model(s) found next to the scene and imported' % found)
    return coll, lines
