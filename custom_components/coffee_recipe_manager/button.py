"""Button platform for Coffee Recipe Manager — brew & abort."""
from __future__ import annotations

import logging

from homeassistant.components import persistent_notification
from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import CoffeeRecipeManagerEntity
from .executor import RecipeExecutor
from .formatting import format_recipe
from .storage import RecipeStorage

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up button entities."""
    executor: RecipeExecutor = hass.data[DOMAIN][entry.entry_id]["executor"]
    storage: RecipeStorage = hass.data[DOMAIN][entry.entry_id]["storage"]
    async_add_entities([
        CoffeeBrewButton(entry, hass, executor, storage),
        CoffeeAbortButton(entry, executor),
        CoffeeViewRecipeButton(entry, hass, storage),
        CoffeeEditRecipeButton(entry, hass),
    ])


# ---------------------------------------------------------------------------

class CoffeeBrewButton(CoffeeRecipeManagerEntity, ButtonEntity):
    """Button that starts the recipe chosen in the Select entity."""

    _attr_name = "Brew Selected Recipe"
    _attr_icon = "mdi:play-circle"

    def __init__(
        self,
        entry: ConfigEntry,
        hass: HomeAssistant,
        executor: RecipeExecutor,
        storage: RecipeStorage,
    ) -> None:
        super().__init__(entry)
        self._hass = hass
        self._executor = executor
        self._storage = storage
        self._attr_unique_id = f"{entry.entry_id}_brew_button"

    async def async_press(self) -> None:
        """Start the selected recipe."""
        select_entity = self._hass.data[DOMAIN][self._entry.entry_id].get("recipe_select")
        if select_entity is None:
            _LOGGER.error("Recipe select entity not found")
            return

        key = select_entity.get_selected_key()
        if not key:
            _LOGGER.warning("No recipe selected")
            return

        recipe = self._storage.get_recipe(key)
        if not recipe:
            _LOGGER.error("Recipe key '%s' not found in storage", key)
            return

        _LOGGER.info("Brew button pressed: starting recipe '%s'", key)
        await self._executor.brew(recipe["name"], recipe["steps"], recipe_key=key)


class CoffeeViewRecipeButton(CoffeeRecipeManagerEntity, ButtonEntity):
    """Button that shows the selected recipe's details in a notification."""

    _attr_name = "View Selected Recipe"
    _attr_icon = "mdi:text-box-search-outline"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        entry: ConfigEntry,
        hass: HomeAssistant,
        storage: RecipeStorage,
    ) -> None:
        super().__init__(entry)
        self._hass = hass
        self._storage = storage
        self._attr_unique_id = f"{entry.entry_id}_view_recipe_button"

    async def async_press(self) -> None:
        """Show selected recipe details as a persistent notification."""
        select_entity = self._hass.data[DOMAIN][self._entry.entry_id].get("recipe_select")
        key = select_entity.get_selected_key() if select_entity else None

        if not key:
            persistent_notification.async_create(
                self._hass, "No recipe selected.",
                title="Coffee Recipe Manager", notification_id=f"{DOMAIN}_view",
            )
            return

        recipe = self._storage.get_recipe(key)
        if not recipe:
            persistent_notification.async_create(
                self._hass, f"Recipe `{key}` not found.",
                title="Coffee Recipe Manager", notification_id=f"{DOMAIN}_view",
            )
            return

        persistent_notification.async_create(
            self._hass,
            format_recipe(recipe, hass=self._hass),
            title=f"Recipe: {recipe['name']}",
            notification_id=f"{DOMAIN}_view",
        )


# ---------------------------------------------------------------------------

class CoffeeEditRecipeButton(CoffeeRecipeManagerEntity, ButtonEntity):
    """Button that sends a persistent notification with a link to the recipe editor."""

    _attr_name = "Edit Recipes"
    _attr_icon = "mdi:pencil-box"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry: ConfigEntry, hass: HomeAssistant) -> None:
        super().__init__(entry)
        self._hass = hass
        self._attr_unique_id = f"{entry.entry_id}_edit_recipe_button"

    async def async_press(self) -> None:
        """Create a notification with a deep-link to the integration's config page."""
        path = f"/config/integrations/integration/{DOMAIN}"
        persistent_notification.async_create(
            self._hass,
            (
                "Tap the link below to open the recipe editor:\n\n"
                f"[✏️ Open Recipe Editor]({path})"
            ),
            title="Coffee Recipe Manager",
            notification_id=f"{DOMAIN}_edit_shortcut",
        )


# ---------------------------------------------------------------------------

class CoffeeAbortButton(CoffeeRecipeManagerEntity, ButtonEntity):
    """Button that aborts the currently running recipe."""

    _attr_name = "Abort Recipe"
    _attr_icon = "mdi:stop-circle"

    def __init__(self, entry: ConfigEntry, executor: RecipeExecutor) -> None:
        super().__init__(entry)
        self._executor = executor
        self._attr_unique_id = f"{entry.entry_id}_abort_button"

    async def async_press(self) -> None:
        """Abort current recipe."""
        _LOGGER.info("Abort button pressed")
        await self._executor.abort()
