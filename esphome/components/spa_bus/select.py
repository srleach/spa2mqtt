import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.components import select

from . import CONF_ENTITY, CONF_SPA_BUS_ID, SpaBus, entity_schema_validator, hub_definition, spa_bus_ns
from . import definition as defs

DEPENDENCIES = ["spa_bus"]

SpaSelect = spa_bus_ns.class_("SpaSelect", select.Select)

CONFIG_SCHEMA = select.select_schema(SpaSelect).extend(
    {
        cv.GenerateID(CONF_SPA_BUS_ID): cv.use_id(SpaBus),
        cv.Required(CONF_ENTITY): cv.string_strict,
    }
)
FINAL_VALIDATE_SCHEMA = entity_schema_validator("select")


async def to_code(config):
    hub = await cg.get_variable(config[CONF_SPA_BUS_ID])
    defn = hub_definition()
    ent = defs.entity(defn, config[CONF_ENTITY])
    sel = await select.new_select(config, options=list(ent["options"]))
    off = ent.get("off_option")
    cg.add(
        hub.register_select(
            sel,
            defs.field_index(defn, ent["field"]),
            defs.button_code(defn, ent["press"]),
            cg.RawExpression(f'"{off}"') if off is not None else cg.RawExpression("nullptr"),
            ent.get("confirm_frames", 10),
            ent.get("off_confirm_frames", 25),
            ent.get("max_presses", 14),
        )
    )
