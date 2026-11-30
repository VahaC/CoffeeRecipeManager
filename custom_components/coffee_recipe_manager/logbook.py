"""Logbook support for Coffee Recipe Manager."""
from __future__ import annotations

from homeassistant.core import HomeAssistant, callback

from .const import (
    DOMAIN,
    EVENT_RECIPE_COMPLETED,
    EVENT_RECIPE_FAILED,
    EVENT_RECIPE_STARTED,
)

LOGBOOK_NAME = "Coffee Recipe Manager"


def async_describe_events(
    hass: HomeAssistant,
    async_describe_event,
) -> None:
    """Describe logbook events so recipe runs and error reasons appear in the activity log."""

    @callback
    def async_describe_recipe_started(event) -> dict:
        recipe = event.data.get("recipe", "unknown")
        return {"name": LOGBOOK_NAME, "message": f"recipe '{recipe}' started"}

    @callback
    def async_describe_recipe_completed(event) -> dict:
        recipe = event.data.get("recipe", "unknown")
        return {"name": LOGBOOK_NAME, "message": f"recipe '{recipe}' completed"}

    @callback
    def async_describe_recipe_failed(event) -> dict:
        data = event.data
        recipe = data.get("recipe", "unknown")
        step = data.get("step", "?")
        reason = data.get("reason", "unknown error")
        return {
            "name": LOGBOOK_NAME,
            "message": f"recipe '{recipe}' failed at step {step}: {reason}",
        }

    async_describe_event(DOMAIN, EVENT_RECIPE_STARTED, async_describe_recipe_started)
    async_describe_event(DOMAIN, EVENT_RECIPE_COMPLETED, async_describe_recipe_completed)
    async_describe_event(DOMAIN, EVENT_RECIPE_FAILED, async_describe_recipe_failed)
