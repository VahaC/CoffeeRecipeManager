"""Tests for serving the bundled Lovelace card and loading it into the frontend."""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from http import HTTPStatus
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL, UrlManager
from homeassistant.components.http import HomeAssistantHTTP
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_COMPONENT_LOADED
from homeassistant.core import HomeAssistant
from homeassistant.setup import ATTR_COMPONENT
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.coffee_recipe_manager import card as card_module
from custom_components.coffee_recipe_manager.card import async_register_card

from .conftest import FakeMachine

COMPONENT = Path(card_module.__file__).parent
CARD_URL = "/coffee_recipe_manager/coffee-recipe-card.js"
CARD_SOURCE = "// Coffee Recipe card (test copy)\n"


def _manifest_version() -> str:
    return json.loads((COMPONENT / "manifest.json").read_text(encoding="utf-8"))["version"]


def _versioned_url() -> str:
    return f"{CARD_URL}?v={_manifest_version()}"


@pytest.fixture
def card_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Serve a test copy, so the tests do not depend on the real card file."""
    path = tmp_path / "coffee-recipe-card.js"
    path.write_text(CARD_SOURCE, encoding="utf-8")
    monkeypatch.setattr(card_module, "CARD_PATH", path)
    return path


def _extra_module_urls(
    hass: HomeAssistant, changes: list[tuple[str, str]] | None = None
) -> UrlManager:
    """Create the list of extra JS modules like the frontend's setup does."""

    def _on_change(change: str, url: str) -> None:
        if changes is not None:
            changes.append((change, url))

    manager = UrlManager(_on_change, [])
    hass.data[DATA_EXTRA_MODULE_URL] = manager
    return manager


@pytest.fixture
def no_http_server() -> Iterator[None]:
    """Keep http from binding a port (it starts once the frontend is loaded)."""
    with patch.object(HomeAssistantHTTP, "start", AsyncMock()):
        yield


@pytest.fixture
def frontend_changes() -> list[tuple[str, str]]:
    """Every (change, url) the frontend was told about."""
    return []


@pytest.fixture
def frontend_loaded(
    hass: HomeAssistant, no_http_server: None, frontend_changes: list[tuple[str, str]]
) -> UrlManager:
    """Make the frontend look set up (its package is not installed in the test image)."""
    manager = _extra_module_urls(hass, frontend_changes)
    hass.config.components.add("frontend")
    return manager


async def test_card_served_and_registered_once(
    hass: HomeAssistant,
    machine: FakeMachine,
    sample_recipes: Path,
    config_entry: MockConfigEntry,
    card_file: Path,
    frontend_loaded: UrlManager,
    frontend_changes: list[tuple[str, str]],
    hass_client_no_auth,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The card is served and added to the frontend once, whatever the entry does."""
    original = HomeAssistantHTTP.async_register_static_paths
    registered: list[str] = []

    async def _spy(self: HomeAssistantHTTP, configs) -> None:
        registered.extend(config.url_path for config in configs)
        await original(self, configs)

    with patch.object(HomeAssistantHTTP, "async_register_static_paths", _spy):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
        assert frontend_loaded.urls == {_versioned_url()}

        # Reloading, unloading and setting up again registers nothing twice.
        assert await hass.config_entries.async_reload(config_entry.entry_id)
        assert await hass.config_entries.async_reload(config_entry.entry_id)
        assert await hass.config_entries.async_unload(config_entry.entry_id)
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.LOADED
    assert registered.count(CARD_URL) == 1
    assert frontend_changes == [("added", _versioned_url())]
    assert frontend_loaded.urls == {_versioned_url()}
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]

    client = await hass_client_no_auth()
    response = await client.get(_versioned_url())
    assert response.status == HTTPStatus.OK
    assert await response.text() == CARD_SOURCE
    assert "javascript" in response.headers["Content-Type"]
    # Not cached for weeks: a replaced file is picked up without a new version.
    assert "max-age" not in response.headers.get("Cache-Control", "")


async def test_card_added_when_frontend_loads_later(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    card_file: Path,
    no_http_server: None,
) -> None:
    """Without the frontend the integration sets up; the card follows the frontend."""
    assert setup_integration.state is ConfigEntryState.LOADED
    assert DATA_EXTRA_MODULE_URL not in hass.data

    manager = _extra_module_urls(hass)
    hass.config.components.add("frontend")
    hass.bus.async_fire(EVENT_COMPONENT_LOADED, {ATTR_COMPONENT: "frontend"})
    await hass.async_block_till_done()
    assert manager.urls == {_versioned_url()}


async def test_missing_card_file_does_not_fail_setup(
    hass: HomeAssistant,
    machine: FakeMachine,
    sample_recipes: Path,
    config_entry: MockConfigEntry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    frontend_loaded: UrlManager,
    hass_client_no_auth,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A missing card file is logged; the integration works without the card."""
    missing = tmp_path / "gone" / "coffee-recipe-card.js"
    monkeypatch.setattr(card_module, "CARD_PATH", missing)

    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.LOADED
    assert hass.services.has_service("coffee_recipe_manager", "brew_recipe")
    assert frontend_loaded.urls == set()
    errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1
    assert str(missing) in errors[0]
    assert "is missing" in errors[0]

    client = await hass_client_no_auth()
    response = await client.get(CARD_URL)
    assert response.status == HTTPStatus.NOT_FOUND


@pytest.mark.parametrize(
    "failing",
    [
        "homeassistant.components.http.HomeAssistantHTTP.async_register_static_paths",
        "custom_components.coffee_recipe_manager.card.async_get_integration",
        "custom_components.coffee_recipe_manager.card.add_extra_js_url",
    ],
    ids=["static_path", "integration_version", "extra_js_url"],
)
async def test_card_registration_failure_does_not_fail_setup(
    hass: HomeAssistant,
    machine: FakeMachine,
    sample_recipes: Path,
    config_entry: MockConfigEntry,
    card_file: Path,
    frontend_loaded: UrlManager,
    caplog: pytest.LogCaptureFixture,
    failing: str,
) -> None:
    """Whatever breaks while registering the card, the integration still sets up."""
    with patch(failing, side_effect=RuntimeError("card trouble")):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.LOADED
    assert hass.services.has_service("coffee_recipe_manager", "brew_recipe")
    assert hass.states.get("sensor.coffee_recipe_manager_recipe_status").state == "idle"
    assert frontend_loaded.urls == set()
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1
    assert "The Coffee Recipe card could not be registered" in errors[0].getMessage()
    assert "card trouble" in str(errors[0].exc_info[1])


async def test_register_card_without_http(
    hass: HomeAssistant, card_file: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Without the http integration the card is skipped with a clear error."""
    assert hass.http is None
    manager = _extra_module_urls(hass)
    await async_register_card(hass)
    await hass.async_block_till_done()
    assert manager.urls == set()
    assert "http integration is not loaded" in caplog.text


def test_card_path_is_inside_the_integration() -> None:
    """The served file is the one shipped in the integration's frontend folder."""
    assert card_module.CARD_PATH == COMPONENT / "frontend" / "coffee-recipe-card.js"
    assert card_module.CARD_URL == CARD_URL


def test_card_version_matches_the_integration() -> None:
    """The version the card prints in the browser console is the manifest version."""
    source = card_module.CARD_PATH.read_text(encoding="utf-8")
    versions = re.findall(
        r"""^\s*const\s+CARD_VERSION\s*=\s*["']([^"']+)["']""", source, re.MULTILINE
    )
    assert len(versions) == 1, "expected exactly one CARD_VERSION constant in the card"
    assert versions[0] == _manifest_version()
