"""Coffee Recipe Executor - core state machine."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    BREW_STATS_STORE_KEY,
    BREW_STATS_STORE_VERSION,
    DEFAULT_STEP_TIMEOUT,
    DOMAIN,
    EVENT_RECIPE_COMPLETED,
    EVENT_RECIPE_FAILED,
    EVENT_RECIPE_STARTED,
    EVENT_STEP_STARTED,
    EXECUTOR_COMPLETED,
    EXECUTOR_ERROR,
    EXECUTOR_IDLE,
    EXECUTOR_RUNNING,
    EXECUTOR_WAITING_FAULT_CLEAR,
)

if TYPE_CHECKING:
    from homeassistant.core import Event, EventStateChangedData

_LOGGER = logging.getLogger(__name__)

# Timing (seconds). Module-level so tests can patch them.
DRINK_SETTLE_DELAY = 2  # after select/double, before pressing Start
SWITCH_RUN_SETTLE_DELAY = 5  # between repeated runs of one auxiliary switch
COMPLETION_GRACE = 5  # extra time on top of the step timeout
FAULT_RESUME_DELAY = 2  # after all faults cleared, before resuming
ABORT_GRACE_PERIOD = 5  # how long abort waits for the run to stop by itself

# Results of _activate_and_wait
_RESULT_OK = "ok"
_RESULT_RETRY = "retry"  # a fault occurred and was cleared: repeat the action
_RESULT_STOP = "stop"  # aborted or failed: status is already set

_NO_DRINK_VALUES = ("", "none")


class RecipeExecutor:
    """Executes coffee recipes step by step with fault monitoring."""

    def __init__(
        self,
        hass: HomeAssistant,
        config: dict,
        on_state_change: Callable | None = None,
    ) -> None:
        self.hass = hass
        self.config = config
        self.on_state_change = on_state_change

        self._status = EXECUTOR_IDLE
        self._current_recipe: str | None = None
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

    # ------------------------------------------------------------------
    # Public control
    # ------------------------------------------------------------------

    async def brew(
        self, recipe_name: str, steps: list[dict], recipe_key: str | None = None
    ) -> None:
        """Start brewing a recipe. Stops any unfinished run first.

        *recipe_key* is the key the brew is counted under (the name if omitted).
        """
        async with self._control_lock:
            if self._task is not None and not self._task.done():
                _LOGGER.info(
                    "Stopping unfinished recipe '%s' (status %s) before starting '%s'",
                    self._current_recipe, self._status, recipe_name,
                )
                await self._async_stop_run()

            self._abort_event.clear()
            self._current_recipe = recipe_name
            self._total_steps = len(steps)
            self._current_step = 0
            self._current_step_drink = None
            self._error = None
            self._set_status(EXECUTOR_RUNNING)

            self.hass.bus.async_fire(EVENT_RECIPE_STARTED, {"recipe": recipe_name})
            _LOGGER.info("Starting recipe: %s (%d steps)", recipe_name, len(steps))

            self._task = self.hass.async_create_background_task(
                self._run(recipe_name, steps, recipe_key or recipe_name),
                f"{DOMAIN} recipe {recipe_name}",
            )

    async def abort(self) -> None:
        """Abort the current recipe (if any). Always ends in status idle."""
        async with self._control_lock:
            _LOGGER.info("Aborting recipe: %s", self._current_recipe)
            await self._async_stop_run()
            self._cleanup()
            self._set_status(EXECUTOR_IDLE)

    async def _async_stop_run(self) -> None:
        """Signal abort and wait until the run task has finished."""
        self._abort_event.set()
        task = self._task
        if task is None or task.done():
            return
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
                    {"recipe": recipe_name, "step": idx + 1, "total": self._total_steps},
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
            self._set_status(EXECUTOR_COMPLETED)
            self.hass.bus.async_fire(EVENT_RECIPE_COMPLETED, {"recipe": recipe_name})
            _LOGGER.info("Recipe '%s' completed successfully", recipe_name)
            self.hass.async_create_task(self._save_stats())

        except asyncio.CancelledError:
            _LOGGER.info("Recipe task cancelled")
        except Exception as exc:  # noqa: BLE001
            _LOGGER.exception("Unexpected error in recipe '%s'", recipe_name)
            await self._fail(str(exc))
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
        # Resolve drink name case-insensitively against the select entity options.
        # This tolerates minor capitalisation differences (e.g. "Hotmilk" vs "HotMilk").
        drink_entity = self.config["machine_drink_select"]
        start_entity = self.config["machine_start_switch"]
        resolved = self._resolve_drink_option(drink, drink_entity)
        if resolved is None:
            await self._fail(
                f"Drink '{drink}' not found in select entity '{drink_entity}'. "
                f"Valid options: {self._get_drink_options(drink_entity)}"
            )
            return False

        while True:
            if self._abort_requested():
                return False

            # 1. Check faults BEFORE starting — wait until cleared
            fault = self._get_active_fault()
            if fault:
                if not await self._wait_for_fault_clear(fault):
                    return False
                continue

            # 2. Select drink
            self._current_step_drink = resolved
            self._set_status(EXECUTOR_RUNNING)
            await self.hass.services.async_call(
                "select", "select_option",
                {"entity_id": drink_entity, "option": resolved},
                blocking=True,
            )

            # 3. Set double if needed
            double_entity = self.config.get("machine_double_switch")
            if double_entity:
                if self.hass.states.get(double_entity) is None:
                    _LOGGER.warning(
                        "Double switch entity '%s' not found — skipping double setting",
                        double_entity,
                    )
                else:
                    if self._abort_requested():
                        return False
                    await self.hass.services.async_call(
                        "switch", "turn_on" if double else "turn_off",
                        {"entity_id": double_entity},
                        blocking=True,
                    )

            # Small delay to let the machine accept the settings
            if not await self._sleep(DRINK_SETTLE_DELAY):
                self._abort_requested()
                return False

            # 4. Press Start and wait for the start switch to go ON -> OFF
            result = await self._activate_and_wait(start_entity, timeout, label=None)
            if result == _RESULT_OK:
                return True
            if result == _RESULT_RETRY:
                _LOGGER.info(
                    "Recipe '%s' step %d: fault cleared, restarting step",
                    self._current_recipe, self._current_step,
                )
                continue
            return False

    async def _run_switches(self, switch_runs: list[tuple[str, int]], timeout: int) -> bool:
        """Run each auxiliary switch the requested number of times, in sequence."""
        # Validate all entities before starting
        for entity_id, _ in switch_runs:
            if self.hass.states.get(entity_id) is None:
                await self._fail(
                    f"Switch entity '{entity_id}' not found. "
                    f"Check the entity ID in the recipe."
                )
                return False

        for entity_id, count in switch_runs:
            _LOGGER.debug(
                "[CRM] switch loop START: entity=%s count=%d timeout=%d recipe='%s' step=%d",
                entity_id, count, timeout, self._current_recipe, self._current_step,
            )
            for run_num in range(count):
                run_start = self.hass.loop.time()
                _LOGGER.debug("[CRM] run %d/%d BEGIN entity=%s", run_num + 1, count, entity_id)

                while True:
                    if self._abort_requested():
                        return False

                    fault = self._get_active_fault()
                    if fault:
                        if not await self._wait_for_fault_clear(fault):
                            return False
                        continue

                    self._current_step_drink = entity_id
                    self._set_status(EXECUTOR_RUNNING)

                    result = await self._activate_and_wait(entity_id, timeout, label=entity_id)
                    _LOGGER.debug(
                        "[CRM] _activate_and_wait returned '%s' entity=%s run %d/%d",
                        result, entity_id, run_num + 1, count,
                    )
                    if result == _RESULT_OK:
                        break  # next run / next switch
                    if result == _RESULT_RETRY:
                        _LOGGER.debug(
                            "[CRM] fault cleared, restarting switch '%s' (run %d/%d)",
                            entity_id, run_num + 1, count,
                        )
                        continue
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

    async def _activate_and_wait(
        self, switch_entity: str, timeout: int, label: str | None
    ) -> str:
        """Turn on *switch_entity* and wait until the machine has finished.

        Used for both the drink path (switch_entity is machine_start_switch) and
        auxiliary switches. The state listener is registered BEFORE turn_on so
        fast ON -> OFF cycles cannot be missed.

        Each watched entity moves ``unknown -> on -> done``: an entity that is
        already OFF is not done; one already ON before turn_on counts as "on";
        only an observed ON -> OFF makes it "done". The run is complete when
        BOTH switch_entity and machine_start_switch are done (for the drink
        path they are the same entity).

        The total wait is ``timeout + COMPLETION_GRACE`` seconds. A fault sensor
        turning on pauses the recipe until the fault is cleared.

        Returns "ok", "retry" (fault cleared, repeat the action) or "stop"
        (aborted or failed; status already set).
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
            # Check faults before starting
            fault = self._get_active_fault()
            if fault:
                cleared = await self._wait_for_fault_clear(fault)
                return _RESULT_RETRY if cleared else _RESULT_STOP

            if self._abort_requested():
                return _RESULT_STOP

            # Something already ON (e.g. machine mid-operation) counts as "on" so the
            # upcoming OFF transition is recognised. OFF/idle stays "unknown".
            for entity in tracked:
                current = self.hass.states.get(entity)
                if current is not None and current.state == "on":
                    tracked[entity] = "on"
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

            if fault_detected:
                cleared = await self._wait_for_fault_clear(
                    ", ".join(fault_detected), fault_entities
                )
                return _RESULT_RETRY if cleared else _RESULT_STOP

            if outcome == "timeout":
                if label:
                    reason = f"Timeout after {timeout}s waiting for machine to finish '{label}'"
                else:
                    reason = f"Timeout after {timeout}s waiting for machine to finish"
                await self._fail(reason)
                return _RESULT_STOP

            return _RESULT_OK
        finally:
            unsub()

    async def _wait_for_fault_clear(
        self, fault_description: str, sensors: Iterable[str] | None = None
    ) -> bool:
        """Pause the recipe until the fault is really gone.

        *sensors* are the fault sensors already known to have reported the fault;
        sensors that are ON now or turn ON during the pause are added to them.
        The recipe resumes only when every one of those sensors reports an explicit
        "off". A sensor that went unavailable/unknown (machine lost power or
        network) keeps the recipe paused, because the fault may still be there.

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

        limit_text = (
            f"The recipe will be cancelled if it is not fixed within {max_wait_min} min."
            if max_wait_min else ""
        )
        await self._notify(
            f"⚠️ Recipe paused: {self._current_recipe}\n"
            f"Step {self._current_step}/{self._total_steps}\n"
            f"Fault: {fault_description}\n"
            f"Fix the issue and brewing will resume automatically."
            + (f"\n{limit_text}" if limit_text else "")
        )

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
                        f"Fault '{fault_description}' was not cleared within "
                        f"{max_wait_min} min"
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

        await self._notify(
            f"✅ Fault resolved. Resuming recipe: {self._current_recipe}\n"
            f"Step {self._current_step}/{self._total_steps}"
        )
        return True

    def _max_fault_wait_minutes(self) -> int:
        """Return the configured max fault wait in minutes (0 = forever)."""
        raw = self.config.get("max_fault_wait") or 0
        try:
            return max(0, int(raw))
        except (TypeError, ValueError):
            _LOGGER.warning("Invalid max_fault_wait %r — waiting forever", raw)
            return 0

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

    async def _fail(self, reason: str) -> None:
        """Mark recipe as failed and send notifications."""
        _LOGGER.error(
            "Recipe '%s' failed at step %d/%d: %s",
            self._current_recipe, self._current_step, self._total_steps, reason
        )
        self._error = reason
        self._set_status(EXECUTOR_ERROR)

        self.hass.bus.async_fire(
            EVENT_RECIPE_FAILED,
            {
                "recipe": self._current_recipe,
                "step": self._current_step,
                "reason": reason,
            },
        )

        await self._notify(
            f"☕ Recipe failed: {self._current_recipe}\n"
            f"Step {self._current_step}/{self._total_steps}\n"
            f"Reason: {reason}"
        )

    async def _notify(self, message: str) -> None:
        """Send persistent notification + optional mobile push. Never raises."""
        try:
            await self.hass.services.async_call(
                "persistent_notification", "create",
                {
                    "title": "Coffee Recipe Manager",
                    "message": message,
                    "notification_id": f"{DOMAIN}_notification",
                },
                blocking=False,
            )
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Failed to create persistent notification: %s", exc)

        notify_service = self.config.get("notify_service", "")
        if notify_service and notify_service != "none":
            try:
                domain, service = notify_service.rsplit(".", 1)
                await self.hass.services.async_call(
                    domain, service,
                    {"title": "☕ Coffee Recipe Manager", "message": message},
                    blocking=False,
                )
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning(
                    "Failed to send mobile notification via '%s': %s", notify_service, exc
                )

    def _set_status(self, status: str) -> None:
        self._status = status
        if self.on_state_change:
            self.on_state_change()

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
