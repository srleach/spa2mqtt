import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.components import switch

from . import CONF_ENTITY, CONF_SPA_BUS_ID, SpaBus, entity_schema_validator, hub_definition, spa_bus_ns
from . import definition as defs

DEPENDENCIES = ["spa_bus"]

SpaSwitch = spa_bus_ns.class_("SpaSwitch", switch.Switch)

# The state comes from the tub. SpaSwitch is not a Component and never applies a restore mode,
# so nothing is pressed at boot; DISABLED says so in the config dump. Inverting would swap on
# and off, so it is blocked.
CONFIG_SCHEMA = switch.switch_schema(SpaSwitch, block_inverted=True, default_restore_mode="DISABLED").extend(
    {
        cv.GenerateID(CONF_SPA_BUS_ID): cv.use_id(SpaBus),
        cv.Required(CONF_ENTITY): cv.string_strict,
    }
)
FINAL_VALIDATE_SCHEMA = entity_schema_validator("switch")


async def to_code(config):
    hub = await cg.get_variable(config[CONF_SPA_BUS_ID])
    sw = await switch.new_switch(config)
    defn = hub_definition()
    ent = defs.entity(defn, config[CONF_ENTITY])
    cg.add(
        hub.register_switch(
            sw,
            defs.field_index(defn, ent["field"]),
            defs.field_index(defn, ent["off_field"]) if "off_field" in ent else -1,
            defs.field_index(defn, ent["progress_field"]) if "progress_field" in ent else -1,
            defs.button_code(defn, ent["press"]),
            ent.get("confirm_frames", 10),
            ent.get("max_presses", 3),
        )
    )
