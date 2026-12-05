import bpy
import os

from bpy.types              import Operator
from bpy.props              import FloatProperty, StringProperty
from bpy_extras.io_utils    import ImportHelper

from ..seut_errors      import seut_report
from ..seut_utils       import get_abs_path, get_seut_blend_data

from .seut_animation_io     import export_animation_xml, import_animation_xml
from .seut_animation_pose   import store_rest, show_rest, rest_basis
from .seut_animation_tools  import selected_subparts, create_action, key_pose, seconds_to_frames, select_action


class SEUT_OT_Animation_Export(Operator):
    """Exports every Action marked for export to the Mod's Data/Animation folder"""
    bl_idname = "animation.export"
    bl_label = "Export Animations"
    bl_options = {'REGISTER'}


    @classmethod
    def poll(cls, context):
        scene = context.scene

        if scene.seut.sceneType != 'mainScene':
            Operator.poll_message_set("Animations can only be exported from main scenes.")
            return False
        if not os.path.exists(get_abs_path(scene.seut.mod_path)):
            Operator.poll_message_set("Mod must first be defined.")
            return False
        if not any(a.seut.export for a in bpy.data.actions):
            Operator.poll_message_set("No Actions are marked for export.")
            return False
        return True


    def execute(self, context):
        return export_animation_xml(self, context)


class SEUT_OT_Animation_Import(Operator, ImportHelper):
    """Imports Animation Engine animations as Actions onto matching subpart empties"""
    bl_idname = "animation.import"
    bl_label = "Import Animations"
    bl_options = {'REGISTER', 'UNDO'}

    filename_ext = ".xml"
    filter_glob: StringProperty(
        default = "*.xml",
        options = {'HIDDEN'}
    )


    def execute(self, context):
        return import_animation_xml(self, context, self.filepath)


class SEUT_OT_Animation_New(Operator):
    """Creates an animation for the selected subpart empties, keyed at their rest pose on its first frame"""
    bl_idname = "animation.new"
    bl_label = "New Animation"
    bl_options = {'REGISTER', 'UNDO'}

    name: StringProperty(
        name = "Name",
        description = "The name scripts and triggers play it by",
        default = "Open"
    )
    seconds: FloatProperty(
        name = "Length",
        description = "Length in seconds, change it later with the frame range",
        default = 1.0,
        min = 0.05,
        unit = 'TIME_ABSOLUTE'
    )


    @classmethod
    def poll(cls, context):
        if context.mode != 'OBJECT' or not selected_subparts(context):
            Operator.poll_message_set("Select the subpart empties to animate.")
            return False
        return True


    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)


    def execute(self, context):
        targets = selected_subparts(context)
        action = create_action(context, self.name.strip() or "Animation", targets, seconds_to_frames(context, self.seconds))
        for obj in targets:
            key_pose(obj, rest_basis(obj), 0)
        select_action(context, action)
        return {'FINISHED'}


class SEUT_OT_Animation_Delete(Operator):
    """Deletes the selected animation"""
    bl_idname = "animation.delete"
    bl_label = "Delete Animation"
    bl_options = {'REGISTER', 'UNDO'}


    @classmethod
    def poll(cls, context):
        return active_action() is not None


    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event, message=f"Delete '{active_action().name}'?")


    def execute(self, context):
        bpy.data.actions.remove(active_action())
        show_rest()
        data = get_seut_blend_data()
        data.seut['actions_index'] = max(0, min(data.seut.actions_index, len(bpy.data.actions) - 1))
        return {'FINISHED'}


class SEUT_OT_Animation_Rest(Operator):
    """Stops previewing: every subpart goes back to its rest pose, the pose the model is exported in"""
    bl_idname = "animation.rest"
    bl_label = "Rest Pose"
    bl_options = {'REGISTER', 'UNDO'}


    def execute(self, context):
        show_rest()
        return {'FINISHED'}


class SEUT_OT_Animation_SetRest(Operator):
    """Makes the selected subparts' current pose their rest pose, the pose the model is exported in"""
    bl_idname = "animation.set_rest"
    bl_label = "Set Rest Pose"
    bl_options = {'REGISTER', 'UNDO'}


    @classmethod
    def poll(cls, context):
        if not selected_subparts(context):
            Operator.poll_message_set("Select subpart empties.")
            return False
        return True


    def execute(self, context):
        targets = selected_subparts(context)
        animated = [o.name for o in targets if o.animation_data is not None and o.animation_data.action is not None]
        if animated:
            seut_report(self, context, 'ERROR', False, 'E059', "', '".join(animated))
            return {'CANCELLED'}
        for obj in targets:
            store_rest(obj)
        return {'FINISHED'}


def active_action():
    data = get_seut_blend_data()
    if 0 <= data.seut.actions_index < len(bpy.data.actions):
        return bpy.data.actions[data.seut.actions_index]
    return None


class SEUT_OT_Animation_Trigger_Add(Operator):
    """Adds an event that plays the selected Action in game without a script"""
    bl_idname = "animation.trigger_add"
    bl_label = "Add Trigger"
    bl_options = {'REGISTER', 'UNDO'}


    @classmethod
    def poll(cls, context):
        return active_action() is not None


    def execute(self, context):
        action = active_action()
        action.seut.triggers.add()
        action.seut.triggers_index = len(action.seut.triggers) - 1
        return {'FINISHED'}


class SEUT_OT_Animation_Trigger_Remove(Operator):
    """Removes the selected trigger"""
    bl_idname = "animation.trigger_remove"
    bl_label = "Remove Trigger"
    bl_options = {'REGISTER', 'UNDO'}


    @classmethod
    def poll(cls, context):
        action = active_action()
        return action is not None and 0 <= action.seut.triggers_index < len(action.seut.triggers)


    def execute(self, context):
        action = active_action()
        action.seut.triggers.remove(action.seut.triggers_index)
        action.seut.triggers_index = max(0, action.seut.triggers_index - 1)
        return {'FINISHED'}
