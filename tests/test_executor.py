"""Tests for the recipe executor state machine."""
from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    async_capture_events,
    async_fire_time_changed,
)

from custom_components.coffee_recipe_manager import executor as executor_module
from custom_components.coffee_recipe_manager.const import (
    BREW_STATS_STORE_KEY,
    EVENT_RECIPE_ABORTED,
    EVENT_RECIPE_COMPLETED,
    EVENT_RECIPE_FAILED,
    EVENT_RECIPE_STARTED,
    EVENT_STEP_STARTED,
    EXECUTOR_COMPLETED,
    EXECUTOR_ERROR,
    EXECUTOR_IDLE,
    EXECUTOR_RUNNING,
    EXECUTOR_WAITING_FAULT_CLEAR,
    FAULT_ACTION_FAIL,
    FAULT_ACTION_RETRY,
    FAULT_ACTION_SKIP,
)
from custom_components.coffee_recipe_manager.executor import NOTIFICATION_ID, RecipeExecutor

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
    """Two brew() calls at once end up with a single run driving the machine.

    The second call for the same recipe is refused, not restarted.
    """
    completed = async_capture_events(hass, EVENT_RECIPE_COMPLETED)
    results = await asyncio.gather(
        executor.brew("Tap", [{"drink": "Espresso", "timeout": 60}]),
        executor.brew("Tap", [{"drink": "Espresso", "timeout": 60}]),
        return_exceptions=True,
    )
    errors = [result for result in results if isinstance(result, HomeAssistantError)]
    assert len(errors) == 1
    assert errors[0].translation_key == "recipe_already_running"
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
    """State listeners are called for status transitions until they are removed."""
    seen: list[str] = []
    also_seen: list[str] = []
    ex = RecipeExecutor(hass, _config())

    def _broken() -> None:
        raise RuntimeError("listener failed")

    ex.async_add_listener(_broken)
    remove = ex.async_add_listener(lambda: seen.append(ex.status))
    ex.async_add_listener(lambda: also_seen.append(ex.status))
    await ex.async_initialize()
    await ex.brew("Cb", [{"drink": "Espresso", "timeout": 60}])
    await _finish(ex)
    # A failing listener stops neither the run nor the other listeners.
    assert seen[0] == EXECUTOR_RUNNING
    assert seen[-1] == EXECUTOR_COMPLETED
    assert also_seen == seen

    remove()
    remove()  # removing twice is harmless
    count = len(seen)
    await ex.abort()
    assert len(seen) == count
    assert also_seen[-1] == EXECUTOR_IDLE


async def test_current_recipe_key_only_while_active(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """current_recipe_key is the running or paused recipe's key, None otherwise."""
    ex = RecipeExecutor(hass, _config())
    await ex.async_initialize()
    assert ex.current_recipe_key is None

    machine.set(FAULT_WATER, "on")
    await ex.brew("Daily Cup", [{"drink": "Espresso", "timeout": 60}], recipe_key="daily")
    await wait_until(lambda: ex.status == EXECUTOR_WAITING_FAULT_CLEAR)
    assert ex.current_recipe_key == "daily"
    machine.set(FAULT_WATER, "off")
    await wait_until(lambda: ex.status in (EXECUTOR_RUNNING, EXECUTOR_COMPLETED))
    await _finish(ex)
    assert ex.status == EXECUTOR_COMPLETED
    assert ex.current_recipe_key is None

    machine.auto = False
    await ex.brew("No Key", [{"drink": "Espresso", "timeout": 60}])
    assert ex.status == EXECUTOR_RUNNING
    assert ex.current_recipe_key == "No Key"
    await ex.abort()
    assert ex.current_recipe_key is None

    await ex.brew("Bad", [{"drink": "Mocha", "timeout": 60}], recipe_key="bad")
    await _finish(ex)
    assert ex.status == EXECUTOR_ERROR
    assert ex.current_recipe_key is None


async def _new_executor(hass: HomeAssistant, **overrides: Any) -> RecipeExecutor:
    ex = RecipeExecutor(hass, _config(**overrides))
    await ex.async_initialize()
    return ex


async def _fault_cycle(
    hass: HomeAssistant, machine: FakeMachine, ex: RecipeExecutor, starts: int
) -> None:
    """Fault during the running drink, then clear it; wait for the next Start press."""
    machine.set(FAULT_WATER, "on")
    await wait_until(lambda: ex.status == EXECUTOR_WAITING_FAULT_CLEAR)
    machine.set(FAULT_WATER, "off")
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == starts)


def _cycle_start(machine: FakeMachine) -> None:
    machine.set(START_SWITCH, "on")
    machine.set(START_SWITCH, "off")


# ── Completion wins over a fault in the same tick ───────────────────────────


@pytest.mark.parametrize("fault_first", [True, False])
async def test_completed_drink_not_repeated_after_fault(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor, fault_first: bool
) -> None:
    """A finished drink is not brewed again when a fault comes with the ON -> OFF."""
    machine.auto = False
    await executor.brew(
        "Same tick",
        [
            {"drink": "Espresso", "timeout": 60},
            {"switch_counts": {MILK_SWITCH: 1}, "timeout": 60},
        ],
    )
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)
    machine.set(START_SWITCH, "on")
    await settle(hass)

    if fault_first:
        machine.set(FAULT_WATER, "on")
        machine.set(START_SWITCH, "off")
    else:
        machine.set(START_SWITCH, "off")
        machine.set(FAULT_WATER, "on")

    # The fault holds the next action, not the finished drink.
    await wait_until(lambda: executor.status == EXECUTOR_WAITING_FAULT_CLEAR)
    await settle(hass)
    assert executor.current_step == 2
    assert machine.turn_on_calls(MILK_SWITCH) == 0

    machine.auto = True
    machine.set(FAULT_WATER, "off")
    await _finish(executor)
    assert executor.status == EXECUTOR_COMPLETED
    assert machine.turn_on_calls(START_SWITCH) == 1
    assert machine.turn_on_calls(MILK_SWITCH) == 1


# ── Busy machine ────────────────────────────────────────────────────────────


async def test_busy_machine_waits_until_idle(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """A foreign ON -> OFF is not taken as the completion of step 1."""
    machine.auto = False
    machine.set(START_SWITCH, "on")
    await executor.brew(
        "Busy", [{"drink": "Espresso", "timeout": 60}, {"drink": "Americano", "timeout": 60}]
    )
    await settle(hass)
    assert machine.calls == []
    assert executor.status == EXECUTOR_RUNNING

    machine.set(START_SWITCH, "off")
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)
    assert machine.call_names() == [
        ("select_option", DRINK_SELECT),
        ("turn_off", DOUBLE_SWITCH),
        ("turn_on", START_SWITCH),
    ]
    await settle(hass)
    assert executor.current_step == 1
    assert executor.status == EXECUTOR_RUNNING

    _cycle_start(machine)
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 2)
    assert executor.current_step == 2
    _cycle_start(machine)
    await _finish(executor)
    assert executor.status == EXECUTOR_COMPLETED


async def test_busy_machine_that_stays_busy_fails(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """A machine that never becomes idle fails the recipe after the step timeout."""
    machine.set(START_SWITCH, "on")
    await executor.brew("Busy", [{"drink": "Espresso", "timeout": 10}])
    await settle(hass)
    assert executor.status == EXECUTOR_RUNNING

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=30))
    await _finish(executor)
    assert executor.status == EXECUTOR_ERROR
    assert "Machine is still busy after 10s" in executor.error
    assert machine.calls == []


# ── Offline machine and drink selection ─────────────────────────────────────


@pytest.mark.parametrize(
    ("entity_id", "step"),
    [
        (START_SWITCH, {"drink": "Espresso", "timeout": 60}),
        (DRINK_SELECT, {"drink": "Espresso", "timeout": 60}),
        (MILK_SWITCH, {"switch_counts": {MILK_SWITCH: 1}, "timeout": 60}),
        (START_SWITCH, {"switch_counts": {MILK_SWITCH: 1}, "timeout": 60}),
    ],
)
async def test_offline_machine_fails_at_once(
    hass: HomeAssistant,
    machine: FakeMachine,
    executor: RecipeExecutor,
    entity_id: str,
    step: dict,
) -> None:
    """An unavailable machine entity fails the run without sending any command."""
    machine.set(entity_id, "unavailable")
    await executor.brew("Offline", [step])
    await _finish(executor)
    assert executor.status == EXECUTOR_ERROR
    assert executor.error == f"Machine is offline: {entity_id} is unavailable"
    assert machine.calls == []


async def test_drink_not_accepted_by_select_fails(
    hass: HomeAssistant,
    machine: FakeMachine,
    executor: RecipeExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A select that keeps showing another drink fails the run; Start is not pressed."""
    monkeypatch.setattr(executor_module, "SELECT_CONFIRM_TIMEOUT", 0.05)

    async def _ignore(call: ServiceCall) -> None:
        machine.calls.append(("select_option", DRINK_SELECT, dict(call.data)))

    hass.services.async_register("select", "select_option", _ignore)
    await executor.brew("Stubborn", [{"drink": "Americano", "timeout": 60}])
    await _finish(executor)
    assert executor.status == EXECUTOR_ERROR
    assert 'did not accept drink "Americano"' in executor.error
    assert '"Espresso"' in executor.error
    assert machine.turn_on_calls(START_SWITCH) == 0


async def test_slow_select_is_awaited(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """A select that shows the new drink a moment later still gets Start pressed."""

    async def _slow(call: ServiceCall) -> None:
        machine.calls.append(("select_option", DRINK_SELECT, dict(call.data)))
        hass.loop.call_later(0.02, machine.set, DRINK_SELECT, call.data["option"])

    hass.services.async_register("select", "select_option", _slow)
    await executor.brew("Slow select", [{"drink": "Americano", "timeout": 60}])
    await _finish(executor)
    assert executor.status == EXECUTOR_COMPLETED
    assert machine.turn_on_calls(START_SWITCH) == 1


# ── Fault policy ────────────────────────────────────────────────────────────


async def test_fault_policy_config_defaults(hass: HomeAssistant, machine: FakeMachine) -> None:
    """Missing or invalid fault policy settings fall back to retry / 3."""
    ex = RecipeExecutor(hass, _config())
    assert ex._fault_action() == FAULT_ACTION_RETRY
    assert ex._max_fault_retries() == 3
    ex = RecipeExecutor(hass, _config(fault_action="bogus", max_fault_retries="x"))
    assert ex._fault_action() == FAULT_ACTION_RETRY
    assert ex._max_fault_retries() == 3
    ex = RecipeExecutor(hass, _config(fault_action=FAULT_ACTION_SKIP, max_fault_retries=-1))
    assert ex._fault_action() == FAULT_ACTION_SKIP
    assert ex._max_fault_retries() == 3
    ex = RecipeExecutor(hass, _config(max_fault_retries="0"))
    assert ex._max_fault_retries() == 0


async def test_fault_action_skip_goes_to_next_action(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """skip: after the fault clears the interrupted drink is not repeated."""
    machine.auto = False
    ex = await _new_executor(hass, fault_action=FAULT_ACTION_SKIP)
    await ex.brew(
        "Skip", [{"drink": "Espresso", "timeout": 60}, {"drink": "Americano", "timeout": 60}]
    )
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)

    await _fault_cycle(hass, machine, ex, starts=2)
    assert ex.current_step == 2
    options = [data["option"] for svc, _, data in machine.calls if svc == "select_option"]
    assert options == ["Espresso", "Americano"]

    _cycle_start(machine)
    await _finish(ex)
    assert ex.status == EXECUTOR_COMPLETED


async def test_fault_action_fail_fails_at_once(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """fail: a fault during a started drink fails the recipe without waiting.

    A fault that is active before the drink starts still just waits.
    """
    machine.auto = False
    failed = async_capture_events(hass, EVENT_RECIPE_FAILED)
    ex = await _new_executor(hass, fault_action=FAULT_ACTION_FAIL)
    machine.set(FAULT_TRAY, "on")
    await ex.brew("Fail", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: ex.status == EXECUTOR_WAITING_FAULT_CLEAR)
    machine.set(FAULT_TRAY, "off")
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)

    machine.set(FAULT_WATER, "on")
    await _finish(ex)
    assert ex.status == EXECUTOR_ERROR
    assert ex.error == f'Fault during "Espresso": {FAULT_WATER} = on'
    assert machine.turn_on_calls(START_SWITCH) == 1
    assert len(failed) == 1


async def test_max_fault_retries_exceeded_fails(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """More faults than max_fault_retries on one drink fail the recipe."""
    machine.auto = False
    ex = await _new_executor(hass, max_fault_retries=1)
    await ex.brew("Flaky", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)

    await _fault_cycle(hass, machine, ex, starts=2)
    machine.set(FAULT_WATER, "on")
    await _finish(ex)
    assert ex.status == EXECUTOR_ERROR
    assert "Gave up after 1 repeats" in ex.error
    assert machine.turn_on_calls(START_SWITCH) == 2


async def test_max_fault_retries_zero_is_unlimited(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """max_fault_retries 0 repeats the action after every fault."""
    machine.auto = False
    ex = await _new_executor(hass, max_fault_retries=0)
    await ex.brew("Patient", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)
    for starts in range(2, 7):
        await _fault_cycle(hass, machine, ex, starts=starts)
    _cycle_start(machine)
    await _finish(ex)
    assert ex.status == EXECUTOR_COMPLETED


async def test_fault_before_start_is_not_a_retry(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """A fault active before the action starts does not use up a repeat."""
    machine.auto = False
    ex = await _new_executor(hass, max_fault_retries=1)
    machine.set(FAULT_TRAY, "on")
    await ex.brew("Pre", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: ex.status == EXECUTOR_WAITING_FAULT_CLEAR)
    machine.set(FAULT_TRAY, "off")
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)

    await _fault_cycle(hass, machine, ex, starts=2)
    _cycle_start(machine)
    await _finish(ex)
    assert ex.status == EXECUTOR_COMPLETED


async def test_fault_retries_counted_per_action(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """The repeat counter starts again for every action."""
    machine.auto = False
    ex = await _new_executor(hass, max_fault_retries=1)
    await ex.brew(
        "Two", [{"drink": "Espresso", "timeout": 60}, {"drink": "Americano", "timeout": 60}]
    )
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)
    await _fault_cycle(hass, machine, ex, starts=2)
    _cycle_start(machine)
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 3)
    await _fault_cycle(hass, machine, ex, starts=4)
    _cycle_start(machine)
    await _finish(ex)
    assert ex.status == EXECUTOR_COMPLETED


# ── Abort and events ────────────────────────────────────────────────────────


async def test_abort_clears_error(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """abort() after a failure clears the error and fires no aborted event."""
    aborted = async_capture_events(hass, EVENT_RECIPE_ABORTED)
    await executor.brew("Bad", [{"drink": "Mocha", "timeout": 60}])
    await _finish(executor)
    assert executor.error is not None

    await executor.abort()
    await settle(hass)
    assert executor.error is None
    assert executor.status == EXECUTOR_IDLE
    assert aborted == []


async def test_abort_fires_aborted_event_once(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """Aborting a running recipe fires one aborted event with name, key and step."""
    machine.auto = False
    aborted = async_capture_events(hass, EVENT_RECIPE_ABORTED)
    await executor.brew(
        "Morning",
        [{"drink": "Espresso", "timeout": 60}, {"drink": "Americano"}],
        recipe_key="morning",
    )
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)

    await executor.abort()
    await executor.abort()
    await settle(hass)
    assert [event.data for event in aborted] == [
        {"recipe": "Morning", "recipe_key": "morning", "step": 1}
    ]


async def test_brew_replacing_run_fires_aborted_event(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """brew() over an unfinished run reports that run as aborted."""
    machine.auto = False
    aborted = async_capture_events(hass, EVENT_RECIPE_ABORTED)
    await executor.brew("First", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)

    await executor.brew("Second", [{"drink": "Americano", "timeout": 60}])
    await settle(hass)
    assert [event.data for event in aborted] == [
        {"recipe": "First", "recipe_key": "First", "step": 1}
    ]


async def test_no_aborted_event_after_completion(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """Abort after a completed run fires no aborted event."""
    aborted = async_capture_events(hass, EVENT_RECIPE_ABORTED)
    await executor.brew("Done", [{"drink": "Espresso", "timeout": 60}])
    await _finish(executor)
    await executor.abort()
    await executor.brew("Again", [{"drink": "Espresso", "timeout": 60}])
    await _finish(executor)
    await settle(hass)
    assert aborted == []


async def test_events_carry_recipe_key(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """Every event names the recipe and its key (the name when no key is given)."""
    started = async_capture_events(hass, EVENT_RECIPE_STARTED)
    steps = async_capture_events(hass, EVENT_STEP_STARTED)
    completed = async_capture_events(hass, EVENT_RECIPE_COMPLETED)
    failed = async_capture_events(hass, EVENT_RECIPE_FAILED)

    await executor.brew("Daily Cup", [{"drink": "Espresso", "timeout": 60}], recipe_key="daily")
    await _finish(executor)
    await executor.brew("Bad", [{"drink": "Mocha", "timeout": 60}])
    await _finish(executor)
    await settle(hass)

    assert [(e.data["recipe"], e.data["recipe_key"]) for e in started] == [
        ("Daily Cup", "daily"),
        ("Bad", "Bad"),
    ]
    assert steps[0].data == {"recipe": "Daily Cup", "recipe_key": "daily", "step": 1, "total": 1}
    assert completed[0].data == {"recipe": "Daily Cup", "recipe_key": "daily"}
    assert failed[0].data["recipe_key"] == "Bad"
    assert failed[0].data["step"] == 1


# ── Fault blip while the machine keeps going ────────────────────────────────


def _starts(machine: FakeMachine) -> int:
    return machine.turn_on_calls(START_SWITCH)


def _selected(machine: FakeMachine) -> list[str]:
    return [data["option"] for svc, _, data in machine.calls if svc == "select_option"]


async def _blip(hass: HomeAssistant, machine: FakeMachine, ex: RecipeExecutor) -> None:
    """A fault sensor turns on and off again while the machine keeps working."""
    machine.set(FAULT_WATER, "on")
    await wait_until(lambda: ex.status == EXECUTOR_WAITING_FAULT_CLEAR)
    machine.set(FAULT_WATER, "off")
    await wait_until(lambda: ex.status == EXECUTOR_RUNNING)
    await settle(hass)


async def test_fault_blip_during_pour_is_not_repeated(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """retry: a drink that carried on through a fault blip is not brewed twice."""
    machine.auto = False
    completed = async_capture_events(hass, EVENT_RECIPE_COMPLETED)
    await executor.brew("Blip", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: _starts(machine) == 1)
    machine.set(START_SWITCH, "on")
    await settle(hass)

    await _blip(hass, machine, executor)
    assert _starts(machine) == 1
    assert _selected(machine) == ["Espresso"]

    machine.set(START_SWITCH, "off")
    await _finish(executor)
    assert executor.status == EXECUTOR_COMPLETED
    assert _starts(machine) == 1
    assert len(completed) == 1


async def test_fault_blip_during_switch_run_is_not_repeated(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """retry: an auxiliary switch run that carried on through a blip runs once."""
    machine.auto = False
    await executor.brew("Milk blip", [{"switch_counts": {MILK_SWITCH: 1}, "timeout": 60}])
    await wait_until(lambda: machine.turn_on_calls(MILK_SWITCH) == 1)
    machine.set(MILK_SWITCH, "on")
    machine.set(START_SWITCH, "on")
    await settle(hass)

    await _blip(hass, machine, executor)
    assert machine.turn_on_calls(MILK_SWITCH) == 1

    machine.set(MILK_SWITCH, "off")
    machine.set(START_SWITCH, "off")
    await _finish(executor)
    assert executor.status == EXECUTOR_COMPLETED
    assert machine.turn_on_calls(MILK_SWITCH) == 1
    assert _starts(machine) == 0


async def test_fault_blip_with_skip_waits_before_next_action(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """skip: the next step starts only after the interrupted drink has finished."""
    machine.auto = False
    ex = await _new_executor(hass, fault_action=FAULT_ACTION_SKIP)
    await ex.brew(
        "Skip blip",
        [{"drink": "Espresso", "timeout": 60}, {"drink": "Americano", "timeout": 60}],
    )
    await wait_until(lambda: _starts(machine) == 1)
    machine.set(START_SWITCH, "on")
    await settle(hass)

    await _blip(hass, machine, ex)
    assert ex.current_step == 1
    assert _starts(machine) == 1
    assert _selected(machine) == ["Espresso"]

    machine.set(START_SWITCH, "off")
    await wait_until(lambda: _starts(machine) == 2)
    assert ex.current_step == 2
    assert _selected(machine) == ["Espresso", "Americano"]
    _cycle_start(machine)
    await _finish(ex)
    assert ex.status == EXECUTOR_COMPLETED


async def test_fault_that_stops_machine_is_still_repeated(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """retry: a machine that stopped during the fault brews the drink again."""
    machine.auto = False
    await executor.brew("Stopped", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: _starts(machine) == 1)
    machine.set(START_SWITCH, "on")
    await settle(hass)

    machine.set(FAULT_WATER, "on")
    await wait_until(lambda: executor.status == EXECUTOR_WAITING_FAULT_CLEAR)
    machine.set(START_SWITCH, "off")
    await settle(hass)
    machine.set(FAULT_WATER, "off")
    await wait_until(lambda: _starts(machine) == 2)
    assert _selected(machine) == ["Espresso", "Espresso"]

    _cycle_start(machine)
    await _finish(executor)
    assert executor.status == EXECUTOR_COMPLETED


async def test_fault_blip_does_not_use_up_a_repeat(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """A blip and then a fault that stops the machine: the one repeat is still free."""
    machine.auto = False
    ex = await _new_executor(hass, max_fault_retries=1)
    await ex.brew("Blip then stop", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: _starts(machine) == 1)
    machine.set(START_SWITCH, "on")
    await settle(hass)

    await _blip(hass, machine, ex)

    # A second fault while the resumed drink runs, and this time the machine stops.
    machine.set(FAULT_WATER, "on")
    await wait_until(lambda: ex.status == EXECUTOR_WAITING_FAULT_CLEAR)
    machine.set(START_SWITCH, "off")
    await settle(hass)
    machine.set(FAULT_WATER, "off")
    await wait_until(lambda: _starts(machine) == 2)
    assert ex.status == EXECUTOR_RUNNING

    _cycle_start(machine)
    await _finish(ex)
    assert ex.status == EXECUTOR_COMPLETED
    assert _starts(machine) == 2


async def test_resumed_action_times_out(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """A drink that carried on after a blip but never finishes fails after its timeout."""
    machine.auto = False
    await executor.brew("Endless", [{"drink": "Espresso", "timeout": 10}])
    await wait_until(lambda: _starts(machine) == 1)
    machine.set(START_SWITCH, "on")
    await settle(hass)
    await _blip(hass, machine, executor)

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=30))
    await _finish(executor)
    assert executor.status == EXECUTOR_ERROR
    assert executor.error == 'Timeout after 10s waiting for machine to finish "Espresso"'
    assert _starts(machine) == 1


# ── Same recipe started twice ───────────────────────────────────────────────


async def test_same_recipe_refused_while_running(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """brew() of the recipe key that is running raises and leaves the run alone."""
    machine.auto = False
    aborted = async_capture_events(hass, EVENT_RECIPE_ABORTED)
    steps = [{"drink": "Espresso", "timeout": 60}]
    await executor.brew("Morning", steps, recipe_key="morning")
    await wait_until(lambda: _starts(machine) == 1)
    machine.set(START_SWITCH, "on")
    task = executor._task

    with pytest.raises(HomeAssistantError) as err:
        await executor.brew("Morning renamed", steps, recipe_key="morning")
    assert err.value.translation_key == "recipe_already_running"
    assert err.value.translation_placeholders == {"recipe": "Morning"}

    await settle(hass)
    assert executor._task is task
    assert not task.done()
    assert executor.status == EXECUTOR_RUNNING
    assert executor.current_recipe == "Morning"
    assert _starts(machine) == 1
    assert aborted == []

    machine.set(START_SWITCH, "off")
    await _finish(executor)
    assert executor.status == EXECUTOR_COMPLETED
    assert executor.brew_count == {"morning": 1}

    # Once finished, the same recipe may be brewed again.
    machine.auto = True
    await executor.brew("Morning", steps, recipe_key="morning")
    await _finish(executor)
    assert executor.brew_count == {"morning": 2}


async def test_same_recipe_refused_while_paused(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """brew() of the paused recipe (key falls back to the name) raises; the run resumes."""
    machine.auto = False
    steps = [{"drink": "Espresso", "timeout": 60}]
    await executor.brew("Paused", steps)
    await wait_until(lambda: _starts(machine) == 1)
    machine.set(FAULT_WATER, "on")
    await wait_until(lambda: executor.status == EXECUTOR_WAITING_FAULT_CLEAR)
    task = executor._task

    with pytest.raises(HomeAssistantError, match="recipe_already_running"):
        await executor.brew("Paused", steps)
    assert executor._task is task
    assert executor.status == EXECUTOR_WAITING_FAULT_CLEAR

    machine.set(FAULT_WATER, "off")
    await wait_until(lambda: _starts(machine) == 2)
    _cycle_start(machine)
    await _finish(executor)
    assert executor.status == EXECUTOR_COMPLETED


async def test_second_brew_inside_lock_is_refused(
    hass: HomeAssistant,
    machine: FakeMachine,
    executor: RecipeExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A second brew() that waits for the first one's lock is refused afterwards."""
    machine.auto = False
    real_load = executor_module.async_load_messages
    gate = asyncio.Event()
    entered = asyncio.Event()

    async def _gated_load(hass_: HomeAssistant) -> None:
        entered.set()
        await gate.wait()
        await real_load(hass_)

    monkeypatch.setattr(executor_module, "async_load_messages", _gated_load)
    steps = [{"drink": "Espresso", "timeout": 60}]
    first = hass.async_create_task(executor.brew("Tap", steps, recipe_key="tap"))
    await wait_until(entered.is_set)
    second = hass.async_create_task(executor.brew("Tap", steps, recipe_key="tap"))
    for _ in range(5):
        await asyncio.sleep(0)
    assert executor._control_lock.locked()
    monkeypatch.setattr(executor_module, "async_load_messages", real_load)
    gate.set()

    await first
    with pytest.raises(HomeAssistantError, match="recipe_already_running"):
        await second
    await wait_until(lambda: _starts(machine) == 1)
    _cycle_start(machine)
    await _finish(executor)
    assert _starts(machine) == 1
    assert executor.brew_count == {"tap": 1}


# ── Double switch ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("double", [True, False])
async def test_unavailable_double_switch_fails(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor, double: bool
) -> None:
    """An unavailable double switch would leave the old portion: fail, Start not pressed."""
    machine.set(DOUBLE_SWITCH, "unavailable")
    await executor.brew("Portion", [{"drink": "Espresso", "double": double, "timeout": 60}])
    await _finish(executor)
    assert executor.status == EXECUTOR_ERROR
    assert executor.error == f"Machine is offline: {DOUBLE_SWITCH} is unavailable"
    assert machine.calls == []


async def test_double_switch_unavailable_before_retry_fails(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """The double switch is checked again before a repeated drink."""
    machine.auto = False
    await executor.brew("Later", [{"drink": "Espresso", "double": True, "timeout": 60}])
    await wait_until(lambda: _starts(machine) == 1)
    machine.set(FAULT_WATER, "on")
    await wait_until(lambda: executor.status == EXECUTOR_WAITING_FAULT_CLEAR)
    machine.set(DOUBLE_SWITCH, "unavailable")
    machine.set(FAULT_WATER, "off")
    await _finish(executor)
    assert executor.status == EXECUTOR_ERROR
    assert executor.error == f"Machine is offline: {DOUBLE_SWITCH} is unavailable"
    assert _starts(machine) == 1


async def test_missing_double_switch_fails_double_portion(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """A configured double switch without a state cannot brew a double."""
    hass.states.async_remove(DOUBLE_SWITCH)
    await executor.brew("Double", [{"drink": "Espresso", "double": True, "timeout": 60}])
    await _finish(executor)
    assert executor.status == EXECUTOR_ERROR
    assert executor.error.startswith(f"Double switch {DOUBLE_SWITCH} not found")
    assert machine.calls == []


async def test_missing_double_switch_single_portion_brews(
    hass: HomeAssistant, machine: FakeMachine, executor: RecipeExecutor
) -> None:
    """A configured double switch without a state is skipped for a single portion."""
    hass.states.async_remove(DOUBLE_SWITCH)
    await executor.brew("Single", [{"drink": "Espresso", "double": False, "timeout": 60}])
    await _finish(executor)
    assert executor.status == EXECUTOR_COMPLETED
    assert machine.call_names() == [
        ("select_option", DRINK_SELECT),
        ("turn_on", START_SWITCH),
    ]


# ── Abort racing a failure ──────────────────────────────────────────────────


async def test_abort_during_failure_ends_as_aborted(
    hass: HomeAssistant,
    machine: FakeMachine,
    executor: RecipeExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An abort that lands while _fail loads its texts ends idle, not failed."""
    real_load = executor_module.async_load_messages
    gate = asyncio.Event()
    entered = asyncio.Event()
    calls = 0

    async def _gated_load(hass_: HomeAssistant) -> None:
        nonlocal calls
        calls += 1
        await real_load(hass_)
        if calls > 1:  # the first call is brew() itself
            entered.set()
            await gate.wait()

    monkeypatch.setattr(executor_module, "async_load_messages", _gated_load)
    failed = async_capture_events(hass, EVENT_RECIPE_FAILED)
    aborted = async_capture_events(hass, EVENT_RECIPE_ABORTED)

    await executor.brew("Bad", [{"drink": "Mocha", "timeout": 60}])
    await wait_until(entered.is_set)
    abort_task = hass.async_create_task(executor.abort())
    for _ in range(5):
        await asyncio.sleep(0)
    gate.set()
    await abort_task
    await settle(hass)

    assert executor.status == EXECUTOR_IDLE
    assert executor.error is None
    assert failed == []
    assert [event.data["recipe"] for event in aborted] == ["Bad"]
    notifications = persistent_notification._async_get_or_create_notifications(hass)
    assert NOTIFICATION_ID not in notifications
