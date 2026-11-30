"""Logic shared by the services, the options flow and the card API."""
from __future__ import annotations

import logging
from typing import Any, NoReturn

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .const import (
    CONF_AUXILIARY_SWITCHES,
    CONF_DRINK_OPTIONS,
    CONF_MACHINE_DRINK_SELECT,
    DEFAULT_AUXILIARY_SWITCHES,
    DOMAIN,
    DRINK_OPTIONS,
)
from .storage import RecipeFileError, RecipeKeyInUseError, RecipeStorage

_LOGGER = logging.getLogger(__name__)


def loaded_entry(hass: HomeAssistant) -> tuple[str, dict[str, Any]] | None:
    """Return (entry id, runtime data) of the loaded config entry, None without one."""
    for entry_id, data in hass.data.get(DOMAIN, {}).items():
        return entry_id, data
    return None


def machine_drink_options(hass: HomeAssistant, entity_id: str | None) -> list[str]:
    """Return drink options from the machine's select entity, falling back to DRINK_OPTIONS."""
    if entity_id:
        state = hass.states.get(entity_id)
        if state:
            opts = state.attributes.get("options", [])
            if opts:
                return list(opts)
    return list(DRINK_OPTIONS)


def configured_drinks(hass: HomeAssistant, config: dict[str, Any]) -> list[str]:
    """Return the drinks a recipe step can pick: the configured list, else the machine's."""
    drinks = config.get(CONF_DRINK_OPTIONS)
    if drinks:
        return list(drinks)
    return machine_drink_options(hass, config.get(CONF_MACHINE_DRINK_SELECT))


def drink_options_entity(config: dict[str, Any]) -> str | None:
    """Return the entity whose state configured_drinks() depends on.

    None when a drink list is configured: no entity state is read then.
    """
    if config.get(CONF_DRINK_OPTIONS):
        return None
    return config.get(CONF_MACHINE_DRINK_SELECT) or None


def configured_auxiliary_switches(config: dict[str, Any]) -> list[str]:
    """Return the auxiliary switches a recipe step offers (defaults when never set)."""
    switches = config.get(CONF_AUXILIARY_SWITCHES)
    if switches is None:
        switches = DEFAULT_AUXILIARY_SWITCHES
    return [str(entity_id) for entity_id in switches]


def raise_file_error(err: RecipeFileError) -> NoReturn:
    """Raise the translated error for a recipes file that was not written."""
    raise HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="recipes_file_error",
        translation_placeholders={"error": str(err)},
    ) from err


async def async_store_recipe(
    data: dict[str, Any], key: str, recipe: dict[str, Any], *, create: bool = False
) -> None:
    """Check a recipe against the configured drinks and write it to the recipes file.

    *data* is the runtime data of the config entry. With *create* the key must
    not be in use yet; otherwise a recipe with that key is replaced.

    Raises ServiceValidationError (the recipe is refused) or HomeAssistantError
    (the file could not be written), both with a translated message.
    """
    storage: RecipeStorage = data["storage"]
    name = recipe["name"]

    allowed = data["config"].get(CONF_DRINK_OPTIONS)
    if allowed:
        invalid = RecipeStorage.validate_drinks(recipe, allowed)
        if invalid:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="drinks_not_configured",
                translation_placeholders={
                    "name": name,
                    "drinks": ", ".join(str(drink) for drink in invalid),
                    "allowed": ", ".join(allowed),
                },
            )

    try:
        saved = await storage.save_recipe(key, recipe, create=create)
    except RecipeKeyInUseError as err:
        if err.existing_name is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="recipe_key_invalid_in_file",
                translation_placeholders={"name": name, "key": key},
            ) from err
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="recipe_exists",
            translation_placeholders={
                "name": name,
                "key": key,
                "existing": err.existing_name,
            },
        ) from err
    except RecipeFileError as err:
        raise_file_error(err)
    if not saved:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="recipe_invalid",
            translation_placeholders={"name": name},
        )
    _LOGGER.info("Recipe '%s' saved as '%s'", name, key)
