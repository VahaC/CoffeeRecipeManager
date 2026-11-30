"""Tests for setup, unload, reload and the entities."""
from __future__ import annotations

from pathlib import Path

import pytest
from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, mock_restore_cache

from custom_components.coffee_recipe_manager.const import (
    CONF_MACHINE_WORK_STATE,
    CONF_MAX_FAULT_WAIT,
    DEFAULT_MAX_FAULT_WAIT,
    DOMAIN,
    EXECUTOR_IDLE,
    EXECUTOR_WAITING_FAULT_CLEAR,
)

from .conftest import ENTRY_DATA, FAULT_WATER, FakeMachine, wait_until

SELECT_ID = "select.coffee_recipe_manager_select_recipe"
SENSOR_ID = "sensor.coffee_recipe_manager_recipe_status"

# entity_id -> (unique_id suffix, entity name) as in v0.3.20 (git HEAD).
EXPECTED_ENTITIES = {
    SENSOR_ID: ("recipe_status", "Recipe Status"),
    SELECT_ID: ("recipe_select", "Select Recipe"),
    "button.coffee_recipe_manager_brew_selected_recipe": ("brew_button", "Brew Selected Recipe"),
    "button.coffee_recipe_manager_abort_recipe": ("abort_button", "Abort Recipe"),
    "button.coffee_recipe_manager_view_selected_recipe": (
        "view_recipe_button",
        "View Selected Recipe",
    ),
    "button.coffee_recipe_manager_edit_recipes": ("edit_recipe_button", "Edit Recipes"),
}


async def test_setup_unload_reload(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The entry sets up, reloads and unloads cleanly; services follow the entry."""
    entry = setup_integration
    assert entry.state is ConfigEntryState.LOADED
    assert hass.services.has_service(DOMAIN, "brew_recipe")

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(SENSOR_ID).state == EXECUTOR_IDLE

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert DOMAIN not in hass.data or entry.entry_id not in hass.data[DOMAIN]
    assert not hass.services.has_service(DOMAIN, "brew_recipe")


@pytest.mark.parametrize(
    "data",
    [
        {**ENTRY_DATA, CONF_MACHINE_WORK_STATE: "sensor.coffee_machine_work_state"},
        {k: v for k, v in ENTRY_DATA.items() if k != CONF_MAX_FAULT_WAIT},
    ],
    ids=["legacy_work_state", "no_max_fault_wait"],
)
async def test_setup_old_entry_data(
    hass: HomeAssistant, machine: FakeMachine, sample_recipes: Path, data: dict
) -> None:
    """Entries created by older versions still set up."""
    entry = MockConfigEntry(domain=DOMAIN, data=data, title="Coffee Recipe Manager")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    executor = hass.data[DOMAIN][entry.entry_id]["executor"]
    expected = data.get(CONF_MAX_FAULT_WAIT, DEFAULT_MAX_FAULT_WAIT)
    assert executor.config["max_fault_wait"] == expected


async def test_setup_broken_file_notifies(
    hass: HomeAssistant, machine: FakeMachine, recipes_path: Path, config_entry
) -> None:
    """A broken recipes file does not fail setup but raises a notification."""
    recipes_path.write_text("recipes: [broken\n", encoding="utf-8")
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED
    notifications = persistent_notification._async_get_or_create_notifications(hass)
    assert f"{DOMAIN}_recipes_file" in notifications
    assert hass.states.get(SELECT_ID).state == "— no recipes —"


async def test_entities_unchanged(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Entity ids, unique ids and names are the same as in earlier versions."""
    registry = er.async_get(hass)
    entries = er.async_entries_for_config_entry(registry, setup_integration.entry_id)
    assert {e.entity_id for e in entries} == set(EXPECTED_ENTITIES)
    for reg_entry in entries:
        suffix, name = EXPECTED_ENTITIES[reg_entry.entity_id]
        assert reg_entry.unique_id == f"{setup_integration.entry_id}_{suffix}"
        assert reg_entry.original_name == name
        assert reg_entry.has_entity_name

    assert (
        registry.async_get("button.coffee_recipe_manager_view_selected_recipe").entity_category
        is EntityCategory.DIAGNOSTIC
    )

    devices = dr.async_entries_for_config_entry(
        dr.async_get(hass), setup_integration.entry_id
    )
    assert len(devices) == 1
    device = devices[0]
    assert device.identifiers == {(DOMAIN, setup_integration.entry_id)}
    assert device.name == "Coffee Recipe Manager"
    assert device.manufacturer == "VahaC"


async def test_status_sensor(
    hass: HomeAssistant, setup_integration: MockConfigEntry, machine: FakeMachine
) -> None:
    """The status sensor is an enum sensor that follows the executor."""
    state = hass.states.get(SENSOR_ID)
    assert state.state == EXECUTOR_IDLE
    assert state.attributes["device_class"] == "enum"
    assert EXECUTOR_WAITING_FAULT_CLEAR in state.attributes["options"]

    machine.set(FAULT_WATER, "on")
    await hass.services.async_call(
        DOMAIN, "brew_recipe", {"recipe_name": "americano"}, blocking=True
    )
    await wait_until(
        lambda: hass.states.get(SENSOR_ID).state == EXECUTOR_WAITING_FAULT_CLEAR
    )
    state = hass.states.get(SENSOR_ID)
    assert state.attributes["recipe_name"] == "Americano"
    assert state.attributes["current_step"] == 1
    assert state.attributes["total_steps"] == 1

    await hass.services.async_call(DOMAIN, "abort_recipe", {}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(SENSOR_ID).state == EXECUTOR_IDLE


async def test_select_restores_choice(
    hass: HomeAssistant, machine: FakeMachine, sample_recipes: Path, config_entry
) -> None:
    """The select entity restores the previously selected recipe."""
    mock_restore_cache(hass, [State(SELECT_ID, "Americano")])
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(SELECT_ID).state == "Americano"


async def test_select_ignores_stale_restore(
    hass: HomeAssistant, machine: FakeMachine, sample_recipes: Path, config_entry
) -> None:
    """A restored recipe that no longer exists falls back to the first recipe."""
    mock_restore_cache(hass, [State(SELECT_ID, "Deleted recipe")])
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(SELECT_ID).state == "Morning"


async def test_select_and_brew_button(
    hass: HomeAssistant, setup_integration: MockConfigEntry, machine: FakeMachine
) -> None:
    """Choosing a recipe and pressing Brew runs it."""
    await hass.services.async_call(
        "select", "select_option", {"entity_id": SELECT_ID, "option": "Americano"},
        blocking=True,
    )
    assert hass.states.get(SELECT_ID).state == "Americano"
    executor = hass.data[DOMAIN][setup_integration.entry_id]["executor"]
    await hass.services.async_call(
        "button", "press",
        {"entity_id": "button.coffee_recipe_manager_brew_selected_recipe"},
        blocking=True,
    )
    await wait_until(lambda: executor.status == "completed")
    assert executor.last_recipe == "Americano"


async def test_view_and_edit_buttons(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """View and Edit buttons create notifications."""
    await hass.services.async_call(
        "button", "press",
        {"entity_id": "button.coffee_recipe_manager_view_selected_recipe"},
        blocking=True,
    )
    await hass.services.async_call(
        "button", "press",
        {"entity_id": "button.coffee_recipe_manager_edit_recipes"},
        blocking=True,
    )
    notifications = persistent_notification._async_get_or_create_notifications(hass)
    assert "Morning" in notifications[f"{DOMAIN}_view"]["message"]
    assert DOMAIN in notifications[f"{DOMAIN}_edit_shortcut"]["message"]
