"""Tests for the Repairs issues about the recipes file."""
from __future__ import annotations

from pathlib import Path

import pytest
from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.coffee_recipe_manager.const import DOMAIN

from .conftest import RECIPES_FILE, FakeMachine

FILE_ISSUE = "recipes_file_unreadable"
INVALID_ISSUE = "invalid_recipes"

INVALID_RECIPE_YAML = """\
recipes:
  good:
    name: Good
    steps:
      - drink: Espresso
  bad:
    name: Bad
    steps: []
"""

GOOD_YAML = "recipes:\n  solo:\n    name: Solo\n    steps:\n      - drink: Espresso\n"


def _issue(hass: HomeAssistant, issue_id: str) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, issue_id)


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_broken_file_issue_at_setup(
    hass: HomeAssistant, machine: FakeMachine, recipes_path: Path, config_entry
) -> None:
    """An unreadable file is an error issue naming the file and the parse error."""
    recipes_path.write_text("recipes: [broken\n", encoding="utf-8")
    await _setup(hass, config_entry)

    issue = _issue(hass, FILE_ISSUE)
    assert issue is not None
    assert issue.severity is ir.IssueSeverity.ERROR
    assert not issue.is_fixable
    assert issue.translation_key == FILE_ISSUE
    placeholders = issue.translation_placeholders
    assert placeholders["file"] == RECIPES_FILE
    assert placeholders["path"] == str(recipes_path)
    assert "expected ',' or ']'" in placeholders["error"]
    assert not placeholders["error"].startswith("Cannot read")
    assert _issue(hass, INVALID_ISSUE) is None


async def test_invalid_recipes_issue_at_setup_and_add_recipe_clears_it(
    hass: HomeAssistant, machine: FakeMachine, recipes_path: Path, config_entry
) -> None:
    """Skipped recipes are a warning issue; saving a valid one under the key clears it."""
    recipes_path.write_text(INVALID_RECIPE_YAML, encoding="utf-8")
    await _setup(hass, config_entry)

    issue = _issue(hass, INVALID_ISSUE)
    assert issue is not None
    assert issue.severity is ir.IssueSeverity.WARNING
    assert not issue.is_fixable
    assert issue.translation_placeholders["count"] == "1"
    assert issue.translation_placeholders["recipes"].startswith("- `bad`: ")
    assert _issue(hass, FILE_ISSUE) is None

    await hass.services.async_call(
        DOMAIN,
        "add_recipe",
        {"name": "Bad", "key": "bad", "steps": [{"drink": "Espresso"}]},
        blocking=True,
    )
    assert _issue(hass, INVALID_ISSUE) is None


async def test_issue_cleared_after_fix_and_reload(
    hass: HomeAssistant, machine: FakeMachine, recipes_path: Path, config_entry
) -> None:
    """Fixing the file and running reload_recipes removes the issue."""
    recipes_path.write_text("recipes: [broken\n", encoding="utf-8")
    await _setup(hass, config_entry)
    assert _issue(hass, FILE_ISSUE) is not None

    recipes_path.write_text(GOOD_YAML, encoding="utf-8")
    await hass.services.async_call(DOMAIN, "reload_recipes", {}, blocking=True)
    assert _issue(hass, FILE_ISSUE) is None
    assert _issue(hass, INVALID_ISSUE) is None


async def test_hand_edit_found_by_options_flow(
    hass: HomeAssistant, setup_integration: MockConfigEntry, sample_recipes: Path
) -> None:
    """Opening recipe management re-reads a hand-edited file and updates the issues."""
    sample_recipes.write_text("recipes: [broken and longer\n", encoding="utf-8")
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "recipes_menu"}
    )
    assert result["reason"] == "recipes_file_error"
    assert _issue(hass, FILE_ISSUE) is not None

    # Fixed by hand again: the next visit to the menu clears it.
    sample_recipes.write_text(INVALID_RECIPE_YAML, encoding="utf-8")
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "recipes_menu"}
    )
    assert _issue(hass, FILE_ISSUE) is None
    assert _issue(hass, INVALID_ISSUE) is not None


async def test_hand_edit_found_by_save(
    hass: HomeAssistant, setup_integration: MockConfigEntry, sample_recipes: Path
) -> None:
    """A save that finds a broken hand edit reports it and raises a clear error."""
    sample_recipes.write_text("recipes: [broken and longer\n", encoding="utf-8")
    with pytest.raises(HomeAssistantError, match="was not changed"):
        await hass.services.async_call(
            DOMAIN,
            "add_recipe",
            {"name": "New", "steps": [{"drink": "Espresso"}]},
            blocking=True,
        )
    assert _issue(hass, FILE_ISSUE) is not None


async def test_issues_removed_on_unload(
    hass: HomeAssistant, machine: FakeMachine, recipes_path: Path, config_entry
) -> None:
    """Unloading the entry removes its issues."""
    recipes_path.write_text(INVALID_RECIPE_YAML, encoding="utf-8")
    await _setup(hass, config_entry)
    assert _issue(hass, INVALID_ISSUE) is not None

    assert await hass.config_entries.async_unload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert _issue(hass, INVALID_ISSUE) is None
    assert _issue(hass, FILE_ISSUE) is None


async def test_legacy_notification_dismissed(
    hass: HomeAssistant, machine: FakeMachine, recipes_path: Path, config_entry
) -> None:
    """The persistent notification of older versions is removed and not created again."""
    persistent_notification.async_create(
        hass, "old", notification_id=f"{DOMAIN}_recipes_file"
    )
    recipes_path.write_text(INVALID_RECIPE_YAML, encoding="utf-8")
    await _setup(hass, config_entry)
    notifications = persistent_notification._async_get_or_create_notifications(hass)
    assert f"{DOMAIN}_recipes_file" not in notifications
    assert _issue(hass, INVALID_ISSUE) is not None
