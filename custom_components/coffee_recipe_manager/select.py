"""Select platform for Coffee Recipe Manager — recipe picker."""
from __future__ import annotations

import logging

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import DOMAIN
from .entity import CoffeeRecipeManagerEntity
from .storage import RecipeStorage

_LOGGER = logging.getLogger(__name__)

NO_RECIPES_OPTION = "— no recipes —"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up select entities."""
    storage: RecipeStorage = hass.data[DOMAIN][entry.entry_id]["storage"]
    entity = CoffeeRecipeSelect(entry, storage)
    async_add_entities([entity])
    # Store reference so button + storage can notify it
    hass.data[DOMAIN][entry.entry_id]["recipe_select"] = entity


class CoffeeRecipeSelect(CoffeeRecipeManagerEntity, SelectEntity, RestoreEntity):
    """Dropdown to pick which recipe to brew; remembers the choice across restarts."""

    _attr_name = "Select Recipe"
    _attr_icon = "mdi:coffee-outline"

    def __init__(self, entry: ConfigEntry, storage: RecipeStorage) -> None:
        super().__init__(entry)
        self._storage = storage
        self._attr_unique_id = f"{entry.entry_id}_recipe_select"
        self._current_option: str | None = None

    async def async_added_to_hass(self) -> None:
        """Restore the last selected recipe if it still exists."""
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if (
            last_state is not None
            and last_state.state != NO_RECIPES_OPTION
            and last_state.state in self._recipe_names()
        ):
            self._current_option = last_state.state

    # ------------------------------------------------------------------

    def reload_options(self) -> None:
        """Re-read recipe list from storage and refresh entity."""
        if self.hass is None:
            # Not added yet: the first state write will pick up the current recipes.
            return
        self.schedule_update_ha_state()

    def _recipe_names(self) -> list[str]:
        return [r["name"] for r in self._storage.recipes.values()]

    @property
    def options(self) -> list[str]:
        names = self._recipe_names()
        if not names:
            return [NO_RECIPES_OPTION]
        return names

    @property
    def current_option(self) -> str | None:
        names = self.options
        if self._current_option in names:
            return self._current_option
        return names[0] if names else None

    async def async_select_option(self, option: str) -> None:
        self._current_option = option
        self.async_write_ha_state()

    def get_selected_key(self) -> str | None:
        """Return the recipe key matching the currently selected name."""
        target = self.current_option
        for key, data in self._storage.recipes.items():
            if data["name"] == target:
                return key
        return None
