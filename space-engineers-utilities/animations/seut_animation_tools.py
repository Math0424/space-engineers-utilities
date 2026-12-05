import bpy
import blf
import math

from bpy.types          import Operator, Menu
from bpy.props          import BoolProperty, EnumProperty, FloatProperty, StringProperty
from bpy.app.handlers   import persistent
from bpy_extras         import anim_utils
from mathutils          import Matrix, Vector

from ..seut_utils           import get_seut_blend_data
from .seut_animations       import TRIGGER_EVENTS, TRIGGER_CONDITIONS
from .seut_animation_io     import rotation_path, set_blender_ease
from .seut_animation_pose   import (is_subpart_empty, subpart_empties, has_rest, rest_basis, store_rest,
                                    show_rest, assign, preview)


AXES = [
    ('X', "X", "The subpart empty's own X axis"),
    ('Y', "Y", "The subpart empty's own Y axis"),
    ('Z', "Z", "The subpart empty's own Z axis"),
]

EASES = [
    ('InOutSine', "Smooth", "Starts and stops gently"),
    ('OutBack', "Overshoot", "Goes a little past, then settles"),
    ('OutBounce', "Bounce", "Bounces at the end"),
    ('OutCubic', "Snappy", "Fast start, soft stop"),
    ('Linear', "Linear", "Constant speed"),
]

PLAYS_ON = [
    ('TERMINAL', "Turned On / Off", "Plays when the block is turned on or off, and restores the state when it's placed or loaded"),
    ('NEARBY', "Player Nearby", "Plays when a player comes within 10 m or leaves"),
    ('NONE', "Only From Scripts", "No triggers, a script plays it"),
]

EVENT_LABELS = {e[0]: e[1] for e in TRIGGER_EVENTS}


def selected_subparts(context) -> list:
    return [o for o in context.selected_objects if is_subpart_empty(o)]


def unique_name(name: str) -> str:
    if name not in bpy.data.actions:
        return name
    n = 2
    while f"{name}{n}" in bpy.data.actions:
        n += 1
    return f"{name}{n}"


def create_action(context, name, targets, frames, loop=False):
    """A new exported animation for targets, assigned to them, with nothing keyed yet"""
    for obj in targets:
        if not has_rest(obj):
            store_rest(obj)
    show_rest()

    action = bpy.data.actions.new(unique_name(name))
    action.use_fake_user = True
    action.seut.export = True
    action.use_frame_range = True
    action.frame_start = 0
    action.frame_end = max(1, frames)
    action.use_cyclic = loop
    for obj in targets:
        assign(obj, action, action.slots.new('OBJECT', obj.name))
    return action


def key_pose(obj, basis: Matrix, frame, previous=None):
    """Keys location and rotation; previous keeps Euler rotations continuous past 180 degrees"""
    loc, rot, _ = basis.decompose()
    obj.location = loc
    path = rotation_path(obj)
    if path == 'rotation_quaternion':
        if previous is not None and rot.dot(previous) < 0:
            rot.negate()
        obj.rotation_quaternion = rot
        result = rot
    elif path == 'rotation_axis_angle':
        axis, angle = rot.to_axis_angle()
        obj.rotation_axis_angle = (angle, *axis)
        result = None
    else:
        result = rot.to_euler(obj.rotation_mode, previous) if previous is not None else rot.to_euler(obj.rotation_mode)
        obj.rotation_euler = result
    obj.keyframe_insert('location', frame=frame)
    obj.keyframe_insert(path, frame=frame)
    return result


def set_eases(action, ease):
    for slot in action.slots:
        channelbag = anim_utils.action_get_channelbag_for_slot(action, slot)
        if channelbag is None:
            continue
        for fc in channelbag.fcurves:
            for kp in fc.keyframe_points:
                set_blender_ease(kp, ease)


def add_trigger(action, event, arg='', condition='NONE'):
    trigger = action.seut.triggers.add()
    trigger.event = event
    trigger.arg = arg
    trigger.condition = condition


def seconds_to_frames(context, seconds) -> int:
    render = context.scene.render
    return max(1, round(seconds * render.fps / render.fps_base))


class SEUT_OT_Animation_Preset(Operator):
    """Makes ready-to-use animations for the selected subparts. They move around their origin, so put it on the hinge"""
    bl_idname = "animation.preset"
    bl_label = "Animation Preset"
    bl_options = {'REGISTER', 'UNDO'}
    bl_property = 'kind'

    kind: EnumProperty(
        name = "Preset",
        items = [
            ('HINGE', "Hinge", "Open and Close: swings around an axis, like a door or lid"),
            ('SLIDE', "Slide", "Open and Close: moves along an axis, like a hatch or piston"),
            ('SPIN', "Spin", "Spin and SpinStop: turns forever, then eases back to rest"),
        ]
    )
    prefix: StringProperty(
        name = "Name",
        description = "Put in front of the animation names, e.g. 'Hatch' makes HatchOpen and HatchClose",
        default = ""
    )
    axis: EnumProperty(name="Axis", items=AXES, default='X')
    angle: FloatProperty(name="Angle", subtype='ANGLE', default=math.radians(90))
    distance: FloatProperty(name="Distance", unit='LENGTH', default=1.0)
    seconds: FloatProperty(name="Length", description="Seconds to open, or for one full turn", default=1.0, min=0.05, unit='TIME_ABSOLUTE')
    ease: EnumProperty(name="Motion", items=EASES, default='InOutSine')
    plays_on: EnumProperty(name="Plays On", items=PLAYS_ON, default='TERMINAL')


    @classmethod
    def poll(cls, context):
        if context.mode != 'OBJECT' or not selected_subparts(context):
            Operator.poll_message_set("Select the subpart empties to animate.")
            return False
        return True


    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, title=f"{self.kind.title()} Preset")


    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, "prefix")
        layout.prop(self, "axis", expand=True)
        if self.kind == 'HINGE':
            layout.prop(self, "angle")
        elif self.kind == 'SLIDE':
            layout.prop(self, "distance")
        layout.prop(self, "seconds")
        if self.kind != 'SPIN':
            layout.prop(self, "ease")
        layout.prop(self, "plays_on")


    def moved(self, basis, fraction=1.0):
        axis = Vector({'X': (1, 0, 0), 'Y': (0, 1, 0), 'Z': (0, 0, 1)}[self.axis])
        if self.kind == 'SLIDE':
            return basis @ Matrix.Translation(axis * self.distance * fraction)
        angle = self.angle if self.kind == 'HINGE' else math.tau
        return basis @ Matrix.Rotation(angle * fraction, 4, axis)


    def execute(self, context):
        targets = selected_subparts(context)
        frames = seconds_to_frames(context, self.seconds)
        made = []

        if self.kind == 'SPIN':
            spin = create_action(context, self.prefix + "Spin", targets, frames, loop=True)
            for obj in targets:
                previous = None
                for quarter in range(5):
                    previous = key_pose(obj, self.moved(rest_basis(obj), quarter / 4), frames * quarter / 4, previous)
            set_eases(spin, 'Linear')

            stop = create_action(context, self.prefix + "SpinStop", targets, seconds_to_frames(context, 0.5))
            for obj in targets:
                key_pose(obj, rest_basis(obj), 0)
                key_pose(obj, rest_basis(obj), stop.frame_end)
            set_eases(stop, 'OutCubic')
            made = [spin, stop]
        else:
            opening = create_action(context, self.prefix + "Open", targets, frames)
            for obj in targets:
                previous = key_pose(obj, rest_basis(obj), 0)
                key_pose(obj, self.moved(rest_basis(obj)), frames, previous)
            set_eases(opening, self.ease)

            closing = create_action(context, self.prefix + "Close", targets, frames)
            for obj in targets:
                previous = key_pose(obj, self.moved(rest_basis(obj)), 0)
                key_pose(obj, rest_basis(obj), frames, previous)
            set_eases(closing, self.ease)
            made = [opening, closing]

        start, stop = made
        if self.plays_on == 'TERMINAL':
            add_trigger(start, 'Block/Enabled')
            add_trigger(start, 'Block/Create', condition='Working')
            add_trigger(stop, 'Block/Disabled')
        elif self.plays_on == 'NEARBY':
            add_trigger(start, 'Distance/Arrive', '10')
            add_trigger(stop, 'Distance/Leave', '10')

        show_rest()
        select_action(context, start)
        self.report({'INFO'}, f"Made {start.name} and {stop.name}")
        return {'FINISHED'}


def previewed_action():
    for obj in subpart_empties():
        if obj.animation_data is not None and obj.animation_data.action is not None:
            return obj.animation_data.action
    return None


def select_action(context, action):
    global _playing_once
    _playing_once = False
    data = get_seut_blend_data()
    data.seut['actions_index'] = bpy.data.actions.find(action.name)
    preview(context, action)


class SEUT_OT_Animation_Preview(Operator):
    """Shows this animation on its subparts"""
    bl_idname = "animation.preview"
    bl_label = "Preview Animation"
    bl_options = {'REGISTER', 'UNDO'}

    name: StringProperty()
    play: BoolProperty(default=False)


    def execute(self, context):
        action = bpy.data.actions.get(self.name)
        if action is None:
            return {'CANCELLED'}
        select_action(context, action)
        if self.play:
            play_once(context, action)
        return {'FINISHED'}


_playing_once = False


def play_once(context, action):
    global _playing_once
    _playing_once = False
    screen = context.screen
    if screen is not None and screen.is_animation_playing:
        bpy.ops.screen.animation_cancel(restore_frame=False)
    _playing_once = not action.use_cyclic
    bpy.ops.screen.animation_play()


def stop_playback():
    for window in bpy.context.window_manager.windows:
        if window.screen.is_animation_playing:
            with bpy.context.temp_override(window=window, screen=window.screen):
                bpy.ops.screen.animation_cancel(restore_frame=False)
    return None


@persistent
def stop_at_end(scene, depsgraph=None):
    global _playing_once
    if not _playing_once:
        return
    if not any(w.screen.is_animation_playing for w in bpy.context.window_manager.windows):
        _playing_once = False
    elif scene.frame_current >= scene.frame_end:
        _playing_once = False
        bpy.app.timers.register(stop_playback, first_interval=0)


def event_label(event, arg) -> str:
    label = EVENT_LABELS.get(event, event)
    return f"{label} ({arg})" if arg else label


class SEUT_MT_AnimationPresets(Menu):
    bl_idname = "SEUT_MT_AnimationPresets"
    bl_label = "Presets"

    def draw(self, context):
        layout = self.layout
        layout.operator_context = 'INVOKE_DEFAULT'
        for kind, label, icon in (('HINGE', "Hinge (Open / Close)", 'DRIVER_ROTATIONAL_DIFFERENCE'),
                                  ('SLIDE', "Slide (Open / Close)", 'DRIVER_DISTANCE'),
                                  ('SPIN', "Spin (Spin / SpinStop)", 'FILE_REFRESH')):
            layout.operator('animation.preset', text=label, icon=icon).kind = kind


class SEUT_MT_Animations(Menu):
    bl_idname = "SEUT_MT_Animations"
    bl_label = "SE Animations"

    def draw(self, context):
        layout = self.layout
        layout.operator_context = 'INVOKE_DEFAULT'
        current = previewed_action()
        exported = [a for a in bpy.data.actions if a.seut.export]
        for action in exported:
            op = layout.operator('animation.preview', text=action.seut.animation_id or action.name,
                                 icon='PLAY' if action == current else 'ACTION')
            op.name = action.name
        if exported:
            layout.separator()
        layout.operator('animation.new', icon='ADD')
        layout.menu('SEUT_MT_AnimationPresets', icon='PRESET')
        layout.operator('animation.rest', icon='ARMATURE_DATA')
        layout.separator()
        layout.operator('animation.export', icon='EXPORT')


def animation_scene(context) -> bool:
    scene = context.scene
    return scene is not None and scene.seut.sceneType in ('mainScene', 'subpart') and any(True for _ in subpart_empties())


def draw_header(self, context):
    if not animation_scene(context):
        return
    current = previewed_action()
    layout = self.layout
    layout.separator()
    layout.menu('SEUT_MT_Animations', text=(current.seut.animation_id or current.name) if current else "SE Animations", icon='ACTION')
    if current is not None:
        op = layout.operator('animation.preview', text="", icon='PLAY')
        op.name = current.name
        op.play = True


def trigger_summary(action) -> str:
    parts = []
    for trigger in action.seut.triggers:
        text = event_label(trigger.event_name(), trigger.arg.strip())
        if trigger.condition != 'NONE':
            text += f", {dict((c[0], c[1]) for c in TRIGGER_CONDITIONS)[trigger.condition].lower()}"
        parts.append(text)
    return ", ".join(parts) if parts else "scripts only"


def draw_overlay():
    context = bpy.context
    if context.scene is None or context.region is None or not animation_scene(context):
        return
    action = previewed_action()
    if action is None:
        return
    scene = context.scene
    fps = scene.render.fps / scene.render.fps_base
    start, end = action.frame_range
    now = min(max(scene.frame_current, start), end) - start
    scale = context.preferences.view.ui_scale
    left = next((r.width for r in context.area.regions if r.type == 'TOOLS'), 0) + 16 * scale

    font = 0
    blf.size(font, 13 * scale)
    blf.color(font, 1, 1, 1, 0.9)
    blf.enable(font, blf.SHADOW)
    blf.shadow(font, 3, 0, 0, 0, 0.8)
    blf.position(font, left, 36 * scale, 0)
    blf.draw(font, f"{action.seut.animation_id or action.name}   {now / fps:.2f} / {(end - start) / fps:.2f} s{'   loops' if action.use_cyclic else ''}")
    blf.size(font, 11 * scale)
    blf.color(font, 0.85, 0.85, 0.85, 0.8)
    blf.position(font, left, 18 * scale, 0)
    blf.draw(font, f"Plays on: {trigger_summary(action)}")
    blf.disable(font, blf.SHADOW)


class SEUT_OT_Animation_Workspace(Operator):
    """Opens a workspace for animating: viewport, Action Editor with SEUT's panel, timeline"""
    bl_idname = "animation.workspace"
    bl_label = "Animation Workspace"
    bl_options = {'REGISTER'}

    NAME = "SE Animation"


    def execute(self, context):
        workspace = bpy.data.workspaces.get(self.NAME)
        if workspace is not None:
            context.window.workspace = workspace
            return {'FINISHED'}

        window = context.window
        name = self.NAME
        window.workspace = bpy.data.workspaces.get("Animation") or context.workspace
        bpy.app.timers.register(lambda: duplicate_workspace(window, name), first_interval=0.05)
        return {'FINISHED'}


def duplicate_workspace(window, name):
    try:
        with bpy.context.temp_override(window=window, screen=window.screen):
            bpy.ops.workspace.duplicate()
        workspace = window.workspace
    except ReferenceError:
        return None
    bpy.app.timers.register(lambda: configure_workspace(window, workspace, name), first_interval=0.05)
    return None


def configure_workspace(window, workspace, name):
    try:
        workspace.name = name
        configure_screen(window)
    except ReferenceError:
        pass
    return None


def configure_screen(window):
    screen = window.screen
    dopesheets = [a for a in screen.areas if a.type == 'DOPESHEET_EDITOR' and a.spaces.active.mode != 'TIMELINE']
    if not dopesheets:
        view = max((a for a in screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height, default=None)
        if view is not None:
            with bpy.context.temp_override(window=window, screen=screen, area=view):
                bpy.ops.screen.area_split(direction='HORIZONTAL', factor=0.3)
            area = min((a for a in screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.y)
            area.type = 'DOPESHEET_EDITOR'
            dopesheets = [area]
    for area in dopesheets:
        area.spaces.active.ui_mode = 'ACTION'
        area.spaces.active.show_region_ui = True
    for area in screen.areas:
        if area.type == 'VIEW_3D':
            area.spaces.active.show_region_ui = True


_overlay = None


def register():
    global _overlay
    bpy.types.DOPESHEET_HT_header.append(draw_header)
    if stop_at_end not in bpy.app.handlers.frame_change_post:
        bpy.app.handlers.frame_change_post.append(stop_at_end)
    if _overlay is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_overlay, 'WINDOW')
    _overlay = bpy.types.SpaceView3D.draw_handler_add(draw_overlay, (), 'WINDOW', 'POST_PIXEL')


def unregister():
    global _overlay
    if _overlay is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_overlay, 'WINDOW')
        _overlay = None
    if stop_at_end in bpy.app.handlers.frame_change_post:
        bpy.app.handlers.frame_change_post.remove(stop_at_end)
    bpy.types.DOPESHEET_HT_header.remove(draw_header)
