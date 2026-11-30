"""Diagnostics for Coffee Recipe Manager."""
from __future__ import annotations

import copy
import os
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_AUXILIARY_SWITCHES, CONF_NOTIFY_SERVICE, DOMAIN
from .executor import RecipeExecutor
from .storage import RecipeStorage

TO_REDACT = {CONF_NOTIFY_SERVICE}


def _state(hass: HomeAssistant, entity_id: str | None) -> str | None:
    """Return the state string of an entity; None when it has no state."""
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    return state.state if state is not None else None


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    data = hass.data.get(DOMAIN, {}).get(entry.entry_id, {})
    storage: RecipeStorage | None = data.get("storage")
    executor: RecipeExecutor | None = data.get("executor")
    config: dict[str, Any] = data.get("config") or {**entry.data, **entry.options}

    result: dict[str, Any] = {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": async_redact_data(dict(entry.options), TO_REDACT),
        },
    }

    if storage is not None:
        result["recipes_file"] = {
            "name": os.path.basename(storage.filepath),
            "load_error": storage.load_error,
            "invalid_recipes": dict(storage.invalid_recipes),
        }
        result["recipes"] = {
            key: {
                "name": recipe.get("name"),
                "steps": copy.deepcopy(recipe.get("steps", [])),
            }
            for key, recipe in storage.recipes.items()
        }

    if executor is not None:
        result["executor"] = {
            "status": executor.status,
            "current_recipe": executor.current_recipe,
            "current_step": executor.current_step,
            "total_steps": executor.total_steps,
            "current_step_drink": executor.current_step_drink,
            "error": executor.error,
        }
        result["brew_statistics"] = {
            "last_recipe": executor.last_recipe,
            "last_completed_at": executor.last_completed_at,
            "brew_count": executor.brew_count,
        }
        machine = executor.config
        drink_select = machine.get("machine_drink_select")
        drink_state = hass.states.get(drink_select) if drink_select else None
        result["machine"] = {
            "drink_select": {
                "entity_id": drink_select,
                "state": drink_state.state if drink_state is not None else None,
                "options": (
                    [str(option) for option in drink_state.attributes.get("options", [])]
                    if drink_state is not None
                    else []
                ),
            },
            "start_switch": {
                "entity_id": machine.get("machine_start_switch"),
                "state": _state(hass, machine.get("machine_start_switch")),
            },
            "double_switch": {
                "entity_id": machine.get("machine_double_switch"),
                "state": _state(hass, machine.get("machine_double_switch")),
            },
            "auxiliary_switches": {
                entity_id: _state(hass, entity_id)
                for entity_id in config.get(CONF_AUXILIARY_SWITCHES) or []
            },
            "fault_sensors": {
                entity_id: _state(hass, entity_id)
                for entity_id in machine.get("fault_sensors") or []
            },
        }

    return result
