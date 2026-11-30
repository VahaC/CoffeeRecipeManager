"""Coffee Recipe Manager integration."""
from __future__ import annotations

import copy
import logging
from typing import Any

import voluptuous as vol
from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import (
    CONF_DRINK_OPTIONS,
    CONF_FAULT_SENSORS,
    CONF_MACHINE_DOUBLE_SWITCH,
    CONF_MACHINE_DRINK_SELECT,
    CONF_MACHINE_START_SWITCH,
    CONF_MAX_FAULT_WAIT,
    CONF_NOTIFY_SERVICE,
    CONF_RECIPES_FILE,
    DEFAULT_DRINK_SELECT,
    DEFAULT_FAULT_SENSORS,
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
from .storage import STEP_SCHEMA, RecipeStorage, recipe_key_from_name

_LOGGER = logging.getLogger(__name__)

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

NOTIFICATION_TITLE = "Coffee Recipe Manager"


def _opt(config: dict[str, Any], key: str, default: Any) -> Any:
    """Return config[key], treating a missing or cleared (None) option as not set."""
    value = config.get(key)
    return default if value is None else value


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
        if executor.on_state_change is not None:
            executor.on_state_change()

    storage.on_recipes_changed = _on_recipes_changed

    _report_storage_problems(hass, storage)

    # Register services (only once)
    if not hass.services.has_service(DOMAIN, SERVICE_BREW_RECIPE):
        _register_services(hass)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

    if unload_ok:
        data = hass.data[DOMAIN].pop(entry.entry_id, {})
        storage: RecipeStorage | None = data.get("storage")
        if storage is not None:
            storage.on_recipes_changed = None
        executor: RecipeExecutor | None = data.get("executor")
        if executor:
            await executor.abort()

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


def _report_storage_problems(hass: HomeAssistant, storage: RecipeStorage) -> str | None:
    """Notify about a broken recipes file or skipped recipes; return the message, if any."""
    lines: list[str] = []
    if storage.load_error:
        lines.append(f"The recipes file could not be loaded: {storage.load_error}")
    if storage.invalid_recipes:
        lines.append("These recipes were skipped because they are invalid:")
        lines.extend(
            f"- `{key}`: {reason}" for key, reason in storage.invalid_recipes.items()
        )
    if not lines:
        persistent_notification.async_dismiss(hass, f"{DOMAIN}_recipes_file")
        return None
    message = "\n".join(lines)
    _LOGGER.warning("Recipe file problems: %s", message)
    persistent_notification.async_create(
        hass,
        message,
        title=NOTIFICATION_TITLE,
        notification_id=f"{DOMAIN}_recipes_file",
    )
    return message


def _available_keys(storage: RecipeStorage) -> str:
    keys = storage.get_recipe_names()
    return ", ".join(keys) if keys else "(no recipes)"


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
                "Coffee Recipe Manager is not set up: no loaded config entry"
            )
        return entry_id, hass.data[DOMAIN][entry_id]

    def _require_recipe(storage: RecipeStorage, key: str) -> dict[str, Any]:
        recipe = storage.get_recipe(key)
        if not recipe:
            raise ServiceValidationError(
                f"Recipe '{key}' not found. Available keys: {_available_keys(storage)}"
            )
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
        _report_storage_problems(hass, storage)
        if storage.load_error:
            raise HomeAssistantError(
                f"Recipes file could not be loaded: {storage.load_error}"
            )
        _migrate_brew_count(data["executor"], storage)
        _LOGGER.info("Recipes reloaded")

    async def handle_add_recipe(call: ServiceCall) -> None:
        """Service: add_recipe - add or update a recipe via service call."""
        _, data = _entry_data()
        storage: RecipeStorage = data["storage"]
        entry_config = data["config"]

        recipe_name = call.data["name"]
        key = call.data.get("key") or recipe_key_from_name(recipe_name)
        if not key:
            raise ServiceValidationError(
                f"Cannot derive a recipe key from the name '{recipe_name}'. "
                "Pass an explicit 'key' (lowercase letters, digits and underscores)."
            )

        recipe = {
            "name": recipe_name,
            "description": call.data.get("description", ""),
            "steps": call.data["steps"],
        }

        # Validate drinks against configured list
        allowed = entry_config.get(CONF_DRINK_OPTIONS)
        if allowed:
            invalid = RecipeStorage.validate_drinks(recipe, allowed)
            if invalid:
                raise ServiceValidationError(
                    f"Recipe '{recipe_name}' uses drinks not configured for this machine: "
                    f"{', '.join(invalid)}. Allowed: {', '.join(allowed)}"
                )

        if not await storage.save_recipe(key, recipe):
            raise ServiceValidationError(
                f"Recipe '{recipe_name}' failed validation and was not saved; "
                "see the Home Assistant log for details"
            )
        _LOGGER.info("Recipe '%s' saved as '%s'", recipe_name, key)

    async def handle_delete_recipe(call: ServiceCall) -> None:
        """Service: delete_recipe."""
        _, data = _entry_data()
        storage: RecipeStorage = data["storage"]
        key = call.data["recipe_name"]
        if not await storage.delete_recipe(key):
            raise ServiceValidationError(
                f"Recipe '{key}' not found. Available keys: {_available_keys(storage)}"
            )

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
            msg = "No recipes found."
        else:
            msg = "\n\n".join(
                format_recipe(r, key, hass, heading="####") for key, r in recipes.items()
            )
        persistent_notification.async_create(
            hass, msg, title="Coffee Recipes", notification_id=f"{DOMAIN}_list"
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
            title="Coffee Recipe Detail",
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


def _get_first_entry_id(hass: HomeAssistant) -> str | None:
    entries = list(hass.data.get(DOMAIN, {}).keys())
    return entries[0] if entries else None


def _refresh_select(hass: HomeAssistant, entry_id: str) -> None:
    """Tell the recipe select entity to refresh its options."""
    select_entity = hass.data.get(DOMAIN, {}).get(entry_id, {}).get("recipe_select")
    if select_entity is not None:
        select_entity.reload_options()
