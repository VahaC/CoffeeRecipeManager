"""Shared entity base for Coffee Recipe Manager."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN


def recipe_manager_device_info(entry: ConfigEntry) -> DeviceInfo:
    """Return the device all entities of a config entry belong to."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name="Coffee Recipe Manager",
        manufacturer="VahaC",
        model="Recipe Manager",
        entry_type=DeviceEntryType.SERVICE,
    )


class CoffeeRecipeManagerEntity(Entity):
    """Base class: entity name scheme and device info shared by all platforms."""

    _attr_has_entity_name = True

    def __init__(self, entry: ConfigEntry) -> None:
        self._entry = entry
        self._attr_device_info = recipe_manager_device_info(entry)
