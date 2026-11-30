"""Shared fixtures for Coffee Recipe Manager tests."""
from __future__ import annotations

import asyncio
import builtins
import os
import shutil
import sys
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant, ServiceCall
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.coffee_recipe_manager import executor as executor_module
from custom_components.coffee_recipe_manager.const import (
    CONF_AUXILIARY_SWITCHES,
    CONF_DRINK_OPTIONS,
    CONF_FAULT_SENSORS,
    CONF_MACHINE_DOUBLE_SWITCH,
    CONF_MACHINE_DRINK_SELECT,
    CONF_MACHINE_START_SWITCH,
    CONF_MAX_FAULT_WAIT,
    CONF_NOTIFY_SERVICE,
    CONF_RECIPES_FILE,
    DOMAIN,
)

DRINK_SELECT = "select.coffee_machine_drink_set"
START_SWITCH = "switch.coffee_machine_start"
DOUBLE_SWITCH = "switch.coffee_machine_double"
MILK_SWITCH = "switch.coffee_machine_milkfrothing"
WATER_SWITCH = "switch.coffee_machine_hotwaterdispensing"
FAULT_WATER = "binary_sensor.coffee_machine_fault_water_empty"
FAULT_TRAY = "binary_sensor.coffee_machine_fault_residual_full"
MACHINE_DRINKS = ["Espresso", "Americano", "Cappuccino", "HotMilk"]
RECIPES_FILE = "coffee_recipes.yaml"
_INTEGRATION_DIR = str(Path(executor_module.__file__).parent)

ENTRY_DATA: dict[str, Any] = {
    CONF_MACHINE_DRINK_SELECT: DRINK_SELECT,
    CONF_MACHINE_START_SWITCH: START_SWITCH,
    CONF_MACHINE_DOUBLE_SWITCH: DOUBLE_SWITCH,
    CONF_AUXILIARY_SWITCHES: [MILK_SWITCH, WATER_SWITCH],
    CONF_DRINK_OPTIONS: list(MACHINE_DRINKS),
    CONF_FAULT_SENSORS: [FAULT_WATER, FAULT_TRAY],
    CONF_MAX_FAULT_WAIT: 30,
    CONF_NOTIFY_SERVICE: "none",
    CONF_RECIPES_FILE: RECIPES_FILE,
}

SAMPLE_RECIPES_YAML = """\
# Hand-written recipes file
recipes:
  morning:
    name: Morning
    description: Espresso then milk
    steps:
      - drink: Espresso
        timeout: 60
      - switch_counts:
          switch.coffee_machine_milkfrothing: 1
        timeout: 60
  americano:
    name: Americano
    steps:
      - drink: Americano
"""


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load the integration from custom_components in every test."""


@pytest.fixture(autouse=True)
def config_dir(hass: HomeAssistant, tmp_path) -> Any:
    """Give every test its own Home Assistant config folder."""
    hass.config.config_dir = str(tmp_path)
    return tmp_path


@pytest.fixture(autouse=True)
def no_file_io_in_event_loop(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Fail when integration code does file I/O in the event loop thread.

    Home Assistant's own blocking-call detection skips open() in tests, so the
    file functions the integration uses are wrapped here instead.
    """
    loop_thread = threading.get_ident()
    violations: list[str] = []

    def _guard(module: Any, name: str) -> None:
        original = getattr(module, name)

        def _wrapper(*args: Any, **kwargs: Any) -> Any:
            caller = sys._getframe(1).f_code.co_filename
            if threading.get_ident() == loop_thread and _INTEGRATION_DIR in caller:
                violations.append(f"{name} called in the event loop from {caller}")
                raise AssertionError(f"Blocking {name}() in the event loop ({caller})")
            return original(*args, **kwargs)

        monkeypatch.setattr(module, name, _wrapper)

    _guard(builtins, "open")
    _guard(os, "fdopen")
    _guard(os, "replace")
    _guard(os, "fsync")
    _guard(shutil, "copy2")
    _guard(tempfile, "mkstemp")
    yield violations
    assert violations == []


@pytest.fixture(autouse=True)
def fast_executor(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove the fixed settle delays of the executor."""
    monkeypatch.setattr(executor_module, "DRINK_SETTLE_DELAY", 0)
    monkeypatch.setattr(executor_module, "SWITCH_RUN_SETTLE_DELAY", 0)
    monkeypatch.setattr(executor_module, "COMPLETION_GRACE", 0)
    monkeypatch.setattr(executor_module, "FAULT_RESUME_DELAY", 0)
    monkeypatch.setattr(executor_module, "ABORT_GRACE_PERIOD", 1)


class FakeMachine:
    """Coffee machine entities plus mock switch / select services.

    In ``auto`` mode a turned-on switch goes ON and then OFF again on the next
    loop iterations (an auxiliary switch also cycles the start switch, like the
    real machine). In manual mode the test sets the states itself.
    """

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.auto = True
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        # Optional coroutine factory awaited inside select.select_option.
        self.select_gate: asyncio.Event | None = None
        self.select_called = asyncio.Event()
        self._real_select_option: Any = None

    def setup(self) -> None:
        hass = self.hass
        hass.states.async_set(
            DRINK_SELECT, "Espresso", {"options": list(MACHINE_DRINKS)}
        )
        for entity_id in (START_SWITCH, DOUBLE_SWITCH, MILK_SWITCH, WATER_SWITCH):
            hass.states.async_set(entity_id, "off")
        for entity_id in (FAULT_WATER, FAULT_TRAY):
            hass.states.async_set(entity_id, "off", {"friendly_name": entity_id})
        self.register_services()

    def register_services(self) -> None:
        """(Re-)register the mock services.

        Setting up the integration loads Home Assistant's select platform, which
        registers the real select.select_option over the mock; call this again
        after setup.
        """
        hass = self.hass
        real_select = hass.services.async_services_internal().get("select", {})
        existing = real_select.get("select_option")
        if existing is not None and existing.job.target != self._select_option:
            self._real_select_option = existing
        hass.services.async_register("switch", "turn_on", self._turn_on)
        hass.services.async_register("switch", "turn_off", self._turn_off)
        hass.services.async_register("select", "select_option", self._select_option)

    @staticmethod
    def _entity(call: ServiceCall) -> str:
        entity_id = call.data["entity_id"]
        if isinstance(entity_id, list):
            return entity_id[0]
        return entity_id

    async def _select_option(self, call: ServiceCall) -> None:
        if self._entity(call) != DRINK_SELECT and self._real_select_option is not None:
            # Not the machine: let Home Assistant's select service handle it.
            result = self.hass.async_run_hass_job(self._real_select_option.job, call)
            if result is not None:
                await result
            return
        self.calls.append(("select_option", self._entity(call), dict(call.data)))
        self.select_called.set()
        if self.select_gate is not None:
            await self.select_gate.wait()
        self.hass.states.async_set(
            self._entity(call), call.data["option"], {"options": list(MACHINE_DRINKS)}
        )

    async def _turn_off(self, call: ServiceCall) -> None:
        entity_id = self._entity(call)
        self.calls.append(("turn_off", entity_id, dict(call.data)))
        self.hass.states.async_set(entity_id, "off")

    async def _turn_on(self, call: ServiceCall) -> None:
        entity_id = self._entity(call)
        self.calls.append(("turn_on", entity_id, dict(call.data)))
        if entity_id == DOUBLE_SWITCH:
            self.hass.states.async_set(entity_id, "on")
            return
        if not self.auto:
            return
        cycle = [entity_id] if entity_id == START_SWITCH else [entity_id, START_SWITCH]
        loop = self.hass.loop

        def _on() -> None:
            for ent in cycle:
                self.hass.states.async_set(ent, "on")
            loop.call_soon(_off)

        def _off() -> None:
            for ent in cycle:
                self.hass.states.async_set(ent, "off")

        loop.call_soon(_on)

    def turn_on_calls(self, entity_id: str) -> int:
        return sum(1 for svc, ent, _ in self.calls if svc == "turn_on" and ent == entity_id)

    def call_names(self) -> list[tuple[str, str]]:
        return [(svc, ent) for svc, ent, _ in self.calls]

    def set(self, entity_id: str, state: str) -> None:
        attrs = {"friendly_name": entity_id} if entity_id.startswith("binary_sensor") else {}
        self.hass.states.async_set(entity_id, state, attrs)


@pytest.fixture
def machine(hass: HomeAssistant) -> FakeMachine:
    """A fake coffee machine with mock services."""
    fake = FakeMachine(hass)
    fake.setup()
    return fake


@pytest.fixture
def recipes_path(config_dir) -> Any:
    """Path of the recipes file inside the test config folder."""
    return config_dir / RECIPES_FILE


@pytest.fixture
def sample_recipes(recipes_path) -> Any:
    """Write a hand-written recipes file."""
    recipes_path.write_text(SAMPLE_RECIPES_YAML, encoding="utf-8")
    return recipes_path


@pytest.fixture
def config_entry(hass: HomeAssistant) -> MockConfigEntry:
    """A config entry with the default test data (not yet set up)."""
    entry = MockConfigEntry(
        domain=DOMAIN, data=dict(ENTRY_DATA), title="Coffee Recipe Manager"
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def setup_integration(
    hass: HomeAssistant, machine: FakeMachine, sample_recipes, config_entry
) -> MockConfigEntry:
    """Set up the integration with the sample recipes and the fake machine."""
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    machine.register_services()
    return config_entry


async def wait_until(predicate: Callable[[], bool], timeout: float = 5) -> None:
    """Wait (real time) until predicate() is true."""
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.005)


async def settle(hass: HomeAssistant, rounds: int = 20) -> None:
    """Give the event loop a number of iterations to process pending work."""
    for _ in range(rounds):
        await asyncio.sleep(0)
    await hass.async_block_till_done()
