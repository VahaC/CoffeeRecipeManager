"""Tests for setup, unload, reload and the entities."""
from __future__ import annotations

from pathlib import Path

import pytest
from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, mock_restore_cache

from custom_components.coffee_recipe_manager.const import (
    CONF_MAX_FAULT_WAIT,
    DEFAULT_MAX_FAULT_WAIT,
    DOMAIN,
    EXECUTOR_IDLE,
    EXECUTOR_WAITING_FAULT_CLEAR,
)
from custom_components.coffee_recipe_manager.select import recipe_option_labels

from .conftest import (
    DRINK_SELECT,
    ENTRY_DATA,
    FAULT_WATER,
    START_SWITCH,
    FakeMachine,
    wait_until,
)

SELECT_ID = "select.coffee_recipe_manager_select_recipe"
SENSOR_ID = "sensor.coffee_recipe_manager_recipe_status"
LAST_BREW_ID = "sensor.coffee_recipe_manager_last_brew"
TOTAL_BREWS_ID = "sensor.coffee_recipe_manager_total_brews"
BREW_BUTTON_ID = "button.coffee_recipe_manager_brew_selected_recipe"

# entity_id -> (unique_id suffix, entity name); all but the last two as in v0.3.20.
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
    LAST_BREW_ID: ("last_brew", "Last Brew"),
    TOTAL_BREWS_ID: ("total_brews", "Total Brews"),
}

DUPLICATE_NAMES_YAML = """\
recipes:
  americano:
    name: Americano
    steps:
      - drink: Americano
  americano_milk:
    name: Americano
    steps:
      - drink: Cappuccino
"""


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
        {**ENTRY_DATA, "machine_work_state": "sensor.coffee_machine_work_state"},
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


async def test_setup_broken_file_creates_issue(
    hass: HomeAssistant, machine: FakeMachine, recipes_path: Path, config_entry
) -> None:
    """A broken recipes file does not fail setup but is reported under Repairs."""
    recipes_path.write_text("recipes: [broken\n", encoding="utf-8")
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED
    assert ir.async_get(hass).async_get_issue(DOMAIN, "recipes_file_unreadable")
    notifications = persistent_notification._async_get_or_create_notifications(hass)
    assert f"{DOMAIN}_recipes_file" not in notifications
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
    assert device.entry_type is dr.DeviceEntryType.SERVICE


async def test_status_sensor(
    hass: HomeAssistant, setup_integration: MockConfigEntry, machine: FakeMachine
) -> None:
    """The status sensor is an enum sensor that follows the executor."""
    state = hass.states.get(SENSOR_ID)
    assert state.state == EXECUTOR_IDLE
    assert state.attributes["device_class"] == "enum"
    assert EXECUTOR_WAITING_FAULT_CLEAR in state.attributes["options"]
    assert state.attributes["recipe_key"] is None

    machine.set(FAULT_WATER, "on")
    await hass.services.async_call(
        DOMAIN, "brew_recipe", {"recipe_name": "americano"}, blocking=True
    )
    await wait_until(
        lambda: hass.states.get(SENSOR_ID).state == EXECUTOR_WAITING_FAULT_CLEAR
    )
    state = hass.states.get(SENSOR_ID)
    assert state.attributes["recipe_name"] == "Americano"
    assert state.attributes["recipe_key"] == "americano"
    assert state.attributes["current_step"] == 1
    assert state.attributes["total_steps"] == 1

    await hass.services.async_call(DOMAIN, "abort_recipe", {}, blocking=True)
    await hass.async_block_till_done()
    state = hass.states.get(SENSOR_ID)
    assert state.state == EXECUTOR_IDLE
    assert state.attributes["recipe_key"] is None

    # A finished run has no running recipe either (the name stays for reference).
    machine.set(FAULT_WATER, "off")
    await hass.services.async_call(
        DOMAIN, "brew_recipe", {"recipe_name": "americano"}, blocking=True
    )
    await wait_until(lambda: hass.states.get(SENSOR_ID).state == "completed")
    state = hass.states.get(SENSOR_ID)
    assert state.attributes["recipe_name"] == "Americano"
    assert state.attributes["recipe_key"] is None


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


async def test_brew_button_refuses_running_recipe(
    hass: HomeAssistant, setup_integration: MockConfigEntry, machine: FakeMachine
) -> None:
    """Pressing Brew again while the selected recipe runs raises; the run goes on."""
    executor = hass.data[DOMAIN][setup_integration.entry_id]["executor"]
    button = "button.coffee_recipe_manager_brew_selected_recipe"
    machine.auto = False
    await hass.services.async_call(
        "select", "select_option", {"entity_id": SELECT_ID, "option": "Americano"},
        blocking=True,
    )
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)
    task = executor._task

    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert err.value.translation_key == "recipe_already_running"
    assert executor._task is task
    assert not task.done()
    assert machine.turn_on_calls(START_SWITCH) == 1

    await hass.services.async_call(DOMAIN, "abort_recipe", {}, blocking=True)
    await hass.async_block_till_done()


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


async def test_entity_names_translated(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Entity names come from the translations and match the earlier English names."""
    for entity_id, (_, name) in EXPECTED_ENTITIES.items():
        state = hass.states.get(entity_id)
        assert state is not None, entity_id
        assert state.attributes["friendly_name"] == f"Coffee Recipe Manager {name}"
    assert hass.states.get(SENSOR_ID).attributes["options"] == [
        "idle", "running", "waiting_fault_clear", "error", "completed",
    ]


def test_option_labels() -> None:
    """Unique names are shown as is; shared names get the recipe key."""
    labels = recipe_option_labels({
        "a": {"name": "Latte"},
        "b": {"name": "Flat White"},
        "c": {"name": "Latte"},
    })
    assert labels == {"a": "Latte (a)", "b": "Flat White", "c": "Latte (c)"}


async def test_select_recipes_with_same_name(
    hass: HomeAssistant, machine: FakeMachine, recipes_path: Path, config_entry
) -> None:
    """Two recipes with one name are both selectable and the right one is brewed."""
    recipes_path.write_text(DUPLICATE_NAMES_YAML, encoding="utf-8")
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    machine.register_services()

    state = hass.states.get(SELECT_ID)
    assert state.attributes["options"] == ["Americano (americano)", "Americano (americano_milk)"]
    assert state.state == "Americano (americano)"
    assert state.attributes["recipe_key"] == "americano"

    await hass.services.async_call(
        "select", "select_option",
        {"entity_id": SELECT_ID, "option": "Americano (americano_milk)"},
        blocking=True,
    )
    state = hass.states.get(SELECT_ID)
    assert state.state == "Americano (americano_milk)"
    assert state.attributes["recipe_key"] == "americano_milk"
    select_entity = hass.data[DOMAIN][config_entry.entry_id]["recipe_select"]
    assert select_entity.get_selected_key() == "americano_milk"

    executor = hass.data[DOMAIN][config_entry.entry_id]["executor"]
    await hass.services.async_call(
        "button", "press", {"entity_id": BREW_BUTTON_ID}, blocking=True
    )
    await wait_until(lambda: executor.status == "completed")
    drinks = [
        data["option"] for svc, ent, data in machine.calls
        if svc == "select_option" and ent == DRINK_SELECT
    ]
    assert drinks == ["Cappuccino"]


async def test_select_follows_rename_and_delete(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Renaming the selected recipe keeps it; deleting it falls back to the first."""
    await hass.services.async_call(
        "select", "select_option", {"entity_id": SELECT_ID, "option": "Americano"},
        blocking=True,
    )
    storage = hass.data[DOMAIN][setup_integration.entry_id]["storage"]
    assert await storage.save_recipe(
        "americano", {"name": "Long Black", "steps": [{"drink": "Americano"}]}
    )
    await hass.async_block_till_done()
    state = hass.states.get(SELECT_ID)
    assert state.state == "Long Black"
    assert state.attributes["recipe_key"] == "americano"

    # A new recipe with the old name does not take over the selection.
    assert await storage.save_recipe(
        "americano_new", {"name": "Americano", "steps": [{"drink": "Americano"}]}
    )
    await hass.async_block_till_done()
    assert hass.states.get(SELECT_ID).state == "Long Black"

    assert await storage.delete_recipe("americano")
    await hass.async_block_till_done()
    state = hass.states.get(SELECT_ID)
    assert state.state == "Morning"
    assert state.attributes["recipe_key"] == "morning"


@pytest.mark.parametrize(
    ("restored", "expected"),
    [
        (State(SELECT_ID, "Renamed while down", {"recipe_key": "americano"}), "Americano"),
        (State(SELECT_ID, "Americano", {"recipe_key": "deleted"}), "Americano"),
        (State(SELECT_ID, "Americano"), "Americano"),
        (State(SELECT_ID, "Deleted recipe", {"recipe_key": "deleted"}), "Morning"),
    ],
    ids=["by_key", "stale_key_label_fallback", "by_label", "stale"],
)
async def test_select_restore_by_key(
    hass: HomeAssistant,
    machine: FakeMachine,
    sample_recipes: Path,
    config_entry,
    restored: State,
    expected: str,
) -> None:
    """The saved recipe key wins on restore; the label is the fallback."""
    mock_restore_cache(hass, [restored])
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(SELECT_ID).state == expected


async def test_brew_button_without_recipes_raises(
    hass: HomeAssistant, machine: FakeMachine, recipes_path: Path, config_entry
) -> None:
    """Pressing Brew with no recipes shows an error instead of failing silently."""
    recipes_path.write_text("recipes: {}\n", encoding="utf-8")
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(SELECT_ID).state == "— no recipes —"
    with pytest.raises(ServiceValidationError, match="no recipe is selected"):
        await hass.services.async_call(
            "button", "press", {"entity_id": BREW_BUTTON_ID}, blocking=True
        )


async def test_statistics_sensors(
    hass: HomeAssistant, setup_integration: MockConfigEntry, machine: FakeMachine
) -> None:
    """Last Brew and Total Brews follow completed recipes and detach on unload."""
    entry = setup_integration
    last = hass.states.get(LAST_BREW_ID)
    assert last.state == "unknown"
    assert last.attributes["device_class"] == "timestamp"
    assert last.attributes["recipe"] is None
    total = hass.states.get(TOTAL_BREWS_ID)
    assert total.state == "0"
    assert total.attributes["state_class"] == "total_increasing"

    executor = hass.data[DOMAIN][entry.entry_id]["executor"]
    for run in (1, 2):
        await hass.services.async_call(
            DOMAIN, "brew_recipe", {"recipe_name": "americano"}, blocking=True
        )
        await wait_until(
            lambda run=run: executor.status == "completed"
            and sum(executor.brew_count.values()) == run
        )
    await hass.async_block_till_done()

    last = hass.states.get(LAST_BREW_ID)
    completed_at = dt_util.parse_datetime(executor.last_completed_at)
    assert dt_util.parse_datetime(last.state) == completed_at.replace(microsecond=0)
    assert last.attributes["recipe"] == "Americano"
    assert hass.states.get(TOTAL_BREWS_ID).state == "2"
    # The status sensor shares the executor push and still updates too.
    assert hass.states.get(SENSOR_ID).state == "completed"
    assert hass.states.get(SENSOR_ID).attributes["brew_count"] == {"Americano": 2}

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert executor._listeners == []
