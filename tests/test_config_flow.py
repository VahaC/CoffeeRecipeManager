"""Tests for the config flow and the options flow."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import yaml
from homeassistant import config_entries
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.coffee_recipe_manager.const import (
    CONF_AUXILIARY_SWITCHES,
    CONF_DRINK_OPTIONS,
    CONF_FAULT_ACTION,
    CONF_FAULT_SENSORS,
    CONF_MACHINE_DOUBLE_SWITCH,
    CONF_MACHINE_DRINK_SELECT,
    CONF_MACHINE_START_SWITCH,
    CONF_MAX_FAULT_RETRIES,
    CONF_MAX_FAULT_WAIT,
    CONF_NOTIFY_SERVICE,
    CONF_RECIPES_FILE,
    DEFAULT_FAULT_ACTION,
    DEFAULT_MAX_FAULT_RETRIES,
    DOMAIN,
    FAULT_ACTION_FAIL,
    FAULT_ACTION_SKIP,
    FAULT_ACTIONS,
    MAX_AUX_SWITCHES,
)
from custom_components.coffee_recipe_manager.formatting import switch_display_name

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

TRANSLATIONS = (
    Path(__file__).parent.parent / "custom_components" / "coffee_recipe_manager" / "translations"
)
EXTRA_SWITCH = "switch.coffee_machine_extra"
MANY_SWITCHES = [f"switch.aux_{i}" for i in range(MAX_AUX_SWITCHES + 1)]


def _field(result: dict, name: str) -> Any:
    """Return the schema key (voluptuous marker) of a form field."""
    return next(key for key in result["data_schema"].schema if str(key) == name)


def _selector_options(result: dict, name: str) -> list:
    sel = result["data_schema"].schema[_field(result, name)]
    return [o if isinstance(o, str) else o["value"] for o in sel.config["options"]]


def _defaults(result: dict) -> dict[str, Any]:
    return {
        str(key): key.default()
        for key in result["data_schema"].schema
        if callable(getattr(key, "default", None))
    }


# ----------------------------------------------------------------------
# Setup flow
# ----------------------------------------------------------------------


async def _start_user_flow(hass: HomeAssistant) -> dict:
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )


async def _to_notify_step(hass: HomeAssistant, faults: dict | None = None) -> dict:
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
    payload = {CONF_FAULT_SENSORS: [FAULT_WATER], CONF_MAX_FAULT_WAIT: 15.0}
    payload.update(faults or {})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], payload)
    assert result["step_id"] == "notify"
    return result


async def _finish_setup(hass: HomeAssistant, flow_id: str, payload: dict) -> dict:
    with (
        patch(
            "custom_components.coffee_recipe_manager.async_setup_entry", return_value=True
        ),
        patch(
            "custom_components.coffee_recipe_manager.async_unload_entry", return_value=True
        ),
    ):
        result = await hass.config_entries.flow.async_configure(flow_id, payload)
        await hass.async_block_till_done()
        if result["type"] is FlowResultType.CREATE_ENTRY:
            assert await hass.config_entries.async_unload(result["result"].entry_id)
    return result


async def test_user_flow_creates_entry(hass: HomeAssistant, machine: FakeMachine) -> None:
    """The four-step setup flow creates an entry with normalised data."""
    result = await _to_notify_step(
        hass, {CONF_FAULT_ACTION: FAULT_ACTION_SKIP, CONF_MAX_FAULT_RETRIES: 5.0}
    )
    result = await _finish_setup(
        hass,
        result["flow_id"],
        {CONF_NOTIFY_SERVICE: "  ", CONF_RECIPES_FILE: " my_recipes.yml "},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        CONF_MACHINE_DRINK_SELECT: DRINK_SELECT,
        CONF_MACHINE_START_SWITCH: START_SWITCH,
        CONF_AUXILIARY_SWITCHES: [MILK_SWITCH],
        CONF_DRINK_OPTIONS: ["Espresso", "Americano"],
        CONF_FAULT_SENSORS: [FAULT_WATER],
        CONF_MAX_FAULT_WAIT: 15,
        CONF_FAULT_ACTION: FAULT_ACTION_SKIP,
        CONF_MAX_FAULT_RETRIES: 5,
        CONF_NOTIFY_SERVICE: "none",
        CONF_RECIPES_FILE: "my_recipes.yml",
    }
    assert isinstance(result["data"][CONF_MAX_FAULT_WAIT], int)
    assert isinstance(result["data"][CONF_MAX_FAULT_RETRIES], int)


async def test_user_flow_fault_policy_defaults(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """The faults step offers the fault policy fields with their defaults."""
    result = await _start_user_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_MACHINE_DRINK_SELECT: DRINK_SELECT, CONF_MACHINE_START_SWITCH: START_SWITCH},
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DRINK_OPTIONS: ["Espresso"]}
    )
    assert result["step_id"] == "faults"
    defaults = _defaults(result)
    assert defaults[CONF_FAULT_ACTION] == DEFAULT_FAULT_ACTION
    assert defaults[CONF_MAX_FAULT_RETRIES] == DEFAULT_MAX_FAULT_RETRIES
    assert _selector_options(result, CONF_FAULT_ACTION) == FAULT_ACTIONS
    sel = result["data_schema"].schema[_field(result, CONF_FAULT_ACTION)]
    assert sel.config["translation_key"] == "fault_action"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_MAX_FAULT_WAIT: 10}
    )
    result = await _finish_setup(
        hass, result["flow_id"], {CONF_RECIPES_FILE: "coffee_recipes.yaml"}
    )
    assert result["data"][CONF_FAULT_ACTION] == DEFAULT_FAULT_ACTION
    assert result["data"][CONF_MAX_FAULT_RETRIES] == DEFAULT_MAX_FAULT_RETRIES


async def test_user_flow_notify_dropdown(hass: HomeAssistant, machine: FakeMachine) -> None:
    """The notify field lists registered notify services and accepts others."""

    async def _handler(call: ServiceCall) -> None:
        return None

    hass.services.async_register("notify", "mobile_app_phone", _handler)
    hass.services.async_register("notify", "family", _handler)
    result = await _to_notify_step(hass)
    assert _selector_options(result, CONF_NOTIFY_SERVICE) == [
        "none",
        "notify.family",
        "notify.mobile_app_phone",
    ]
    sel = result["data_schema"].schema[_field(result, CONF_NOTIFY_SERVICE)]
    assert sel.config["custom_value"] is True

    # A service that is not registered (yet) is accepted.
    result = await _finish_setup(
        hass,
        result["flow_id"],
        {CONF_NOTIFY_SERVICE: " notify.later_phone ", CONF_RECIPES_FILE: "coffee.yaml"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_NOTIFY_SERVICE] == "notify.later_phone"


@pytest.mark.parametrize("value", ["phone", "notify phone", "notify.", ".phone", "a.b.c"])
async def test_user_flow_rejects_bad_notify_service(
    hass: HomeAssistant, machine: FakeMachine, value: str
) -> None:
    """A notify value that is neither none nor <domain>.<service> is refused."""
    result = await _to_notify_step(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_NOTIFY_SERVICE: value, CONF_RECIPES_FILE: "coffee.yaml"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_NOTIFY_SERVICE: "invalid_notify_service"}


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
    result = await _to_notify_step(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_NOTIFY_SERVICE: "none", CONF_RECIPES_FILE: name}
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


async def test_user_flow_too_many_switches(hass: HomeAssistant, machine: FakeMachine) -> None:
    """More auxiliary switches than the step form can label are refused."""
    result = await _start_user_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_MACHINE_DRINK_SELECT: DRINK_SELECT,
            CONF_MACHINE_START_SWITCH: START_SWITCH,
            CONF_AUXILIARY_SWITCHES: MANY_SWITCHES,
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_AUXILIARY_SWITCHES: "too_many_switches"}
    assert result["description_placeholders"]["max_switches"] == str(MAX_AUX_SWITCHES)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_MACHINE_DRINK_SELECT: DRINK_SELECT,
            CONF_MACHINE_START_SWITCH: START_SWITCH,
            CONF_AUXILIARY_SWITCHES: MANY_SWITCHES[:MAX_AUX_SWITCHES],
        },
    )
    assert result["step_id"] == "drinks"


async def test_single_instance(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    """A second setup flow is aborted."""
    result = await _start_user_flow(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"


def test_translations_cover_max_aux_switches() -> None:
    """Both translation files label every switch count field the step form can show."""
    for name in ("en.json", "uk.json"):
        step = json.loads((TRANSLATIONS / name).read_text(encoding="utf-8"))["options"][
            "step"
        ]["recipe_step"]
        for i in range(MAX_AUX_SWITCHES):
            assert f"{{sw_name_{i}}}" in step["data"][f"switch_count_{i}"], (name, i)
            assert f"{{sw_name_{i}}}" in step["data_description"][f"switch_count_{i}"]
        assert f"switch_count_{MAX_AUX_SWITCHES}" not in step["data"]


def test_translations_have_selector_options() -> None:
    """The select fields with a translation_key have labels for every option."""
    for name in ("en.json", "uk.json"):
        data = json.loads((TRANSLATIONS / name).read_text(encoding="utf-8"))
        assert set(data["selector"]["fault_action"]["options"]) == set(FAULT_ACTIONS)
        assert set(data["selector"]["recipe_steps_action"]["options"]) == {
            "save", "add", "edit", "delete", "move_up", "move_down",
        }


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
                CONF_FAULT_ACTION: FAULT_ACTION_FAIL,
                CONF_MAX_FAULT_RETRIES: 0.0,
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
        CONF_FAULT_ACTION: FAULT_ACTION_FAIL,
        CONF_MAX_FAULT_RETRIES: 0,
        CONF_NOTIFY_SERVICE: "notify.phone",
        CONF_AUXILIARY_SWITCHES: [WATER_SWITCH],
    }
    assert isinstance(entry.options[CONF_MAX_FAULT_WAIT], int)
    assert isinstance(entry.options[CONF_MAX_FAULT_RETRIES], int)
    assert reload.call_count == 1  # settings changed: entry reloads

    executor = hass.data[DOMAIN][entry.entry_id]["executor"]
    assert executor.config["machine_double_switch"] is None
    assert executor.config["max_fault_wait"] == 5
    assert executor.config["fault_action"] == FAULT_ACTION_FAIL
    assert executor.config["max_fault_retries"] == 0


async def test_old_entry_gets_fault_policy_defaults(
    hass: HomeAssistant, machine: FakeMachine, sample_recipes: Path
) -> None:
    """An entry created before the fault policy fields sets up with the defaults."""
    data = {
        k: v
        for k, v in ENTRY_DATA.items()
        if k not in (CONF_FAULT_ACTION, CONF_MAX_FAULT_RETRIES)
    }
    entry = MockConfigEntry(domain=DOMAIN, data=data, title="Coffee Recipe Manager")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    executor = hass.data[DOMAIN][entry.entry_id]["executor"]
    assert executor.config["fault_action"] == DEFAULT_FAULT_ACTION
    assert executor.config["max_fault_retries"] == DEFAULT_MAX_FAULT_RETRIES

    # The machine settings form is prefilled with the defaults too.
    result = await _options_menu(hass, entry, "machine_settings")
    suggested = {
        str(key): key.description.get("suggested_value")
        for key in result["data_schema"].schema
        if key.description
    }
    assert suggested[CONF_FAULT_ACTION] == DEFAULT_FAULT_ACTION
    assert suggested[CONF_MAX_FAULT_RETRIES] == DEFAULT_MAX_FAULT_RETRIES


async def test_entry_fault_policy_reaches_executor(
    hass: HomeAssistant, machine: FakeMachine, sample_recipes: Path
) -> None:
    """Configured fault policy values are passed to the executor."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={**ENTRY_DATA, CONF_FAULT_ACTION: FAULT_ACTION_SKIP, CONF_MAX_FAULT_RETRIES: 7},
        title="Coffee Recipe Manager",
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    executor = hass.data[DOMAIN][entry.entry_id]["executor"]
    assert executor.config["fault_action"] == FAULT_ACTION_SKIP
    assert executor.config["max_fault_retries"] == 7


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


async def test_machine_settings_too_many_switches_and_bad_notify(
    hass: HomeAssistant, entry_with_options: MockConfigEntry
) -> None:
    """Machine settings refuse too many switches and a malformed notify service."""
    entry = entry_with_options
    options_before = dict(entry.options)
    result = await _options_menu(hass, entry, "machine_settings")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_MACHINE_DRINK_SELECT: DRINK_SELECT,
            CONF_MACHINE_START_SWITCH: START_SWITCH,
            CONF_MAX_FAULT_WAIT: 5,
            CONF_NOTIFY_SERVICE: "my phone",
            CONF_AUXILIARY_SWITCHES: MANY_SWITCHES,
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {
        CONF_AUXILIARY_SWITCHES: "too_many_switches",
        CONF_NOTIFY_SERVICE: "invalid_notify_service",
    }
    assert entry.options == options_before


async def test_machine_settings_notify_dropdown(
    hass: HomeAssistant, entry_with_options: MockConfigEntry
) -> None:
    """Machine settings list the registered notify services."""

    async def _handler(call: ServiceCall) -> None:
        return None

    hass.services.async_register("notify", "mobile_app_phone", _handler)
    result = await _options_menu(hass, entry_with_options, "machine_settings")
    assert _selector_options(result, CONF_NOTIFY_SERVICE) == [
        "none",
        "notify.mobile_app_phone",
    ]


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
    assert suggested[CONF_NOTIFY_SERVICE] == "none"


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


# ----------------------------------------------------------------------
# Recipes: helpers
# ----------------------------------------------------------------------


async def _add_recipe(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    name: str,
    steps: list[dict],
    save: bool = True,
) -> dict:
    """Add a recipe step by step ("add another"), then save it from the overview."""
    result = await _options_menu(hass, entry, "recipe_add")
    assert result["step_id"] == "recipe_add"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"name": name, "description": "desc"}
    )
    for index, step in enumerate(steps):
        assert result["type"] is FlowResultType.FORM, result
        assert result["step_id"] == "recipe_step"
        assert "add_another" in _defaults(result)
        payload = dict(step)
        payload["add_another"] = index < len(steps) - 1
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], payload
        )
    assert result["type"] is FlowResultType.FORM, result
    assert result["step_id"] == "recipe_steps"
    if save:
        result = await _steps_action(hass, result, "save")
    return result


async def _steps_action(
    hass: HomeAssistant, result: dict, action: str, step: int | None = None
) -> dict:
    """Submit the recipe_steps overview form."""
    assert result["step_id"] == "recipe_steps", result
    payload: dict[str, Any] = {"action": action}
    if step is not None:
        payload["step"] = str(step)
    return await hass.config_entries.options.async_configure(result["flow_id"], payload)


async def _edit_recipe(hass: HomeAssistant, entry: MockConfigEntry, key: str) -> dict:
    """Open a recipe for editing and return the steps overview."""
    result = await _options_menu(hass, entry, "recipe_edit_select")
    assert result["step_id"] == "recipe_edit_select"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"recipe_key": key}
    )
    assert result["step_id"] == "recipe_edit"
    defaults = {
        str(k): k.description.get("suggested_value")
        for k in result["data_schema"].schema
        if k.description
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"name": defaults["name"], "description": defaults.get("description") or ""},
    )
    assert result["step_id"] == "recipe_steps"
    return result


def _write_recipes(path: Path, recipes: dict) -> None:
    path.write_text(
        yaml.safe_dump({"recipes": recipes}, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


# ----------------------------------------------------------------------
# Recipes: add
# ----------------------------------------------------------------------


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


async def test_add_recipe_overview_lists_steps_before_saving(
    hass: HomeAssistant, entry_with_options: MockConfigEntry, sample_recipes: Path
) -> None:
    """Unticking "add another" shows the overview; nothing is written until save."""
    entry = entry_with_options
    before = sample_recipes.read_bytes()
    result = await _add_recipe(
        hass,
        entry,
        "Evening",
        [{"drink": "Espresso", "timeout": 60}, {"drink": "Americano", "timeout": 90}],
        save=False,
    )
    placeholders = result["description_placeholders"]
    assert placeholders["recipe_name"] == "Evening"
    assert placeholders["steps"].splitlines() == [
        "1. ☕ Espresso — 60s",
        "2. ☕ Americano — 90s",
    ]
    assert _selector_options(result, "action") == [
        "save", "add", "edit", "delete", "move_up", "move_down",
    ]
    action = result["data_schema"].schema[_field(result, "action")]
    assert action.config["translation_key"] == "recipe_steps_action"
    assert _selector_options(result, "step") == ["0", "1"]
    assert sample_recipes.read_bytes() == before

    result = await _steps_action(hass, result, "save")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    storage = hass.data[DOMAIN][entry.entry_id]["storage"]
    assert [s["drink"] for s in storage.get_recipe("evening")["steps"]] == [
        "Espresso", "Americano",
    ]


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


async def test_add_recipe_key_of_invalid_recipe_refused(
    hass: HomeAssistant, entry_with_options: MockConfigEntry, sample_recipes: Path
) -> None:
    """A key used by an invalid recipe kept in the file cannot be reused."""
    entry = entry_with_options
    _write_recipes(
        sample_recipes,
        {
            "morning": {"name": "Morning", "steps": [{"drink": "Espresso"}]},
            "broken": {"name": "Broken", "steps": []},
        },
    )
    result = await _options_menu(hass, entry, "recipe_add")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"name": "Broken"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"name": "recipe_key_invalid_in_file"}
    assert result["description_placeholders"]["recipe_key"] == "broken"


def _suggested(result: dict) -> dict[str, Any]:
    """Return the suggested (prefilled) values of a form."""
    return {
        str(key): key.description.get("suggested_value")
        for key in result["data_schema"].schema
        if key.description
    }


@pytest.mark.parametrize(
    ("taken", "error"),
    [
        # A valid recipe with the same key was added to the file by hand.
        ({"name": "Later", "steps": [{"drink": "Americano"}]}, "recipe_exists"),
        # An invalid recipe with the same key was written by hand (kept in the file).
        ({"name": "Later", "steps": [{"bogus": 1}]}, "recipe_key_invalid_in_file"),
    ],
)
async def test_add_recipe_key_taken_before_save_asks_new_name(
    hass: HomeAssistant,
    entry_with_options: MockConfigEntry,
    sample_recipes: Path,
    taken: dict,
    error: str,
) -> None:
    """A key taken in the file meanwhile asks for a new name and keeps the steps."""
    entry = entry_with_options
    storage = hass.data[DOMAIN][entry.entry_id]["storage"]
    result = await _add_recipe(
        hass,
        entry,
        "Later",
        [{"drink": "Espresso", "timeout": 60}, {"drink": "Americano", "timeout": 90}],
        save=False,
    )
    _write_recipes(
        sample_recipes,
        {"morning": {"name": "Morning", "steps": [{"drink": "Espresso"}]}, "later": taken},
    )
    before = sample_recipes.read_bytes()

    result = await _steps_action(hass, result, "save")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "recipe_add"
    assert result["errors"] == {"name": error}
    assert result["description_placeholders"]["recipe_key"] == "later"
    assert _suggested(result) == {"name": "Later", "description": "desc"}
    assert sample_recipes.read_bytes() == before

    # A name that is taken too is refused on the same form; the steps stay.
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"name": "Morning", "description": "desc"}
    )
    assert result["step_id"] == "recipe_add"
    assert result["errors"] == {"name": "recipe_exists"}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"name": "Later Two", "description": "other"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "recipe_steps"
    assert result["errors"] == {}
    assert result["description_placeholders"]["recipe_key"] == "later_two"
    assert result["description_placeholders"]["steps"].splitlines() == [
        "1. ☕ Espresso — 60s",
        "2. ☕ Americano — 90s",
    ]

    result = await _steps_action(hass, result, "save")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    on_disk = yaml.safe_load(sample_recipes.read_text(encoding="utf-8"))["recipes"]
    # The recipe that took the key is kept (a valid one with its defaults filled in).
    assert on_disk["later"]["name"] == "Later"
    for field, value in taken["steps"][0].items():
        assert on_disk["later"]["steps"][0][field] == value
    assert on_disk["later_two"]["name"] == "Later Two"
    assert on_disk["later_two"]["description"] == "other"
    assert [s["drink"] for s in on_disk["later_two"]["steps"]] == ["Espresso", "Americano"]
    assert [s["drink"] for s in storage.get_recipe("later_two")["steps"]] == [
        "Espresso", "Americano",
    ]
    assert "morning" in on_disk


@pytest.mark.parametrize(
    ("taken", "error"),
    [
        ({"name": "Later", "steps": [{"drink": "Americano"}]}, "recipe_exists"),
        ({"name": "Later", "steps": [{"bogus": 1}]}, "recipe_key_invalid_in_file"),
    ],
)
async def test_add_recipe_key_taken_during_save_is_not_overwritten(
    hass: HomeAssistant,
    entry_with_options: MockConfigEntry,
    sample_recipes: Path,
    taken: dict,
    error: str,
) -> None:
    """A key taken between the flow's own check and the write is not overwritten."""
    entry = entry_with_options
    storage = hass.data[DOMAIN][entry.entry_id]["storage"]
    result = await _add_recipe(
        hass, entry, "Later", [{"drink": "Espresso", "timeout": 60}], save=False
    )
    refresh = storage.async_refresh_if_changed
    written: list[bytes] = []

    async def _refresh_then_hand_edit() -> bool:
        # The flow looks at the file, finds the key free, and only then the
        # file gets a recipe with that key.
        changed = await refresh()
        if not written:
            _write_recipes(
                sample_recipes,
                {
                    "morning": {"name": "Morning", "steps": [{"drink": "Espresso"}]},
                    "later": taken,
                },
            )
            written.append(sample_recipes.read_bytes())
        return changed

    with patch.object(storage, "async_refresh_if_changed", _refresh_then_hand_edit):
        result = await _steps_action(hass, result, "save")

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "recipe_add"
    assert result["errors"] == {"name": error}
    assert result["description_placeholders"]["recipe_key"] == "later"
    assert _suggested(result) == {"name": "Later", "description": "desc"}
    # Nothing was written: the recipe that took the key is still there as it was.
    assert sample_recipes.read_bytes() == written[0]
    if error == "recipe_exists":
        assert [s["drink"] for s in storage.get_recipe("later")["steps"]] == ["Americano"]
    else:
        assert "later" in storage.invalid_recipes

    # Another name saves the entered steps.
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"name": "Later Two", "description": "desc"}
    )
    assert result["step_id"] == "recipe_steps"
    result = await _steps_action(hass, result, "save")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert [s["drink"] for s in storage.get_recipe("later_two")["steps"]] == ["Espresso"]
    on_disk = yaml.safe_load(sample_recipes.read_text(encoding="utf-8"))["recipes"]
    if error == "recipe_exists":
        assert list(on_disk) == ["morning", "later", "later_two"]
        assert on_disk["later"]["steps"][0]["drink"] == "Americano"
    else:
        # The invalid recipe is kept unchanged (invalid ones are written last).
        assert list(on_disk) == ["morning", "later_two", "later"]
        assert on_disk["later"] == taken


async def test_add_recipe_opens_blank_first_step(
    hass: HomeAssistant, entry_with_options: MockConfigEntry, sample_recipes: Path
) -> None:
    """A normal add still opens a blank first step form."""
    result = await _options_menu(hass, entry_with_options, "recipe_add")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"name": "Fresh"}
    )
    assert result["step_id"] == "recipe_step"
    assert result["description_placeholders"]["step_num"] == "1"
    assert _defaults(result)["drink"] == "none"


# ----------------------------------------------------------------------
# Recipes: delete
# ----------------------------------------------------------------------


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


# ----------------------------------------------------------------------
# Recipes: edit
# ----------------------------------------------------------------------


async def test_edit_recipe(
    hass: HomeAssistant, entry_with_options: MockConfigEntry
) -> None:
    """Editing shows the steps, edits one and saves under the same key."""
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
    assert result["step_id"] == "recipe_steps"
    assert result["description_placeholders"]["steps"].splitlines() == [
        "1. ☕ Espresso — 60s",
        f"2. ⇄ {switch_display_name(MILK_SWITCH, hass)} ×1 — 60s",
    ]

    result = await _steps_action(hass, result, "edit", 1)
    assert result["step_id"] == "recipe_step"
    defaults = _defaults(result)
    assert "add_another" not in defaults  # an existing step is being edited
    assert defaults["switch_count_0"] == 1
    assert defaults["drink"] == "none"
    assert result["description_placeholders"]["step_num"] == "2"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"drink": "none", "switch_count_0": 3, "timeout": 60}
    )
    assert result["step_id"] == "recipe_steps"
    assert _defaults(result)["step"] == "1"

    with patch.object(
        hass.config_entries, "async_reload", wraps=hass.config_entries.async_reload
    ) as reload:
        result = await _steps_action(hass, result, "save")
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == options_before
    assert reload.call_count == 0
    storage = hass.data[DOMAIN][entry.entry_id]["storage"]
    recipe = storage.get_recipe("morning")
    assert recipe["name"] == "Morning v2"
    assert recipe["steps"][0] == {"drink": "Espresso", "double": False, "timeout": 60}
    assert recipe["steps"][1]["switch_counts"] == {MILK_SWITCH: 3}


async def test_edit_overview_actions(
    hass: HomeAssistant, entry_with_options: MockConfigEntry, sample_recipes: Path
) -> None:
    """Move, delete, edit and add steps; steps not opened are saved unchanged."""
    entry = entry_with_options
    _write_recipes(
        sample_recipes,
        {
            "trio": {
                "name": "Trio",
                "steps": [
                    {"drink": "Espresso", "timeout": 60},
                    {"switch": MILK_SWITCH, "timeout": 45},
                    {"drink": "Americano", "timeout": 90},
                ],
            }
        },
    )
    result = await _edit_recipe(hass, entry, "trio")
    storage = hass.data[DOMAIN][entry.entry_id]["storage"]
    legacy = dict(storage.get_recipe("trio")["steps"][1])
    assert legacy["switch"] == MILK_SWITCH

    milk = switch_display_name(MILK_SWITCH, hass)

    def lines(res: dict) -> list[str]:
        return res["description_placeholders"]["steps"].splitlines()

    result = await _steps_action(hass, result, "move_down", 0)
    assert lines(result) == [
        f"1. ⇄ {milk} — 45s",
        "2. ☕ Espresso — 60s",
        "3. ☕ Americano — 90s",
    ]
    assert _defaults(result)["step"] == "1"  # selection follows the moved step

    result = await _steps_action(hass, result, "move_up", 0)  # top: no-op
    assert lines(result)[0] == f"1. ⇄ {milk} — 45s"
    result = await _steps_action(hass, result, "move_down", 2)  # bottom: no-op
    assert lines(result)[2] == "3. ☕ Americano — 90s"

    result = await _steps_action(hass, result, "move_up", 2)
    assert lines(result) == [
        f"1. ⇄ {milk} — 45s",
        "2. ☕ Americano — 90s",
        "3. ☕ Espresso — 60s",
    ]

    result = await _steps_action(hass, result, "delete", 1)
    assert lines(result) == [
        f"1. ⇄ {milk} — 45s",
        "2. ☕ Espresso — 60s",
    ]

    result = await _steps_action(hass, result, "edit", 1)
    assert result["step_id"] == "recipe_step"
    assert _defaults(result)["drink"] == "Espresso"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"drink": "Americano", "double": True, "timeout": 120}
    )
    assert lines(result)[1] == "2. ☕ Americano (double) — 120s"

    result = await _steps_action(hass, result, "add")
    assert result["step_id"] == "recipe_step"
    defaults = _defaults(result)
    assert defaults["drink"] == "none"
    assert defaults["add_another"] is False
    assert result["description_placeholders"]["step_num"] == "3"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"drink": "none", "switch_count_1": 2, "timeout": 30}
    )
    assert result["step_id"] == "recipe_steps"
    assert len(lines(result)) == 3

    result = await _steps_action(hass, result, "save")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    steps = storage.get_recipe("trio")["steps"]
    assert steps == [
        legacy,
        {"drink": "Americano", "double": True, "timeout": 120},
        {"switch_counts": {WATER_SWITCH: 2}, "double": False, "timeout": 30},
    ]
    on_disk = yaml.safe_load(sample_recipes.read_text(encoding="utf-8"))["recipes"]["trio"]
    assert on_disk["steps"][0]["switch"] == MILK_SWITCH
    assert "switch_counts" not in on_disk["steps"][0]


async def test_edit_save_without_steps_is_form_error(
    hass: HomeAssistant, entry_with_options: MockConfigEntry, sample_recipes: Path
) -> None:
    """Deleting every step and saving shows a form error, not an abort."""
    entry = entry_with_options
    before = sample_recipes.read_bytes()
    result = await _edit_recipe(hass, entry, "americano")
    result = await _steps_action(hass, result, "delete", 0)
    assert result["description_placeholders"]["steps"] == "—"
    assert _selector_options(result, "action") == ["save", "add"]
    assert "step" not in _defaults(result)

    result = await _steps_action(hass, result, "save")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "recipe_steps"
    assert result["errors"] == {"base": "recipe_no_steps"}
    assert sample_recipes.read_bytes() == before

    result = await _steps_action(hass, result, "add")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"drink": "Espresso", "timeout": 60}
    )
    result = await _steps_action(hass, result, "save")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    storage = hass.data[DOMAIN][entry.entry_id]["storage"]
    assert storage.get_recipe("americano")["steps"] == [
        {"drink": "Espresso", "double": False, "timeout": 60}
    ]


async def test_edit_keeps_switch_outside_aux_list(
    hass: HomeAssistant, entry_with_options: MockConfigEntry, sample_recipes: Path
) -> None:
    """A switch a step uses that is not an auxiliary switch survives an edit."""
    entry = entry_with_options
    _write_recipes(
        sample_recipes,
        {
            "special": {
                "name": "Special",
                "steps": [
                    {"switch_counts": {EXTRA_SWITCH: 2, MILK_SWITCH: 1}, "timeout": 60},
                ],
            }
        },
    )
    storage = hass.data[DOMAIN][entry.entry_id]["storage"]

    result = await _edit_recipe(hass, entry, "special")
    result = await _steps_action(hass, result, "edit", 0)
    defaults = _defaults(result)
    # Configured switches first, then the step's own extra switch.
    assert defaults["switch_count_0"] == 1  # milk
    assert defaults["switch_count_1"] == 0  # water
    assert defaults["switch_count_2"] == 2  # extra
    assert result["description_placeholders"]["sw_name_2"] == "Coffee Machine Extra"
    # Every placeholder the translations mention has a value.
    for i in range(MAX_AUX_SWITCHES):
        assert f"sw_name_{i}" in result["description_placeholders"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**defaults, "timeout": 90}
    )
    result = await _steps_action(hass, result, "save")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    step = storage.get_recipe("special")["steps"][0]
    assert step["switch_counts"] == {EXTRA_SWITCH: 2, MILK_SWITCH: 1}
    assert list(step["switch_counts"]) == [EXTRA_SWITCH, MILK_SWITCH]  # order kept
    assert step["timeout"] == 90

    # Setting its count to 0 removes it.
    result = await _edit_recipe(hass, entry, "special")
    result = await _steps_action(hass, result, "edit", 0)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**_defaults(result), "switch_count_2": 0}
    )
    result = await _steps_action(hass, result, "save")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert storage.get_recipe("special")["steps"][0]["switch_counts"] == {MILK_SWITCH: 1}


async def test_edit_legacy_switches_prefilled(
    hass: HomeAssistant, entry_with_options: MockConfigEntry, sample_recipes: Path
) -> None:
    """Legacy switch / switches entries count as 1 and are kept when the step is saved."""
    entry = entry_with_options
    _write_recipes(
        sample_recipes,
        {"legacy": {"name": "Legacy", "steps": [{"switches": [EXTRA_SWITCH, MILK_SWITCH]}]}},
    )
    result = await _edit_recipe(hass, entry, "legacy")
    result = await _steps_action(hass, result, "edit", 0)
    defaults = _defaults(result)
    assert defaults["switch_count_0"] == 1
    assert defaults["switch_count_2"] == 1
    result = await hass.config_entries.options.async_configure(result["flow_id"], defaults)
    result = await _steps_action(hass, result, "save")
    storage = hass.data[DOMAIN][entry.entry_id]["storage"]
    step = storage.get_recipe("legacy")["steps"][0]
    assert step["switch_counts"] == {EXTRA_SWITCH: 1, MILK_SWITCH: 1}
    assert "switches" not in step


async def test_edit_switch_fields_capped(
    hass: HomeAssistant, machine: FakeMachine, sample_recipes: Path
) -> None:
    """Switches past the field limit are not shown and keep their counts."""
    aux = [f"switch.aux_{i}" for i in range(MAX_AUX_SWITCHES)]
    _write_recipes(
        sample_recipes,
        {"big": {"name": "Big", "steps": [{"switch_counts": {MILK_SWITCH: 3}}]}},
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=dict(ENTRY_DATA),
        options={CONF_AUXILIARY_SWITCHES: aux},
        title="Coffee Recipe Manager",
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await _edit_recipe(hass, entry, "big")
    result = await _steps_action(hass, result, "edit", 0)
    defaults = _defaults(result)
    assert f"switch_count_{MAX_AUX_SWITCHES - 1}" in defaults
    assert f"switch_count_{MAX_AUX_SWITCHES}" not in defaults
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**defaults, "drink": "Espresso", "switch_count_0": 1}
    )
    result = await _steps_action(hass, result, "save")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    storage = hass.data[DOMAIN][entry.entry_id]["storage"]
    step = storage.get_recipe("big")["steps"][0]
    assert step["drink"] == "Espresso"
    assert step["switch_counts"] == {MILK_SWITCH: 3, "switch.aux_0": 1}


async def test_edit_invalid_drink_is_form_error(
    hass: HomeAssistant, entry_with_options: MockConfigEntry, sample_recipes: Path
) -> None:
    """A drink outside the configured list is reported on the overview, steps kept."""
    entry = entry_with_options
    result = await _edit_recipe(hass, entry, "morning")
    # The configured drink list shrinks while the overview is open.
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_DRINK_OPTIONS: ["Americano"]}
    )
    # The update reloads the entry; let it finish so the flow does not race it.
    await hass.async_block_till_done()
    result = await _steps_action(hass, result, "save")
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_drink_in_recipe"}
    assert len(result["description_placeholders"]["steps"].splitlines()) == 2


async def test_hand_edit_visible_in_edit_list(
    hass: HomeAssistant, entry_with_options: MockConfigEntry, sample_recipes: Path
) -> None:
    """A recipe added to the file by hand is offered without reloading recipes."""
    entry = entry_with_options
    _write_recipes(
        sample_recipes,
        {
            "morning": {"name": "Morning", "steps": [{"drink": "Espresso"}]},
            "evening": {"name": "Evening", "steps": [{"drink": "Americano"}]},
        },
    )
    result = await _options_menu(hass, entry, "recipe_edit_select")
    assert result["step_id"] == "recipe_edit_select"
    assert _selector_options(result, "recipe_key") == ["morning", "evening"]


async def test_broken_file_aborts_at_recipe_menu(
    hass: HomeAssistant, entry_with_options: MockConfigEntry, sample_recipes: Path
) -> None:
    """A broken recipes file aborts as soon as recipe management is opened."""
    entry = entry_with_options
    sample_recipes.write_text("recipes: [broken\n", encoding="utf-8")
    before = sample_recipes.read_bytes()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "recipes_menu"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "recipes_file_error"
    assert sample_recipes.read_bytes() == before


async def test_save_recipe_with_broken_file_aborts(
    hass: HomeAssistant, entry_with_options: MockConfigEntry, sample_recipes: Path
) -> None:
    """A file broken while a recipe is being built aborts the save untouched."""
    entry = entry_with_options
    result = await _add_recipe(
        hass, entry, "New one", [{"drink": "Espresso", "timeout": 60}], save=False
    )
    sample_recipes.write_text("recipes: [broken\n", encoding="utf-8")
    before = sample_recipes.read_bytes()
    result = await _steps_action(hass, result, "save")
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "recipes_file_error"
    assert sample_recipes.read_bytes() == before
