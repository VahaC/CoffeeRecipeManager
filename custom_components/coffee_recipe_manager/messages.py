"""Runtime texts (notifications, failure reasons, logbook lines) in the user's language.

The texts live in the translation files, under the top-level "exceptions" section
(key -> {"message": text}), so en.json / uk.json stay the single source of truth.
Home Assistant loads that section for every set-up integration and keeps it in
memory; message() only reads that cache, so it never does I/O in the event loop.
"""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import translation

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

CATEGORY = "exceptions"
FALLBACK_LANGUAGE = "en"


def _languages(hass: HomeAssistant) -> list[str]:
    """Return the instance language and English, without duplicates."""
    return list(dict.fromkeys((hass.config.language or FALLBACK_LANGUAGE, FALLBACK_LANGUAGE)))


async def async_load_messages(hass: HomeAssistant) -> None:
    """Make sure the texts of the instance language and English are cached.

    Home Assistant loads them when the integration is set up and again when the
    language changes; this covers code that runs without a set-up config entry.
    The files are read in the executor, and only once per language.
    """
    for language in _languages(hass):
        await translation.async_get_translations(hass, language, CATEGORY, [DOMAIN])


@callback
def message(hass: HomeAssistant, key: str, /, **placeholders: Any) -> str:
    """Return the text *key* in the instance language, falling back to English.

    Placeholders are filled with str() of the given values (hass and key are
    positional-only, so a text can have a placeholder named "key"). When the
    text is not cached at all (translations not loaded), the key itself is
    returned.
    """
    lookup = f"component.{DOMAIN}.{CATEGORY}.{key}.message"
    text: str | None = None
    for language in _languages(hass):
        cached = translation.async_get_cached_translations(hass, language, CATEGORY, DOMAIN)
        if text := cached.get(lookup):
            break
    if not text:
        _LOGGER.debug("No text for message key %s", key)
        text = key
    if not placeholders:
        return text
    try:
        return text.format(**{name: str(value) for name, value in placeholders.items()})
    except (KeyError, IndexError, ValueError):
        _LOGGER.warning("Message %s has unexpected placeholders: %s", key, text)
        return text
