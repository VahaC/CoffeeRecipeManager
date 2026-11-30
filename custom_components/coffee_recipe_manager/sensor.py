"""Sensor platform for Coffee Recipe Manager."""
from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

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

ATTR_RECIPE = "recipe"


class _ExecutorStateDispatcher:
    """Fan out the executor's single ``on_state_change`` slot to several sensors.

    Installed in the slot while at least one sensor is registered; the slot is
    reset to None when the last one goes away.
    """

    def __init__(self, executor: RecipeExecutor) -> None:
        self._executor = executor
        self._callbacks: list[Callable[[], None]] = []

    def __call__(self) -> None:
        for cb in list(self._callbacks):
            cb()

    def add(self, cb: Callable[[], None]) -> None:
        self._callbacks.append(cb)
        self._executor.on_state_change = self

    def remove(self, cb: Callable[[], None]) -> bool:
        """Unregister a callback; return True when none are left."""
        if cb in self._callbacks:
            self._callbacks.remove(cb)
        if self._callbacks:
            return False
        if self._executor.on_state_change is self:
            self._executor.on_state_change = None
        return True


_DISPATCHERS: dict[RecipeExecutor, _ExecutorStateDispatcher] = {}


def _subscribe(executor: RecipeExecutor, cb: Callable[[], None]) -> None:
    dispatcher = _DISPATCHERS.get(executor)
    if dispatcher is None:
        dispatcher = _DISPATCHERS[executor] = _ExecutorStateDispatcher(executor)
    dispatcher.add(cb)


def _unsubscribe(executor: RecipeExecutor, cb: Callable[[], None]) -> None:
    dispatcher = _DISPATCHERS.get(executor)
    if dispatcher is not None and dispatcher.remove(cb):
        del _DISPATCHERS[executor]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up sensor entities."""
    data = hass.data[DOMAIN][entry.entry_id]
    executor: RecipeExecutor = data["executor"]
    async_add_entities(
        [
            CoffeeRecipeStatusSensor(entry, executor, data["storage"]),
            CoffeeLastBrewSensor(entry, executor),
            CoffeeTotalBrewsSensor(entry, executor),
        ]
    )


class _ExecutorPushedSensor(CoffeeRecipeManagerEntity, SensorEntity):
    """Base for sensors that the executor pushes state changes to."""

    def __init__(self, entry: ConfigEntry, executor: RecipeExecutor) -> None:
        super().__init__(entry)
        self._executor = executor

    async def async_added_to_hass(self) -> None:
        """Start receiving executor state pushes."""
        await super().async_added_to_hass()
        _subscribe(self._executor, self._push_update)

    async def async_will_remove_from_hass(self) -> None:
        """Detach from the executor."""
        _unsubscribe(self._executor, self._push_update)
        await super().async_will_remove_from_hass()

    @callback
    def _push_update(self) -> None:
        """Called by executor (in the event loop) when its state changes."""
        if self.hass is None:
            return
        self.async_write_ha_state()


class CoffeeRecipeStatusSensor(_ExecutorPushedSensor):
    """Sensor showing current recipe execution status."""

    _attr_translation_key = "recipe_status"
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
        super().__init__(entry, executor)
        self._storage = storage
        self._attr_unique_id = f"{entry.entry_id}_recipe_status"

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


class CoffeeLastBrewSensor(_ExecutorPushedSensor):
    """Timestamp of the last completed recipe."""

    _attr_translation_key = "last_brew"
    _attr_icon = "mdi:coffee-to-go"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, entry: ConfigEntry, executor: RecipeExecutor) -> None:
        super().__init__(entry, executor)
        self._attr_unique_id = f"{entry.entry_id}_last_brew"

    @property
    def native_value(self) -> datetime | None:
        value = self._executor.last_completed_at
        if not value:
            return None
        parsed = dt_util.parse_datetime(value)
        if parsed is None:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {ATTR_RECIPE: self._executor.last_recipe}


class CoffeeTotalBrewsSensor(_ExecutorPushedSensor):
    """Number of recipes completed so far, over all recipes."""

    _attr_translation_key = "total_brews"
    _attr_icon = "mdi:counter"
    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    def __init__(self, entry: ConfigEntry, executor: RecipeExecutor) -> None:
        super().__init__(entry, executor)
        self._attr_unique_id = f"{entry.entry_id}_total_brews"

    @property
    def native_value(self) -> int:
        return sum(self._executor.brew_count.values())
