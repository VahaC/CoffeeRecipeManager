"""Sensor platform for Coffee Recipe Manager."""
from __future__ import annotations

import logging

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    ATTR_BREW_COUNT,
    ATTR_CURRENT_STEP,
    ATTR_CURRENT_STEP_DRINK,
    ATTR_ERROR,
    ATTR_LAST_COMPLETED_AT,
    ATTR_LAST_RECIPE,
    ATTR_RECIPE_NAME,
    ATTR_TOTAL_STEPS,
    DOMAIN,
    EXECUTOR_COMPLETED,
    EXECUTOR_ERROR,
    EXECUTOR_IDLE,
    EXECUTOR_RUNNING,
    EXECUTOR_WAITING_FAULT_CLEAR,
)
from .entity import CoffeeRecipeManagerEntity
from .executor import RecipeExecutor
from .storage import RecipeStorage

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up sensor entities."""
    data = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [CoffeeRecipeStatusSensor(entry, data["executor"], data["storage"])]
    )


class CoffeeRecipeStatusSensor(CoffeeRecipeManagerEntity, SensorEntity):
    """Sensor showing current recipe execution status."""

    _attr_name = "Recipe Status"
    _attr_icon = "mdi:coffee-maker"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [
        EXECUTOR_IDLE,
        EXECUTOR_RUNNING,
        EXECUTOR_WAITING_FAULT_CLEAR,
        EXECUTOR_ERROR,
        EXECUTOR_COMPLETED,
    ]

    def __init__(
        self, entry: ConfigEntry, executor: RecipeExecutor, storage: RecipeStorage
    ) -> None:
        super().__init__(entry)
        self._executor = executor
        self._storage = storage
        self._attr_unique_id = f"{entry.entry_id}_recipe_status"

    async def async_added_to_hass(self) -> None:
        """Start receiving executor state pushes."""
        await super().async_added_to_hass()
        self._executor.on_state_change = self._push_update

    async def async_will_remove_from_hass(self) -> None:
        """Detach from the executor."""
        if self._executor.on_state_change == self._push_update:
            self._executor.on_state_change = None
        await super().async_will_remove_from_hass()

    @callback
    def _push_update(self) -> None:
        """Called by executor (in the event loop) when its state changes."""
        if self.hass is None:
            return
        self.async_write_ha_state()

    @property
    def native_value(self) -> str:
        return self._executor.status

    @property
    def extra_state_attributes(self) -> dict:
        return {
            ATTR_RECIPE_NAME: self._executor.current_recipe,
            ATTR_CURRENT_STEP: self._executor.current_step,
            ATTR_CURRENT_STEP_DRINK: self._executor.current_step_drink,
            ATTR_TOTAL_STEPS: self._executor.total_steps,
            ATTR_ERROR: self._executor.error,
            ATTR_LAST_RECIPE: self._executor.last_recipe,
            ATTR_LAST_COMPLETED_AT: self._executor.last_completed_at,
            ATTR_BREW_COUNT: self._brew_count_by_name(),
        }

    def _brew_count_by_name(self) -> dict[str, int]:
        """Brew counts under the recipes' current names.

        Counts are stored by recipe key so a rename keeps them; a key without a
        recipe (deleted since) is shown as is.
        """
        counts: dict[str, int] = {}
        for key, count in self._executor.brew_count.items():
            recipe = self._storage.get_recipe(key)
            name = (recipe or {}).get("name") or key
            counts[name] = counts.get(name, 0) + count
        return counts
