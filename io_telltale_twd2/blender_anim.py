"""Import Telltale .anm animations onto an armature made by import_skl.

Each bone's pose basis is F^-1 @ Rest^-1 @ Anim @ F, where Rest / Anim are the bone's local
(parent-relative) Telltale transforms and F the bone's axis fix (tt_axis_fix) - the same frame
import_skl builds the bones in - so rotation and location keys are independent and are keyed
at their own times."""

import os

import bpy
from mathutils import Matrix, Quaternion, Vector

from .anm import Animation
from .hashdb import crc64


def bone_hash(name):
    """CRC of an armature bone's Telltale name ('0x...' names are the hash itself)."""
    base = name.split('.')[0] if '.' in name and name.rsplit('.', 1)[1].isdigit() else name
    if base.startswith('0x'):
        try:
            return int(base, 16)
        except ValueError:
            pass
    return crc64(base)


def armature_bones(arm_obj):
    """{bone CRC: bone name} for an armature imported from a .skl."""
    out = {}
    for b in arm_obj.data.bones:
        if 'tt_rest' in b:
            out.setdefault(bone_hash(b.name), b.name)
    return out


def find_armature(context, anim):
    """The armature for an animation: the active / selected one, else the scene armature
    sharing the most bones with it."""
    cands = []
    act = context.active_object
    if act is not None and act.type == 'ARMATURE':
        cands.append(act)
    if act is not None and act.type == 'MESH' and act.parent and act.parent.type == 'ARMATURE':
        cands.append(act.parent)
    cands += [o for o in context.selected_objects if o.type == 'ARMATURE']
    for o in cands:
        if set(armature_bones(o)) & set(anim.tracks):
            return o
    best, score = None, 0
    for o in context.scene.objects:
        if o.type == 'ARMATURE':
            s = len(set(armature_bones(o)) & set(anim.tracks))
            if s > score:
                best, score = o, s
    return best


def _rest(bone):
    r = bone['tt_rest']
    pos = Vector(r[0:3])
    x, y, z, w = r[3:7]
    return pos, Quaternion((w, x, y, z)).normalized()


def _fix(bone):
    f = bone.get('tt_axis_fix')
    return Quaternion(f).normalized() if f else Quaternion()


def import_anm(context, path, arm_obj=None, resolver=None, fps=None, start_frame=1,
               set_range=True, action_name=None):
    """Imports the animation as an Action on the armature. Returns (action, report lines)."""
    anim = Animation.from_file(path)
    arm_obj = arm_obj or find_armature(context, anim)
    if arm_obj is None:
        raise ValueError('No armature for this animation: import or select the character\'s '
                         '.skl (or its mesh) first')
    fps = fps or (context.scene.render.fps / context.scene.render.fps_base)
    name = action_name or os.path.splitext(os.path.basename(path))[0]
    bones = armature_bones(arm_obj)
    act = bpy.data.actions.new(name)
    act['tt_anm_path'] = os.path.abspath(path)
    if arm_obj.animation_data is None:
        arm_obj.animation_data_create()
    arm_obj.animation_data.action = act

    def curves(bname, prop, n):
        path_ = 'pose.bones["%s"].%s' % (bpy.utils.escape_identifier(bname), prop)
        out = []
        for i in range(n):
            fc = act.fcurves.find(path_, index=i) if hasattr(act, 'fcurves') else None
            if fc is None:
                fc = _new_fcurve(arm_obj, act, path_, i, bname)
            out.append(fc)
        return out

    used, missing = 0, []
    for h, tr in anim.tracks.items():
        bname = bones.get(h)
        if bname is None:
            missing.append(resolver.bone(h) if resolver else '%016x' % h)
            continue
        bone = arm_obj.data.bones[bname]
        pb = arm_obj.pose.bones[bname]
        pb.rotation_mode = 'QUATERNION'
        rpos, rq = _rest(bone)
        F = _fix(bone)
        Fi = F.inverted()
        rqi = rq.inverted()
        length = rpos.length
        if tr.rot:
            fcs = curves(bname, 'rotation_quaternion', 4)
            prev = None
            pts = [[] for _ in range(4)]
            for t, (x, y, z, w) in tr.rot:
                q = Fi @ rqi @ Quaternion((w, x, y, z)).normalized() @ F
                if prev is not None and prev.dot(q) < 0:
                    q.negate()
                prev = q
                for i in range(4):
                    pts[i].append((start_frame + t * fps, q[i]))
            for fc, p in zip(fcs, pts):
                _key(fc, p)
        if tr.loc:
            fcs = curves(bname, 'location', 3)
            pts = [[] for _ in range(3)]
            Fm = Fi.to_matrix()
            rm = rqi.to_matrix()
            for t, v in tr.loc:
                v = Vector(v) * (length if tr.relative else 1.0)
                d = Fm @ (rm @ (v - rpos))
                for i in range(3):
                    pts[i].append((start_frame + t * fps, d[i]))
            for fc, p in zip(fcs, pts):
                _key(fc, p)
        used += 1
    end = start_frame + anim.length * fps
    if set_range:
        context.scene.frame_start = start_frame
        context.scene.frame_end = max(start_frame + 1, int(round(end)))
    act.use_frame_range = True
    act.frame_range = (start_frame, max(start_frame + 1, end))
    act['tt_length'] = anim.length
    lines = ['%s: %d bones animated, %.2f s (%d frames at %g fps)'
             % (name, used, anim.length, int(round(anim.length * fps)), fps)]
    if missing:
        lines.append('%d animated bones are not in %s: %s'
                     % (len(missing), arm_obj.name, ', '.join(missing[:8])
                        + (' ...' if len(missing) > 8 else '')))
    return act, lines


def _new_fcurve(arm_obj, act, path_, index, group):
    """F-curve on an action, for both the legacy and the layered (Blender 4.4+) actions."""
    if hasattr(act, 'fcurve_ensure_for_datablock'):
        return act.fcurve_ensure_for_datablock(arm_obj, path_, index=index, group_name=group)
    return act.fcurves.new(path_, index=index, action_group=group)


def _key(fc, pts):
    fc.keyframe_points.add(len(pts))
    flat = [c for p in pts for c in p]
    fc.keyframe_points.foreach_set('co', flat)
    for kp in fc.keyframe_points:
        kp.interpolation = 'LINEAR'
    fc.update()


# ------------------------------------------------------------------ chores, tables, styles
def _anm_path(folder, h):
    from .tt_meta import folder_names
    n = folder_names(folder, ('.anm',)).get(h)
    return os.path.join(folder, n) if n else None


def import_chore(context, path, arm_obj=None, resolver=None, fps=None, start_frame=1):
    """Puts each Animation resource of a chore on its agent's armature as an NLA strip at the
    resource block's start time (blocks give start / end / scale / looping). Animations are
    looked up by name next to the chore. Returns report lines."""
    from .tt_formats import Chore, T_ANIMATION
    ch = Chore.from_file(path)
    folder = os.path.dirname(os.path.abspath(path))
    fps = fps or (context.scene.render.fps / context.scene.render.fps_base)
    lines, missing = [], []
    by_res = {}
    for ag in ch.agents:
        for i in ag['resources']:
            by_res.setdefault(i, []).append(ag['name'])
    placed = 0
    arm_used = None
    for i, res in enumerate(ch.resources):
        if res['type'] != T_ANIMATION or not res['enabled']:
            continue
        p = _anm_path(folder, res['object'])
        if p is None:
            missing.append('0x%016x' % res['object'])
            continue
        anim = Animation.from_file(p)
        arm = arm_obj or find_armature(context, anim)
        if arm is None:
            lines.append('%s: no armature with its bones' % os.path.basename(p))
            continue
        act, l2 = import_anm(context, p, arm, resolver, fps=fps, start_frame=0,
                             set_range=False)
        act.use_fake_user = True
        arm.animation_data.action = None
        track = arm.animation_data.nla_tracks.new()
        track.name = '%s: %s' % (ch.name, ', '.join(by_res.get(i, [])) or 'resource %d' % i)
        for b in res['blocks'] or [{'start': 0.0, 'end': res['length'], 'looping': False,
                                     'scale': 1.0}]:
            strip = track.strips.new(act.name, int(round(start_frame + b['start'] * fps)), act)
            strip.scale = b['scale'] or 1.0
            if b['looping'] and res['length'] > 0:
                strip.repeat = max(1.0, (b['end'] - b['start']) / (res['length'] * strip.scale))
            placed += 1
        arm_used = arm
    if arm_used is not None:
        context.scene.frame_start = start_frame
        context.scene.frame_end = max(start_frame + 1, int(round(start_frame + ch.length * fps)))
    lines.insert(0, '%s: %.2f s, %d animation block(s) placed' % (ch.name, ch.length, placed))
    if missing:
        lines.append('Animations not found next to the chore: %s' % ', '.join(missing))
    return lines


def import_anim_list(context, path, items, arm_obj=None, resolver=None):
    """Imports the named animations (label, CRC) found next to `path` as Actions (fake user,
    not assigned) - for phoneme tables and style guides. Returns report lines."""
    folder = os.path.dirname(os.path.abspath(path))
    base = os.path.splitext(os.path.basename(path))[0]
    done, missing = 0, []
    for label, h in items:
        p = _anm_path(folder, h)
        if p is None:
            missing.append(label)
            continue
        anim = Animation.from_file(p)
        arm = arm_obj or find_armature(context, anim)
        if arm is None:
            missing.append(label + ' (no armature)')
            continue
        prev = arm.animation_data.action if arm.animation_data else None
        act, _l = import_anm(context, p, arm, resolver, set_range=False,
                             action_name='%s %s' % (base, label))
        act.use_fake_user = True
        arm.animation_data.action = prev
        done += 1
    lines = ['%s: %d animation(s) imported as actions' % (os.path.basename(path), done)]
    if missing:
        lines.append('%d not found next to the file: %s' % (len(missing), ', '.join(missing[:10])
                                                             + (' ...' if len(missing) > 10
                                                                else '')))
    return lines
