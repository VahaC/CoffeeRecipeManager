"""Tests for the recipe executor state machine."""
from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    async_capture_events,
    async_fire_time_changed,
)

from custom_components.coffee_recipe_manager.const import (
    BREW_STATS_STORE_KEY,
    EVENT_RECIPE_COMPLETED,
    EVENT_RECIPE_FAILED,
    EXECUTOR_COMPLETED,
    EXECUTOR_ERROR,
    EXECUTOR_IDLE,
    EXECUTOR_RUNNING,
    EXECUTOR_WAITING_FAULT_CLEAR,
)
from custom_components.coffee_recipe_manager.executor import RecipeExecutor

from .conftest import (
    DOUBLE_SWITCH,
    DRINK_SELECT,
    FAULT_TRAY,
    FAULT_WATER,
    MILK_SWITCH,
    START_SWITCH,
    WATER_SWITCH,
    FakeMachine,
    settle,
    wait_until,
)


def _config(**overrides: Any) -> dict[str, Any]:
    config = {
        "machine_drink_select": DRINK_SELECT,
        "machine_start_switch": START_SWITCH,
        "machine_double_switch": DOUBLE_SWITCH,
        "fault_sensors": [FAULT_WATER, FAULT_TRAY],
        "notify_service": "none",
        "max_fault_wait": 30,
    }
    config.update(overrides)
    return config


@pytest.fixture
async def executor(hass: HomeAssistant, machine: FakeMachine) -> Any:
    """An initialised executor driving the fake machine."""
    ex = RecipeExecutor(hass, _config())
    await ex.async_initialize()
    yield ex
    await ex.abort()


async def _finish(ex: RecipeExecutor) -> None:
    """Wait until the current run task has ended."""
    await wait_until(lambda: ex._task is not None and ex._task.done())


async def test_drink_step_completes_only_after_start_on_off(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """unavailable -> off must not complete a drink; ON -> OFF does."""
    machine.auto = False
    completed = async_capture_events(hass, EVENT_RECIPE_COMPLETED)

    await executor.brew("Espresso run", [{"drink": "espresso", "double": True, "timeout": 60}])
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)

    # Drink resolved case-insensitively, double set, then Start pressed.
    assert machine.call_names() == [
        ("select_option", DRINK_SELECT),
        ("turn_on", DOUBLE_SWITCH),
        ("turn_on", START_SWITCH),
    ]
    assert machine.calls[0][2]["option"] == "Espresso"

    machine.set(START_SWITCH, "unavailable")
    machine.set(START_SWITCH, "off")
    await settle(hass)
    assert executor.status == EXECUTOR_RUNNING

    machine.set(START_SWITCH, "on")
    await settle(hass)
    assert executor.status == EXECUTOR_RUNNING
    machine.set(START_SWITCH, "off")
    await _finish(executor)

    assert executor.status == EXECUTOR_COMPLETED
    assert len(completed) == 1


async def test_unavailable_to_off_after_on_does_not_complete(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """ON -> unavailable -> OFF is not an ON -> OFF completion."""
    machine.auto = False
    await executor.brew("Flaky", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)

    machine.set(START_SWITCH, "on")
    machine.set(START_SWITCH, "unavailable")
    machine.set(START_SWITCH, "off")
    await settle(hass)
    assert executor.status == EXECUTOR_RUNNING

    machine.set(START_SWITCH, "on")
    machine.set(START_SWITCH, "off")
    await _finish(executor)
    assert executor.status == EXECUTOR_COMPLETED


async def test_double_switch_turned_off_for_single(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """A single portion turns the double switch off."""
    await executor.brew("Single", [{"drink": "Espresso", "timeout": 60}])
    await _finish(executor)
    assert ("turn_off", DOUBLE_SWITCH) in machine.call_names()
    assert executor.status == EXECUTOR_COMPLETED


@pytest.mark.parametrize("first", [MILK_SWITCH, START_SWITCH])
async def test_aux_switch_needs_both_switches_on_off(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor, first: str
) -> None:
    """An aux run is done only when the aux AND the start switch went ON -> OFF."""
    machine.auto = False
    second = START_SWITCH if first == MILK_SWITCH else MILK_SWITCH

    await executor.brew("Milk", [{"switch_counts": {MILK_SWITCH: 1}, "timeout": 60}])
    await wait_until(lambda: machine.turn_on_calls(MILK_SWITCH) == 1)

    machine.set(first, "on")
    machine.set(first, "off")
    await settle(hass)
    assert executor.status == EXECUTOR_RUNNING

    machine.set(second, "on")
    machine.set(second, "off")
    await _finish(executor)
    assert executor.status == EXECUTOR_COMPLETED


async def test_switch_repeat_counts(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """switch_counts runs each switch the requested number of times, in order."""
    await executor.brew(
        "Repeat", [{"switch_counts": {MILK_SWITCH: 2, WATER_SWITCH: 1}, "timeout": 60}]
    )
    await _finish(executor)
    assert executor.status == EXECUTOR_COMPLETED
    turn_ons = [ent for svc, ent in machine.call_names() if svc == "turn_on"]
    assert turn_ons == [MILK_SWITCH, MILK_SWITCH, WATER_SWITCH]


@pytest.mark.parametrize(
    "step",
    [
        {"switch": MILK_SWITCH, "timeout": 60},
        {"switches": [MILK_SWITCH], "timeout": 60},
        {"switches": MILK_SWITCH, "timeout": 60},
    ],
)
async def test_legacy_switch_formats(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor, step: dict
) -> None:
    """Legacy switch / switches steps run the switch once."""
    await executor.brew("Legacy", [step])
    await _finish(executor)
    assert executor.status == EXECUTOR_COMPLETED
    assert machine.turn_on_calls(MILK_SWITCH) == 1


async def test_drink_runs_before_switches(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """Within one step the drink is brewed first, then the switches."""
    await executor.brew(
        "Combined",
        [
            {"drink": "Cappuccino", "switch_counts": {MILK_SWITCH: 1}, "timeout": 60},
            {"drink": "Americano", "timeout": 60},
        ],
    )
    await _finish(executor)
    assert executor.status == EXECUTOR_COMPLETED
    relevant = [
        (svc, ent) for svc, ent in machine.call_names() if ent != DOUBLE_SWITCH
    ]
    assert relevant == [
        ("select_option", DRINK_SELECT),
        ("turn_on", START_SWITCH),
        ("turn_on", MILK_SWITCH),
        ("select_option", DRINK_SELECT),
        ("turn_on", START_SWITCH),
    ]
    assert executor.current_step == 2


async def test_fault_pauses_and_retries(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """A fault during a drink pauses the run; clearing it repeats the drink."""
    machine.auto = False
    await executor.brew("Faulty", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)

    machine.set(FAULT_WATER, "on")
    await wait_until(lambda: executor.status == EXECUTOR_WAITING_FAULT_CLEAR)

    machine.set(FAULT_WATER, "off")
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 2)
    assert executor.status == EXECUTOR_RUNNING
    selects = [ent for svc, ent in machine.call_names() if svc == "select_option"]
    assert len(selects) == 2

    machine.set(START_SWITCH, "on")
    machine.set(START_SWITCH, "off")
    await _finish(executor)
    assert executor.status == EXECUTOR_COMPLETED


async def test_fault_before_start_waits(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """An active fault before the step starts blocks the drink until cleared."""
    machine.set(FAULT_TRAY, "on")
    await executor.brew("Blocked", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: executor.status == EXECUTOR_WAITING_FAULT_CLEAR)
    await settle(hass)
    assert machine.calls == []

    machine.set(FAULT_TRAY, "off")
    await _finish(executor)
    assert executor.status == EXECUTOR_COMPLETED
    assert machine.turn_on_calls(START_SWITCH) == 1


async def test_max_fault_wait_expiry_fails(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """A fault not cleared within max_fault_wait ends in status error."""
    ex = RecipeExecutor(hass, _config(max_fault_wait=1))
    await ex.async_initialize()
    failed = async_capture_events(hass, EVENT_RECIPE_FAILED)

    machine.set(FAULT_WATER, "on")
    await ex.brew("Stuck", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: ex.status == EXECUTOR_WAITING_FAULT_CLEAR)

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=30))
    await settle(hass)
    assert ex.status == EXECUTOR_WAITING_FAULT_CLEAR

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=2))
    await _finish(ex)

    assert ex.status == EXECUTOR_ERROR
    assert "not cleared within 1 min" in ex.error
    assert len(failed) == 1
    assert failed[0].data["recipe"] == "Stuck"
    assert failed[0].data["step"] == 1
    assert machine.turn_on_calls(START_SWITCH) == 0


async def test_unavailable_fault_sensor_keeps_pause(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """A fault sensor going unavailable is not "fault cleared"; only off resumes."""
    machine.auto = False
    await executor.brew("Offline", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)

    machine.set(FAULT_WATER, "on")
    await wait_until(lambda: executor.status == EXECUTOR_WAITING_FAULT_CLEAR)

    machine.set(FAULT_WATER, "unavailable")
    await settle(hass)
    assert executor.status == EXECUTOR_WAITING_FAULT_CLEAR
    assert machine.turn_on_calls(START_SWITCH) == 1

    machine.set(FAULT_WATER, "off")
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 2)
    assert executor.status == EXECUTOR_RUNNING


async def test_fault_on_then_unavailable_before_pause_still_blocks(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """A sensor that flips on -> unavailable in one go still holds the recipe."""
    machine.auto = False
    await executor.brew("Flap", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)

    machine.set(FAULT_WATER, "on")
    machine.set(FAULT_WATER, "unavailable")
    await wait_until(lambda: executor.status == EXECUTOR_WAITING_FAULT_CLEAR)
    await settle(hass)
    assert executor.status == EXECUTOR_WAITING_FAULT_CLEAR
    assert machine.turn_on_calls(START_SWITCH) == 1

    machine.set(FAULT_WATER, "off")
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 2)


async def test_unrelated_unavailable_sensor_does_not_block(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """A sensor that never reported the fault may stay unavailable."""
    machine.set(FAULT_TRAY, "unavailable")
    machine.set(FAULT_WATER, "on")
    await executor.brew("Half", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: executor.status == EXECUTOR_WAITING_FAULT_CLEAR)

    machine.set(FAULT_WATER, "off")
    await _finish(executor)
    assert executor.status == EXECUTOR_COMPLETED
    assert machine.turn_on_calls(START_SWITCH) == 1


async def test_unavailable_fault_sensor_expires_with_max_fault_wait(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """A fault sensor stuck unavailable ends the recipe after max_fault_wait."""
    ex = RecipeExecutor(hass, _config(max_fault_wait=1))
    await ex.async_initialize()

    machine.set(FAULT_WATER, "on")
    await ex.brew("Gone", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: ex.status == EXECUTOR_WAITING_FAULT_CLEAR)
    machine.set(FAULT_WATER, "unavailable")
    await settle(hass)
    assert ex.status == EXECUTOR_WAITING_FAULT_CLEAR

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=2))
    await _finish(ex)
    assert ex.status == EXECUTOR_ERROR
    assert "not cleared within 1 min" in ex.error
    assert machine.turn_on_calls(START_SWITCH) == 0


async def test_brew_while_paused_leaves_one_run(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """brew() while another run waits for a fault replaces it completely."""
    machine.auto = False
    await executor.brew("First", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)
    first_task = executor._task

    machine.set(FAULT_WATER, "on")
    await wait_until(lambda: executor.status == EXECUTOR_WAITING_FAULT_CLEAR)

    await executor.brew("Second", [{"drink": "Americano", "timeout": 60}])
    assert first_task.done()
    assert executor.current_recipe == "Second"
    await wait_until(lambda: executor.status == EXECUTOR_WAITING_FAULT_CLEAR)

    machine.set(FAULT_WATER, "off")
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 2)
    await settle(hass)
    # Only the second run pressed Start again, with its own drink.
    assert machine.turn_on_calls(START_SWITCH) == 2
    options = [data["option"] for svc, _, data in machine.calls if svc == "select_option"]
    assert options == ["Espresso", "Americano"]

    completed = async_capture_events(hass, EVENT_RECIPE_COMPLETED)
    machine.set(START_SWITCH, "on")
    machine.set(START_SWITCH, "off")
    await _finish(executor)
    await settle(hass)
    assert executor.status == EXECUTOR_COMPLETED
    assert [event.data["recipe"] for event in completed] == ["Second"]
    assert executor.brew_count == {"Second": 1}


async def test_double_brew_call_creates_one_run(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """Two brew() calls at once end up with a single run driving the machine."""
    completed = async_capture_events(hass, EVENT_RECIPE_COMPLETED)
    await asyncio.gather(
        executor.brew("Tap", [{"drink": "Espresso", "timeout": 60}]),
        executor.brew("Tap", [{"drink": "Espresso", "timeout": 60}]),
    )
    await _finish(executor)
    await settle(hass)
    assert executor.status == EXECUTOR_COMPLETED
    assert machine.turn_on_calls(START_SWITCH) == 1
    assert len(completed) == 1
    assert executor.brew_count == {"Tap": 1}


async def test_abort_between_select_and_start(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """Abort while the drink is being selected never presses Start."""
    machine.select_gate = asyncio.Event()
    await executor.brew("Abort me", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(machine.select_called.is_set)

    abort_task = hass.async_create_task(executor.abort())
    for _ in range(5):
        await asyncio.sleep(0)
    machine.select_gate.set()
    await abort_task
    await settle(hass)

    assert machine.turn_on_calls(START_SWITCH) == 0
    assert executor.status == EXECUTOR_IDLE
    assert executor._task.done()


async def test_abort_while_waiting_for_machine(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """Abort during the ON -> OFF wait stops the run and ends idle."""
    machine.auto = False
    completed = async_capture_events(hass, EVENT_RECIPE_COMPLETED)
    await executor.brew("Abort", [{"drink": "Espresso", "timeout": 60}, {"drink": "Americano"}])
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)
    await executor.abort()
    assert executor.status == EXECUTOR_IDLE
    machine.set(START_SWITCH, "on")
    machine.set(START_SWITCH, "off")
    await settle(hass)
    assert machine.turn_on_calls(START_SWITCH) == 1
    assert completed == []


async def test_step_timeout_fails(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """No ON -> OFF within the step timeout ends in status error."""
    machine.auto = False
    failed = async_capture_events(hass, EVENT_RECIPE_FAILED)
    await executor.brew("Slow", [{"drink": "Espresso", "timeout": 10}])
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=30))
    await _finish(executor)

    assert executor.status == EXECUTOR_ERROR
    assert "Timeout after 10s" in executor.error
    assert len(failed) == 1


async def test_unknown_drink_fails(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """A drink the select entity does not offer fails the run without pressing Start."""
    await executor.brew("Bad", [{"drink": "Mocha", "timeout": 60}])
    await _finish(executor)
    assert executor.status == EXECUTOR_ERROR
    assert "Mocha" in executor.error
    assert machine.calls == []


async def test_missing_switch_entity_fails(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """A switch that does not exist fails the run."""
    await executor.brew("Ghost", [{"switch_counts": {"switch.ghost": 1}, "timeout": 60}])
    await _finish(executor)
    assert executor.status == EXECUTOR_ERROR
    assert "switch.ghost" in executor.error


async def test_brew_stats_persist(
    hass: HomeAssistant, machine: FakeMachine, hass_storage: dict[str, Any]
) -> None:
    """Completed runs are counted and survive a new executor instance."""
    ex = RecipeExecutor(hass, _config())
    await ex.async_initialize()
    await ex.brew("Daily", [{"drink": "Espresso", "timeout": 60}])
    await _finish(ex)
    await hass.async_block_till_done()

    assert ex.last_recipe == "Daily"
    assert ex.last_completed_at is not None
    stored = hass_storage[BREW_STATS_STORE_KEY]["data"]
    assert stored["brew_count"] == {"Daily": 1}
    assert stored["last_recipe"] == "Daily"

    fresh = RecipeExecutor(hass, _config())
    await fresh.async_initialize()
    assert fresh.brew_count == {"Daily": 1}
    assert fresh.last_recipe == "Daily"
    assert fresh.last_completed_at == ex.last_completed_at


async def test_brew_counted_by_recipe_key(
    hass: HomeAssistant, machine: FakeMachine, hass_storage: dict[str, Any]
) -> None:
    """A brew is counted under the recipe key, not the display name."""
    ex = RecipeExecutor(hass, _config())
    await ex.async_initialize()
    await ex.brew("Daily Cup", [{"drink": "Espresso", "timeout": 60}], recipe_key="daily")
    await _finish(ex)
    await hass.async_block_till_done()

    assert ex.brew_count == {"daily": 1}
    assert ex.last_recipe == "Daily Cup"
    stored = hass_storage[BREW_STATS_STORE_KEY]["data"]
    assert stored["brew_count"] == {"daily": 1}
    assert stored["brew_count_by"] == "key"


async def test_brew_count_migrates_from_names(
    hass: HomeAssistant, machine: FakeMachine, hass_storage: dict[str, Any]
) -> None:
    """Counts saved by name before 0.4.0 are re-keyed once; unknown names stay."""
    hass_storage[BREW_STATS_STORE_KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": BREW_STATS_STORE_KEY,
        "data": {
            "last_recipe": "Morning",
            "last_completed_at": None,
            "brew_count": {"Morning": 3, "Old Morning": 1, "Deleted": 2},
        },
    }
    ex = RecipeExecutor(hass, _config())
    await ex.async_initialize()
    assert ex.brew_count == {"Morning": 3, "Old Morning": 1, "Deleted": 2}

    ex.async_migrate_brew_count({"Morning": "morning", "Old Morning": "morning"})
    await hass.async_block_till_done()
    assert ex.brew_count == {"morning": 4, "Deleted": 2}
    stored = hass_storage[BREW_STATS_STORE_KEY]["data"]
    assert stored["brew_count"] == {"morning": 4, "Deleted": 2}
    assert stored["brew_count_by"] == "key"

    # Already keyed by recipe key: a second call must not touch the counts.
    ex.async_migrate_brew_count({"morning": "other"})
    assert ex.brew_count == {"morning": 4, "Deleted": 2}

    fresh = RecipeExecutor(hass, _config())
    await fresh.async_initialize()
    fresh.async_migrate_brew_count({"morning": "other"})
    assert fresh.brew_count == {"morning": 4, "Deleted": 2}


async def test_failing_notify_service_does_not_break_run(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """A notify service that raises is logged, the run still completes."""
    notify_calls: list[ServiceCall] = []

    async def _broken(call: ServiceCall) -> None:
        notify_calls.append(call)
        raise RuntimeError("push service down")

    hass.services.async_register("notify", "broken_phone", _broken)
    ex = RecipeExecutor(hass, _config(notify_service="notify.broken_phone"))
    await ex.async_initialize()

    machine.set(FAULT_WATER, "on")
    await ex.brew("Notify", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: ex.status == EXECUTOR_WAITING_FAULT_CLEAR)
    machine.set(FAULT_WATER, "off")
    await _finish(ex)
    await settle(hass)

    assert ex.status == EXECUTOR_COMPLETED
    assert len(notify_calls) == 2  # paused + resumed


async def test_invalid_notify_service_name_is_ignored(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """A notify service name without a domain does not break a failing run."""
    ex = RecipeExecutor(hass, _config(notify_service="not_a_service"))
    await ex.async_initialize()
    await ex.brew("Bad", [{"drink": "Mocha", "timeout": 60}])
    await _finish(ex)
    assert ex.status == EXECUTOR_ERROR


async def test_status_callback_called(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """on_state_change is called for status transitions."""
    seen: list[str] = []
    ex = RecipeExecutor(hass, _config())
    ex.on_state_change = lambda: seen.append(ex.status)
    await ex.async_initialize()
    await ex.brew("Cb", [{"drink": "Espresso", "timeout": 60}])
    await _finish(ex)
    assert seen[0] == EXECUTOR_RUNNING
    assert seen[-1] == EXECUTOR_COMPLETED
