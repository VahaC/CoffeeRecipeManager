"""Serve the bundled Lovelace card and load it into the frontend."""
from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration
from homeassistant.setup import async_when_setup

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

CARD_FILENAME = "coffee-recipe-card.js"
CARD_URL = f"/{DOMAIN}/{CARD_FILENAME}"
CARD_PATH = Path(__file__).parent / "frontend" / CARD_FILENAME


_NOT_REGISTERED = (
    "The Coffee Recipe card could not be registered; "
    "the integration works without it"
)


async def async_register_card(hass: HomeAssistant) -> None:
    """Serve the card's JavaScript and make the frontend load it.

    Call it once per Home Assistant run (from async_setup): a static path
    cannot be registered twice. The card is an extra, so nothing here raises:
    a problem is logged and the integration works without the card.
    """
    try:
        await _async_register_card(hass)
    except Exception:  # noqa: BLE001
        _LOGGER.exception(_NOT_REGISTERED)


async def _async_register_card(hass: HomeAssistant) -> None:
    """Register the card; may raise (see async_register_card)."""
    if hass.http is None:
        _LOGGER.error(
            "The Coffee Recipe card is not available: the http integration is not loaded"
        )
        return
    if not await hass.async_add_executor_job(CARD_PATH.is_file):
        _LOGGER.error(
            "The Coffee Recipe card is not available: %s is missing. "
            "Reinstall the integration to restore the file",
            CARD_PATH,
        )
        return

    integration = await async_get_integration(hass, DOMAIN)
    url = f"{CARD_URL}?v={integration.version}"

    await hass.http.async_register_static_paths(
        # No long-lived cache headers: the browser revalidates the file, so a
        # replaced file is picked up even when the version did not change.
        [StaticPathConfig(CARD_URL, str(CARD_PATH), cache_headers=False)]
    )

    async def _add_to_frontend(hass: HomeAssistant, component: str) -> None:
        try:
            add_extra_js_url(hass, url)
        except Exception:  # noqa: BLE001
            _LOGGER.exception(_NOT_REGISTERED)
            return
        _LOGGER.debug("Coffee Recipe card registered as %s", url)

    # Runs now when the frontend is loaded (the normal case: it is an
    # after-dependency), otherwise as soon as it gets loaded.
    async_when_setup(hass, "frontend", _add_to_frontend)
