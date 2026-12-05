import bpy

from bpy.types  import Panel, UIList

from ..utils.seut_patch_blend       import check_patch_needed
from ..seut_utils                   import get_seut_blend_data, get_preferences
from .seut_animation_io             import slot_objects, subpart_name
from .seut_animation_pose           import subpart_empties


def is_previewing(action) -> bool:
    return any(o.animation_data is not None and o.animation_data.action == action for o in subpart_empties())


class SEUT_UL_Actions(UIList):
    """Lists the BLEND file's Actions with their export toggle"""

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.prop(item.seut, "export", text="")
        row.prop(item, "name", text="", emboss=False, icon='PLAY' if is_previewing(item) else 'ACTION')
        if item.use_cyclic:
            row.label(text="", icon='FILE_REFRESH')
        elif len(item.seut.triggers) > 0:
            row.label(text="", icon='LIGHT')


class SEUT_UL_ActionTriggers(UIList):
    """Lists the events that play an Action without a script"""

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        layout.label(text=item.label(), icon='PLAY')


class AnimationPanel:
    bl_label = "Animation"
    bl_category = "SEUT"
    bl_region_type = "UI"


    @classmethod
    def poll(cls, context):
        scene = context.scene
        return scene.seut.sceneType in ['mainScene', 'subpart'] and 'SEUT' in scene.view_layers and not check_patch_needed() and get_preferences().animation


    def draw(self, context):
        data = get_seut_blend_data()
        scene = context.scene
        layout = self.layout

        if context.area.type == 'VIEW_3D':
            layout.operator('animation.workspace', icon='WORKSPACE')

        box = layout.box()
        box.label(text="Animations", icon='ACTION')
        row = box.row()
        row.template_list("SEUT_UL_Actions", "", bpy.data, "actions", data.seut, "actions_index", rows=4)
        col = row.column(align=True)
        col.operator('animation.new', icon='ADD', text="")
        col.operator('animation.delete', icon='REMOVE', text="")

        row = box.row(align=True)
        row.menu('SEUT_MT_AnimationPresets', icon='PRESET')

        row = box.row(align=True)
        row.operator('animation.rest', icon='ARMATURE_DATA')
        row.operator('animation.set_rest', icon='PINNED', text="Set Rest")
        row.prop(scene.tool_settings, "use_keyframe_insert_auto", text="Auto Key", toggle=True)

        if not 0 <= data.seut.actions_index < len(bpy.data.actions):
            box.label(text="Select subpart empties, then + or a preset", icon='INFO')
        else:
            action = bpy.data.actions[data.seut.actions_index]
            if is_previewing(action):
                hint = "Change frame, move the subpart" if scene.tool_settings.use_keyframe_insert_auto else "Change frame, move the subpart, press I"
                box.label(text=hint, icon='INFO')
            else:
                box.label(text="Click the animation to preview it", icon='INFO')

            col = box.column(align=True)
            col.prop(action.seut, "animation_id", placeholder=action.name)
            col.prop(action, "use_cyclic", text="Loop")
            row = col.row(align=True)
            row.prop(action, "use_frame_range", text="", icon='PREVIEW_RANGE')
            sub = row.row(align=True)
            sub.enabled = action.use_frame_range
            sub.prop(action, "frame_start", text="Start")
            sub.prop(action, "frame_end", text="End")

            triggers = box.box()
            triggers.label(text="Plays in game on (no script needed)", icon='LIGHT')
            row = triggers.row()
            row.template_list("SEUT_UL_ActionTriggers", "", action.seut, "triggers", action.seut, "triggers_index", rows=2)
            col = row.column(align=True)
            col.operator('animation.trigger_add', icon='ADD', text="")
            col.operator('animation.trigger_remove', icon='REMOVE', text="")
            if 0 <= action.seut.triggers_index < len(action.seut.triggers):
                trigger = action.seut.triggers[action.seut.triggers_index]
                col = triggers.column(align=True)
                col.prop(trigger, "event")
                if trigger.event == 'CUSTOM':
                    col.prop(trigger, "custom_event")
                col.prop(trigger, "arg")
                col.prop(trigger, "condition")

            slots = box.box()
            slots.label(text="Moves", icon='EMPTY_DATA')
            for slot in action.slots:
                objects = slot_objects(action, slot)
                row = slots.row()
                if objects:
                    row.label(text=", ".join(subpart_name(o) for o in objects), icon='DOT')
                else:
                    row.alert = True
                    row.label(text=f"{slot.name_display}: not a subpart empty", icon='ERROR')

            if len(action.pose_markers) > 0:
                box.label(text=f"{len(action.pose_markers)} Pose Marker(s) become animation events", icon='PMARKER_ACT')

        row = layout.row(align=True)
        row.operator('animation.export', icon='EXPORT')
        row.operator('animation.import', icon='IMPORT')


class SEUT_PT_Panel_Animation(AnimationPanel, Panel):
    """Creates the Animation menu"""
    bl_idname = "SEUT_PT_Panel_Animation"
    bl_space_type = "VIEW_3D"
    bl_options = {'DEFAULT_CLOSED'}


class SEUT_PT_Panel_AnimationDopeSheet(AnimationPanel, Panel):
    """The Animation menu in the Dope Sheet's sidebar"""
    bl_idname = "SEUT_PT_Panel_AnimationDopeSheet"
    bl_space_type = "DOPESHEET_EDITOR"
