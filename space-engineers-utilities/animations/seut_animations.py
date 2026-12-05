import bpy

from bpy.types  import PropertyGroup
from bpy.props  import BoolProperty, CollectionProperty, EnumProperty, IntProperty, StringProperty


# Animation Engine events a block raises; 'CUSTOM' takes any other event name
TRIGGER_EVENTS = [
    ('Block/Enabled', "Turned On", "The block was turned on in its terminal"),
    ('Block/Disabled', "Turned Off", "The block was turned off in its terminal"),
    ('Block/Working', "Working", "The block became working: built, powered and enabled"),
    ('Block/NotWorking', "Not Working", "The block stopped working"),
    ('Block/Create', "Placed / Loaded", "The block was placed, loaded, streamed in or reskinned. Combine with a condition to restore a state"),
    ('Block/Built', "Built", "The block was fully built"),
    ('Block/Damaged', "Damaged", "The block took damage"),
    ('Door/Open', "Door Opens", "The door starts opening"),
    ('Door/Close', "Door Closes", "The door starts closing"),
    ('Production/Start', "Production Starts", "An assembler or refinery started producing"),
    ('Production/Stop', "Production Stops", "Production stopped"),
    ('Cockpit/Enter', "Pilot Enters", "A pilot sat down"),
    ('Cockpit/Exit', "Pilot Exits", "The pilot left"),
    ('Distance/Arrive', "Player Arrives", "A player came within range. Set the range in Argument"),
    ('Distance/Leave', "Player Leaves", "No player is within range any more. Set the range in Argument"),
    ('ButtonPanel/Pressed', "Panel Button", "A button panel button was pressed. Set the button index in Argument, or leave it empty for any"),
    ('CUSTOM', "Custom", "Any other Animation Engine event, typed in"),
]

TRIGGER_CONDITIONS = [
    ('NONE', "Always", "Play whenever the event fires"),
    ('Working', "While Working", "Only while the block is working"),
    ('!Working', "While Not Working", "Only while the block isn't working"),
    ('Powered', "While Powered", "Only while the block is powered"),
    ('!Powered', "While Not Powered", "Only while the block isn't powered"),
    ('Functional', "While Functional", "Only while the block is built past its functional point"),
    ('!Functional', "While Not Functional", "Only while the block isn't functional"),
    ('Producing', "While Producing", "Only while the block is producing"),
    ('!Producing', "While Not Producing", "Only while the block isn't producing"),
]


class SEUT_ActionTriggers(PropertyGroup):
    """An event that plays the Action in game without a script"""

    event: EnumProperty(
        name = "Event",
        description = "The Animation Engine event that plays this animation",
        items = TRIGGER_EVENTS,
        default = 'Block/Enabled'
    )
    custom_event: StringProperty(
        name = "Event Name",
        description = "An Animation Engine event name, e.g. 'WeaponCore/Firing'"
    )
    arg: StringProperty(
        name = "Argument",
        description = "The event's argument if it takes one, e.g. the range for Player Arrives"
    )
    condition: EnumProperty(
        name = "Condition",
        description = "Only play while the block is in this state",
        items = TRIGGER_CONDITIONS,
        default = 'NONE'
    )

    def event_name(self) -> str:
        return self.custom_event.strip() if self.event == 'CUSTOM' else self.event

    def label(self) -> str:
        text = self.event_name() or "(no event)"
        if self.arg:
            text += f" ({self.arg})"
        if self.condition != 'NONE':
            text += f", {self.condition}"
        return text


class SEUT_Actions(PropertyGroup):
    """SEUT Action prop holder"""

    export: BoolProperty(
        name = "Export",
        description = "Export this Action as an Animation Engine animation. Every slot of the Action animates the subpart empty that uses it",
        default = False
    )
    animation_id: StringProperty(
        name = "ID",
        description = "The name scripts play this animation by. Uses the Action's name if empty"
    )
    triggers: CollectionProperty(
        type = SEUT_ActionTriggers
    )
    triggers_index: IntProperty(
        default = 0
    )
