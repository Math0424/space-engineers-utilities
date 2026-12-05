import bpy
import math
import os
import re
import xml.etree.ElementTree as ET

from copy                   import deepcopy
from mathutils             import Euler, Matrix, Quaternion, Vector
from bpy_extras             import anim_utils
from bpy_extras.io_utils    import axis_conversion

from ..seut_errors          import seut_report
from ..seut_utils           import get_abs_path
from .seut_animations       import TRIGGER_EVENTS, TRIGGER_CONDITIONS
from .seut_animation_pose   import is_subpart_empty, subpart_empties, has_rest, rest_basis, rest_channels, store_rest


FORMAT_VERSION = 3
TICKS_PER_SECOND = 60
FRAME_EPSILON = 0.0001

TRACKS = ('Position', 'Rotation', 'Scale')
TOLERANCE = {
    'Position': 0.0005,
    'Rotation': math.radians(0.1),
    'Scale': 0.0005,
}

PENNER = {
    'SINE': 'Sine', 'QUAD': 'Quad', 'CUBIC': 'Cubic', 'QUART': 'Quart', 'QUINT': 'Quint',
    'EXPO': 'Expo', 'CIRC': 'Circ', 'BACK': 'Back', 'BOUNCE': 'Bounce', 'ELASTIC': 'Elastic',
}
PENNER_BLENDER = {v: k for k, v in PENNER.items()}
EASING_PREFIX = {'EASE_IN': 'In', 'EASE_OUT': 'Out', 'EASE_IN_OUT': 'InOut'}
PREFIX_EASING = {v: k for k, v in EASING_PREFIX.items()}


# Must match AnimationEngine's Easing curves
_C1 = 1.70158
_C3 = _C1 + 1
_C4 = 2 * math.pi / 3


def _bounce_out(t):
    n1, d1 = 7.5625, 2.75
    if t < 1 / d1:
        return n1 * t * t
    if t < 2 / d1:
        t -= 1.5 / d1
        return n1 * t * t + 0.75
    if t < 2.5 / d1:
        t -= 2.25 / d1
        return n1 * t * t + 0.9375
    t -= 2.625 / d1
    return n1 * t * t + 0.984375


EASE_IN = {
    'Sine': lambda t: 1 - math.cos(t * math.pi / 2),
    'Quad': lambda t: t * t,
    'Cubic': lambda t: t ** 3,
    'Quart': lambda t: t ** 4,
    'Quint': lambda t: t ** 5,
    'Expo': lambda t: 0.0 if t <= 0 else 2 ** (10 * t - 10),
    'Circ': lambda t: 1 - math.sqrt(max(0.0, 1 - t * t)),
    'Back': lambda t: _C3 * t ** 3 - _C1 * t * t,
    'Elastic': lambda t: t if t <= 0 or t >= 1 else -(2 ** (10 * t - 10) * math.sin((t * 10 - 10.75) * _C4)),
    'Bounce': lambda t: 1 - _bounce_out(1 - t),
}


def bezier_timing(x1, y1, x2, y2):
    """CSS style cubic-bezier timing curve from (0, 0) to (1, 1)"""

    def axis(a1, a2, s):
        return 3 * a1 * s * (1 - s) ** 2 + 3 * a2 * s * s * (1 - s) + s ** 3

    def timing(t):
        if t <= 0 or t >= 1:
            return t
        lo, hi = 0.0, 1.0
        s = t
        for _ in range(48):
            if axis(x1, x2, s) < t:
                lo = s
            else:
                hi = s
            s = (lo + hi) / 2
        return axis(y1, y2, s)

    return timing


def ease_function(name, curve=None):
    if name == 'Linear':
        return lambda t: t
    if name == 'Constant':
        return lambda t: 1.0 if t >= 1 else 0.0
    if name == 'Bezier':
        return bezier_timing(*curve)
    for prefix in ('InOut', 'In', 'Out'):
        family = name[len(prefix):]
        if name.startswith(prefix) and family in EASE_IN:
            f = EASE_IN[family]
            if prefix == 'In':
                return f
            if prefix == 'Out':
                return lambda t: 1 - f(1 - t)
            return lambda t: f(2 * t) / 2 if t < 0.5 else 1 - f(2 - 2 * t) / 2
    raise ValueError(f"Unknown easing '{name}'")


def slerp(a: Quaternion, b: Quaternion, t: float) -> Quaternion:
    """Shortest path and unclamped, the same as VRageMath's Quaternion.Slerp"""
    dot = a.dot(b)
    sign = 1.0
    if dot < 0:
        dot = -dot
        sign = -1.0
    if dot > 0.999999:
        s1, s2 = 1 - t, sign * t
    else:
        omega = math.acos(min(1.0, dot))
        inv = 1 / math.sin(omega)
        s1, s2 = math.sin((1 - t) * omega) * inv, sign * math.sin(t * omega) * inv
    return Quaternion((a.w * s1 + b.w * s2, a.x * s1 + b.x * s2, a.y * s1 + b.y * s2, a.z * s1 + b.z * s2))


def interpolate(track, a, b, t):
    if track == 'Rotation':
        return slerp(a, b, t)
    return a.lerp(b, t)


def difference(track, a, b):
    if track == 'Rotation':
        return 2 * math.acos(min(1.0, abs(a.normalized().dot(b.normalized()))))
    return (a - b).length


def subpart_name(obj) -> str:
    """The name the FBX export gives the empty: without a Blender '.001' suffix"""
    name = re.sub(r'\.\d{3}$', '', obj.name)
    return name[len('subpart_'):] if name.startswith('subpart_') else name


def owner_scene(obj):
    for scene in bpy.data.scenes:
        if obj.name in scene.objects and scene.seut.sceneType in ('mainScene', 'subpart'):
            return scene
    return obj.users_scene[0] if obj.users_scene else None


def parent_subparts(obj) -> list:
    """Subparts nest by scene: an empty in a subpart scene hangs from every empty that links that scene.
    [None] for a subpart that has no parent"""
    scene = owner_scene(obj)
    if scene is None or scene.seut.sceneType != 'subpart':
        return [None]
    parents = [subpart_name(other) for other in subpart_empties() if other.seut.linkedScene == scene]
    return parents or [None]


def exported_scenes(scene) -> set:
    """The scene and every subpart scene linked from it, transitively"""
    scenes = {scene}
    pending = [scene]
    while pending:
        current = pending.pop()
        for obj in subpart_empties():
            linked = obj.seut.linkedScene
            if linked is not None and linked not in scenes and owner_scene(obj) == current:
                scenes.add(linked)
                pending.append(linked)
    return scenes


def axis_matrix(scene, subpart=None) -> Matrix:
    # Same conversion SEUT's FBX export uses for that scene type
    if subpart is None:
        subpart = scene is not None and scene.seut.sceneType == 'subpart'
    return axis_conversion(to_forward='-Z' if subpart else 'Z', to_up='Y').to_4x4()


def rotation_path(obj) -> str:
    return {'QUATERNION': 'rotation_quaternion', 'AXIS_ANGLE': 'rotation_axis_angle'}.get(obj.rotation_mode, 'rotation_euler')


def track_paths(obj) -> dict:
    return {'Position': 'location', 'Rotation': rotation_path(obj), 'Scale': 'scale'}


class SubpartSpace:
    """Converts an empty's Blender transform to and from its parent space in SE coordinates"""

    def __init__(self, obj):
        self.obj = obj
        self.axes = axis_matrix(owner_scene(obj))
        self.axes_inverse = self.axes.inverted()
        # the model keeps the empty's own frame in subpart orientation, so a main scene empty carries the difference
        self.frame = self.axes @ axis_matrix(None, True).inverted()
        self.frame_inverse = self.frame.inverted()
        self.parent_inverse = obj.matrix_parent_inverse.copy() if obj.parent else Matrix.Identity(4)

    def to_se(self, basis: Matrix):
        return (self.axes @ self.parent_inverse @ basis @ self.axes_inverse @ self.frame).decompose()

    def to_basis(self, position, rotation, scale) -> Matrix:
        local = Matrix.LocRotScale(position, rotation, scale)
        return self.parent_inverse.inverted() @ self.axes_inverse @ local @ self.frame_inverse @ self.axes


class Sampler:
    """Evaluates an object's transform from F-Curves without changing the scene frame"""

    def __init__(self, obj, fcurves):
        self.obj = obj
        self.curves = {(fc.data_path, fc.array_index): fc for fc in fcurves}
        self.space = SubpartSpace(obj)
        self.rest = rest_channels(obj)

    def _channel(self, path, index, frame):
        fc = self.curves.get((path, index))
        return fc.evaluate(frame) if fc is not None else self.rest[path][index]

    def sample(self, frame):
        obj = self.obj
        loc = Vector([self._channel('location', i, frame) for i in range(3)])
        scale = Vector([self._channel('scale', i, frame) for i in range(3)])
        if obj.rotation_mode == 'QUATERNION':
            rot = Quaternion([self._channel('rotation_quaternion', i, frame) for i in range(4)]).normalized()
        elif obj.rotation_mode == 'AXIS_ANGLE':
            angle, x, y, z = [self._channel('rotation_axis_angle', i, frame) for i in range(4)]
            rot = Quaternion(Vector((x, y, z)), angle)
        else:
            rot = Euler([self._channel('rotation_euler', i, frame) for i in range(3)], obj.rotation_mode).to_quaternion()
        position, rotation, scale = self.space.to_se(Matrix.LocRotScale(loc, rot, scale))
        return {'Position': position, 'Rotation': rotation, 'Scale': scale}


def blender_ease(kf) -> str:
    if kf.interpolation == 'CONSTANT':
        return 'Constant'
    if kf.interpolation == 'LINEAR':
        return 'Linear'
    if kf.interpolation == 'BEZIER':
        return 'Bezier'
    easing = kf.easing
    if easing == 'AUTO':
        easing = 'EASE_OUT' if kf.interpolation in ('BACK', 'BOUNCE', 'ELASTIC') else 'EASE_IN'
    return EASING_PREFIX[easing] + PENNER[kf.interpolation]


def bezier_curve(k0, k1):
    dx = k1.co.x - k0.co.x
    dy = k1.co.y - k0.co.y
    clamp = lambda v: min(1.0, max(0.0, v))
    return (clamp((k0.handle_right.x - k0.co.x) / dx), (k0.handle_right.y - k0.co.y) / dy,
            clamp((k1.handle_left.x - k0.co.x) / dx), (k1.handle_left.y - k0.co.y) / dy)


def segment_ease(fcurves, t0, t1):
    """The easing of the first channel keyed at both ends of the segment; sampling decides whether it holds"""
    flat = None
    for fc in fcurves:
        points = fc.keyframe_points
        for i in range(len(points) - 1):
            k0, k1 = points[i], points[i + 1]
            if abs(k0.co.x - t0) > FRAME_EPSILON or abs(k1.co.x - t1) > FRAME_EPSILON:
                continue
            ease = blender_ease(k0)
            if abs(k1.co.y - k0.co.y) < 1e-9:
                flat = flat or (ease if ease != 'Bezier' else 'Linear', None)
                break
            return ease, bezier_curve(k0, k1) if ease == 'Bezier' else None
    return flat or ('Linear', None)


def fits(track, samples, t0, t1, ease, frames) -> bool:
    a, b = samples[t0][track], samples[t1][track]
    for f in frames:
        value = interpolate(track, a, b, ease((f - t0) / (t1 - t0)))
        if difference(track, value, samples[f][track]) > TOLERANCE[track]:
            return False
    return True


def simplify(track, samples, frames) -> list:
    """Fewest linear keys through baked samples that stay within tolerance"""
    linear = ease_function('Linear')
    keys = [frames[0]]
    i = 0
    while i < len(frames) - 1:
        j = i + 1
        while j + 1 < len(frames) and fits(track, samples, frames[i], frames[j + 1], linear, frames[i + 1:j + 1]):
            j += 1
        keys.append(frames[j])
        i = j
    return keys


def build_track(track, fcurves, samples, frames, start, end):
    """Keys as (frame, ease, curve), the last key has no ease; None if the channel has no F-Curves.
    A keyed but constant track is kept, it holds that pose.
    frames: sorted sample frames, every game tick plus every key"""
    if not fcurves:
        return None, 0

    times = {start, end}
    for fc in fcurves:
        for kp in fc.keyframe_points:
            if start < kp.co.x < end:
                times.add(round(kp.co.x, 4))
    times = sorted(times)

    keys = []
    baked = 0
    for t0, t1 in zip(times, times[1:]):
        name, curve = segment_ease(fcurves, t0, t1)
        inner = [f for f in frames if t0 < f < t1]
        if fits(track, samples, t0, t1, ease_function(name, curve), inner):
            keys.append((t0, name, curve))
            continue
        baked += 1
        span = simplify(track, samples, [t0] + inner + [t1])
        keys.extend((f, 'Linear', None) for f in span[:-1])
    keys.append((times[-1], None, None))
    return keys, baked


def fmt(x: float) -> str:
    s = f"{x:.6f}".rstrip('0').rstrip('.')
    return '0' if s in ('-0', '') else s


def fmt_value(track, value) -> str:
    if track == 'Rotation':
        return ' '.join(fmt(c) for c in (value.x, value.y, value.z, value.w))
    return ' '.join(fmt(c) for c in value)


def write_track(parent, track, keys, samples):
    element = ET.SubElement(parent, track)
    previous = None
    for frame, ease, curve in keys:
        value = samples[frame][track]
        if track == 'Rotation':
            value = value.copy()
            if previous is not None and previous.dot(value) < 0:
                value.negate()
            previous = value
        key = ET.SubElement(element, 'Key', f=fmt(frame), v=fmt_value(track, value))
        if ease is not None:
            key.set('ease', ease)
        if curve is not None:
            key.set('curve', ' '.join(fmt(c) for c in curve))


def slot_objects(action, slot) -> list:
    users = [u for u in slot.users() if isinstance(u, bpy.types.Object)]
    if not users:
        obj = bpy.data.objects.get(slot.name_display)
        users = [obj] if obj is not None else []
    return [o for o in users if is_subpart_empty(o)]


def slot_fcurves(action, slot) -> list:
    channelbag = anim_utils.action_get_channelbag_for_slot(action, slot)
    return list(channelbag.fcurves) if channelbag is not None else []


def export_animation(self, context, action, fps, root, scenes) -> int:
    exact = [float(f) for f in action.frame_range]
    start = float(round(exact[0]))
    end = max(start + 1, float(round(exact[1])))
    if abs(exact[0] - start) > FRAME_EPSILON or abs(exact[1] - end) > FRAME_EPSILON:
        seut_report(self, context, 'WARNING', False, 'W023', action.name,
                    f"{fmt(round(exact[0], 3))}-{fmt(round(exact[1], 3))}", f"{fmt(start)}-{fmt(end)}")
    step = fps / TICKS_PER_SECOND
    grid = []
    f = start
    while f < end - FRAME_EPSILON:
        grid.append(round(f, 4))
        f += step
    grid.append(round(end, 4))

    animation = ET.SubElement(root, 'Animation', id=action.seut.animation_id or action.name, start=fmt(start), end=fmt(end))
    if action.use_cyclic:
        animation.set('loop', 'true')

    for trigger in action.seut.triggers:
        event = trigger.event_name()
        if not event:
            continue
        element = ET.SubElement(animation, 'Trigger', event=event)
        if trigger.arg.strip():
            element.set('arg', trigger.arg.strip())
        if trigger.condition != 'NONE':
            element.set('when', trigger.condition)

    baked = 0
    for slot in action.slots:
        if slot.target_id_type != 'OBJECT':
            continue
        slot_users = slot_objects(action, slot)
        if not slot_users:
            seut_report(self, context, 'WARNING', False, 'W015', action.name, slot.name_display)
            continue
        objects = [o for o in slot_users if owner_scene(o) in scenes]

        fcurves = slot_fcurves(action, slot)
        for obj in objects:
            sampler = Sampler(obj, fcurves)
            paths = track_paths(obj)
            frames = list(grid)
            for fc in fcurves:
                for kp in fc.keyframe_points:
                    if start <= kp.co.x <= end:
                        frames.append(round(kp.co.x, 4))
            frames = sorted(set(frames))
            samples = {f: sampler.sample(f) for f in frames}

            if not has_rest(obj):
                seut_report(self, context, 'WARNING', False, 'W026', obj.name)

            subpart = ET.Element('Subpart', name=subpart_name(obj))
            rest =sampler.space.to_se(rest_basis(obj))
            ET.SubElement(subpart, 'Rest',
                          position=fmt_value('Position', rest[0]),
                          rotation=fmt_value('Rotation', rest[1]),
                          scale=fmt_value('Scale', rest[2]))

            tracks = 0
            for track in TRACKS:
                keys, track_baked = build_track(track, [fc for fc in fcurves if fc.data_path == paths[track]], samples, frames, start, end)
                if keys is None:
                    continue
                write_track(subpart, track, keys, samples)
                tracks += 1
                baked += track_baked

            if tracks > 0:
                for parent in parent_subparts(obj):
                    copy = deepcopy(subpart)
                    if parent is not None:
                        copy.set('parent', parent)
                    animation.append(copy)

    for marker in sorted(action.pose_markers, key=lambda m: m.frame):
        ET.SubElement(animation, 'Marker', f=fmt(marker.frame), name=marker.name)

    if baked > 0:
        print(f"SEUT: Animation '{action.name}': {baked} segment(s) could not be expressed by one easing and were baked.")
    return len(animation.findall('Subpart'))


def export_animation_xml(self, context):
    """Exports every Action marked for export into one XML file per BLEND"""

    scene = context.scene
    actions = [a for a in bpy.data.actions if a.seut.export]
    if not actions:
        seut_report(self, context, 'ERROR', False, 'E058')
        return {'CANCELLED'}

    fps = scene.render.fps / scene.render.fps_base
    root = ET.Element('Animations', version=str(FORMAT_VERSION), fps=fmt(fps))
    root.set('generator', f"SEUT / Blender {bpy.app.version_string}")
    if scene.seut.subtypeId:
        root.set('block', scene.seut.subtypeId)

    scenes = exported_scenes(scene)
    seen = set()
    count = 0
    for action in actions:
        animation_id = action.seut.animation_id or action.name
        if animation_id.lower() in seen:
            seut_report(self, context, 'WARNING', False, 'W025', animation_id, action.name)
            continue
        seen.add(animation_id.lower())
        if export_animation(self, context, action, fps, root, scenes) > 0:
            count += 1
        else:
            root.remove(root.findall('Animation')[-1])
            seut_report(self, context, 'WARNING', False, 'W024', animation_id)

    if count == 0:
        seut_report(self, context, 'ERROR', False, 'E060')
        return {'CANCELLED'}

    ET.indent(root, space='    ')
    path_data = os.path.join(get_abs_path(scene.seut.mod_path), "Data", "Animation")
    os.makedirs(path_data, exist_ok=True)
    filename = scene.seut.subtypeId or os.path.splitext(os.path.basename(bpy.data.filepath))[0] or 'animations'
    target_file = os.path.join(path_data, f"{filename}.xml")
    ET.ElementTree(root).write(target_file, encoding='utf-8', xml_declaration=True)
    register_main_info(path_data, filename)

    seut_report(self, context, 'INFO', False, 'I024', count, target_file)
    return {'FINISHED'}


def register_main_info(path_data, name):
    """Lists the file in main.info so the Animation Engine loads its triggers without a script"""
    info = os.path.join(path_data, 'main.info')
    lines = []
    if os.path.exists(info):
        with open(info, encoding='utf-8') as f:
            lines = f.read().splitlines()
    entry = f"xml {name}"
    legacy = f"xmlanimation {name}".lower()
    kept = [line for line in lines if line.strip().lower() != legacy]
    if any(line.strip().lower() == entry.lower() for line in kept):
        if len(kept) == len(lines):
            return
    else:
        kept.append(entry)
    with open(info, 'w', encoding='utf-8') as f:
        f.write("\n".join(kept) + "\n")


def parse_floats(text) -> list:
    return [float(v) for v in text.split()]


def parse_value(track, text):
    values = parse_floats(text)
    if len(values) != (4 if track == 'Rotation' else 3):
        raise ValueError(f"{track} value '{text}' has {len(values)} components")
    if track == 'Rotation':
        x, y, z, w = values
        return Quaternion((w, x, y, z)).normalized()
    return Vector(values)


def check_ease(ease, curve):
    if ease in (None, 'Linear', 'Constant'):
        return
    if ease == 'Bezier':
        if curve is None or len(curve) != 4:
            raise ValueError("Bezier key needs a curve of 4 numbers")
        return
    if not any(ease.startswith(p) and ease[len(p):] in PENNER_BLENDER for p in ('InOut', 'In', 'Out')):
        raise ValueError(f"Unknown easing '{ease}'")


def find_subparts(name, parent) -> list:
    return [obj for obj in subpart_empties() if subpart_name(obj) == name and parent in parent_subparts(obj)]


def assign_slot(obj, action):
    slot = next((s for s in action.slots if obj in s.users()), None)
    if slot is None:
        slot = next((s for s in action.slots if s.target_id_type == 'OBJECT' and s.name_display == obj.name), None)
    if slot is None:
        slot = action.slots.new('OBJECT', obj.name)
    animation_data = obj.animation_data or obj.animation_data_create()
    animation_data.action = action
    animation_data.action_slot = slot
    return slot


def set_blender_ease(kp, ease):
    if ease in (None, 'Linear'):
        kp.interpolation = 'LINEAR'
    elif ease == 'Constant':
        kp.interpolation = 'CONSTANT'
    elif ease == 'Bezier':
        kp.interpolation = 'BEZIER'
    else:
        for prefix in ('InOut', 'In', 'Out'):
            if ease.startswith(prefix) and ease[len(prefix):] in PENNER_BLENDER:
                kp.interpolation = PENNER_BLENDER[ease[len(prefix):]]
                kp.easing = PREFIX_EASING[prefix]
                return
        raise ValueError(f"Unknown easing '{ease}'")


def write_channel(channelbag, path, index, group, keys):
    """keys: (frame, value, ease, curve)"""
    fc = channelbag.fcurves.ensure(path, index=index, group_name=group)
    fc.keyframe_points.clear()
    fc.keyframe_points.add(len(keys))
    points = fc.keyframe_points
    for kp, (frame, value, ease, _) in zip(points, keys):
        kp.co = (frame, value)
        kp.handle_left_type = 'FREE'
        kp.handle_right_type = 'FREE'
        set_blender_ease(kp, ease)

    for i, kp in enumerate(points):
        prev = points[i - 1] if i > 0 else None
        nxt = points[i + 1] if i + 1 < len(points) else None
        kp.handle_left = kp.co if prev is None else kp.co.lerp(prev.co, 1 / 3)
        kp.handle_right = kp.co if nxt is None else kp.co.lerp(nxt.co, 1 / 3)

    for i, (_, _, ease, curve) in enumerate(keys[:-1]):
        if ease != 'Bezier':
            continue
        k0, k1 = points[i], points[i + 1]
        dx, dy = k1.co.x - k0.co.x, k1.co.y - k0.co.y
        x1, y1, x2, y2 = curve
        k0.handle_right = (k0.co.x + x1 * dx, k0.co.y + y1 * dy)
        k1.handle_left = (k0.co.x + x2 * dx, k0.co.y + y2 * dy)
    fc.update()


def import_track(obj, space, base, channelbag, track, keys):
    index = TRACKS.index(track)
    components = []
    for _, value, _, _ in keys:
        parts = list(base)
        parts[index] = value
        components.append(space.to_basis(*parts).decompose()[index])

    group = obj.name
    if track == 'Position':
        for i in range(3):
            write_channel(channelbag, 'location', i, group, [(k[0], c[i], k[2], k[3]) for k, c in zip(keys, components)])
        return
    if track == 'Scale':
        for i in range(3):
            write_channel(channelbag, 'scale', i, group, [(k[0], c[i], k[2], k[3]) for k, c in zip(keys, components)])
        return

    if obj.rotation_mode == 'QUATERNION':
        previous = None
        values = []
        for q in components:
            q = q.copy()
            if previous is not None and previous.dot(q) < 0:
                q.negate()
            previous = q
            values.append(q)
        for i in range(4):
            write_channel(channelbag, 'rotation_quaternion', i, group, [(k[0], q[i], k[2], k[3]) for k, q in zip(keys, values)])
        return

    previous = None
    values = []
    for q in components:
        euler = q.to_euler(obj.rotation_mode) if previous is None else q.to_euler(obj.rotation_mode, previous)
        previous = euler
        values.append(euler)
    for i in range(3):
        write_channel(channelbag, 'rotation_euler', i, group, [(k[0], e[i], k[2], k[3]) for k, e in zip(keys, values)])


def parse_animation(element, frame_scale) -> dict:
    name = element.get('id')
    if not name:
        raise ValueError("Animation without an id")

    subparts = []
    for sub in element.findall('Subpart'):
        sub_name = sub.get('name')
        if not sub_name:
            raise ValueError(f"Animation '{name}' has a Subpart without a name")
        tracks = {}
        for track in TRACKS:
            track_element = sub.find(track)
            if track_element is None:
                continue
            keys = []
            for key in track_element.findall('Key'):
                if key.get('f') is None or key.get('v') is None:
                    raise ValueError(f"Animation '{name}', subpart '{sub_name}': {track} key without f or v")
                curve = parse_floats(key.get('curve')) if key.get('curve') else None
                check_ease(key.get('ease'), curve)
                keys.append((float(key.get('f')) * frame_scale, parse_value(track, key.get('v')), key.get('ease'), curve))
            if keys:
                tracks[track] = keys
        subparts.append((sub_name, sub.get('parent'), tracks))

    markers = []
    for marker in element.findall('Marker'):
        if marker.get('f') is None:
            raise ValueError(f"Animation '{name}' has a Marker without f")
        markers.append((marker.get('name', ''), int(round(float(marker.get('f')) * frame_scale))))

    return {
        'id': name,
        'start': float(element.get('start', 0)) * frame_scale,
        'end': float(element.get('end', 0)) * frame_scale,
        'loop': element.get('loop') == 'true',
        'triggers': [(t.get('event', ''), t.get('arg', ''), t.get('when', 'NONE')) for t in element.findall('Trigger')],
        'subparts': subparts,
        'markers': markers,
    }


def apply_animation(self, context, data):
    name = data['id']
    action = bpy.data.actions.get(name)
    if action is not None:
        seut_report(self, context, 'WARNING', False, 'W027', name)
    else:
        action = bpy.data.actions.new(name)
    for layer in action.layers:
        for strip in layer.strips:
            for channelbag in strip.channelbags:
                channelbag.fcurves.clear()
    while action.pose_markers:
        action.pose_markers.remove(action.pose_markers[0])

    action.use_fake_user = True
    action.seut.export = True
    action.seut.animation_id = '' if name == action.name else name
    action.use_frame_range = True
    action.frame_start = data['start']
    action.frame_end = data['end']
    action.use_cyclic = data['loop']

    known_events = {e[0] for e in TRIGGER_EVENTS if e[0] != 'CUSTOM'}
    known_conditions = {c[0] for c in TRIGGER_CONDITIONS}
    action.seut.triggers.clear()
    for event, arg, when in data['triggers']:
        trigger = action.seut.triggers.add()
        if event in known_events:
            trigger.event = event
        else:
            trigger.event = 'CUSTOM'
            trigger.custom_event = event
        trigger.arg = arg
        if when in known_conditions:
            trigger.condition = when

    bound = set()
    for sub_name, parent, tracks in data['subparts']:
        candidates = find_subparts(sub_name, parent)
        if not candidates:
            seut_report(self, context, 'WARNING', False, 'W022', name, sub_name)
            continue
        obj = next((o for o in candidates if o not in bound), None)
        if obj is None:
            continue
        bound.add(obj)

        space = SubpartSpace(obj)
        if not has_rest(obj) and (obj.animation_data is None or obj.animation_data.action is None):
            store_rest(obj)
        base = space.to_se(rest_basis(obj))
        if 'Rotation' in tracks and obj.rotation_mode == 'AXIS_ANGLE':
            seut_report(self, context, 'WARNING', False, 'W028', obj.name)
            obj.rotation_mode = 'QUATERNION'
        slot = assign_slot(obj, action)
        channelbag = anim_utils.action_ensure_channelbag_for_slot(action, slot)
        for track, keys in tracks.items():
            import_track(obj, space, base, channelbag, track, keys)

    for marker_name, frame in data['markers']:
        action.pose_markers.new(marker_name).frame = frame


def import_animation_xml(self, context, path):
    """Creates or replaces one Action per animation in the file"""

    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError) as e:
        seut_report(self, context, 'ERROR', False, 'E057', path, str(e))
        return {'CANCELLED'}
    if root.tag != 'Animations' or root.get('version') != str(FORMAT_VERSION):
        seut_report(self, context, 'ERROR', False, 'E057', path, f"expected <Animations version=\"{FORMAT_VERSION}\">")
        return {'CANCELLED'}

    scene = context.scene
    try:
        frame_scale = (scene.render.fps / scene.render.fps_base) / float(root.get('fps', TICKS_PER_SECOND))
    except ValueError as e:
        seut_report(self, context, 'ERROR', False, 'E057', path, str(e))
        return {'CANCELLED'}

    count = 0
    for element in root.findall('Animation'):
        try:
            data = parse_animation(element, frame_scale)
        except (ValueError, TypeError) as e:
            seut_report(self, context, 'ERROR', False, 'E057', path, f"Animation '{element.get('id')}': {e}")
            continue
        apply_animation(self, context, data)
        count += 1

    seut_report(self, context, 'INFO', False, 'I025', count, path)
    return {'FINISHED'}
