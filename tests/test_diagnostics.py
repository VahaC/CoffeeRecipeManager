"""Tests for the diagnostics download."""
from __future__ import annotations

import json

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.coffee_recipe_manager.const import (
    CONF_NOTIFY_SERVICE,
    DOMAIN,
    EXECUTOR_COMPLETED,
)
from custom_components.coffee_recipe_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import (
    DOUBLE_SWITCH,
    DRINK_SELECT,
    ENTRY_DATA,
    FAULT_TRAY,
    FAULT_WATER,
    MACHINE_DRINKS,
    MILK_SWITCH,
    RECIPES_FILE,
    START_SWITCH,
    WATER_SWITCH,
    FakeMachine,
    wait_until,
)


async def test_diagnostics(
    hass: HomeAssistant, machine: FakeMachine, recipes_path, config_entry
) -> None:
    """Diagnostics show the setup, recipes, problems, status and machine states."""
    recipes_path.write_text(
        "recipes:\n"
        "  solo:\n    name: Solo\n    steps:\n      - drink: Espresso\n"
        "  bad:\n    name: Bad\n    steps: []\n",
        encoding="utf-8",
    )
    hass.config_entries.async_update_entry(
        config_entry,
        options={CONF_NOTIFY_SERVICE: "notify.mobile_app_secret_phone"},
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    machine.register_services()

    executor = hass.data[DOMAIN][config_entry.entry_id]["executor"]
    await hass.services.async_call(DOMAIN, "brew_recipe", {"recipe_name": "solo"}, blocking=True)
    await wait_until(lambda: executor.status == EXECUTOR_COMPLETED)

    result = await async_get_config_entry_diagnostics(hass, config_entry)
    # JSON-serialisable as is.
    assert json.loads(json.dumps(result)) == result

    assert result["entry"]["data"][CONF_NOTIFY_SERVICE] == "**REDACTED**"
    assert result["entry"]["options"][CONF_NOTIFY_SERVICE] == "**REDACTED**"
    assert "secret_phone" not in json.dumps(result)
    assert result["entry"]["data"]["machine_start_switch"] == ENTRY_DATA["machine_start_switch"]

    assert result["recipes_file"]["name"] == RECIPES_FILE
    assert result["recipes_file"]["load_error"] is None
    assert set(result["recipes_file"]["invalid_recipes"]) == {"bad"}
    assert result["recipes"]["solo"]["name"] == "Solo"
    assert result["recipes"]["solo"]["steps"][0]["drink"] == "Espresso"

    assert result["executor"]["status"] == EXECUTOR_COMPLETED
    assert result["executor"]["current_recipe"] == "Solo"
    assert result["executor"]["error"] is None
    assert result["brew_statistics"]["brew_count"] == {"solo": 1}
    assert result["brew_statistics"]["last_recipe"] == "Solo"

    machine_states = result["machine"]
    assert machine_states["drink_select"] == {
        "entity_id": DRINK_SELECT,
        "state": "Espresso",
        "options": list(MACHINE_DRINKS),
    }
    assert machine_states["start_switch"] == {"entity_id": START_SWITCH, "state": "off"}
    assert machine_states["double_switch"]["entity_id"] == DOUBLE_SWITCH
    assert machine_states["auxiliary_switches"] == {MILK_SWITCH: "off", WATER_SWITCH: "off"}
    assert machine_states["fault_sensors"] == {FAULT_WATER: "off", FAULT_TRAY: "off"}


async def test_diagnostics_missing_entities(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Entities without a state are reported as None."""
    hass.states.async_remove(DRINK_SELECT)
    hass.states.async_remove(FAULT_TRAY)
    result = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert result["machine"]["drink_select"] == {
        "entity_id": DRINK_SELECT, "state": None, "options": [],
    }
    assert result["machine"]["fault_sensors"][FAULT_TRAY] is None
