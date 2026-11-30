"""Select platform for Coffee Recipe Manager — recipe picker."""
from __future__ import annotations

import logging
from collections import Counter
from typing import Any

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
ATTR_RECIPE_KEY = "recipe_key"


def recipe_option_labels(recipes: dict[str, dict[str, Any]]) -> dict[str, str]:
    """Map recipe keys to unique option labels.

    A recipe is shown by its name; recipes that share a name are shown as
    ``Name (key)`` so every option can be picked.
    """
    counts = Counter(recipe["name"] for recipe in recipes.values())
    labels: dict[str, str] = {}
    for key, recipe in recipes.items():
        name = recipe["name"]
        labels[key] = name if counts[name] == 1 else f"{name} ({key})"
    return labels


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
    """Dropdown to pick which recipe to brew; remembers the choice across restarts.

    The selection is tracked by recipe key, so renaming the selected recipe keeps
    it selected and recipes with the same name stay distinguishable.
    """

    _attr_translation_key = "recipe_select"
    _attr_icon = "mdi:coffee-outline"

    def __init__(self, entry: ConfigEntry, storage: RecipeStorage) -> None:
        super().__init__(entry)
        self._storage = storage
        self._attr_unique_id = f"{entry.entry_id}_recipe_select"
        self._selected_key: str | None = None

    async def async_added_to_hass(self) -> None:
        """Restore the last selected recipe if it still exists.

        The saved recipe key wins; the saved option label is the fallback (states
        written by older versions have no key).
        """
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is None:
            return
        recipes = self._storage.recipes
        key = last_state.attributes.get(ATTR_RECIPE_KEY)
        if key in recipes:
            self._selected_key = key
            return
        self._selected_key = self._key_for_label(last_state.state)

    # ------------------------------------------------------------------

    def reload_options(self) -> None:
        """Re-read recipe list from storage and refresh entity."""
        if self._selected_key not in self._storage.recipes:
            # Deleted: fall back to the first recipe for good.
            self._selected_key = None
        if self.hass is None:
            # Not added yet: the first state write will pick up the current recipes.
            return
        self.schedule_update_ha_state()

    def _labels(self) -> dict[str, str]:
        return recipe_option_labels(self._storage.recipes)

    def _key_for_label(self, label: str | None) -> str | None:
        if label is None or label == NO_RECIPES_OPTION:
            return None
        for key, key_label in self._labels().items():
            if key_label == label:
                return key
        return None

    @property
    def options(self) -> list[str]:
        labels = list(self._labels().values())
        if not labels:
            return [NO_RECIPES_OPTION]
        return labels

    @property
    def current_option(self) -> str | None:
        key = self.get_selected_key()
        if key is None:
            return NO_RECIPES_OPTION
        return self._labels()[key]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {ATTR_RECIPE_KEY: self.get_selected_key()}

    async def async_select_option(self, option: str) -> None:
        key = self._key_for_label(option)
        if key is not None:
            self._selected_key = key
        self.async_write_ha_state()

    def get_selected_key(self) -> str | None:
        """Return the key of the selected recipe (the first recipe if none is chosen)."""
        recipes = self._storage.recipes
        if self._selected_key in recipes:
            return self._selected_key
        return next(iter(recipes), None)
