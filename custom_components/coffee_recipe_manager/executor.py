"""Coffee Recipe Executor - core state machine."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable
from typing import TYPE_CHECKING, NamedTuple

from homeassistant.components import persistent_notification
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    BREW_STATS_STORE_KEY,
    BREW_STATS_STORE_VERSION,
    DEFAULT_FAULT_ACTION,
    DEFAULT_MAX_FAULT_RETRIES,
    DEFAULT_STEP_TIMEOUT,
    DOMAIN,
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
    FAULT_ACTIONS,
)
from .messages import async_load_messages, message

if TYPE_CHECKING:
    from homeassistant.core import Event, EventStateChangedData

_LOGGER = logging.getLogger(__name__)

# Timing (seconds). Module-level so tests can patch them.
DRINK_SETTLE_DELAY = 2  # after select/double, before pressing Start
SWITCH_RUN_SETTLE_DELAY = 5  # between repeated runs of one auxiliary switch
COMPLETION_GRACE = 5  # extra time on top of the step timeout
FAULT_RESUME_DELAY = 2  # after all faults cleared, before resuming
ABORT_GRACE_PERIOD = 5  # how long abort waits for the run to stop by itself
SELECT_CONFIRM_TIMEOUT = 10  # how long the drink select may take to show the new drink

# Results of an action attempt / of the fault policy
_RESULT_OK = "ok"
_RESULT_RETRY = "retry"  # a fault occurred and was cleared: repeat the action
_RESULT_SKIP = "skip"  # a fault occurred and was cleared: go on with the next action
_RESULT_STOP = "stop"  # aborted or failed: status is already set

_NO_DRINK_VALUES = ("", "none")

NOTIFICATION_ID = f"{DOMAIN}_notification"
NOTIFICATION_TITLE = "Coffee Recipe Manager"


class _Reason(NamedTuple):
    """A failure reason: a message key and its placeholders."""

    key: str
    placeholders: dict[str, object]


class _Fault(NamedTuple):
    """A fault that interrupted an action after it was started."""

    description: str
    sensors: set[str]


class RecipeExecutor:
    """Executes coffee recipes step by step with fault monitoring."""

    def __init__(self, hass: HomeAssistant, config: dict) -> None:
        self.hass = hass
        self.config = config
        # Called (in the event loop) after every state change; see async_add_listener.
        self._listeners: list[Callable[[], None]] = []

        self._status = EXECUTOR_IDLE
        self._current_recipe: str | None = None
        self._current_recipe_key: str | None = None
        self._current_step: int = 0
        self._total_steps: int = 0
        self._error: str | None = None
        self._last_recipe: str | None = None
        self._current_step_drink: str | None = None
        self._last_completed_at: str | None = None
        # Keyed by recipe key, so renaming a recipe keeps its count.
        self._brew_count: dict[str, int] = {}
        # True while counts loaded from an older version are still keyed by name.
        self._brew_count_by_name = False
        self._abort_event = asyncio.Event()
        self._task: asyncio.Task | None = None
        # Serialises brew()/abort() so a double tap cannot start two runs.
        self._control_lock = asyncio.Lock()
        self._store = Store(hass, BREW_STATS_STORE_VERSION, BREW_STATS_STORE_KEY)
        # True while the status notification only says "paused" (not a failure).
        self._pause_notification_shown = False

    # ------------------------------------------------------------------
    # Public properties
    # ------------------------------------------------------------------

    @property
    def status(self) -> str:
        return self._status

    @property
    def current_recipe(self) -> str | None:
        return self._current_recipe

    @property
    def current_recipe_key(self) -> str | None:
        """Key of the recipe that is running or paused on a fault; None otherwise.

        It is the key the brew is counted under (the name when brew() got no key).
        """
        if self._status in (EXECUTOR_RUNNING, EXECUTOR_WAITING_FAULT_CLEAR):
            return self._current_recipe_key
        return None

    @property
    def current_step(self) -> int:
        return self._current_step

    @property
    def total_steps(self) -> int:
        return self._total_steps

    @property
    def error(self) -> str | None:
        return self._error

    @property
    def last_recipe(self) -> str | None:
        return self._last_recipe

    @property
    def current_step_drink(self) -> str | None:
        return self._current_step_drink

    @property
    def last_completed_at(self) -> str | None:
        return self._last_completed_at

    @property
    def brew_count(self) -> dict[str, int]:
        """Completed brews per recipe key."""
        return dict(self._brew_count)

    # ------------------------------------------------------------------
    # State listeners
    # ------------------------------------------------------------------

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call *listener* (in the event loop) after every state change.

        A state change is a new status or step, a completed brew (brew counts)
        or re-keyed brew counts. Returns a function that removes the listener.
        """
        self._listeners.append(listener)

        @callback
        def _remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _remove

    @callback
    def async_notify_listeners(self) -> None:
        """Call every state listener; a failing one does not stop the others."""
        for listener in list(self._listeners):
            try:
                listener()
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Error in executor state listener")

    # ------------------------------------------------------------------
    # Initialization (persistent storage)
    # ------------------------------------------------------------------

    async def async_initialize(self) -> None:
        """Load persisted brew stats from storage."""
        data = await self._store.async_load()
        if data:
            self._last_recipe = data.get("last_recipe")
            self._last_completed_at = data.get("last_completed_at")
            self._brew_count = dict(data.get("brew_count") or {})
            self._brew_count_by_name = (
                bool(self._brew_count) and data.get("brew_count_by") != "key"
            )
            _LOGGER.debug(
                "Loaded brew stats: last=%s, counts=%s",
                self._last_recipe, self._brew_count,
            )

    async def _save_stats(self) -> None:
        """Persist brew stats."""
        await self._store.async_save({
            "last_recipe": self._last_recipe,
            "last_completed_at": self._last_completed_at,
            "brew_count": self._brew_count,
            "brew_count_by": "name" if self._brew_count_by_name else "key",
        })

    @callback
    def async_migrate_brew_count(self, name_to_key: dict[str, str]) -> None:
        """Re-key brew counts stored by recipe name (before 0.4.0) to recipe keys.

        Counts of names that match no current recipe are kept under the old name.
        Does nothing once the counts are keyed by recipe key.
        """
        if not self._brew_count_by_name:
            return
        migrated: dict[str, int] = {}
        for name, count in self._brew_count.items():
            key = name_to_key.get(name, name)
            migrated[key] = migrated.get(key, 0) + count
        self._brew_count = migrated
        self._brew_count_by_name = False
        _LOGGER.info("Brew counts are now stored by recipe key: %s", migrated)
        self.hass.async_create_task(self._save_stats())
        self.async_notify_listeners()

    # ------------------------------------------------------------------
    # Public control
    # ------------------------------------------------------------------

    async def brew(
        self, recipe_name: str, steps: list[dict], recipe_key: str | None = None
    ) -> None:
        """Start brewing a recipe. Stops an unfinished run of another recipe first.

        *recipe_key* is the key the brew is counted under (the name if omitted).
        Raises HomeAssistantError when the same recipe key is still running or
        paused: starting it again would pour a second cup into the same one.
        The current run is left untouched in that case.
        """
        count_key = recipe_key or recipe_name
        async with self._control_lock:
            if self._run_active() and self._current_recipe_key == count_key:
                _LOGGER.warning(
                    "Recipe '%s' is already running (status %s); not starting it again",
                    self._current_recipe, self._status,
                )
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="recipe_already_running",
                    translation_placeholders={"recipe": str(self._current_recipe)},
                )

            if self._task is not None and not self._task.done():
                _LOGGER.info(
                    "Stopping unfinished recipe '%s' (status %s) before starting '%s'",
                    self._current_recipe, self._status, recipe_name,
                )
                await self._async_stop_run()

            # Texts in the instance language; a no-op once they are cached.
            await async_load_messages(self.hass)
            # A new run makes the last pause or failure notification obsolete.
            self._dismiss_notification()

            self._abort_event.clear()
            self._current_recipe = recipe_name
            self._current_recipe_key = count_key
            self._total_steps = len(steps)
            self._current_step = 0
            self._current_step_drink = None
            self._error = None
            self._set_status(EXECUTOR_RUNNING)

            self.hass.bus.async_fire(EVENT_RECIPE_STARTED, self._event_data())
            _LOGGER.info("Starting recipe: %s (%d steps)", recipe_name, len(steps))

            self._task = self.hass.async_create_background_task(
                self._run(recipe_name, steps, count_key),
                f"{DOMAIN} recipe {recipe_name}",
            )

    def _run_active(self) -> bool:
        """Return True while a run is brewing or paused on a fault."""
        return (
            self._task is not None
            and not self._task.done()
            and self._status in (EXECUTOR_RUNNING, EXECUTOR_WAITING_FAULT_CLEAR)
        )

    async def abort(self) -> None:
        """Abort the current recipe (if any). Always ends in status idle."""
        async with self._control_lock:
            _LOGGER.info("Aborting recipe: %s", self._current_recipe)
            await self._async_stop_run()
            self._cleanup()
            self._error = None
            self._dismiss_pause_notification()
            self._set_status(EXECUTOR_IDLE)

    async def _async_stop_run(self) -> None:
        """Signal abort and wait until the run task has finished.

        Fires EVENT_RECIPE_ABORTED when this stops a run that had neither
        completed nor failed yet.
        """
        self._abort_event.set()
        task = self._task
        if task is None or task.done():
            return
        unfinished = self._status not in (EXECUTOR_COMPLETED, EXECUTOR_ERROR)
        data = self._event_data(step=self._current_step)
        try:
            done, _ = await asyncio.wait({task}, timeout=ABORT_GRACE_PERIOD)
            if done:
                return
            _LOGGER.warning(
                "Recipe '%s' did not stop within %ss, cancelling it",
                self._current_recipe, ABORT_GRACE_PERIOD,
            )
            task.cancel()
            done, _ = await asyncio.wait({task}, timeout=ABORT_GRACE_PERIOD)
            if not done:
                _LOGGER.error("Recipe task '%s' ignored cancellation", self._current_recipe)
        finally:
            # A run that completed or failed while we waited was not ended by the abort.
            if unfinished and self._status not in (EXECUTOR_COMPLETED, EXECUTOR_ERROR):
                self.hass.bus.async_fire(EVENT_RECIPE_ABORTED, data)

    # ------------------------------------------------------------------
    # Internal execution
    # ------------------------------------------------------------------

    async def _run(self, recipe_name: str, steps: list[dict], count_key: str) -> None:
        """Main execution loop."""
        try:
            for idx, step in enumerate(steps):
                if self._abort_requested():
                    _LOGGER.info("Recipe aborted before step %d", idx + 1)
                    return

                self._current_step = idx + 1
                self._set_status(EXECUTOR_RUNNING)
                self.hass.bus.async_fire(
                    EVENT_STEP_STARTED,
                    self._event_data(step=idx + 1, total=self._total_steps),
                )
                _LOGGER.info(
                    "Recipe '%s': step %d/%d — %s",
                    recipe_name, idx + 1, self._total_steps, step
                )

                if not await self._execute_step(step):
                    # Aborted (status idle) or failed (status error): already set.
                    return

            # All steps done
            self._last_recipe = recipe_name
            self._last_completed_at = dt_util.utcnow().isoformat()
            self._brew_count[count_key] = self._brew_count.get(count_key, 0) + 1
            self._current_step_drink = None
            self._dismiss_pause_notification()
            self._set_status(EXECUTOR_COMPLETED)
            self.hass.bus.async_fire(EVENT_RECIPE_COMPLETED, self._event_data())
            _LOGGER.info("Recipe '%s' completed successfully", recipe_name)
            self.hass.async_create_task(self._save_stats())

        except asyncio.CancelledError:
            _LOGGER.info("Recipe task cancelled")
        except Exception as exc:  # noqa: BLE001
            _LOGGER.exception("Unexpected error in recipe '%s'", recipe_name)
            await self._fail("reason_unexpected", error=exc)
        finally:
            self._cleanup()

    async def _execute_step(self, step: dict) -> bool:
        """Execute one step with automatic fault-wait-resume.

        The drink (if any) is brewed first, then the auxiliary switches.
        Returns True if the step finished; False if it was aborted or failed
        (status is already set in that case).
        """
        drink = step.get("drink")
        if drink is None or (
            isinstance(drink, str) and drink.strip().lower() in _NO_DRINK_VALUES
        ):
            drink = None
        double = step.get("double", False)
        timeout = int(step.get("timeout") or DEFAULT_STEP_TIMEOUT)
        switch_runs = self._collect_switch_runs(step)

        # ── Drink first ─────────────────────────────────────────────────────
        if drink is not None and not await self._brew_drink(str(drink), double, timeout):
            return False

        # ── Switch step(s) after drink ──────────────────────────────────────
        if switch_runs and not await self._run_switches(switch_runs, timeout):
            return False

        if drink is None and not switch_runs:
            _LOGGER.warning("Step has no 'drink' or switch action, skipping: %s", step)

        return True

    @staticmethod
    def _collect_switch_runs(step: dict) -> list[tuple[str, int]]:
        """Build (entity_id, count) pairs from a step.

        Supports three formats (newest first):
          switch_counts: {"entity_id": N, ...}  (UI / v0.3.3, per-switch repeat count)
          switches: ["entity1", ...]             (UI / v0.3.2, list, each run once)
          switch: "entity_id"                    (YAML / legacy, single, run once)
        """
        switch_runs: list[tuple[str, int]] = []
        if step.get("switch_counts"):
            for entity_id, count in step["switch_counts"].items():
                n = int(count) if count else 0
                if n > 0:
                    switch_runs.append((entity_id, n))
        elif step.get("switches"):
            raw = step["switches"]
            entities = [raw] if isinstance(raw, str) else list(raw)
            switch_runs = [(e, 1) for e in entities]
        elif step.get("switch"):
            switch_runs = [(step["switch"], 1)]
        return switch_runs

    async def _brew_drink(self, drink: str, double: bool, timeout: int) -> bool:
        """Select the drink, set double, press Start and wait for completion."""
        drink_entity = self.config["machine_drink_select"]
        start_entity = self.config["machine_start_switch"]
        machine_entities = [drink_entity, start_entity]

        # An offline select has no usable options: report it as offline, not as
        # an unknown drink. An unusable double switch would change the portion.
        problem = self._offline_reason(machine_entities) or self._double_switch_problem(double)
        if problem is not None:
            await self._fail(*problem)
            return False

        # Resolve drink name case-insensitively against the select entity options.
        # This tolerates minor capitalisation differences (e.g. "Hotmilk" vs "HotMilk").
        resolved = self._resolve_drink_option(drink, drink_entity)
        if resolved is None:
            await self._fail(
                "reason_drink_not_found",
                drink=drink,
                entity_id=drink_entity,
                options=", ".join(self._get_drink_options(drink_entity)),
            )
            return False

        async def _attempt() -> str | _Fault:
            self._current_step_drink = resolved
            self._set_status(EXECUTOR_RUNNING)
            await self.hass.services.async_call(
                "select", "select_option",
                {"entity_id": drink_entity, "option": resolved},
                blocking=True,
            )
            if not await self._confirm_drink_selected(drink_entity, resolved):
                return _RESULT_STOP

            double_entity = self.config.get("machine_double_switch")
            if double_entity:
                # Checked again: the switch may have dropped out since the step began.
                if (problem := self._double_switch_problem(double)) is not None:
                    await self._fail(*problem)
                    return _RESULT_STOP
                if self.hass.states.get(double_entity) is None:
                    _LOGGER.warning(
                        "Double switch entity '%s' not found — skipping double setting",
                        double_entity,
                    )
                else:
                    if self._abort_requested():
                        return _RESULT_STOP
                    await self.hass.services.async_call(
                        "switch", "turn_on" if double else "turn_off",
                        {"entity_id": double_entity},
                        blocking=True,
                    )

            # Small delay to let the machine accept the settings
            if not await self._sleep(DRINK_SETTLE_DELAY):
                self._abort_requested()
                return _RESULT_STOP

            # Press Start and wait for the start switch to go ON -> OFF
            return await self._activate_and_wait(start_entity, timeout, label=None)

        return await self._run_action(machine_entities, timeout, resolved, _attempt)

    async def _run_switches(self, switch_runs: list[tuple[str, int]], timeout: int) -> bool:
        """Run each auxiliary switch the requested number of times, in sequence."""
        # Validate all entities before starting
        for entity_id, _ in switch_runs:
            if self.hass.states.get(entity_id) is None:
                await self._fail("reason_switch_not_found", entity_id=entity_id)
                return False

        start_entity = self.config["machine_start_switch"]
        for entity_id, count in switch_runs:
            _LOGGER.debug(
                "[CRM] switch loop START: entity=%s count=%d timeout=%d recipe='%s' step=%d",
                entity_id, count, timeout, self._current_recipe, self._current_step,
            )
            machine_entities = list(dict.fromkeys((start_entity, entity_id)))

            async def _attempt(entity_id: str = entity_id) -> str | _Fault:
                self._current_step_drink = entity_id
                self._set_status(EXECUTOR_RUNNING)
                return await self._activate_and_wait(entity_id, timeout, label=entity_id)

            for run_num in range(count):
                run_start = self.hass.loop.time()
                _LOGGER.debug("[CRM] run %d/%d BEGIN entity=%s", run_num + 1, count, entity_id)

                if not await self._run_action(machine_entities, timeout, entity_id, _attempt):
                    return False

                _LOGGER.debug(
                    "[CRM] run %d/%d DONE entity=%s elapsed=%.2fs",
                    run_num + 1, count, entity_id, self.hass.loop.time() - run_start,
                )

                if run_num < count - 1:
                    # The run already waited for full completion (both aux and
                    # machine_start ON -> OFF), so just a short settle pause.
                    _LOGGER.debug(
                        "[CRM] inter-run settle %ss before run %d/%d entity=%s",
                        SWITCH_RUN_SETTLE_DELAY, run_num + 2, count, entity_id,
                    )
                    if not await self._sleep(SWITCH_RUN_SETTLE_DELAY):
                        self._abort_requested()
                        return False

            _LOGGER.debug(
                "[CRM] switch loop END: entity=%s all %d runs complete", entity_id, count,
            )
        return True

    async def _run_action(
        self,
        machine_entities: list[str],
        timeout: int,
        label: str,
        attempt: Callable[[], Awaitable[str | _Fault]],
    ) -> bool:
        """Run one action (one drink, or one run of one switch) until it is done.

        Before every attempt the machine must be online, free of faults and idle.
        A fault that interrupts a started attempt goes to the fault policy; the
        number of repeats it causes is counted per action.

        When the machine is still busy (start switch ON) once the fault has
        cleared, the action carried on by itself (a short fault blip): it is
        awaited to the end and counts as done, never repeated, under both the
        retry and the skip policy. Only a machine that stopped is repeated
        (retry) or left for the next action (skip).

        Returns True when the action completed (or was skipped after a fault);
        False when the run was aborted or failed (status is already set).
        """
        retries = 0
        while True:
            if not await self._prepare_action(machine_entities, timeout):
                return False

            result = await attempt()
            repeat = False
            while isinstance(result, _Fault):
                policy = await self._handle_action_fault(result, retries, label)
                if policy == _RESULT_STOP:
                    return False
                if self._machine_busy():
                    _LOGGER.info(
                        "Recipe '%s' step %d: fault cleared, '%s' continued by itself; "
                        "waiting for it to finish",
                        self._current_recipe, self._current_step, label,
                    )
                    # OK, another fault (handled by this loop) or STOP.
                    result = await self._wait_resumed_action(timeout, label)
                    continue
                if policy == _RESULT_SKIP:
                    _LOGGER.info(
                        "Recipe '%s' step %d: fault cleared, skipping '%s'",
                        self._current_recipe, self._current_step, label,
                    )
                    return True
                retries += 1
                _LOGGER.info(
                    "Recipe '%s' step %d: fault cleared, repeating '%s' (repeat %d)",
                    self._current_recipe, self._current_step, label, retries,
                )
                repeat = True
                break

            if repeat:
                continue
            if result == _RESULT_OK:
                return True
            if result == _RESULT_RETRY:
                # A fault before the action was started: nothing was poured yet.
                continue
            return False

    async def _wait_resumed_action(self, timeout: int, label: str) -> str | _Fault:
        """Wait for an action that carried on by itself after a fault to finish.

        The machine is busy (start switch ON); the action is done when the start
        switch goes directly ON -> OFF. Waits at most ``timeout +
        COMPLETION_GRACE`` seconds.

        Returns "ok", a _Fault (a fault sensor turned on again before the
        machine finished) or "stop" (aborted or failed; status already set).
        """
        start_entity = self.config["machine_start_switch"]
        fault_sensors = list(self.config.get("fault_sensors", []))
        wake_event = asyncio.Event()
        finished: list[bool] = []
        fault_detected: list[str] = []
        fault_entities: set[str] = set()

        @callback
        def _listener(event: Event[EventStateChangedData]) -> None:
            entity = event.data["entity_id"]
            new_state = event.data["new_state"]
            if new_state is None:
                return
            if entity == start_entity:
                old_state = event.data["old_state"]
                if (
                    new_state.state == "off"
                    and old_state is not None
                    and old_state.state == "on"
                ):
                    finished.append(True)
                    wake_event.set()
            elif new_state.state == "on":
                fault_detected.append(f"{entity} = on")
                fault_entities.add(entity)
                wake_event.set()

        unsub = async_track_state_change_event(
            self.hass, [start_entity, *fault_sensors], _listener
        )
        try:
            if not self._machine_busy():
                return _RESULT_OK
            # A fault that came back during the resume delay.
            if active := self._active_fault_sensors():
                return _Fault(
                    ", ".join(f"{sensor} = on" for sensor in active), set(active)
                )

            outcome = await self._wait_or_abort(wake_event, timeout + COMPLETION_GRACE)
            if outcome == "abort":
                self._abort_requested()
                return _RESULT_STOP
            if finished:
                # Finished; a fault that came with it is handled before the next action.
                return _RESULT_OK
            if fault_detected:
                return _Fault(", ".join(fault_detected), set(fault_entities))
            await self._fail("reason_timeout_label", timeout=timeout, label=label)
            return _RESULT_STOP
        finally:
            unsub()

    async def _prepare_action(self, machine_entities: list[str], timeout: int) -> bool:
        """Wait until the machine can take the next command.

        Fails at once when one of *machine_entities* is offline (Home Assistant
        silently skips service calls to unavailable entities). Waits for active
        faults to clear and for a busy machine (start switch ON) to finish.
        Returns False when aborted or failed (status is already set).
        """
        while True:
            if self._abort_requested():
                return False

            if (offline := self._offline_reason(machine_entities)) is not None:
                await self._fail(*offline)
                return False

            fault = self._get_active_fault()
            if fault:
                if not await self._wait_for_fault_clear(fault):
                    return False
                continue

            if self._machine_busy():
                if not await self._wait_machine_idle(timeout):
                    return False
                continue  # re-check: the machine may have faulted or gone offline

            return True

    def _machine_busy(self) -> bool:
        """Return True while the machine's start switch is ON."""
        state = self.hass.states.get(self.config["machine_start_switch"])
        return state is not None and state.state == "on"

    async def _wait_machine_idle(self, timeout: int) -> bool:
        """Wait until the start switch is no longer ON (someone else is brewing).

        Without this the foreign ON -> OFF would be taken as our own completion.
        Returns True when idle; False when aborted or when the machine stayed
        busy for *timeout* seconds (recipe failed).
        """
        start_entity = self.config["machine_start_switch"]
        idle_event = asyncio.Event()

        @callback
        def _idle_listener(event: Event[EventStateChangedData]) -> None:
            new_state = event.data["new_state"]
            if new_state is None or new_state.state != "on":
                idle_event.set()

        unsub = async_track_state_change_event(self.hass, [start_entity], _idle_listener)
        try:
            if not self._machine_busy():
                return True
            _LOGGER.info(
                "Recipe '%s' step %d: machine is busy (%s is on), waiting up to %ss",
                self._current_recipe, self._current_step, start_entity, timeout,
            )
            outcome = await self._wait_or_abort(idle_event, timeout)
            if outcome == "abort":
                self._abort_requested()
                return False
            if outcome == "timeout":
                await self._fail(
                    "reason_machine_busy", timeout=timeout, entity_id=start_entity
                )
                return False
            return True
        finally:
            unsub()

    async def _confirm_drink_selected(self, drink_entity: str, option: str) -> bool:
        """Wait until the drink select shows *option*.

        Returns False when aborted or when the select did not change within
        SELECT_CONFIRM_TIMEOUT seconds (recipe failed; Start is not pressed).
        """
        selected = asyncio.Event()

        @callback
        def _select_listener(event: Event[EventStateChangedData]) -> None:
            new_state = event.data["new_state"]
            if new_state is not None and new_state.state == option:
                selected.set()

        unsub = async_track_state_change_event(self.hass, [drink_entity], _select_listener)
        try:
            state = self.hass.states.get(drink_entity)
            if state is not None and state.state == option:
                return True
            outcome = await self._wait_or_abort(selected, SELECT_CONFIRM_TIMEOUT)
            if outcome == "abort":
                self._abort_requested()
                return False
            if outcome == "timeout":
                state = self.hass.states.get(drink_entity)
                shown = state.state if state is not None else STATE_UNKNOWN
                await self._fail(
                    "reason_drink_not_accepted",
                    drink=option,
                    entity_id=drink_entity,
                    shown=shown,
                )
                return False
            return True
        finally:
            unsub()

    async def _handle_action_fault(self, fault: _Fault, retries: int, label: str) -> str:
        """Apply the configured fault policy to a fault that interrupted an action.

        Returns _RESULT_RETRY (repeat the action), _RESULT_SKIP (go on with the
        next action) or _RESULT_STOP (aborted or failed; status already set).
        """
        action = self._fault_action()
        if action == FAULT_ACTION_FAIL:
            await self._fail("reason_fault_during", label=label, fault=fault.description)
            return _RESULT_STOP

        if action == FAULT_ACTION_RETRY:
            max_retries = self._max_fault_retries()
            if max_retries and retries >= max_retries:
                await self._fail(
                    "reason_fault_gave_up",
                    label=label,
                    fault=fault.description,
                    max_retries=max_retries,
                )
                return _RESULT_STOP

        if not await self._wait_for_fault_clear(
            fault.description, fault.sensors, interrupted=label, retries=retries
        ):
            return _RESULT_STOP
        return _RESULT_SKIP if action == FAULT_ACTION_SKIP else _RESULT_RETRY

    async def _activate_and_wait(
        self, switch_entity: str, timeout: int, label: str | None
    ) -> str | _Fault:
        """Turn on *switch_entity* and wait until the machine has finished.

        Used for both the drink path (switch_entity is machine_start_switch) and
        auxiliary switches. The state listener is registered BEFORE turn_on so
        fast ON -> OFF cycles cannot be missed.

        Each watched entity moves ``unknown -> on -> done``: an entity that is
        already OFF is not done; an auxiliary switch already ON before turn_on
        counts as "on"; only an observed ON -> OFF makes it "done". The run is
        complete when BOTH switch_entity and machine_start_switch are done (for
        the drink path they are the same entity). The start switch is known to
        be idle here (see _prepare_action), so its own ON is always awaited.

        The total wait is ``timeout + COMPLETION_GRACE`` seconds. When the
        completion was observed the action is done even if a fault sensor also
        turned on; that fault is handled before the next action.

        Returns "ok", "retry" (a fault was active before turn_on and has cleared:
        nothing was started, repeat the action), a _Fault (a fault interrupted
        the started action) or "stop" (aborted or failed; status already set).
        """
        machine_start_entity = self.config["machine_start_switch"]
        fault_sensors = list(self.config.get("fault_sensors", []))
        tracked: dict[str, str] = {
            entity: "unknown" for entity in (switch_entity, machine_start_entity)
        }
        wake_event = asyncio.Event()
        fault_detected: list[str] = []
        fault_entities: set[str] = set()

        @callback
        def _state_listener(event: Event[EventStateChangedData]) -> None:
            entity = event.data["entity_id"]
            new_state = event.data["new_state"]
            if new_state is None:
                return
            old_state = event.data["old_state"]
            val = new_state.state
            _LOGGER.debug(
                "[CRM] state_listener: entity=%s old=%s new=%s tracked=%s",
                entity, old_state.state if old_state else "?", val, tracked,
            )
            if entity in tracked:
                if val == "on":
                    tracked[entity] = "on"
                elif (
                    val == "off"
                    and tracked[entity] == "on"
                    and old_state is not None
                    and old_state.state == "on"
                ):
                    # Only a direct ON -> OFF counts; ON -> unavailable -> OFF
                    # (machine dropped off the network) does not.
                    tracked[entity] = "done"
                if all(state == "done" for state in tracked.values()):
                    _LOGGER.debug("[CRM] all of %s completed (ON -> OFF)", list(tracked))
                    wake_event.set()
            elif entity in fault_sensors and val == "on":
                fault_detected.append(f"{entity} = on")
                fault_entities.add(entity)
                wake_event.set()

        unsub = async_track_state_change_event(
            self.hass, list(tracked) + fault_sensors, _state_listener
        )
        try:
            # A fault that appeared after _prepare_action (e.g. during the drink
            # settle delay): nothing was started yet, so just wait and repeat.
            fault = self._get_active_fault()
            if fault:
                cleared = await self._wait_for_fault_clear(fault)
                return _RESULT_RETRY if cleared else _RESULT_STOP

            if self._abort_requested():
                return _RESULT_STOP

            # An auxiliary switch already ON counts as "on" so its upcoming OFF
            # is recognised. OFF/idle stays "unknown".
            if switch_entity != machine_start_entity:
                current = self.hass.states.get(switch_entity)
                if current is not None and current.state == "on":
                    tracked[switch_entity] = "on"
            _LOGGER.debug(
                "[CRM] PRE-CHECK entity=%s tracked=%s", switch_entity, tracked,
            )

            _LOGGER.debug("[CRM] calling turn_on entity=%s", switch_entity)
            await self.hass.services.async_call(
                "switch", "turn_on", {"entity_id": switch_entity}, blocking=True,
            )

            outcome = await self._wait_or_abort(wake_event, timeout + COMPLETION_GRACE)
            _LOGGER.debug(
                "[CRM] wait finished entity=%s outcome=%s tracked=%s fault=%s",
                switch_entity, outcome, tracked, fault_detected,
            )

            if outcome == "abort":
                self._abort_requested()
                return _RESULT_STOP

            if all(state == "done" for state in tracked.values()):
                # Finished; a fault that came with it is handled before the next action.
                return _RESULT_OK

            if fault_detected:
                return _Fault(", ".join(fault_detected), set(fault_entities))

            if label:
                await self._fail("reason_timeout_label", timeout=timeout, label=label)
            else:
                await self._fail("reason_timeout", timeout=timeout)
            return _RESULT_STOP
        finally:
            unsub()

    async def _wait_for_fault_clear(
        self,
        fault_description: str,
        sensors: Iterable[str] | None = None,
        interrupted: str | None = None,
        retries: int = 0,
    ) -> bool:
        """Pause the recipe until the fault is really gone.

        *sensors* are the fault sensors already known to have reported the fault;
        sensors that are ON now or turn ON during the pause are added to them.
        The recipe resumes only when every one of those sensors reports an explicit
        "off". A sensor that went unavailable/unknown (machine lost power or
        network) keeps the recipe paused, because the fault may still be there.

        *interrupted* is the label of the drink / switch run the fault interrupted
        (None when nothing was started yet); the notification says what happens
        to it under the fault policy. *retries* is how often it was repeated.

        Notifies the user. Returns True when cleared. Returns False when aborted
        (status idle) or when the configured max fault wait (minutes, 0 = forever)
        elapsed (recipe failed, status error).
        """
        max_wait_min = self._max_fault_wait_minutes()
        _LOGGER.warning(
            "Recipe '%s' paused at step %d/%d — fault: %s. Waiting for resolution "
            "(limit: %s)...",
            self._current_recipe, self._current_step, self._total_steps,
            fault_description, f"{max_wait_min} min" if max_wait_min else "none",
        )
        self._set_status(EXECUTOR_WAITING_FAULT_CLEAR)

        await self._notify(
            self._pause_text(fault_description, interrupted, retries, max_wait_min)
        )
        self._pause_notification_shown = True

        fault_sensors = list(self.config.get("fault_sensors", []))
        clear_event = asyncio.Event()
        blocking: set[str] = set(sensors or ())

        def _all_clear() -> bool:
            blocking.update(self._active_fault_sensors())
            for sensor_id in blocking:
                state = self.hass.states.get(sensor_id)
                if state is None or state.state != "off":
                    return False
            return True

        @callback
        def _fault_clear_listener(event: Event[EventStateChangedData]) -> None:
            # Fire only when every sensor involved reports "off"
            if _all_clear():
                clear_event.set()

        unsub = async_track_state_change_event(
            self.hass, fault_sensors, _fault_clear_listener
        )
        try:
            if not _all_clear():
                outcome = await self._wait_or_abort(
                    clear_event, max_wait_min * 60 if max_wait_min else None
                )
                if outcome == "abort":
                    self._abort_requested()
                    return False
                if outcome == "timeout":
                    await self._fail(
                        "reason_fault_not_cleared",
                        fault=fault_description,
                        minutes=max_wait_min,
                    )
                    return False
        finally:
            unsub()

        # Fault cleared — small delay then resume
        _LOGGER.info(
            "Fault cleared for recipe '%s' step %d, resuming in %ss...",
            self._current_recipe, self._current_step, FAULT_RESUME_DELAY,
        )
        if not await self._sleep(FAULT_RESUME_DELAY):
            self._abort_requested()
            return False
        self._set_status(EXECUTOR_RUNNING)

        # The pause is over: drop its notification; the push still tells the user.
        self._dismiss_pause_notification()
        await self._notify(
            self._text(
                "notify_resumed",
                recipe=self._current_recipe,
                step=self._current_step,
                total=self._total_steps,
            ),
            persistent=False,
        )
        return True

    def _pause_text(
        self,
        fault_description: str,
        interrupted: str | None,
        retries: int,
        max_wait_min: int,
    ) -> str:
        """Return the pause notification: what happened and what happens next."""
        lines = [
            self._text(
                "notify_paused",
                recipe=self._current_recipe,
                step=self._current_step,
                total=self._total_steps,
                fault=fault_description,
            )
        ]
        if interrupted is None:
            lines.append(self._text("pause_then_continue"))
        elif self._fault_action() == FAULT_ACTION_SKIP:
            lines.append(self._text("pause_then_skip", label=interrupted))
        elif max_retries := self._max_fault_retries():
            lines.append(
                self._text(
                    "pause_then_repeat_limited",
                    label=interrupted,
                    repeat=retries + 1,
                    max_retries=max_retries,
                )
            )
        else:
            lines.append(self._text("pause_then_repeat", label=interrupted))
        if max_wait_min:
            lines.append(self._text("pause_time_limit", minutes=max_wait_min))
        else:
            lines.append(self._text("pause_no_time_limit"))
        return "\n".join(lines)

    def _max_fault_wait_minutes(self) -> int:
        """Return the configured max fault wait in minutes (0 = forever)."""
        raw = self.config.get("max_fault_wait") or 0
        try:
            return max(0, int(raw))
        except (TypeError, ValueError):
            _LOGGER.warning("Invalid max_fault_wait %r — waiting forever", raw)
            return 0

    def _fault_action(self) -> str:
        """Return the configured fault policy (retry / skip / fail)."""
        raw = self.config.get("fault_action")
        if raw in FAULT_ACTIONS:
            return raw
        if raw not in (None, ""):
            _LOGGER.warning(
                "Invalid fault_action %r — using '%s'", raw, DEFAULT_FAULT_ACTION
            )
        return DEFAULT_FAULT_ACTION

    def _max_fault_retries(self) -> int:
        """Return how often one action may be repeated after faults (0 = unlimited)."""
        raw = self.config.get("max_fault_retries")
        if raw is None or raw == "":
            return DEFAULT_MAX_FAULT_RETRIES
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = -1
        if value < 0:
            _LOGGER.warning(
                "Invalid max_fault_retries %r — using %s", raw, DEFAULT_MAX_FAULT_RETRIES
            )
            return DEFAULT_MAX_FAULT_RETRIES
        return value

    # ------------------------------------------------------------------
    # Waiting helpers (abort-aware)
    # ------------------------------------------------------------------

    def _abort_requested(self) -> bool:
        """Return True (and set status idle) if an abort was requested."""
        if self._abort_event.is_set():
            self._set_status(EXECUTOR_IDLE)
            return True
        return False

    async def _wait_or_abort(self, event: asyncio.Event, timeout: float | None) -> str:
        """Wait for *event*, the abort event or the timeout.

        Returns "abort", "event" or "timeout" (abort wins if both are set).
        """
        if not self._abort_event.is_set() and not event.is_set():
            waiters = {
                asyncio.ensure_future(self._abort_event.wait()),
                asyncio.ensure_future(event.wait()),
            }
            try:
                await asyncio.wait(
                    waiters, timeout=timeout, return_when=asyncio.FIRST_COMPLETED
                )
            finally:
                for waiter in waiters:
                    waiter.cancel()
        if self._abort_event.is_set():
            return "abort"
        if event.is_set():
            return "event"
        return "timeout"

    async def _sleep(self, seconds: float) -> bool:
        """Sleep that ends early on abort. Returns False if aborted."""
        if self._abort_event.is_set():
            return False
        try:
            await asyncio.wait_for(self._abort_event.wait(), timeout=seconds)
        except TimeoutError:
            return True
        return False

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _offline_reason(self, entity_ids: Iterable[str]) -> _Reason | None:
        """Return why the machine is offline, or None when all entities are usable."""
        for entity_id in entity_ids:
            state = self.hass.states.get(entity_id)
            if state is None:
                return _Reason("reason_offline_no_state", {"entity_id": entity_id})
            if state.state == STATE_UNAVAILABLE:
                return _Reason("reason_offline_unavailable", {"entity_id": entity_id})
        return None

    def _double_switch_problem(self, double: bool) -> _Reason | None:
        """Return why the configured double switch cannot set the portion, or None.

        Home Assistant skips turn_on / turn_off on an unavailable entity, so the
        machine would keep whatever portion was set before: that is an offline
        machine. A switch without any state (removed or misconfigured) fails a
        double portion; for a single portion it is only warned about and skipped.
        """
        double_entity = self.config.get("machine_double_switch")
        if not double_entity:
            return None
        state = self.hass.states.get(double_entity)
        if state is None:
            if double:
                return _Reason("reason_double_switch_missing", {"entity_id": double_entity})
            return None
        if state.state == STATE_UNAVAILABLE:
            return _Reason("reason_offline_unavailable", {"entity_id": double_entity})
        return None

    def _active_fault_sensors(self) -> list[str]:
        """Return the entity IDs of all fault sensors that are ON right now."""
        return [
            sensor_id
            for sensor_id in self.config.get("fault_sensors", [])
            if (state := self.hass.states.get(sensor_id)) and state.state == "on"
        ]

    def _get_active_fault(self) -> str | None:
        """Return description of first active fault sensor, or None."""
        for sensor_id in self.config.get("fault_sensors", []):
            state = self.hass.states.get(sensor_id)
            if state and state.state == "on":
                return state.attributes.get("friendly_name", sensor_id)
        return None

    def _text(self, key: str, **placeholders: object) -> str:
        """Return a runtime text in the instance language (see messages.py)."""
        return message(self.hass, key, **placeholders)

    async def _fail(
        self, key: str, placeholders: dict[str, object] | None = None, **kwargs: object
    ) -> None:
        """Mark recipe as failed and send notifications.

        The reason is the message *key* with its placeholders, given as a dict
        or as keyword arguments. It is stored, sent with the failed event and
        notified in the instance language.

        When an abort was requested (before or while the texts load), the run
        ends as aborted instead: status idle, no failed event, no notification.
        """
        if self._abort_requested():
            return
        await async_load_messages(self.hass)
        reason = self._text(key, **(placeholders or {}), **kwargs)
        if self._abort_requested():
            _LOGGER.info(
                "Recipe '%s' was aborted; not reporting the failure: %s",
                self._current_recipe, reason,
            )
            return
        _LOGGER.error(
            "Recipe '%s' failed at step %d/%d: %s",
            self._current_recipe, self._current_step, self._total_steps, reason
        )
        self._error = reason
        self._set_status(EXECUTOR_ERROR)

        self.hass.bus.async_fire(
            EVENT_RECIPE_FAILED,
            self._event_data(step=self._current_step, reason=reason),
        )

        await self._notify(
            self._text(
                "notify_failed",
                recipe=self._current_recipe,
                step=self._current_step,
                total=self._total_steps,
                reason=reason,
            )
        )

    def _dismiss_notification(self) -> None:
        """Remove the status notification (pause or failure), if any."""
        self._pause_notification_shown = False
        persistent_notification.async_dismiss(self.hass, NOTIFICATION_ID)

    def _dismiss_pause_notification(self) -> None:
        """Remove the status notification when it only reports a pause."""
        if self._pause_notification_shown:
            self._dismiss_notification()

    async def _notify(self, message: str, persistent: bool = True) -> None:
        """Send persistent notification + optional mobile push. Never raises.

        With *persistent* False only the mobile push is sent.
        """
        if persistent:
            self._pause_notification_shown = False
            # Created directly (not via the service) so a later dismiss cannot
            # overtake it.
            try:
                persistent_notification.async_create(
                    self.hass, message, title=NOTIFICATION_TITLE, notification_id=NOTIFICATION_ID
                )
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning("Failed to create persistent notification: %s", exc)

        notify_service = self.config.get("notify_service", "")
        if notify_service and notify_service != "none":
            try:
                domain, service = notify_service.rsplit(".", 1)
                await self.hass.services.async_call(
                    domain, service,
                    {"title": f"☕ {NOTIFICATION_TITLE}", "message": message},
                    blocking=False,
                )
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning(
                    "Failed to send mobile notification via '%s': %s", notify_service, exc
                )

    def _event_data(self, **extra) -> dict:
        """Event payload: the recipe name and key plus *extra*."""
        return {
            "recipe": self._current_recipe,
            "recipe_key": self._current_recipe_key,
            **extra,
        }

    def _set_status(self, status: str) -> None:
        self._status = status
        self.async_notify_listeners()

    def _get_drink_options(self, drink_entity: str) -> list[str]:
        """Return the list of valid options from the select entity."""
        state = self.hass.states.get(drink_entity)
        if state:
            return list(state.attributes.get("options", []))
        return []

    def _resolve_drink_option(self, drink: str, drink_entity: str) -> str | None:
        """
        Return the correctly-cased option name for *drink* from the select entity.
        Tries exact match first, then case-insensitive. Returns None if not found.
        """
        options = self._get_drink_options(drink_entity)
        if not options:
            # Entity unavailable — can't validate; pass through as-is and let HA decide
            _LOGGER.warning(
                "Could not read options from '%s' — using drink name as-is: %s",
                drink_entity, drink,
            )
            return drink
        if drink in options:
            return drink
        drink_lower = drink.lower()
        for opt in options:
            if opt.lower() == drink_lower:
                _LOGGER.warning(
                    "Drink name '%s' matched to '%s' (case-insensitive). "
                    "Update the recipe to use the exact name.",
                    drink, opt,
                )
                return opt
        return None

    def _cleanup(self) -> None:
        self._current_step_drink = None
