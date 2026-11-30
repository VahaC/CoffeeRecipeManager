"""Tests for the integration services."""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.coffee_recipe_manager.const import (
    BREW_STATS_STORE_KEY,
    DOMAIN,
    EXECUTOR_COMPLETED,
)

from .conftest import MILK_SWITCH, START_SWITCH, WATER_SWITCH, FakeMachine, wait_until


def _storage(hass: HomeAssistant, entry: MockConfigEntry):
    return hass.data[DOMAIN][entry.entry_id]["storage"]


def _notifications(hass: HomeAssistant) -> dict:
    return persistent_notification._async_get_or_create_notifications(hass)


async def test_services_registered(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """All services are registered."""
    for service in (
        "brew_recipe",
        "abort_recipe",
        "reload_recipes",
        "add_recipe",
        "delete_recipe",
        "list_recipes",
        "get_recipe",
    ):
        assert hass.services.has_service(DOMAIN, service)


async def test_add_recipe_formats(
    hass: HomeAssistant, setup_integration: MockConfigEntry, sample_recipes: Path
) -> None:
    """add_recipe accepts switch_counts, legacy switch / switches and an explicit key."""
    await hass.services.async_call(
        DOMAIN,
        "add_recipe",
        {
            "name": "Milky",
            "description": "milk things",
            "steps": [
                {"drink": "espresso", "double": True},
                {"switch_counts": {MILK_SWITCH: 2}, "timeout": 60},
                {"switch": WATER_SWITCH},
                {"switches": [MILK_SWITCH, WATER_SWITCH], "drink": "none"},
            ],
        },
        blocking=True,
    )
    await hass.services.async_call(
        DOMAIN,
        "add_recipe",
        {"name": "☕", "key": "cup_icon", "steps": [{"drink": "Americano"}]},
        blocking=True,
    )
    storage = _storage(hass, setup_integration)
    milky = storage.get_recipe("milky")
    assert milky["description"] == "milk things"
    assert milky["steps"][0]["drink"] == "espresso"
    assert milky["steps"][1]["switch_counts"] == {MILK_SWITCH: 2}
    assert milky["steps"][2]["switch"] == WATER_SWITCH
    assert "drink" not in milky["steps"][3]
    assert storage.get_recipe("cup_icon")["name"] == "☕"
    on_disk = yaml.safe_load(sample_recipes.read_text(encoding="utf-8"))["recipes"]
    assert {"milky", "cup_icon"} <= set(on_disk)

    # Same key again updates the recipe.
    await hass.services.async_call(
        DOMAIN,
        "add_recipe",
        {"name": "Milky", "steps": [{"drink": "Cappuccino"}]},
        blocking=True,
    )
    assert storage.get_recipe("milky")["steps"] == [
        {"drink": "Cappuccino", "double": False, "timeout": 300}
    ]


@pytest.mark.parametrize(
    "data",
    [
        {"name": "☕", "steps": [{"drink": "Espresso"}]},
        {"name": "Bad drink", "steps": [{"drink": "Mocha"}]},
    ],
)
async def test_add_recipe_rejected(
    hass: HomeAssistant, setup_integration: MockConfigEntry, data: dict
) -> None:
    """A name with no key or an unknown drink is a validation error."""
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "add_recipe", data, blocking=True)


@pytest.mark.parametrize(
    "data",
    [
        {"name": "Empty", "steps": []},
        {"name": "Timeout", "steps": [{"drink": "Espresso", "timeout": 1}]},
        {"name": "Key", "key": "Not A Slug", "steps": [{"drink": "Espresso"}]},
    ],
)
async def test_add_recipe_schema_errors(
    hass: HomeAssistant, setup_integration: MockConfigEntry, data: dict
) -> None:
    """Schema errors are rejected before anything is saved."""
    with pytest.raises(Exception) as err:  # noqa: B017
        await hass.services.async_call(DOMAIN, "add_recipe", data, blocking=True)
    assert err.type.__name__ in ("MultipleInvalid", "Invalid", "ServiceValidationError")


@pytest.mark.parametrize("service", ["brew_recipe", "delete_recipe", "get_recipe"])
async def test_unknown_recipe_key(
    hass: HomeAssistant, setup_integration: MockConfigEntry, service: str
) -> None:
    """Unknown keys raise ServiceValidationError listing the available keys."""
    kwargs = {"return_response": True} if service == "get_recipe" else {}
    with pytest.raises(ServiceValidationError, match="morning"):
        await hass.services.async_call(
            DOMAIN, service, {"recipe_name": "nope"}, blocking=True, **kwargs
        )


async def test_brew_and_abort_services(
    hass: HomeAssistant, setup_integration: MockConfigEntry, machine: FakeMachine
) -> None:
    """brew_recipe runs the recipe; the status sensor follows."""
    executor = hass.data[DOMAIN][setup_integration.entry_id]["executor"]
    await hass.services.async_call(
        DOMAIN, "brew_recipe", {"recipe_name": "morning"}, blocking=True
    )
    await wait_until(lambda: executor.status == EXECUTOR_COMPLETED)
    await hass.async_block_till_done()
    assert machine.turn_on_calls(START_SWITCH) == 1
    assert machine.turn_on_calls(MILK_SWITCH) == 1
    assert machine.calls[0][:2] == ("select_option", "select.coffee_machine_drink_set")
    state =hass.states.get("sensor.coffee_recipe_manager_recipe_status")
    assert state.state == EXECUTOR_COMPLETED
    assert state.attributes["brew_count"] == {"Morning": 1}
    assert state.attributes["last_recipe"] == "Morning"

    machine.auto = False
    await hass.services.async_call(
        DOMAIN, "brew_recipe", {"recipe_name": "americano"}, blocking=True
    )
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 2)
    assert hass.states.get("sensor.coffee_recipe_manager_recipe_status").state == "running"
    await hass.services.async_call(DOMAIN, "abort_recipe", {}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.coffee_recipe_manager_recipe_status").state == "idle"


async def test_brew_service_refuses_running_recipe(
    hass: HomeAssistant, setup_integration: MockConfigEntry, machine: FakeMachine
) -> None:
    """brew_recipe for the recipe that is running fails; the run goes on."""
    executor = hass.data[DOMAIN][setup_integration.entry_id]["executor"]
    machine.auto = False
    await hass.services.async_call(
        DOMAIN, "brew_recipe", {"recipe_name": "americano"}, blocking=True
    )
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)
    task = executor._task

    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            DOMAIN, "brew_recipe", {"recipe_name": "americano"}, blocking=True
        )
    assert err.value.translation_key == "recipe_already_running"
    assert str(err.value) == (
        'Recipe "Americano" is already running. Abort it first to start it again'
    )
    assert executor._task is task
    assert not task.done()
    assert machine.turn_on_calls(START_SWITCH) == 1

    await hass.services.async_call(DOMAIN, "abort_recipe", {}, blocking=True)
    await hass.async_block_till_done()


async def test_brew_count_survives_rename(
    hass: HomeAssistant, setup_integration: MockConfigEntry, machine: FakeMachine
) -> None:
    """Renaming a recipe keeps its brew count; the sensor shows the new name."""
    executor = hass.data[DOMAIN][setup_integration.entry_id]["executor"]
    await hass.services.async_call(
        DOMAIN, "brew_recipe", {"recipe_name": "americano"}, blocking=True
    )
    await wait_until(lambda: executor.status == EXECUTOR_COMPLETED)
    await hass.async_block_till_done()
    assert executor.brew_count == {"americano": 1}

    await hass.services.async_call(
        DOMAIN,
        "add_recipe",
        {"name": "Long Black", "key": "americano", "steps": [{"drink": "Americano"}]},
        blocking=True,
    )
    await hass.async_block_till_done()
    state = hass.states.get("sensor.coffee_recipe_manager_recipe_status")
    assert state.attributes["brew_count"] == {"Long Black": 1}

    await hass.services.async_call(
        DOMAIN, "delete_recipe", {"recipe_name": "americano"}, blocking=True
    )
    await hass.async_block_till_done()
    state = hass.states.get("sensor.coffee_recipe_manager_recipe_status")
    assert state.attributes["brew_count"] == {"americano": 1}


async def test_brew_count_migrated_on_setup(
    hass: HomeAssistant,
    machine: FakeMachine,
    sample_recipes: Path,
    config_entry: MockConfigEntry,
    hass_storage: dict,
) -> None:
    """Brew counts saved by recipe name are re-keyed when the integration starts."""
    hass_storage[BREW_STATS_STORE_KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": BREW_STATS_STORE_KEY,
        "data": {
            "last_recipe": "Morning",
            "last_completed_at": None,
            "brew_count": {"Morning": 5, "Deleted": 2},
        },
    }
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    executor = hass.data[DOMAIN][config_entry.entry_id]["executor"]
    assert executor.brew_count == {"morning": 5, "Deleted": 2}
    assert hass_storage[BREW_STATS_STORE_KEY]["data"]["brew_count_by"] == "key"
    state = hass.states.get("sensor.coffee_recipe_manager_recipe_status")
    assert state.attributes["brew_count"] == {"Morning": 5, "Deleted": 2}


async def test_delete_recipe_service(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """delete_recipe removes the recipe."""
    await hass.services.async_call(
        DOMAIN, "delete_recipe", {"recipe_name": "americano"}, blocking=True
    )
    assert _storage(hass, setup_integration).get_recipe("americano") is None


async def test_list_recipes_response(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """list_recipes returns response data when asked."""
    response = await hass.services.async_call(
        DOMAIN, "list_recipes", {}, blocking=True, return_response=True
    )
    assert [r["key"] for r in response["recipes"]] == ["morning", "americano"]
    morning = response["recipes"][0]
    assert morning["name"] == "Morning"
    assert morning["description"] == "Espresso then milk"
    assert len(morning["steps"]) == 2
    assert response["invalid_recipes"] == {}
    assert response["load_error"] is None
    assert f"{DOMAIN}_list" not in _notifications(hass)


async def test_list_recipes_notification(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """list_recipes without a response creates a notification."""
    response = await hass.services.async_call(DOMAIN, "list_recipes", {}, blocking=True)
    assert response is None
    notification = _notifications(hass)[f"{DOMAIN}_list"]
    assert "Morning" in notification["message"]
    assert "`americano`" in notification["message"]


async def test_get_recipe_response_and_notification(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """get_recipe returns one recipe or shows it in a notification."""
    response = await hass.services.async_call(
        DOMAIN, "get_recipe", {"recipe_name": "morning"}, blocking=True, return_response=True
    )
    assert response["key"] == "morning"
    assert response["steps"][0]["drink"] == "Espresso"

    await hass.services.async_call(
        DOMAIN, "get_recipe", {"recipe_name": "morning"}, blocking=True
    )
    notification = _notifications(hass)[f"{DOMAIN}_detail_morning"]
    assert "Espresso" in notification["message"]


async def test_reload_recipes(
    hass: HomeAssistant, setup_integration: MockConfigEntry, sample_recipes: Path
) -> None:
    """reload_recipes picks up edits and raises on a broken file."""
    sample_recipes.write_text(
        "recipes:\n  solo:\n    name: Solo\n    steps:\n      - drink: Espresso\n",
        encoding="utf-8",
    )
    await hass.services.async_call(DOMAIN, "reload_recipes", {}, blocking=True)
    await hass.async_block_till_done()
    assert list(_storage(hass, setup_integration).recipes) == ["solo"]
    state = hass.states.get("select.coffee_recipe_manager_select_recipe")
    assert state.attributes["options"] == ["Solo"]

    sample_recipes.write_text("recipes: [broken\n", encoding="utf-8")
    with pytest.raises(HomeAssistantError, match="could not be loaded"):
        await hass.services.async_call(DOMAIN, "reload_recipes", {}, blocking=True)
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, "recipes_file_unreadable")

    # A broken file blocks add_recipe without touching the file.
    before = sample_recipes.read_bytes()
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN, "add_recipe", {"name": "X", "steps": [{"drink": "Espresso"}]},
            blocking=True,
        )
    assert sample_recipes.read_bytes() == before

    sample_recipes.write_text(
        "recipes:\n  solo:\n    name: Solo\n    steps:\n      - drink: Espresso\n",
        encoding="utf-8",
    )
    await hass.services.async_call(DOMAIN, "reload_recipes", {}, blocking=True)
    assert issues.async_get_issue(DOMAIN, "recipes_file_unreadable") is None
