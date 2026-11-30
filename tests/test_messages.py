"""Tests for localised runtime messages and the status notification."""
from __future__ import annotations

from typing import Any

import pytest
from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import translation
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
)

from custom_components.coffee_recipe_manager.const import (
    DOMAIN,
    EVENT_RECIPE_FAILED,
    EXECUTOR_COMPLETED,
    EXECUTOR_ERROR,
    EXECUTOR_RUNNING,
    EXECUTOR_WAITING_FAULT_CLEAR,
    FAULT_ACTION_RETRY,
    FAULT_ACTION_SKIP,
)
from custom_components.coffee_recipe_manager.executor import NOTIFICATION_ID, RecipeExecutor
from custom_components.coffee_recipe_manager.messages import async_load_messages, message

from .conftest import (
    DOUBLE_SWITCH,
    DRINK_SELECT,
    FAULT_TRAY,
    FAULT_WATER,
    START_SWITCH,
    FakeMachine,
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


async def _executor(hass: HomeAssistant, **overrides: Any) -> RecipeExecutor:
    ex = RecipeExecutor(hass, _config(**overrides))
    await ex.async_initialize()
    return ex


async def _finish(ex: RecipeExecutor) -> None:
    await wait_until(lambda: ex._task is not None and ex._task.done())


def _notification(hass: HomeAssistant) -> str | None:
    notifications = persistent_notification._async_get_or_create_notifications(hass)
    entry = notifications.get(NOTIFICATION_ID)
    return entry["message"] if entry else None


async def _pause_during_drink(
    hass: HomeAssistant, machine: FakeMachine, ex: RecipeExecutor
) -> str:
    """Start a drink, fault it, return the pause notification text."""
    machine.auto = False
    await ex.brew("Faulty", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)
    machine.set(FAULT_WATER, "on")
    await wait_until(lambda: ex.status == EXECUTOR_WAITING_FAULT_CLEAR)
    text = _notification(hass)
    assert text is not None
    return text


# ── Language ────────────────────────────────────────────────────────────────


async def test_failure_reason_in_ukrainian(hass: HomeAssistant, machine: FakeMachine) -> None:
    """With a Ukrainian instance the reason, event and notification are Ukrainian."""
    hass.config.language = "uk"
    failed = async_capture_events(hass, EVENT_RECIPE_FAILED)
    ex = await _executor(hass)
    await ex.brew("Погана", [{"drink": "Mocha", "timeout": 60}])
    await _finish(ex)
    await hass.async_block_till_done()

    assert ex.status == EXECUTOR_ERROR
    assert ex.error.startswith("Напій «Mocha» не знайдено")
    assert failed[0].data["reason"] == ex.error
    text = _notification(hass)
    assert text.startswith("☕ Рецепт не вдався: Погана")
    assert ex.error in text


async def test_pause_notification_in_ukrainian(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """The pause notification follows the instance language too."""
    hass.config.language = "uk"
    ex = await _executor(hass)
    text = await _pause_during_drink(hass, machine, ex)
    assert text.startswith("⚠️ Рецепт на паузі: Faulty")
    assert "«Espresso» буде повторено" in text
    assert "30 хв" in text
    await ex.abort()


async def test_unknown_language_falls_back_to_english(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """A language without a translation file gets English texts."""
    hass.config.language = "xx"
    ex = await _executor(hass)
    await ex.brew("Bad", [{"drink": "Mocha", "timeout": 60}])
    await _finish(ex)
    assert ex.error.startswith('Drink "Mocha" not found')
    assert _notification(hass).startswith("☕ Recipe failed: Bad")


async def test_executor_without_setup_is_english(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """An executor built without a config entry still produces English texts."""
    ex = await _executor(hass)
    machine.set(START_SWITCH, "unavailable")
    await ex.brew("Offline", [{"drink": "Espresso", "timeout": 60}])
    await _finish(ex)
    assert ex.error == f"Machine is offline: {START_SWITCH} is unavailable"


async def test_message_helper_fallbacks(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unknown keys return the key; a language not loaded yet falls back to English."""
    await async_load_messages(hass)
    assert message(hass, "reason_timeout", timeout=5) == (
        "Timeout after 5s waiting for machine to finish"
    )
    assert message(hass, "no_such_key") == "no_such_key"
    # A text may have a placeholder that is called "key".
    assert message(hass, "text_recipe_not_found", key="gone") == "Recipe `gone` not found."
    # A placeholder missing from the call leaves the text unformatted.
    assert "{timeout}" in message(hass, "reason_timeout", other=1)

    hass.config.language = "uk"
    await async_load_messages(hass)
    assert message(hass, "text_no_recipes") == "Рецептів не знайдено."

    # Ukrainian not in the cache (the tests share one translation cache, so
    # simulate it): English is used.
    real = translation.async_get_cached_translations

    def _without_uk(hass: HomeAssistant, language: str, *args: Any) -> dict[str, str]:
        return {} if language == "uk" else real(hass, language, *args)

    monkeypatch.setattr(translation, "async_get_cached_translations", _without_uk)
    assert message(hass, "text_no_recipes") == "No recipes found."


# ── Pause text per fault policy ─────────────────────────────────────────────


@pytest.mark.parametrize(
    ("overrides", "expected", "not_expected"),
    [
        (
            {"fault_action": FAULT_ACTION_RETRY, "max_fault_retries": 3},
            '"Espresso" is then repeated (repeat 1 of at most 3)',
            "skipped",
        ),
        (
            {"fault_action": FAULT_ACTION_RETRY, "max_fault_retries": 0},
            '"Espresso" is then repeated and the recipe continues',
            "at most",
        ),
        (
            {"fault_action": FAULT_ACTION_SKIP},
            '"Espresso" is then skipped',
            "repeated",
        ),
    ],
    ids=["retry_limited", "retry_unlimited", "skip"],
)
async def test_pause_text_follows_fault_policy(
    hass: HomeAssistant,
    machine: FakeMachine,
    overrides: dict[str, Any],
    expected: str,
    not_expected: str,
) -> None:
    """The pause notification says what happens to the interrupted drink."""
    ex = await _executor(hass, **overrides)
    text = await _pause_during_drink(hass, machine, ex)
    assert text.startswith("⚠️ Recipe paused: Faulty\nStep 1/1\nFault: ")
    assert expected in text
    assert not_expected not in text
    assert "within 30 min, the recipe is stopped" in text
    await ex.abort()


async def test_pause_text_before_start_and_without_limit(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """A fault before anything started just continues; no limit says so."""
    ex = await _executor(hass, max_fault_wait=0)
    machine.set(FAULT_TRAY, "on")
    await ex.brew("Blocked", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: ex.status == EXECUTOR_WAITING_FAULT_CLEAR)
    text = _notification(hass)
    assert "Nothing was started yet" in text
    assert "waits until the fault is fixed" in text
    await ex.abort()


# ── Status notification lifecycle ───────────────────────────────────────────


async def test_pause_notification_dismissed_on_resume_and_push_sent(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """Resuming removes the pause notification; the push gets both texts."""
    pushes: list[ServiceCall] = []

    async def _push(call: ServiceCall) -> None:
        pushes.append(call)

    hass.services.async_register("notify", "phone", _push)
    ex = await _executor(hass, notify_service="notify.phone")
    machine.set(FAULT_TRAY, "on")
    await ex.brew("Blocked", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: ex.status == EXECUTOR_WAITING_FAULT_CLEAR)
    assert _notification(hass) is not None

    machine.set(FAULT_TRAY, "off")
    await wait_until(lambda: ex.status in (EXECUTOR_RUNNING, EXECUTOR_COMPLETED))
    await _finish(ex)
    await hass.async_block_till_done()
    assert ex.status == EXECUTOR_COMPLETED
    assert _notification(hass) is None
    assert [call.data["message"].split("\n")[0] for call in pushes] == [
        "⚠️ Recipe paused: Blocked",
        "✅ Fault resolved. Resuming recipe: Blocked",
    ]
    assert pushes[0].data["title"] == "☕ Coffee Recipe Manager"


async def test_pause_notification_dismissed_on_abort(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """Aborting a paused recipe removes its pause notification."""
    ex = await _executor(hass)
    await _pause_during_drink(hass, machine, ex)
    await ex.abort()
    assert _notification(hass) is None


async def test_failure_notification_kept_until_next_brew(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """A failure stays after abort / completion checks and goes when the next run starts."""
    ex = await _executor(hass)
    await ex.brew("Bad", [{"drink": "Mocha", "timeout": 60}])
    await _finish(ex)
    assert _notification(hass).startswith("☕ Recipe failed")

    await ex.abort()
    assert _notification(hass).startswith("☕ Recipe failed")

    await ex.brew("Good", [{"drink": "Espresso", "timeout": 60}])
    assert _notification(hass) is None
    await _finish(ex)
    assert ex.status == EXECUTOR_COMPLETED
    assert _notification(hass) is None


async def test_failure_after_pause_replaces_pause_notification(
    hass: HomeAssistant, machine: FakeMachine
) -> None:
    """A fault policy "fail" after a pause leaves the failure notification."""
    ex = await _executor(hass, fault_action="fail")
    machine.auto = False
    machine.set(FAULT_TRAY, "on")
    await ex.brew("Faulty", [{"drink": "Espresso", "timeout": 60}])
    await wait_until(lambda: ex.status == EXECUTOR_WAITING_FAULT_CLEAR)
    machine.set(FAULT_TRAY, "off")
    await wait_until(lambda: machine.turn_on_calls(START_SWITCH) == 1)
    machine.set(FAULT_WATER, "on")
    await _finish(ex)
    assert ex.status == EXECUTOR_ERROR
    assert ex.error == f'Fault during "Espresso": {FAULT_WATER} = on'
    assert _notification(hass).startswith("☕ Recipe failed")


# ── Service and button errors ───────────────────────────────────────────────


async def test_service_errors_are_translated_and_readable(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Errors keep their class, carry a translation key and read well in English."""
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN, "brew_recipe", {"recipe_name": "nope"}, blocking=True
        )
    assert err.value.translation_domain == DOMAIN
    assert err.value.translation_key == "recipe_not_found"
    assert str(err.value) == 'Recipe "nope" not found. Available keys: morning, americano'

    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN, "add_recipe", {"name": "Bad", "steps": [{"drink": "Mocha"}]},
            blocking=True,
        )
    assert str(err.value) == (
        'Recipe "Bad" uses drinks not configured for this machine: Mocha. '
        "Allowed: Espresso, Americano, Cappuccino, HotMilk"
    )

    with pytest.raises(ServiceValidationError, match='name "☕"'):
        await hass.services.async_call(
            DOMAIN, "add_recipe", {"name": "☕", "steps": [{"drink": "Espresso"}]},
            blocking=True,
        )


async def test_service_errors_stay_english_in_log_text(
    hass: HomeAssistant, setup_integration: MockConfigEntry, sample_recipes
) -> None:
    """str() of a translated error is English whatever the instance language."""
    hass.config.language = "uk"
    sample_recipes.write_text("recipes: [broken\n", encoding="utf-8")
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(DOMAIN, "reload_recipes", {}, blocking=True)
    assert err.value.translation_key == "recipes_file_not_loaded"
    assert str(err.value).startswith("Recipes file could not be loaded: Cannot read ")


async def test_brew_button_errors_translated(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The Brew button raises translated errors for a missing select or recipe."""
    entry_data = hass.data[DOMAIN][setup_integration.entry_id]
    select_entity = entry_data["recipe_select"]
    button = "button.coffee_recipe_manager_brew_selected_recipe"

    entry_data["recipe_select"] = None
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert err.value.translation_key == "brew_select_not_loaded"
    assert "recipe select entity" in str(err.value)

    entry_data["recipe_select"] = select_entity
    # Deleted between choosing the recipe and pressing Brew.
    storage = entry_data["storage"]
    storage.get_recipe = lambda key: None
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert err.value.translation_key == "brew_recipe_gone"
    assert str(err.value) == (
        'Cannot brew: the selected recipe "morning" no longer exists. '
        "Pick another recipe and try again"
    )


async def test_notifications_follow_language(
    hass: HomeAssistant, machine: FakeMachine, sample_recipes, config_entry
) -> None:
    """Service and button notifications use the instance language."""
    hass.config.language = "uk"
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    await hass.services.async_call(DOMAIN, "list_recipes", {}, blocking=True)
    await hass.services.async_call(
        DOMAIN, "get_recipe", {"recipe_name": "morning"}, blocking=True
    )
    await hass.services.async_call(
        "button", "press",
        {"entity_id": "button.coffee_recipe_manager_view_selected_recipe"},
        blocking=True,
    )
    await hass.services.async_call(
        "button", "press",
        {"entity_id": "button.coffee_recipe_manager_edit_recipes"},
        blocking=True,
    )
    notifications = persistent_notification._async_get_or_create_notifications(hass)
    assert notifications[f"{DOMAIN}_list"]["title"] == "Рецепти кави"
    assert notifications[f"{DOMAIN}_detail_morning"]["title"] == "Деталі рецепта"
    assert notifications[f"{DOMAIN}_view"]["title"] == "Рецепт: Morning"
    assert "Відкрити редактор рецептів" in notifications[f"{DOMAIN}_edit_shortcut"]["message"]


async def test_view_button_without_recipes(
    hass: HomeAssistant, machine: FakeMachine, recipes_path, config_entry
) -> None:
    """With no recipes the View button and list_recipes say so."""
    recipes_path.write_text("recipes: {}\n", encoding="utf-8")
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    await hass.services.async_call(
        "button", "press",
        {"entity_id": "button.coffee_recipe_manager_view_selected_recipe"},
        blocking=True,
    )
    await hass.services.async_call(DOMAIN, "list_recipes", {}, blocking=True)
    notifications = persistent_notification._async_get_or_create_notifications(hass)
    assert notifications[f"{DOMAIN}_view"]["message"] == "No recipe selected."
    assert notifications[f"{DOMAIN}_list"]["message"] == "No recipes found."
