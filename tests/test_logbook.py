"""Tests for the logbook descriptions."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.core import Event, HomeAssistant

from custom_components.coffee_recipe_manager.const import (
    DOMAIN,
    EVENT_RECIPE_COMPLETED,
    EVENT_RECIPE_FAILED,
    EVENT_RECIPE_STARTED,
)
from custom_components.coffee_recipe_manager.logbook import async_describe_events


async def test_logbook_descriptions(hass: HomeAssistant) -> None:
    """Started / completed / failed events get readable logbook messages."""
    described: dict[str, Callable[[Event], dict[str, Any]]] = {}

    def _describe(domain: str, event_type: str, func: Callable) -> None:
        assert domain == DOMAIN
        described[event_type] = func

    async_describe_events(hass, _describe)
    assert set(described) == {
        EVENT_RECIPE_STARTED,
        EVENT_RECIPE_COMPLETED,
        EVENT_RECIPE_FAILED,
    }

    started = described[EVENT_RECIPE_STARTED](Event(EVENT_RECIPE_STARTED, {"recipe": "Morning"}))
    assert started == {"name": "Coffee Recipe Manager", "message": "recipe 'Morning' started"}

    failed = described[EVENT_RECIPE_FAILED](
        Event(EVENT_RECIPE_FAILED, {"recipe": "Morning", "step": 2, "reason": "Timeout"})
    )
    assert failed["message"] == "recipe 'Morning' failed at step 2: Timeout"
