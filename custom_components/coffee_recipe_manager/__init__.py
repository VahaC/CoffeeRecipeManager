"""Coffee Recipe Manager integration."""
from __future__ import annotations

import copy
import logging
import os
from typing import Any, NoReturn

import voluptuous as vol
from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import (
    Event,
    EventStateChangedData,
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.typing import ConfigType

from .card import async_register_card
from .const import (
    CONF_FAULT_ACTION,
    CONF_FAULT_SENSORS,
    CONF_MACHINE_DOUBLE_SWITCH,
    CONF_MACHINE_DRINK_SELECT,
    CONF_MACHINE_START_SWITCH,
    CONF_MAX_FAULT_RETRIES,
    CONF_MAX_FAULT_WAIT,
    CONF_NOTIFY_SERVICE,
    CONF_RECIPES_FILE,
    DEFAULT_DRINK_SELECT,
    DEFAULT_FAULT_ACTION,
    DEFAULT_FAULT_SENSORS,
    DEFAULT_MAX_FAULT_RETRIES,
    DEFAULT_MAX_FAULT_WAIT,
    DEFAULT_RECIPES_FILE,
    DEFAULT_START_SWITCH,
    DOMAIN,
    SERVICE_ABORT_RECIPE,
    SERVICE_ADD_RECIPE,
    SERVICE_BREW_RECIPE,
    SERVICE_DELETE_RECIPE,
    SERVICE_GET_RECIPE,
    SERVICE_LIST_RECIPES,
    SERVICE_RELOAD_RECIPES,
)
from .executor import RecipeExecutor
from .formatting import format_recipe
from .helpers import async_store_recipe, drink_options_entity, raise_file_error
from .messages import message
from .storage import STEP_SCHEMA, RecipeFileError, RecipeStorage, recipe_key_from_name
from .websocket_api import async_notify_card_data_changed, async_register_websocket_api

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS = ["sensor", "select", "button"]

ALL_SERVICES = (
    SERVICE_BREW_RECIPE,
    SERVICE_ABORT_RECIPE,
    SERVICE_RELOAD_RECIPES,
    SERVICE_ADD_RECIPE,
    SERVICE_DELETE_RECIPE,
    SERVICE_LIST_RECIPES,
    SERVICE_GET_RECIPE,
)

# Persistent notification older versions used for recipes-file problems (now Repairs).
LEGACY_RECIPES_FILE_NOTIFICATION = f"{DOMAIN}_recipes_file"
ISSUE_RECIPES_FILE = "recipes_file_unreadable"
ISSUE_INVALID_RECIPES = "invalid_recipes"


def _opt(config: dict[str, Any], key: str, default: Any) -> Any:
    """Return config[key], treating a missing or cleared (None) option as not set."""
    value = config.get(key)
    return default if value is None else value


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up what lives for the whole Home Assistant run: the card and its API."""
    async_register_websocket_api(hass)
    await async_register_card(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Coffee Recipe Manager from config entry."""
    hass.data.setdefault(DOMAIN, {})

    config = {**entry.data, **entry.options}

    # Build recipes file path
    recipes_filename = config.get(CONF_RECIPES_FILE) or DEFAULT_RECIPES_FILE
    recipes_path = hass.config.path(recipes_filename)

    # Init storage
    storage = RecipeStorage(hass, recipes_path)
    await storage.load()

    # Init executor
    executor = RecipeExecutor(
        hass=hass,
        config={
            "machine_drink_select": config.get(CONF_MACHINE_DRINK_SELECT) or DEFAULT_DRINK_SELECT,
            "machine_start_switch": config.get(CONF_MACHINE_START_SWITCH) or DEFAULT_START_SWITCH,
            "machine_double_switch": config.get(CONF_MACHINE_DOUBLE_SWITCH) or None,
            "fault_sensors": _opt(config, CONF_FAULT_SENSORS, DEFAULT_FAULT_SENSORS),
            "notify_service": _opt(config, CONF_NOTIFY_SERVICE, "none"),
            "max_fault_wait": int(_opt(config, CONF_MAX_FAULT_WAIT, DEFAULT_MAX_FAULT_WAIT)),
            "fault_action": _opt(config, CONF_FAULT_ACTION, DEFAULT_FAULT_ACTION),
            "max_fault_retries": int(
                _opt(config, CONF_MAX_FAULT_RETRIES, DEFAULT_MAX_FAULT_RETRIES)
            ),
        },
    )

    hass.data[DOMAIN][entry.entry_id] = {
        "executor": executor,
        "storage": storage,
        "config": config,
        "recipe_select": None,
    }

    await executor.async_initialize()
    _migrate_brew_count(executor, storage)

    # Single refresh path for the select entity: every storage change (service calls,
    # options flow edits, reloads) goes through this callback.
    def _on_recipes_changed() -> None:
        _refresh_select(hass, entry.entry_id)
        # The status sensor shows brew counts under the recipes' current names.
        executor.async_notify_listeners()

    # Repairs and the card follow every load (also a failed one), save and delete.
    def _on_status_changed() -> None:
        _sync_storage_issues(hass, storage)
        async_notify_card_data_changed(hass)

    storage.on_recipes_changed = _on_recipes_changed
    storage.on_status_changed = _on_status_changed

    persistent_notification.async_dismiss(hass, LEGACY_RECIPES_FILE_NOTIFICATION)
    _sync_storage_issues(hass, storage)

    # Register services (only once)
    if not hass.services.has_service(DOMAIN, SERVICE_BREW_RECIPE):
        _register_services(hass)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    # The card data holds brew counts (executor) and the entity ids of this
    # entry (entity registry: users can rename or disable them).
    @callback
    def _on_executor_state_changed() -> None:
        async_notify_card_data_changed(hass)

    @callback
    def _on_entity_registry_updated(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        if event.data["action"] != "update":
            return
        reg_entry = er.async_get(hass).async_get(event.data["entity_id"])
        if reg_entry is not None and reg_entry.config_entry_id == entry.entry_id:
            async_notify_card_data_changed(hass)

    entry.async_on_unload(executor.async_add_listener(_on_executor_state_changed))
    entry.async_on_unload(
        hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _on_entity_registry_updated)
    )
    # Without a configured drink list the card offers the machine's own drinks,
    # which come from the state of its select entity (it can appear, become
    # unavailable or get other options at any time). With a configured list no
    # state is read, so nothing is tracked.
    drink_entity = drink_options_entity(config)
    if drink_entity is not None:

        @callback
        def _on_machine_drinks_changed(event: Event[EventStateChangedData]) -> None:
            async_notify_card_data_changed(hass)

        entry.async_on_unload(
            async_track_state_change_event(hass, [drink_entity], _on_machine_drinks_changed)
        )
    # The entry is loaded (again): its settings and entities are in place now.
    async_notify_card_data_changed(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

    if unload_ok:
        data = hass.data[DOMAIN].pop(entry.entry_id, {})
        storage: RecipeStorage | None = data.get("storage")
        if storage is not None:
            storage.on_recipes_changed = None
            storage.on_status_changed = None
        _delete_storage_issues(hass)
        executor: RecipeExecutor | None = data.get("executor")
        if executor:
            await executor.abort()
        async_notify_card_data_changed(hass)

    # Remove services if no more entries
    if not hass.data[DOMAIN]:
        for service in ALL_SERVICES:
            hass.services.async_remove(DOMAIN, service)

    return unload_ok


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Handle options update."""
    await hass.config_entries.async_reload(entry.entry_id)


def _migrate_brew_count(executor: RecipeExecutor, storage: RecipeStorage) -> None:
    """Re-key brew counts saved by recipe name (before 0.4.0) to recipe keys.

    Skipped while the recipes file cannot be loaded: without the recipes there is
    nothing to match the old names against. It runs again on the next reload.
    """
    if storage.load_error:
        return
    executor.async_migrate_brew_count(
        {
            recipe["name"]: key
            for key, recipe in storage.recipes.items()
            if recipe.get("name")
        }
    )


def _sync_storage_issues(hass: HomeAssistant, storage: RecipeStorage) -> None:
    """Show recipes-file problems under Repairs; remove an issue once it is fixed."""
    if storage.load_error:
        ir.async_create_issue(
            hass,
            DOMAIN,
            ISSUE_RECIPES_FILE,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=ISSUE_RECIPES_FILE,
            translation_placeholders={
                "file": os.path.basename(storage.filepath),
                "path": storage.filepath,
                "error": storage.load_error_detail or storage.load_error,
            },
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_RECIPES_FILE)

    if storage.invalid_recipes:
        ir.async_create_issue(
            hass,
            DOMAIN,
            ISSUE_INVALID_RECIPES,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_INVALID_RECIPES,
            translation_placeholders={
                "file": os.path.basename(storage.filepath),
                "count": str(len(storage.invalid_recipes)),
                "recipes": "\n".join(
                    f"- `{key}`: {reason}"
                    for key, reason in storage.invalid_recipes.items()
                ),
            },
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_INVALID_RECIPES)


def _delete_storage_issues(hass: HomeAssistant) -> None:
    """Remove the recipes-file issues (the entry is unloaded)."""
    ir.async_delete_issue(hass, DOMAIN, ISSUE_RECIPES_FILE)
    ir.async_delete_issue(hass, DOMAIN, ISSUE_INVALID_RECIPES)


def _available_keys(storage: RecipeStorage) -> str:
    keys = storage.get_recipe_names()
    return ", ".join(keys) if keys else "—"


def _recipe_response(key: str, recipe: dict[str, Any]) -> dict[str, Any]:
    """Return a JSON-serialisable description of one recipe."""
    return {
        "key": key,
        "name": recipe.get("name", key),
        "description": recipe.get("description", ""),
        "steps": copy.deepcopy(recipe.get("steps", [])),
    }


def _register_services(hass: HomeAssistant) -> None:
    """Register all integration services."""

    def _entry_data() -> tuple[str, dict[str, Any]]:
        entry_id = _get_first_entry_id(hass)
        if not entry_id:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="not_set_up"
            )
        return entry_id, hass.data[DOMAIN][entry_id]

    def _require_recipe(storage: RecipeStorage, key: str) -> dict[str, Any]:
        recipe = storage.get_recipe(key)
        if not recipe:
            _raise_recipe_not_found(storage, key)
        return recipe

    async def handle_brew_recipe(call: ServiceCall) -> None:
        """Service: brew_recipe."""
        _, data = _entry_data()
        storage: RecipeStorage = data["storage"]
        executor: RecipeExecutor = data["executor"]
        key = call.data["recipe_name"]
        recipe = _require_recipe(storage, key)
        await executor.brew(recipe["name"], recipe["steps"], recipe_key=key)

    async def handle_abort_recipe(call: ServiceCall) -> None:
        """Service: abort_recipe."""
        _, data = _entry_data()
        executor: RecipeExecutor = data["executor"]
        await executor.abort()

    async def handle_reload_recipes(call: ServiceCall) -> None:
        """Service: reload_recipes."""
        _, data = _entry_data()
        storage: RecipeStorage = data["storage"]
        await storage.load()
        if storage.load_error:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="recipes_file_not_loaded",
                translation_placeholders={"error": storage.load_error},
            )
        _migrate_brew_count(data["executor"], storage)
        _LOGGER.info("Recipes reloaded")

    async def handle_add_recipe(call: ServiceCall) -> None:
        """Service: add_recipe - add or update a recipe via service call."""
        _, data = _entry_data()

        recipe_name = call.data["name"]
        key = call.data.get("key") or recipe_key_from_name(recipe_name)
        if not key:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="no_recipe_key",
                translation_placeholders={"name": recipe_name},
            )

        recipe = {
            "name": recipe_name,
            "description": call.data.get("description", ""),
            "steps": call.data["steps"],
        }
        await async_store_recipe(data, key, recipe)

    async def handle_delete_recipe(call: ServiceCall) -> None:
        """Service: delete_recipe."""
        _, data = _entry_data()
        storage: RecipeStorage = data["storage"]
        key = call.data["recipe_name"]
        try:
            deleted = await storage.delete_recipe(key)
        except RecipeFileError as err:
            raise_file_error(err)
        if not deleted:
            _raise_recipe_not_found(storage, key)

    async def handle_list_recipes(call: ServiceCall) -> ServiceResponse:
        """Service: list_recipes — return all recipes or show them in a notification."""
        _, data = _entry_data()
        storage: RecipeStorage = data["storage"]
        recipes = storage.recipes

        if call.return_response:
            return {
                "recipes": [_recipe_response(key, r) for key, r in recipes.items()],
                "invalid_recipes": dict(storage.invalid_recipes),
                "load_error": storage.load_error,
            }

        if not recipes:
            msg = message(hass, "text_no_recipes")
        else:
            msg = "\n\n".join(
                format_recipe(r, key, hass, heading="####") for key, r in recipes.items()
            )
        persistent_notification.async_create(
            hass,
            msg,
            title=message(hass, "title_recipe_list"),
            notification_id=f"{DOMAIN}_list",
        )
        return None

    async def handle_get_recipe(call: ServiceCall) -> ServiceResponse:
        """Service: get_recipe — return one recipe or show it in a notification."""
        _, data = _entry_data()
        storage: RecipeStorage = data["storage"]
        key = call.data["recipe_name"]
        recipe = _require_recipe(storage, key)

        if call.return_response:
            return _recipe_response(key, recipe)

        persistent_notification.async_create(
            hass,
            format_recipe(recipe, key, hass),
            title=message(hass, "title_recipe_detail"),
            notification_id=f"{DOMAIN}_detail_{key}",
        )
        return None

    recipe_key_schema = vol.Schema({vol.Required("recipe_name"): cv.string})

    hass.services.async_register(
        DOMAIN, SERVICE_BREW_RECIPE, handle_brew_recipe, schema=recipe_key_schema
    )
    hass.services.async_register(
        DOMAIN, SERVICE_ABORT_RECIPE, handle_abort_recipe, schema=vol.Schema({})
    )
    hass.services.async_register(
        DOMAIN, SERVICE_RELOAD_RECIPES, handle_reload_recipes, schema=vol.Schema({})
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_ADD_RECIPE,
        handle_add_recipe,
        schema=vol.Schema({
            vol.Required("name"): cv.string,
            vol.Optional("key"): cv.slug,
            vol.Optional("description", default=""): cv.string,
            vol.Required("steps"): vol.All(list, vol.Length(min=1), [STEP_SCHEMA]),
        }),
    )
    hass.services.async_register(
        DOMAIN, SERVICE_DELETE_RECIPE, handle_delete_recipe, schema=recipe_key_schema
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_LIST_RECIPES,
        handle_list_recipes,
        schema=vol.Schema({}),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_RECIPE,
        handle_get_recipe,
        schema=recipe_key_schema,
        supports_response=SupportsResponse.OPTIONAL,
    )


def _raise_recipe_not_found(storage: RecipeStorage, key: str) -> NoReturn:
    raise ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="recipe_not_found",
        translation_placeholders={"key": key, "available": _available_keys(storage)},
    )


def _get_first_entry_id(hass: HomeAssistant) -> str | None:
    entries = list(hass.data.get(DOMAIN, {}).keys())
    return entries[0] if entries else None


def _refresh_select(hass: HomeAssistant, entry_id: str) -> None:
    """Tell the recipe select entity to refresh its options."""
    select_entity = hass.data.get(DOMAIN, {}).get(entry_id, {}).get("recipe_select")
    if select_entity is not None:
        select_entity.reload_options()
