"""Tests for the config flow and the options flow."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
import yaml
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.coffee_recipe_manager.const import (
    CONF_AUXILIARY_SWITCHES,
    CONF_DRINK_OPTIONS,
    CONF_FAULT_SENSORS,
    CONF_MACHINE_DOUBLE_SWITCH,
    CONF_MACHINE_DRINK_SELECT,
    CONF_MACHINE_START_SWITCH,
    CONF_MAX_FAULT_WAIT,
    CONF_NOTIFY_SERVICE,
    CONF_RECIPES_FILE,
    DOMAIN,
)

from .conftest import (
    DOUBLE_SWITCH,
    DRINK_SELECT,
    ENTRY_DATA,
    FAULT_WATER,
    MACHINE_DRINKS,
    MILK_SWITCH,
    START_SWITCH,
    WATER_SWITCH,
    FakeMachine,
)

# ----------------------------------------------------------------------
# Setup flow
# ----------------------------------------------------------------------


async def _start_user_flow(hass: HomeAssistant) -> dict:
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )


async def _to_notify_step(hass: HomeAssistant) -> str:
    result = await _start_user_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_MACHINE_DRINK_SELECT: DRINK_SELECT,
            CONF_MACHINE_START_SWITCH: START_SWITCH,
            CONF_AUXILIARY_SWITCHES: [MILK_SWITCH],
        },
    )
    assert result["step_id"] == "drinks"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DRINK_OPTIONS: ["Espresso", "Americano"]}
    )
    assert result["step_id"] == "faults"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_FAULT_SENSORS: [FAULT_WATER], CONF_MAX_FAULT_WAIT: 15.0}
    )
    assert result["step_id"] == "notify"
    return result["flow_id"]


async def test_user_flow_creates_entry(hass: HomeAssistant, machine: FakeMachine) -> None:
    """The four-step setup flow creates an entry with normalised data."""
    flow_id = await _to_notify_step(hass)
    with (
        patch(
            "custom_components.coffee_recipe_manager.async_setup_entry", return_value=True
        ),
        patch(
            "custom_components.coffee_recipe_manager.async_unload_entry", return_value=True
        ),
    ):
        result = await hass.config_entries.flow.async_configure(
            flow_id, {CONF_NOTIFY_SERVICE: "  ", CONF_RECIPES_FILE: " my_recipes.yml "}
        )
        await hass.async_block_till_done()
        assert await hass.config_entries.async_unload(result["result"].entry_id)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        CONF_MACHINE_DRINK_SELECT: DRINK_SELECT,
        CONF_MACHINE_START_SWITCH: START_SWITCH,
        CONF_AUXILIARY_SWITCHES: [MILK_SWITCH],
        CONF_DRINK_OPTIONS: ["Espresso", "Americano"],
        CONF_FAULT_SENSORS: [FAULT_WATER],
        CONF_MAX_FAULT_WAIT: 15,
        CONF_NOTIFY_SERVICE: "none",
        CONF_RECIPES_FILE: "my_recipes.yml",
    }
    assert isinstance(result["data"][CONF_MAX_FAULT_WAIT], int)


async def test_user_flow_drinks_default_from_machine(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """The drinks step offers the options of the machine's select entity."""
    result = await _start_user_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_MACHINE_DRINK_SELECT: DRINK_SELECT, CONF_MACHINE_START_SWITCH: START_SWITCH},
    )
    assert result["step_id"] == "drinks"
    schema = result["data_schema"].schema
    key = next(k for k in schema if k == CONF_DRINK_OPTIONS)
    assert key.default() == MACHINE_DRINKS


@pytest.mark.parametrize(
    "name",
    [
        "../coffee.yaml",
        "sub/coffee.yaml",
        "sub\\coffee.yaml",
        "/config/coffee.yaml",
        "C:coffee.yaml",
        "coffee.txt",
        "coffee",
        ".yaml",
        "",
    ],
)
async def test_user_flow_rejects_bad_recipes_file(
    hass: HomeAssistant, machine: FakeMachine, name: str
) -> None:
    """Only a bare *.yaml / *.yml file name is accepted."""
    flow_id = await _to_notify_step(hass)
    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_NOTIFY_SERVICE: "none", CONF_RECIPES_FILE: name}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_RECIPES_FILE: "invalid_recipes_file"}


async def test_user_flow_missing_entities(hass: HomeAssistant, machine: FakeMachine) -> None:
    """Entities that do not exist give entity_not_found."""
    result = await _start_user_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_MACHINE_DRINK_SELECT: "select.missing",
            CONF_MACHINE_START_SWITCH: "switch.missing",
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {
        CONF_MACHINE_DRINK_SELECT: "entity_not_found",
        CONF_MACHINE_START_SWITCH: "entity_not_found",
    }


async def test_single_instance(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    """A second setup flow is aborted."""
    result = await _start_user_flow(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"


# ----------------------------------------------------------------------
# Options flow
# ----------------------------------------------------------------------


@pytest.fixture
async def entry_with_options(
    hass: HomeAssistant, machine: FakeMachine, sample_recipes: Path
) -> MockConfigEntry:
    """A set-up entry that already has options."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=dict(ENTRY_DATA),
        options={CONF_DRINK_OPTIONS: ["Espresso", "Americano"], CONF_NOTIFY_SERVICE: "none"},
        title="Coffee Recipe Manager",
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _options_menu(hass: HomeAssistant, entry: MockConfigEntry, choice: str) -> dict:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "init"
    if choice in ("recipe_add", "recipe_edit_select", "recipe_delete_select"):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "recipes_menu"}
        )
        assert result["type"] is FlowResultType.MENU
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": choice}
    )


async def test_machine_settings_merge(
    hass: HomeAssistant, entry_with_options: MockConfigEntry
) -> None:
    """Machine settings merge into options; cleared double switch becomes None."""
    entry = entry_with_options
    result = await _options_menu(hass, entry, "machine_settings")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "machine_settings"

    with patch.object(
        hass.config_entries, "async_reload", wraps=hass.config_entries.async_reload
    ) as reload:
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {
                CONF_MACHINE_DRINK_SELECT: DRINK_SELECT,
                CONF_MACHINE_START_SWITCH: START_SWITCH,
                CONF_FAULT_SENSORS: [FAULT_WATER],
                CONF_MAX_FAULT_WAIT: 5.0,
                CONF_NOTIFY_SERVICE: "notify.phone",
                CONF_AUXILIARY_SWITCHES: [WATER_SWITCH],
            },
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {
        CONF_DRINK_OPTIONS: ["Espresso", "Americano"],
        CONF_MACHINE_DRINK_SELECT: DRINK_SELECT,
        CONF_MACHINE_START_SWITCH: START_SWITCH,
        CONF_MACHINE_DOUBLE_SWITCH: None,
        CONF_FAULT_SENSORS: [FAULT_WATER],
        CONF_MAX_FAULT_WAIT: 5,
        CONF_NOTIFY_SERVICE: "notify.phone",
        CONF_AUXILIARY_SWITCHES: [WATER_SWITCH],
    }
    assert isinstance(entry.options[CONF_MAX_FAULT_WAIT], int)
    assert reload.call_count == 1  # settings changed: entry reloads

    executor = hass.data[DOMAIN][entry.entry_id]["executor"]
    assert executor.config["machine_double_switch"] is None
    assert executor.config["max_fault_wait"] == 5


async def test_machine_settings_missing_entity(
    hass: HomeAssistant, entry_with_options: MockConfigEntry
) -> None:
    """Machine settings reject entities that do not exist."""
    result = await _options_menu(hass, entry_with_options, "machine_settings")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_MACHINE_DRINK_SELECT: "select.nope",
            CONF_MACHINE_START_SWITCH: START_SWITCH,
            CONF_MAX_FAULT_WAIT: 5,
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_MACHINE_DRINK_SELECT: "entity_not_found"}


async def test_machine_settings_prefill(
    hass: HomeAssistant, entry_with_options: MockConfigEntry
) -> None:
    """The machine settings form is prefilled from data + options."""
    result = await _options_menu(hass, entry_with_options, "machine_settings")
    suggested = {
        str(key): key.description.get("suggested_value")
        for key in result["data_schema"].schema
        if key.description
    }
    assert suggested[CONF_MACHINE_DOUBLE_SWITCH] == DOUBLE_SWITCH
    assert suggested[CONF_MAX_FAULT_WAIT] == 30
    assert suggested[CONF_AUXILIARY_SWITCHES] == [MILK_SWITCH, WATER_SWITCH]


async def test_available_drinks_merge(
    hass: HomeAssistant, entry_with_options: MockConfigEntry
) -> None:
    """Available drinks merge into options."""
    entry = entry_with_options
    result = await _options_menu(hass, entry, "machine_drinks")
    assert result["step_id"] == "machine_drinks"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_DRINK_OPTIONS: ["Cappuccino"]}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {
        CONF_DRINK_OPTIONS: ["Cappuccino"],
        CONF_NOTIFY_SERVICE: "none",
    }


async def _add_recipe(
    hass: HomeAssistant, entry: MockConfigEntry, name: str, steps: list[dict]
) -> dict:
    result = await _options_menu(hass, entry, "recipe_add")
    assert result["step_id"] == "recipe_add"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"name": name, "description": "desc"}
    )
    for index, step in enumerate(steps):
        assert result["type"] is FlowResultType.FORM, result
        assert result["step_id"] == "recipe_step"
        payload = dict(step)
        payload["add_another"] = index < len(steps) - 1
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], payload
        )
    return result


async def test_add_recipe_keeps_options_and_does_not_reload(
    hass: HomeAssistant, entry_with_options: MockConfigEntry, sample_recipes: Path
) -> None:
    """Saving a recipe leaves entry.options unchanged and does not reload."""
    entry = entry_with_options
    options_before = dict(entry.options)
    storage = hass.data[DOMAIN][entry.entry_id]["storage"]

    with patch.object(
        hass.config_entries, "async_reload", wraps=hass.config_entries.async_reload
    ) as reload:
        result = await _add_recipe(
            hass,
            entry,
            "Ранкова кава",
            [
                {"drink": "Espresso", "double": True, "timeout": 60},
                {"drink": "none", "switch_count_0": 2, "switch_count_1": 0, "timeout": 30},
            ],
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == options_before
    assert reload.call_count == 0
    assert hass.data[DOMAIN][entry.entry_id]["storage"] is storage

    recipe = storage.get_recipe("rankova_kava")
    assert recipe["name"] == "Ранкова кава"
    assert recipe["steps"] == [
        {"drink": "Espresso", "double": True, "timeout": 60},
        {"switch_counts": {MILK_SWITCH: 2}, "timeout": 30, "double": False},
    ]
    on_disk = yaml.safe_load(sample_recipes.read_text(encoding="utf-8"))["recipes"]
    assert "rankova_kava" in on_disk

    # The select entity offers the new recipe without a reload.
    state = hass.states.get("select.coffee_recipe_manager_select_recipe")
    assert "Ранкова кава" in state.attributes["options"]


async def test_add_recipe_step_without_action(
    hass: HomeAssistant, entry_with_options: MockConfigEntry
) -> None:
    """A step with no drink and no switch counts is refused."""
    result = await _options_menu(hass, entry_with_options, "recipe_add")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"name": "Nothing"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"drink": "none", "timeout": 60}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"drink": "step_no_action"}


@pytest.mark.parametrize(
    ("name", "error"),
    [
        ("Morning", "recipe_exists"),
        ("morning", "recipe_exists"),
        ("☕", "invalid_recipe_name"),
        ("   ", "invalid_recipe_name"),
    ],
)
async def test_add_recipe_name_errors(
    hass: HomeAssistant, entry_with_options: MockConfigEntry, name: str, error: str
) -> None:
    """Existing keys and names without a usable key are form errors."""
    result = await _options_menu(hass, entry_with_options, "recipe_add")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"name": name}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "recipe_add"
    assert result["errors"] == {"name": error}


async def test_delete_recipe_keeps_options_and_does_not_reload(
    hass: HomeAssistant, entry_with_options: MockConfigEntry, sample_recipes: Path
) -> None:
    """Deleting a recipe leaves entry.options unchanged and does not reload."""
    entry = entry_with_options
    options_before = dict(entry.options)
    with patch.object(
        hass.config_entries, "async_reload", wraps=hass.config_entries.async_reload
    ) as reload:
        result = await _options_menu(hass, entry, "recipe_delete_select")
        assert result["step_id"] == "recipe_delete_select"
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"recipe_key": "americano"}
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == options_before
    assert reload.call_count == 0
    storage = hass.data[DOMAIN][entry.entry_id]["storage"]
    assert "americano" not in storage.recipes
    state = hass.states.get("select.coffee_recipe_manager_select_recipe")
    assert "Americano" not in state.attributes["options"]


async def test_edit_recipe(
    hass: HomeAssistant, entry_with_options: MockConfigEntry
) -> None:
    """Editing prefills steps and saves under the same key."""
    entry = entry_with_options
    options_before = dict(entry.options)
    result = await _options_menu(hass, entry, "recipe_edit_select")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"recipe_key": "morning"}
    )
    assert result["step_id"] == "recipe_edit"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"name": "Morning v2", "description": "new"}
    )
    assert result["step_id"] == "recipe_step"
    schema = result["data_schema"].schema
    defaults = {str(k): k.default() for k in schema}
    assert defaults["drink"] == "Espresso"
    assert defaults["add_another"] is True

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"drink": "Americano", "timeout": 60, "add_another": True}
    )
    schema = result["data_schema"].schema
    defaults = {str(k): k.default() for k in schema}
    assert defaults["switch_count_0"] == 1
    assert defaults["drink"] == "none"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"drink": "none", "switch_count_0": 3, "timeout": 60}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == options_before
    storage = hass.data[DOMAIN][entry.entry_id]["storage"]
    recipe = storage.get_recipe("morning")
    assert recipe["name"] == "Morning v2"
    assert recipe["steps"][0]["drink"] == "Americano"
    assert recipe["steps"][1]["switch_counts"] == {MILK_SWITCH: 3}


async def test_save_recipe_with_broken_file_aborts(
    hass: HomeAssistant, entry_with_options: MockConfigEntry, sample_recipes: Path
) -> None:
    """A broken recipes file aborts recipe edits without touching the file."""
    entry = entry_with_options
    storage = hass.data[DOMAIN][entry.entry_id]["storage"]
    sample_recipes.write_text("recipes: [broken\n", encoding="utf-8")
    await storage.load()
    before = sample_recipes.read_bytes()

    result = await _add_recipe(hass, entry, "New one", [{"drink": "Espresso", "timeout": 60}])
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "recipes_file_error"

    result = await _options_menu(hass, entry, "recipe_delete_select")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"recipe_key": "americano"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "recipes_file_error"
    assert sample_recipes.read_bytes() == before
