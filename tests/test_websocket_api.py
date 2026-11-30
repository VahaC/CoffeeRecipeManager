"""Tests for the websocket API of the Coffee Recipe card."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import yaml
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.coffee_recipe_manager import websocket_api as ws_module
from custom_components.coffee_recipe_manager.const import (
    BREW_STATS_STORE_KEY,
    CONF_AUXILIARY_SWITCHES,
    CONF_DRINK_OPTIONS,
    CONF_MACHINE_DOUBLE_SWITCH,
    DEFAULT_AUXILIARY_SWITCHES,
    DOMAIN,
    DRINK_OPTIONS,
    EXECUTOR_COMPLETED,
)
from custom_components.coffee_recipe_manager.websocket_api import (
    SIGNAL_CARD_DATA_CHANGED,
    async_card_data,
)

from .conftest import (
    DOUBLE_SWITCH,
    DRINK_SELECT,
    ENTRY_DATA,
    FAULT_TRAY,
    FAULT_WATER,
    MACHINE_DRINKS,
    MILK_SWITCH,
    START_SWITCH,
    WATER_SWITCH,
    FakeMachine,
    wait_until,
)

SUBSCRIBE = f"{DOMAIN}/subscribe_card_data"
SAVE = f"{DOMAIN}/save_recipe"

STATUS_ID = "sensor.coffee_recipe_manager_recipe_status"
SELECT_ID = "select.coffee_recipe_manager_select_recipe"
LAST_BREW_ID = "sensor.coffee_recipe_manager_last_brew"
TOTAL_BREWS_ID = "sensor.coffee_recipe_manager_total_brews"

VERSION = json.loads(
    (Path(ws_module.__file__).parent / "manifest.json").read_text(encoding="utf-8")
)["version"]

MORNING = {
    "key": "morning",
    "name": "Morning",
    "label": "Morning",
    "description": "Espresso then milk",
    "steps": [
        {"drink": "Espresso", "double": False, "timeout": 60},
        {"switch_counts": {MILK_SWITCH: 1}, "double": False, "timeout": 60},
    ],
    "brew_count": 0,
}
AMERICANO = {
    "key": "americano",
    "name": "Americano",
    "label": "Americano",
    "description": "",
    "steps": [{"drink": "Americano", "double": False, "timeout": 300}],
    "brew_count": 0,
}
SOLO_YAML = "recipes:\n  solo:\n    name: Solo\n    steps:\n      - drink: Espresso\n"


def _storage(hass: HomeAssistant, entry: MockConfigEntry) -> Any:
    return hass.data[DOMAIN][entry.entry_id]["storage"]


async def _subscribe_with_id(client: Any) -> tuple[int, dict[str, Any]]:
    """Subscribe to the card data; return the subscription id and the first payload."""
    await client.send_json_auto_id({"type": SUBSCRIBE})
    result = await client.receive_json()
    assert result["success"], result
    msg = await client.receive_json()
    assert msg["type"] == "event", msg
    assert msg["id"] == result["id"]
    return result["id"], msg["event"]


async def _subscribe(client: Any) -> dict[str, Any]:
    """Subscribe to the card data and return the first payload."""
    return (await _subscribe_with_id(client))[1]


async def _next_payload(client: Any) -> dict[str, Any]:
    """Return the payload of the next message, which must be a card data event."""
    msg = await client.receive_json()
    assert msg["type"] == "event", msg
    return msg["event"]


async def _assert_nothing_pushed(hass: HomeAssistant, client: Any) -> None:
    """The next message is the answer to a ping: no event was queued before it."""
    await hass.async_block_till_done()
    await client.send_json_auto_id({"type": "ping"})
    msg = await client.receive_json()
    assert msg["type"] == "pong", msg


async def _save(client: Any, **data: Any) -> dict[str, Any]:
    """Send save_recipe and return the whole answer."""
    await client.send_json_auto_id({"type": SAVE, **data})
    return await client.receive_json()


# ----------------------------------------------------------------------
# subscribe_card_data
# ----------------------------------------------------------------------


async def test_subscribe_sends_full_payload(
    hass: HomeAssistant,
    machine: FakeMachine,
    sample_recipes: Path,
    config_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    hass_ws_client,
) -> None:
    """The first event holds every field of the card data."""
    hass_storage[BREW_STATS_STORE_KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": BREW_STATS_STORE_KEY,
        "data": {
            "last_recipe": "Morning",
            "last_completed_at": None,
            "brew_count": {"morning": 3, "deleted_recipe": 2},
            "brew_count_by": "key",
        },
    }
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    client = await hass_ws_client(hass)
    payload = await _subscribe(client)
    assert payload == {
        "loaded": True,
        "version": VERSION,
        "entities": {
            "status": STATUS_ID,
            "select": SELECT_ID,
            "last_brew": LAST_BREW_ID,
            "total_brews": TOTAL_BREWS_ID,
        },
        "machine": {
            "drink_select": DRINK_SELECT,
            "start_switch": START_SWITCH,
            "double_switch": DOUBLE_SWITCH,
        },
        "drink_options": MACHINE_DRINKS,
        "auxiliary_switches": [MILK_SWITCH, WATER_SWITCH],
        "fault_sensors": [FAULT_WATER, FAULT_TRAY],
        "limits": {
            "min_timeout": 10,
            "max_timeout": 3600,
            "default_timeout": 300,
            "max_switch_count": 10,
        },
        "recipes": [{**MORNING, "brew_count": 3}, AMERICANO],
        # Like the Total Brews sensor, brews of a deleted recipe count too.
        "total_brews": 5,
        "invalid_recipes": {},
        "load_error": None,
    }
    assert hass.states.get(TOTAL_BREWS_ID).state == "5"
    await _assert_nothing_pushed(hass, client)


async def test_payload_defaults_labels_and_problems(
    hass: HomeAssistant, machine: FakeMachine, recipes_path: Path, hass_ws_client
) -> None:
    """Unset options fall back like in the options flow; file problems are reported."""
    recipes_path.write_text(
        "recipes:\n"
        "  flat:\n    name: Latte\n    steps:\n      - drink: Espresso\n"
        "  tall:\n    name: Latte\n    steps:\n      - drink: Cappuccino\n"
        "  bad:\n    name: Bad\n    steps: []\n",
        encoding="utf-8",
    )
    data = {
        key: value
        for key, value in ENTRY_DATA.items()
        if key
        not in (CONF_MACHINE_DOUBLE_SWITCH, CONF_DRINK_OPTIONS, CONF_AUXILIARY_SWITCHES)
    }
    entry = MockConfigEntry(domain=DOMAIN, data=data, title="Coffee Recipe Manager")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    client = await hass_ws_client(hass)
    payload = await _subscribe(client)
    assert payload["machine"]["double_switch"] is None
    # No configured drink list: the machine's own options, as the recipe editor offers.
    assert payload["drink_options"] == MACHINE_DRINKS
    assert payload["auxiliary_switches"] == DEFAULT_AUXILIARY_SWITCHES
    assert [(r["key"], r["label"]) for r in payload["recipes"]] == [
        ("flat", "Latte (flat)"),
        ("tall", "Latte (tall)"),
    ]
    assert list(payload["invalid_recipes"]) == ["bad"]
    assert "at least one step" in payload["invalid_recipes"]["bad"]
    assert payload["invalid_recipes"] == _storage(hass, entry).invalid_recipes
    assert payload["load_error"] is None

    # Without the machine's select entity the built-in drink list is used.
    hass.states.async_remove(DRINK_SELECT)
    payload = await _next_payload(client)
    assert payload["drink_options"] == DRINK_OPTIONS

    recipes_path.write_text("recipes: [broken\n", encoding="utf-8")
    with pytest.raises(HomeAssistantError, match="could not be loaded"):
        await hass.services.async_call(DOMAIN, "reload_recipes", {}, blocking=True)
    payload = await _next_payload(client)
    assert payload["load_error"].startswith(f"Cannot read {recipes_path}")
    # The recipes of the last successful load stay.
    assert [r["key"] for r in payload["recipes"]] == ["flat", "tall"]


async def test_push_when_machine_drink_list_changes(
    hass: HomeAssistant, machine: FakeMachine, sample_recipes: Path, hass_ws_client
) -> None:
    """Without a configured drink list the card follows the machine's select entity."""
    data = {k: v for k, v in ENTRY_DATA.items() if k != CONF_DRINK_OPTIONS}
    entry = MockConfigEntry(domain=DOMAIN, data=data, title="Coffee Recipe Manager")
    entry.add_to_hass(hass)
    # The card is opened while the machine's integration is not there yet.
    hass.states.async_remove(DRINK_SELECT)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    client = await hass_ws_client(hass)
    payload = await _subscribe(client)
    assert payload["drink_options"] == DRINK_OPTIONS

    hass.states.async_set(DRINK_SELECT, "Espresso", {"options": ["Espresso", "Lungo"]})
    assert (await _next_payload(client))["drink_options"] == ["Espresso", "Lungo"]

    # Choosing a drink changes the state, not the list: nothing is pushed.
    hass.states.async_set(DRINK_SELECT, "Lungo", {"options": ["Espresso", "Lungo"]})
    await _assert_nothing_pushed(hass, client)

    hass.states.async_set(DRINK_SELECT, "Lungo", {"options": ["Lungo", "Mocha"]})
    assert (await _next_payload(client))["drink_options"] == ["Lungo", "Mocha"]

    hass.states.async_set(DRINK_SELECT, "unavailable")
    assert (await _next_payload(client))["drink_options"] == DRINK_OPTIONS

    # The entity is not tracked any more once the entry is unloaded.
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert await _next_payload(client) == {"loaded": False}
    with patch.object(ws_module, "async_card_data", wraps=async_card_data) as build:
        hass.states.async_set(DRINK_SELECT, "Lungo", {"options": ["Lungo"]})
        await hass.async_block_till_done()
        assert build.call_count == 0


async def test_configured_drink_list_ignores_the_machine_entity(
    hass: HomeAssistant, setup_integration: MockConfigEntry, hass_ws_client
) -> None:
    """A configured drink list reads no entity state, so its changes are not tracked."""
    client = await hass_ws_client(hass)
    payload = await _subscribe(client)
    assert payload["drink_options"] == MACHINE_DRINKS

    with patch.object(ws_module, "async_card_data", wraps=async_card_data) as build:
        hass.states.async_set(DRINK_SELECT, "Lungo", {"options": ["Lungo", "Mocha"]})
        hass.states.async_remove(DRINK_SELECT)
        await hass.async_block_till_done()
        assert build.call_count == 0
    await _assert_nothing_pushed(hass, client)


async def test_payload_follows_the_entity_registry(
    hass: HomeAssistant,
    machine: FakeMachine,
    sample_recipes: Path,
    config_entry: MockConfigEntry,
    hass_ws_client,
) -> None:
    """Renamed entities are reported under the new id; disabled or removed ones as null."""
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{config_entry.entry_id}_total_brews",
        config_entry=config_entry,
        suggested_object_id="coffee_recipe_manager_total_brews",
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    client = await hass_ws_client(hass)
    payload = await _subscribe(client)
    assert payload["entities"] == {
        "status": STATUS_ID,
        "select": SELECT_ID,
        "last_brew": LAST_BREW_ID,
        "total_brews": None,
    }

    registry.async_update_entity(STATUS_ID, new_entity_id="sensor.kitchen_coffee_status")
    payload = await _next_payload(client)
    assert payload["entities"]["status"] == "sensor.kitchen_coffee_status"

    # Other integrations' entities and unrelated changes push nothing.
    registry.async_get_or_create("sensor", "other", "abc", suggested_object_id="other")
    registry.async_update_entity("sensor.other", new_entity_id="sensor.other_renamed")
    registry.async_update_entity(SELECT_ID, icon="mdi:coffee")
    await _assert_nothing_pushed(hass, client)

    registry.async_remove(LAST_BREW_ID)
    assert async_card_data(hass)["entities"]["last_brew"] is None


async def test_push_on_save_delete_and_reload(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    sample_recipes: Path,
    hass_ws_client,
) -> None:
    """Saving, deleting and reloading recipes push the new payload."""
    client = await hass_ws_client(hass)
    first = await _subscribe(client)
    assert first["recipes"] == [MORNING, AMERICANO]

    await hass.services.async_call(
        DOMAIN,
        "add_recipe",
        {"name": "Milky", "steps": [{"switch_counts": {MILK_SWITCH: 2}}]},
        blocking=True,
    )
    payload = await _next_payload(client)
    assert [r["key"] for r in payload["recipes"]] == ["morning", "americano", "milky"]
    assert payload["recipes"][2] == {
        "key": "milky",
        "name": "Milky",
        "label": "Milky",
        "description": "",
        "steps": [{"switch_counts": {MILK_SWITCH: 2}, "double": False, "timeout": 300}],
        "brew_count": 0,
    }
    # Everything else is unchanged.
    assert {**payload, "recipes": first["recipes"]} == first
    await _assert_nothing_pushed(hass, client)

    await hass.services.async_call(
        DOMAIN, "delete_recipe", {"recipe_name": "morning"}, blocking=True
    )
    payload = await _next_payload(client)
    assert [r["key"] for r in payload["recipes"]] == ["americano", "milky"]

    sample_recipes.write_text(SOLO_YAML, encoding="utf-8")
    await hass.services.async_call(DOMAIN, "reload_recipes", {}, blocking=True)
    payload = await _next_payload(client)
    assert [r["key"] for r in payload["recipes"]] == ["solo"]
    await _assert_nothing_pushed(hass, client)


async def test_push_on_brew_count_change(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    machine: FakeMachine,
    hass_ws_client,
) -> None:
    """A completed recipe pushes the new counts once; status changes push nothing."""
    executor = hass.data[DOMAIN][setup_integration.entry_id]["executor"]
    client = await hass_ws_client(hass)
    await _subscribe(client)

    await hass.services.async_call(
        DOMAIN, "brew_recipe", {"recipe_name": "morning"}, blocking=True
    )
    await wait_until(lambda: executor.status == EXECUTOR_COMPLETED)
    payload = await _next_payload(client)
    assert [r["brew_count"] for r in payload["recipes"]] == [1, 0]
    assert payload["total_brews"] == 1
    await _assert_nothing_pushed(hass, client)

    # A run that does not complete changes no count: nothing is pushed.
    machine.auto = False
    await hass.services.async_call(
        DOMAIN, "brew_recipe", {"recipe_name": "americano"}, blocking=True
    )
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 2)
    await hass.services.async_call(DOMAIN, "abort_recipe", {}, blocking=True)
    await _assert_nothing_pushed(hass, client)

    # Deleting a brewed recipe keeps its brews in the total.
    await hass.services.async_call(
        DOMAIN, "delete_recipe", {"recipe_name": "morning"}, blocking=True
    )
    payload = await _next_payload(client)
    assert [(r["key"], r["brew_count"]) for r in payload["recipes"]] == [("americano", 0)]
    assert payload["total_brews"] == 1


async def test_no_push_when_nothing_changed(
    hass: HomeAssistant, setup_integration: MockConfigEntry, hass_ws_client
) -> None:
    """A change signal with the same payload is not sent again."""
    client = await hass_ws_client(hass)
    first = await _subscribe(client)

    with patch.object(ws_module, "async_card_data", wraps=async_card_data) as build:
        # Reloading an unchanged file and bare signals rebuild the same payload.
        await hass.services.async_call(DOMAIN, "reload_recipes", {}, blocking=True)
        async_dispatcher_send(hass, SIGNAL_CARD_DATA_CHANGED)
        async_dispatcher_send(hass, SIGNAL_CARD_DATA_CHANGED)
        await _assert_nothing_pushed(hass, client)
        assert build.call_count >= 3

    # A second subscription gets its own first payload.
    other = await hass_ws_client(hass)
    assert await _subscribe(other) == first


async def test_push_on_entry_reload_and_unload(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    machine: FakeMachine,
    hass_ws_client,
) -> None:
    """New options reach the card after the reload; an unloaded entry is reported."""
    entry = setup_integration
    client = await hass_ws_client(hass)
    first = await _subscribe(client)

    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_DRINK_OPTIONS: ["Espresso", "Americano"],
            CONF_AUXILIARY_SWITCHES: [WATER_SWITCH],
            CONF_MACHINE_DOUBLE_SWITCH: None,
        },
    )
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert await _next_payload(client) == {"loaded": False}
    payload = await _next_payload(client)
    assert payload == {
        **first,
        "machine": {**first["machine"], "double_switch": None},
        "drink_options": ["Espresso", "Americano"],
        "auxiliary_switches": [WATER_SWITCH],
    }
    await _assert_nothing_pushed(hass, client)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert await _next_payload(client) == {"loaded": False}
    await _assert_nothing_pushed(hass, client)

    # A subscription made while nothing is loaded starts with the same answer.
    other = await hass_ws_client(hass)
    assert await _subscribe(other) == {"loaded": False}

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert await _next_payload(client) == payload
    assert await _next_payload(other) == payload


async def test_subscribe_before_the_entry_is_set_up(
    hass: HomeAssistant, machine: FakeMachine, sample_recipes: Path, hass_ws_client
) -> None:
    """Without a loaded entry the card gets loaded: false, then the data once it loads."""
    assert await async_setup_component(hass, DOMAIN, {})
    client = await hass_ws_client(hass)
    assert await _subscribe(client) == {"loaded": False}

    config_entry = MockConfigEntry(
        domain=DOMAIN, data=dict(ENTRY_DATA), title="Coffee Recipe Manager"
    )
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    payload = await _next_payload(client)
    assert payload["loaded"] is True
    assert payload["entities"]["status"] == STATUS_ID
    assert payload["recipes"] == [MORNING, AMERICANO]
    await _assert_nothing_pushed(hass, client)


async def test_unsubscribe_and_disconnect_remove_the_listener(
    hass: HomeAssistant, setup_integration: MockConfigEntry, hass_ws_client
) -> None:
    """After unsubscribing or disconnecting the payload is not even built any more."""
    client = await hass_ws_client(hass)
    subscription, _ = await _subscribe_with_id(client)
    leaving = await hass_ws_client(hass)
    await _subscribe(leaving)

    with patch.object(ws_module, "async_card_data", wraps=async_card_data) as build:

        def _builds_per_signal() -> int:
            build.reset_mock()
            async_dispatcher_send(hass, SIGNAL_CARD_DATA_CHANGED)
            return build.call_count

        assert _builds_per_signal() == 2

        await client.send_json_auto_id(
            {"type": "unsubscribe_events", "subscription": subscription}
        )
        assert (await client.receive_json())["success"]
        assert _builds_per_signal() == 1

        await leaving.close()
        await wait_until(lambda: _builds_per_signal() == 0)

        build.reset_mock()
        await hass.services.async_call(
            DOMAIN, "delete_recipe", {"recipe_name": "morning"}, blocking=True
        )
        assert build.call_count == 0

    await _assert_nothing_pushed(hass, client)


async def test_commands_need_no_admin(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    hass_ws_client,
    hass_read_only_access_token: str,
) -> None:
    """The card works for users who are not administrators."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    payload = await _subscribe(client)
    assert payload["loaded"] is True

    await client.send_json_auto_id(
        {"type": SAVE, "name": "Guest Cup", "steps": [{"drink": "Espresso"}]}
    )
    payload = await _next_payload(client)
    assert [r["key"] for r in payload["recipes"]] == ["morning", "americano", "guest_cup"]
    answer = await client.receive_json()
    assert answer["success"], answer
    assert answer["result"] == {"key": "guest_cup"}


# ----------------------------------------------------------------------
# save_recipe
# ----------------------------------------------------------------------


async def test_save_recipe_creates(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    sample_recipes: Path,
    hass_ws_client,
) -> None:
    """Without a key a new recipe is stored under a key made from the name."""
    client = await hass_ws_client(hass)
    await _subscribe(client)

    await client.send_json_auto_id(
        {
            "type": SAVE,
            "name": "  Evening Mix ",
            "description": "Milk first",
            "steps": [
                {"switch_counts": {MILK_SWITCH: 2}, "timeout": 45},
                {"drink": "espresso", "double": True},
            ],
        }
    )
    # The new data is pushed while saving, so it arrives before the answer.
    payload = await _next_payload(client)
    answer = await client.receive_json()
    assert answer["success"], answer
    assert answer["result"] == {"key": "evening_mix"}

    expected = {
        "name": "Evening Mix",
        "description": "Milk first",
        "steps": [
            {"switch_counts": {MILK_SWITCH: 2}, "double": False, "timeout": 45},
            {"drink": "espresso", "double": True, "timeout": 300},
        ],
    }
    assert _storage(hass, setup_integration).get_recipe("evening_mix") == expected
    on_disk = yaml.safe_load(sample_recipes.read_text(encoding="utf-8"))["recipes"]
    assert list(on_disk) == ["morning", "americano", "evening_mix"]
    assert on_disk["evening_mix"] == expected
    assert payload["recipes"][2] == {
        "key": "evening_mix",
        "label": "Evening Mix",
        "brew_count": 0,
        **expected,
    }
    assert hass.states.get(SELECT_ID).attributes["options"] == [
        "Morning", "Americano", "Evening Mix",
    ]


async def test_save_recipe_updates_by_key(
    hass: HomeAssistant, setup_integration: MockConfigEntry, hass_ws_client
) -> None:
    """With a key the recipe is replaced; a new name does not change the key."""
    storage = _storage(hass, setup_integration)
    client = await hass_ws_client(hass)

    answer = await _save(
        client, key="morning", name="Sunrise", steps=[{"drink": "Cappuccino"}]
    )
    assert answer["success"], answer
    assert answer["result"] == {"key": "morning"}
    assert list(storage.recipes) == ["morning", "americano"]
    assert storage.get_recipe("morning") == {
        "name": "Sunrise",
        "description": "",
        "steps": [{"drink": "Cappuccino", "double": False, "timeout": 300}],
    }

    # With a key the name does not have to give one; a blank name is still refused.
    answer = await _save(client, key="morning", name="☕", steps=[{"drink": "Espresso"}])
    assert answer["success"], answer
    assert storage.get_recipe("morning")["name"] == "☕"
    answer = await _save(client, key="morning", name="   ", steps=[{"drink": "Espresso"}])
    assert not answer["success"]
    assert answer["error"]["translation_key"] == "recipe_name_invalid"
    assert storage.get_recipe("morning")["name"] == "☕"

    # A key that is not in use yet becomes a new recipe (it must be a slug then).
    answer = await _save(client, key="late_cup", name="Late", steps=[{"drink": "Espresso"}])
    assert answer["result"] == {"key": "late_cup"}
    answer = await _save(client, key="Not A Slug", name="Late", steps=[{"drink": "Espresso"}])
    assert not answer["success"]
    assert answer["error"]["code"] == "invalid_format"
    assert list(storage.recipes) == ["morning", "americano", "late_cup"]


async def test_save_recipe_updates_hand_written_key(
    hass: HomeAssistant,
    machine: FakeMachine,
    recipes_path: Path,
    config_entry: MockConfigEntry,
    hass_ws_client,
) -> None:
    """A recipe whose hand-written key is not a slug can be edited from the card."""
    recipes_path.write_text(
        "recipes:\n  My-Recipe:\n    name: Mine\n    steps:\n      - drink: Espresso\n",
        encoding="utf-8",
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    client = await hass_ws_client(hass)

    answer = await _save(client, key="My-Recipe", name="Mine 2", steps=[{"drink": "Americano"}])
    assert answer["success"], answer
    assert answer["result"] == {"key": "My-Recipe"}
    storage = _storage(hass, config_entry)
    assert list(storage.recipes) == ["My-Recipe"]
    assert storage.get_recipe("My-Recipe")["name"] == "Mine 2"


async def test_save_recipe_never_overwrites_without_key(
    hass: HomeAssistant,
    machine: FakeMachine,
    recipes_path: Path,
    config_entry: MockConfigEntry,
    hass_ws_client,
) -> None:
    """A new recipe whose key is taken, also by an invalid recipe, is refused."""
    recipes_path.write_text(
        "recipes:\n"
        "  morning:\n    name: Morning Cup\n    steps:\n      - drink: Espresso\n"
        "  broken:\n    name: Broken\n    steps: []\n",
        encoding="utf-8",
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    storage = _storage(hass, config_entry)
    before = recipes_path.read_bytes()
    client = await hass_ws_client(hass)

    answer = await _save(client, name="Morning!", steps=[{"drink": "Americano"}])
    assert not answer["success"]
    assert answer["error"] == {
        "code": "home_assistant_error",
        "message": (
            'Recipe "Morning!" was not added: its key morning is already used by the '
            'recipe "Morning Cup". Choose another name or edit that recipe'
        ),
        "translation_key": "recipe_exists",
        "translation_domain": DOMAIN,
        "translation_placeholders": {
            "name": "Morning!",
            "key": "morning",
            "existing": "Morning Cup",
        },
    }

    answer = await _save(client, name="Broken", steps=[{"drink": "Americano"}])
    assert not answer["success"]
    assert answer["error"]["translation_key"] == "recipe_key_invalid_in_file"
    assert answer["error"]["message"] == (
        'Recipe "Broken" was not added: the recipes file already has an invalid recipe '
        "with the key broken. Fix or delete that recipe in the YAML file first, or "
        "choose another name"
    )

    assert storage.get_recipe("morning")["name"] == "Morning Cup"
    assert list(storage.invalid_recipes) == ["broken"]
    assert recipes_path.read_bytes() == before

    # A recipe added to the file by hand since the last load is not overwritten either.
    recipes_path.write_text(
        before.decode("utf-8")
        + "  by_hand:\n    name: By Hand\n    steps:\n      - drink: Espresso\n",
        encoding="utf-8",
    )
    answer = await _save(client, name="By hand", steps=[{"drink": "Americano"}])
    assert answer["error"]["translation_key"] == "recipe_exists"
    assert storage.get_recipe("by_hand")["name"] == "By Hand"


async def test_save_recipe_twice_at_once_creates_one(
    hass: HomeAssistant, setup_integration: MockConfigEntry, hass_ws_client
) -> None:
    """Two identical create requests in a row do not overwrite each other."""
    client = await hass_ws_client(hass)
    for description in ("first", "second"):
        await client.send_json_auto_id(
            {
                "type": SAVE,
                "name": "Twice",
                "description": description,
                "steps": [{"drink": "Espresso"}],
            }
        )
    first = await client.receive_json()
    second = await client.receive_json()
    assert first["success"], first
    assert first["result"] == {"key": "twice"}
    assert not second["success"]
    assert second["error"]["translation_key"] == "recipe_exists"
    assert _storage(hass, setup_integration).get_recipe("twice")["description"] == "first"


async def test_save_recipe_name_without_key(
    hass: HomeAssistant, setup_integration: MockConfigEntry, hass_ws_client
) -> None:
    """A new recipe whose name gives no key is refused with a readable message."""
    client = await hass_ws_client(hass)
    for name in ("☕", "   "):
        answer = await _save(client, name=name, steps=[{"drink": "Espresso"}])
        assert not answer["success"]
        assert answer["error"]["code"] == "home_assistant_error"
        assert answer["error"]["translation_key"] == "recipe_name_invalid"
        assert answer["error"]["message"] == (
            "The recipe name must contain at least one letter or digit"
        )
    assert list(_storage(hass, setup_integration).recipes) == ["morning", "americano"]


async def test_save_recipe_checks_configured_drinks(
    hass: HomeAssistant, setup_integration: MockConfigEntry, hass_ws_client
) -> None:
    """A drink that is not configured for the machine is refused, like in add_recipe."""
    client = await hass_ws_client(hass)
    answer = await _save(
        client, name="Choco", steps=[{"drink": "Espresso"}, {"drink": "Mocha"}]
    )
    assert not answer["success"]
    assert answer["error"]["code"] == "home_assistant_error"
    assert answer["error"]["translation_key"] == "drinks_not_configured"
    assert answer["error"]["message"] == (
        'Recipe "Choco" uses drinks not configured for this machine: Mocha. '
        "Allowed: Espresso, Americano, Cappuccino, HotMilk"
    )
    assert _storage(hass, setup_integration).get_recipe("choco") is None


@pytest.mark.parametrize(
    "data",
    [
        {"name": "No steps", "steps": []},
        {"name": "Steps", "steps": "Espresso"},
        {"name": "Timeout", "steps": [{"drink": "Espresso", "timeout": 1}]},
        {"name": "Idle step", "steps": [{"drink": "Espresso"}, {"timeout": 60}]},
        {"name": "Unknown", "steps": [{"drink": "Espresso", "sugar": 2}]},
        {"name": "Count", "steps": [{"switch_counts": {MILK_SWITCH: 11}}]},
        {"name": "Not a switch", "steps": [{"switch_counts": {"light.kitchen": 1}}]},
        {"steps": [{"drink": "Espresso"}]},
        {"name": "No steps at all"},
        {"name": "Extra", "steps": [{"drink": "Espresso"}], "color": "brown"},
    ],
    ids=lambda data: data.get("name", "no name"),
)
async def test_save_recipe_invalid_input(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    sample_recipes: Path,
    hass_ws_client,
    data: dict[str, Any],
) -> None:
    """Input that breaks the recipe format is rejected before anything is saved."""
    before = sample_recipes.read_bytes()
    client = await hass_ws_client(hass)
    answer = await _save(client, **data)
    assert not answer["success"]
    assert answer["error"]["code"] == "invalid_format"
    assert answer["error"]["message"]
    assert list(_storage(hass, setup_integration).recipes) == ["morning", "americano"]
    assert sample_recipes.read_bytes() == before


async def test_save_recipe_file_error(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    sample_recipes: Path,
    hass_ws_client,
) -> None:
    """A recipes file that cannot be used blocks saving and is left untouched."""
    sample_recipes.write_text("recipes: [broken\n", encoding="utf-8")
    before = sample_recipes.read_bytes()
    client = await hass_ws_client(hass)

    for extra in ({}, {"key": "morning"}):
        answer = await _save(client, name="Late", steps=[{"drink": "Espresso"}], **extra)
        assert not answer["success"]
        assert answer["error"]["code"] == "home_assistant_error"
        assert answer["error"]["translation_key"] == "recipes_file_error"
        assert answer["error"]["message"].startswith(
            f"The recipes file was not changed: Cannot read {sample_recipes}"
        )
    assert sample_recipes.read_bytes() == before


async def test_save_recipe_rejected_by_storage(
    hass: HomeAssistant, setup_integration: MockConfigEntry, hass_ws_client
) -> None:
    """A recipe the storage refuses is reported, not silently dropped."""
    storage = _storage(hass, setup_integration)
    client = await hass_ws_client(hass)

    async def _refuse(*args: Any, **kwargs: Any) -> bool:
        return False

    with patch.object(storage, "save_recipe", _refuse):
        answer = await _save(client, name="Late", steps=[{"drink": "Espresso"}])
    assert not answer["success"]
    assert answer["error"]["translation_key"] == "recipe_invalid"
    assert answer["error"]["message"].startswith('Recipe "Late" failed validation')


async def test_save_recipe_errors_in_instance_language(
    hass: HomeAssistant,
    machine: FakeMachine,
    sample_recipes: Path,
    config_entry: MockConfigEntry,
    hass_ws_client,
) -> None:
    """The error message is in the Home Assistant language, not always English."""
    hass.config.language = "uk"
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    client = await hass_ws_client(hass)

    answer = await _save(client, name="Morning!", steps=[{"drink": "Espresso"}])
    assert answer["error"]["translation_key"] == "recipe_exists"
    assert answer["error"]["message"] == (
        "Рецепт «Morning!» не додано: його ключ morning уже використовує рецепт "
        "«Morning». Виберіть іншу назву або відредагуйте той рецепт"
    )

    answer = await _save(client, name="Choco", steps=[{"drink": "Mocha"}])
    assert answer["error"]["message"] == (
        "Рецепт «Choco» містить напої, не налаштовані для цієї машини: Mocha. "
        "Дозволені: Espresso, Americano, Cappuccino, HotMilk"
    )

    answer = await _save(client, name="☕", steps=[{"drink": "Espresso"}])
    assert answer["error"]["message"] == (
        "Назва рецепта має містити хоча б одну літеру або цифру"
    )


async def test_save_recipe_without_loaded_entry(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    sample_recipes: Path,
    hass_ws_client,
) -> None:
    """Saving while the entry is not loaded gives a clear error."""
    before = sample_recipes.read_bytes()
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    await hass.async_block_till_done()
    client = await hass_ws_client(hass)

    answer = await _save(client, name="Late", steps=[{"drink": "Espresso"}])
    assert not answer["success"]
    assert answer["error"]["code"] == "home_assistant_error"
    assert answer["error"]["translation_key"] == "not_set_up"
    assert answer["error"]["message"] == (
        "Coffee Recipe Manager is not set up: no loaded config entry"
    )
    assert sample_recipes.read_bytes() == before
