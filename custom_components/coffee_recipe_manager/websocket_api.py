"""WebSocket API used by the Coffee Recipe card."""
from __future__ import annotations

import copy
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.loader import async_get_loaded_integration

from .const import (
    DEFAULT_STEP_TIMEOUT,
    DOMAIN,
    MAX_STEP_TIMEOUT,
    MAX_SWITCH_COUNT,
    MIN_STEP_TIMEOUT,
)
from .executor import RecipeExecutor
from .helpers import (
    async_store_recipe,
    configured_auxiliary_switches,
    configured_drinks,
    loaded_entry,
)
from .messages import async_load_messages, message
from .select import recipe_option_labels
from .storage import STEP_SCHEMA, RecipeStorage, recipe_key_from_name

WS_SUBSCRIBE_CARD_DATA = f"{DOMAIN}/subscribe_card_data"
WS_SAVE_RECIPE = f"{DOMAIN}/save_recipe"

SIGNAL_CARD_DATA_CHANGED = f"{DOMAIN}_card_data_changed"

# Name in the card data -> (entity domain, unique id suffix) of the entity.
_CARD_ENTITIES = {
    "status": ("sensor", "recipe_status"),
    "select": ("select", "recipe_select"),
    "last_brew": ("sensor", "last_brew"),
    "total_brews": ("sensor", "total_brews"),
}


@callback
def async_register_websocket_api(hass: HomeAssistant) -> None:
    """Register the card's websocket commands (once per Home Assistant run)."""
    websocket_api.async_register_command(hass, ws_subscribe_card_data)
    websocket_api.async_register_command(hass, ws_save_recipe)


@callback
def async_notify_card_data_changed(hass: HomeAssistant) -> None:
    """Tell the card subscriptions that their data may have changed.

    Must be called in the event loop. Each subscription builds the data again
    and sends it only when it differs from what it sent last.
    """
    async_dispatcher_send(hass, SIGNAL_CARD_DATA_CHANGED)


def _entity_id(registry: er.EntityRegistry, domain: str, unique_id: str) -> str | None:
    """Return the current entity id for a unique id; None when missing or disabled."""
    entity_id = registry.async_get_entity_id(domain, DOMAIN, unique_id)
    if entity_id is None:
        return None
    reg_entry = registry.async_get(entity_id)
    if reg_entry is None or reg_entry.disabled:
        return None
    return entity_id


@callback
def async_card_data(hass: HomeAssistant) -> dict[str, Any]:
    """Return everything the card shows that is not in an entity state.

    Built from the loaded config entry on every call (the entry can be
    reloaded while a subscription lives); the result shares nothing with the
    integration's own data.
    """
    loaded = loaded_entry(hass)
    if loaded is None:
        return {"loaded": False}
    entry_id, data = loaded
    storage: RecipeStorage = data["storage"]
    executor: RecipeExecutor = data["executor"]
    config: dict[str, Any] = data["config"]

    registry = er.async_get(hass)
    recipes = storage.recipes
    labels = recipe_option_labels(recipes)
    brew_count = executor.brew_count
    version = async_get_loaded_integration(hass, DOMAIN).version

    return {
        "loaded": True,
        "version": str(version) if version else None,
        "entities": {
            name: _entity_id(registry, domain, f"{entry_id}_{suffix}")
            for name, (domain, suffix) in _CARD_ENTITIES.items()
        },
        "machine": {
            "drink_select": executor.config["machine_drink_select"],
            "start_switch": executor.config["machine_start_switch"],
            "double_switch": executor.config["machine_double_switch"] or None,
        },
        "drink_options": configured_drinks(hass, config),
        "auxiliary_switches": configured_auxiliary_switches(config),
        "fault_sensors": [str(entity_id) for entity_id in executor.config["fault_sensors"]],
        "limits": {
            "min_timeout": MIN_STEP_TIMEOUT,
            "max_timeout": MAX_STEP_TIMEOUT,
            "default_timeout": DEFAULT_STEP_TIMEOUT,
            "max_switch_count": MAX_SWITCH_COUNT,
        },
        "recipes": [
            {
                "key": key,
                "name": recipe["name"],
                "label": labels[key],
                "description": recipe.get("description", ""),
                "steps": copy.deepcopy(recipe["steps"]),
                "brew_count": brew_count.get(key, 0),
            }
            for key, recipe in recipes.items()
        ],
        # Like the Total Brews sensor: brews of recipes deleted since count too.
        "total_brews": sum(brew_count.values()),
        "invalid_recipes": dict(storage.invalid_recipes),
        "load_error": storage.load_error,
    }


@websocket_api.websocket_command({vol.Required("type"): WS_SUBSCRIBE_CARD_DATA})
@callback
def ws_subscribe_card_data(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Send the card data now and again whenever it changes."""
    last_sent: dict[str, Any] | None = None

    @callback
    def _push() -> None:
        nonlocal last_sent
        data = async_card_data(hass)
        if data == last_sent:
            return
        last_sent = data
        connection.send_message(websocket_api.event_message(msg["id"], data))

    # Removed by Home Assistant when the client unsubscribes or disconnects.
    connection.subscriptions[msg["id"]] = async_dispatcher_connect(
        hass, SIGNAL_CARD_DATA_CHANGED, _push
    )
    connection.send_result(msg["id"])
    _push()


@websocket_api.websocket_command(
    {
        vol.Required("type"): WS_SAVE_RECIPE,
        vol.Required("name"): cv.string,
        # An existing key (hand-written ones need not be slugs) or a slug.
        vol.Optional("key"): cv.string,
        vol.Optional("description", default=""): cv.string,
        vol.Required("steps"): vol.All(list, vol.Length(min=1), [STEP_SCHEMA]),
    }
)
@websocket_api.async_response
async def ws_save_recipe(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Create a recipe (no key given) or replace the recipe with the given key."""
    try:
        key = await _async_save_recipe(hass, msg)
    except HomeAssistantError as err:
        await _async_send_error(hass, connection, msg["id"], err)
        return
    connection.send_result(msg["id"], {"key": key})


async def _async_save_recipe(hass: HomeAssistant, msg: dict[str, Any]) -> str:
    """Save the recipe of a save_recipe message and return its key."""
    loaded = loaded_entry(hass)
    if loaded is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="not_set_up"
        )
    _, data = loaded
    storage: RecipeStorage = data["storage"]

    name = msg["name"].strip()
    key = msg.get("key")
    create = not key
    if create:
        # A new recipe gets its key from the name and never replaces another one.
        key = recipe_key_from_name(name)
    elif not storage.has_key(key):
        # Not an existing recipe: the key becomes a new one, so it must be a slug.
        cv.slug(key)
    if not name or not key:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="recipe_name_invalid"
        )

    recipe = {"name": name, "description": msg["description"], "steps": msg["steps"]}
    await async_store_recipe(data, key, recipe, create=create)
    return key


async def _async_send_error(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg_id: int,
    err: HomeAssistantError,
) -> None:
    """Send an error whose message is in the instance language.

    Home Assistant itself would send str(err), which is always English; the
    card shows the message as is. The translation key and placeholders are
    sent along as usual.
    """
    text = str(err)
    if err.translation_key and err.translation_domain == DOMAIN:
        await async_load_messages(hass)
        text = message(hass, err.translation_key, **(err.translation_placeholders or {}))
    connection.send_error(
        msg_id,
        websocket_api.ERR_HOME_ASSISTANT_ERROR,
        text,
        translation_key=err.translation_key,
        translation_domain=err.translation_domain,
        translation_placeholders=err.translation_placeholders,
    )
