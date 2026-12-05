import bpy

from mathutils          import Matrix
from bpy.app.handlers   import persistent
from bpy_extras         import anim_utils


def is_subpart_empty(obj) -> bool:
    return obj is not None and obj.type == 'EMPTY' and 'file' in obj and not obj.seut.linked


def subpart_empties() -> list:
    return [o for o in bpy.data.objects if is_subpart_empty(o)]


def has_rest(obj) -> bool:
    return obj.seut.anim_rest_set


def rest_basis(obj) -> Matrix:
    if not has_rest(obj):
        return obj.matrix_basis.copy()
    values = list(obj.seut.anim_rest)
    return Matrix([values[0:4], values[4:8], values[8:12], values[12:16]])


def store_rest(obj, basis: Matrix = None):
    basis = obj.matrix_basis if basis is None else basis
    obj.seut.anim_rest = [v for row in basis for v in row]
    obj.seut.anim_rest_set = True


def rest_channels(obj) -> dict:
    """The rest pose as the object's own channels, for channels an Action doesn't animate"""
    loc, rot, scale = rest_basis(obj).decompose()
    if obj.rotation_mode == 'QUATERNION':
        rotation = ('rotation_quaternion', list(rot))
    elif obj.rotation_mode == 'AXIS_ANGLE':
        axis, angle = rot.to_axis_angle()
        rotation = ('rotation_axis_angle', [angle, *axis])
    else:
        rotation = ('rotation_euler', list(rot.to_euler(obj.rotation_mode)))
    return {'location': list(loc), rotation[0]: rotation[1], 'scale': list(scale)}


def show_rest():
    for obj in subpart_empties():
        if obj.animation_data is not None and obj.animation_data.action is not None:
            if has_rest(obj):
                obj.animation_data.action = None
                obj.matrix_basis = rest_basis(obj)
        elif has_rest(obj):
            store_rest(obj)


def action_subparts(action) -> list:
    from .seut_animation_io import slot_objects
    return [(slot, obj) for slot in action.slots if slot.target_id_type == 'OBJECT' for obj in slot_objects(action, slot)]


def assign(obj, action, slot):
    animation_data = obj.animation_data or obj.animation_data_create()
    animation_data.action = action
    animation_data.action_slot = slot


def preview(context, action):
    """Shows one animation: its subparts play it, every other subpart stands at rest"""
    pairs = action_subparts(action)
    for _, obj in pairs:
        if not has_rest(obj):
            store_rest(obj)
    show_rest()
    for slot, obj in pairs:
        assign(obj, action, slot)

    scene = context.scene
    start, end = (int(round(f)) for f in action.frame_range)
    scene.frame_start = start
    scene.frame_end = max(end, start + 1)
    scene.frame_set(start)

    objects = [obj for _, obj in pairs if obj.name in context.view_layer.objects]
    if objects:
        for obj in context.selected_objects:
            obj.select_set(False)
        for obj in objects:
            obj.select_set(True)
        context.view_layer.objects.active = objects[0]


class RestPose:
    """Puts every subpart at rest for a model export and brings the animations back afterwards"""

    def __enter__(self):
        self.saved = []
        for obj in subpart_empties():
            if obj.animation_data is not None and obj.animation_data.action is not None and has_rest(obj):
                self.saved.append((obj.name, obj.animation_data.action, obj.animation_data.action_slot))
        show_rest()
        return self

    def __exit__(self, *_):
        for name, action, slot in self.saved:
            obj = bpy.data.objects.get(name)
            if obj is not None:
                assign(obj, action, slot)
        return False


def just_keyed(obj) -> bool:
    animation_data = obj.animation_data
    if animation_data is None or animation_data.action is None or animation_data.action_slot is None:
        return False
    channelbag = anim_utils.action_get_channelbag_for_slot(animation_data.action, animation_data.action_slot)
    return channelbag is not None and all(len(fc.keyframe_points) <= 1 for fc in channelbag.fcurves)


@persistent
def capture_rest(scene, depsgraph):
    """A subpart keyed for the first time keeps the pose it had then as its rest pose"""
    for update in depsgraph.updates:
        obj = update.id.original if isinstance(update.id, bpy.types.Object) else None
        if is_subpart_empty(obj) and not has_rest(obj) and just_keyed(obj):
            store_rest(obj)


def register():
    if capture_rest not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(capture_rest)


def unregister():
    if capture_rest in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(capture_rest)
