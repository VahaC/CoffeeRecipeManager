"""Tests for the scheduled brew automation blueprint shipped in blueprints/."""
from __future__ import annotations

import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA
from homeassistant.components.blueprint import Blueprint
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from homeassistant.util import yaml as yaml_util
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
    async_mock_service,
)

from custom_components.coffee_recipe_manager.const import DOMAIN

BLUEPRINT_RELATIVE_PATH = "coffee_recipe_manager/scheduled_brew.yaml"
BLUEPRINT_FILE = (
    Path(__file__).resolve().parents[1] / "blueprints" / "automation" / BLUEPRINT_RELATIVE_PATH
)
AUTOMATION_ENTITY = "automation.scheduled_coffee"
GUEST_SWITCH = "input_boolean.guest_mode"


def _load_blueprint() -> Blueprint:
    """Load the file the way Home Assistant's blueprint loader does."""
    return Blueprint(
        yaml_util.load_yaml_dict(str(BLUEPRINT_FILE)),
        path=BLUEPRINT_RELATIVE_PATH,
        expected_domain="automation",
        schema=AUTOMATION_BLUEPRINT_SCHEMA,
    )


def test_blueprint_validates() -> None:
    """The blueprint passes the automation blueprint schema and the version check."""
    blueprint = _load_blueprint()

    assert blueprint.domain == "automation"
    assert blueprint.validate() is None
    assert set(blueprint.inputs) == {"recipe_key", "brew_time", "weekdays", "extra_conditions"}
    assert blueprint.metadata["source_url"].endswith(
        "/blob/main/blueprints/automation/" + BLUEPRINT_RELATIVE_PATH
    )
    assert blueprint.data["mode"] == "single"

    actions = blueprint.data["actions"]
    assert len(actions) == 1
    assert actions[0]["action"] == f"{DOMAIN}.brew_recipe"
    recipe_input = actions[0]["data"]["recipe_name"]
    assert isinstance(recipe_input, yaml_util.Input)
    assert recipe_input.name == "recipe_key"


async def _setup_automation(hass: HomeAssistant, config_dir: Path, inputs: dict[str, Any]) -> None:
    """Install the blueprint in the config folder and create an automation from it."""
    target = config_dir / "blueprints" / "automation" / BLUEPRINT_RELATIVE_PATH
    target.parent.mkdir(parents=True)
    shutil.copyfile(BLUEPRINT_FILE, target)

    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "id": "scheduled_coffee",
                "alias": "Scheduled coffee",
                "use_blueprint": {"path": BLUEPRINT_RELATIVE_PATH, "input": inputs},
            }
        },
    )
    await hass.async_block_till_done()
    # A blueprint or input that fails validation leaves the automation unavailable.
    assert hass.states.get(AUTOMATION_ENTITY).state == STATE_ON


async def _run_to(hass: HomeAssistant, freezer: FrozenDateTimeFactory, moment: datetime) -> None:
    freezer.move_to(moment)
    async_fire_time_changed(hass, moment)
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("weekdays", "guest_mode", "expect_brew"),
    [
        (None, "on", True),  # input defaults: every day, no extra condition
        (["mon", "wed"], "on", True),
        (["tue", "sun"], "on", False),  # 2026-11-30 is a Monday
        (["mon"], "off", False),  # extra condition blocks the brew
    ],
)
async def test_blueprint_brews_at_scheduled_time(
    hass: HomeAssistant,
    config_dir: Path,
    freezer: FrozenDateTimeFactory,
    weekdays: list[str] | None,
    guest_mode: str,
    expect_brew: bool,
) -> None:
    """The automation calls brew_recipe with the recipe key at the chosen time and days."""
    calls = async_mock_service(hass, DOMAIN, "brew_recipe")
    hass.states.async_set(GUEST_SWITCH, guest_mode)
    monday_morning = datetime(2026, 11, 30, 6, 59, 0, tzinfo=dt_util.get_default_time_zone())
    freezer.move_to(monday_morning)

    inputs: dict[str, Any] = {"recipe_key": "morning_boost", "brew_time": "07:00:00"}
    if weekdays is not None:
        inputs["weekdays"] = weekdays
        inputs["extra_conditions"] = [
            {"condition": "state", "entity_id": GUEST_SWITCH, "state": "on"}
        ]
    await _setup_automation(hass, config_dir, inputs)

    await _run_to(hass, freezer, monday_morning + timedelta(seconds=30))
    assert calls == []

    await _run_to(hass, freezer, monday_morning + timedelta(minutes=1, seconds=1))
    if expect_brew:
        assert len(calls) == 1
        assert calls[0].data == {"recipe_name": "morning_boost"}
    else:
        assert calls == []

    # Detach the time trigger so no timer for the next day outlives the test.
    await hass.services.async_call(
        "automation", "turn_off", {"entity_id": AUTOMATION_ENTITY}, blocking=True
    )
