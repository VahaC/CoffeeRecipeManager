"""Config flow for Coffee Recipe Manager."""
from __future__ import annotations

import copy
import logging
import os
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback, valid_entity_id
from homeassistant.helpers import selector

from .const import (
    CONF_AUXILIARY_SWITCHES,
    CONF_DRINK_OPTIONS,
    CONF_FAULT_ACTION,
    CONF_FAULT_SENSORS,
    CONF_MACHINE_DOUBLE_SWITCH,
    CONF_MACHINE_DRINK_SELECT,
    CONF_MACHINE_START_SWITCH,
    CONF_MAX_FAULT_RETRIES,
    CONF_MAX_FAULT_WAIT,
    CONF_NOTIFY_SERVICE,
    CONF_RECIPES_FILE,
    DEFAULT_AUXILIARY_SWITCHES,
    DEFAULT_DRINK_SELECT,
    DEFAULT_FAULT_ACTION,
    DEFAULT_FAULT_SENSORS,
    DEFAULT_MAX_FAULT_RETRIES,
    DEFAULT_MAX_FAULT_WAIT,
    DEFAULT_RECIPES_FILE,
    DEFAULT_START_SWITCH,
    DEFAULT_STEP_TIMEOUT,
    DOMAIN,
    DRINK_OPTIONS,
    FAULT_ACTIONS,
    MAX_AUX_SWITCHES,
    MAX_FAULT_RETRIES,
    MAX_STEP_TIMEOUT,
    MAX_SWITCH_COUNT,
    MIN_STEP_TIMEOUT,
)
from .formatting import format_step, switch_display_name
from .storage import RecipeFileError, RecipeStorage, recipe_key_from_name

_LOGGER = logging.getLogger(__name__)

DOCS_URL = "https://github.com/VahaC/CoffeeRecipeManager"

MAX_FAULT_WAIT_MINUTES = 1440  # upper bound of the "max fault wait" field

NOTIFY_NONE = "none"

# Entity ids the runtime cannot work without; checked for existence.
_REQUIRED_ENTITY_KEYS = (CONF_MACHINE_DRINK_SELECT, CONF_MACHINE_START_SWITCH)

# Actions of the recipe steps overview form.
STEPS_ACTION_SAVE = "save"
STEPS_ACTION_ADD = "add"
STEPS_ACTION_EDIT = "edit"
STEPS_ACTION_DELETE = "delete"
STEPS_ACTION_MOVE_UP = "move_up"
STEPS_ACTION_MOVE_DOWN = "move_down"
STEPS_ACTIONS = [
    STEPS_ACTION_SAVE,
    STEPS_ACTION_ADD,
    STEPS_ACTION_EDIT,
    STEPS_ACTION_DELETE,
    STEPS_ACTION_MOVE_UP,
    STEPS_ACTION_MOVE_DOWN,
]
# Actions that apply to the step picked in the "step" field.
_STEP_TARGET_ACTIONS = (
    STEPS_ACTION_EDIT,
    STEPS_ACTION_DELETE,
    STEPS_ACTION_MOVE_UP,
    STEPS_ACTION_MOVE_DOWN,
)


# ----------------------------------------------------------------------
# Shared helpers
# ----------------------------------------------------------------------


def _get_machine_drink_options(hass: HomeAssistant, entity_id: str | None) -> list[str]:
    """Return drink options from the machine's select entity, falling back to DRINK_OPTIONS."""
    if entity_id:
        state = hass.states.get(entity_id)
        if state:
            opts = state.attributes.get("options", [])
            if opts:
                return list(opts)
    return list(DRINK_OPTIONS)


def _current(config: dict[str, Any], key: str, default: Any) -> Any:
    """Return a config value, treating a missing or None (cleared) value as unset."""
    value = config.get(key)
    return default if value is None else value


def _max_fault_wait_selector() -> selector.NumberSelector:
    """Number field for the maximum fault wait, in minutes (0 = wait forever)."""
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=0,
            max=MAX_FAULT_WAIT_MINUTES,
            step=1,
            unit_of_measurement="min",
            mode=selector.NumberSelectorMode.BOX,
        )
    )


def _fault_action_selector() -> selector.SelectSelector:
    """Choice of what to do when a fault interrupts a running action."""
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=list(FAULT_ACTIONS),
            mode=selector.SelectSelectorMode.LIST,
            translation_key=CONF_FAULT_ACTION,
        )
    )


def _max_fault_retries_selector() -> selector.NumberSelector:
    """Number field for the repeats of one action after faults (0 = unlimited)."""
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=0,
            max=MAX_FAULT_RETRIES,
            step=1,
            mode=selector.NumberSelectorMode.BOX,
        )
    )


def _notify_selector(hass: HomeAssistant) -> selector.SelectSelector:
    """Dropdown of the registered notify services; any other service may be typed."""
    services = sorted(hass.services.async_services().get("notify", {}))
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=[NOTIFY_NONE] + [f"notify.{service}" for service in services],
            custom_value=True,
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )


def _normalise_notify_service(value: Any) -> str | None:
    """Return "none" or a "<domain>.<service>" name, or None when malformed.

    The service does not have to exist yet: it may be registered later.
    """
    text = str(value or "").strip().lower()
    if not text or text == NOTIFY_NONE:
        return NOTIFY_NONE
    if valid_entity_id(text):  # same <domain>.<name> shape as a service name
        return text
    return None


def _fault_policy(user_input: dict[str, Any]) -> dict[str, Any]:
    """Return the fault action and retry limit from a submitted form."""
    action = user_input.get(CONF_FAULT_ACTION) or DEFAULT_FAULT_ACTION
    if action not in FAULT_ACTIONS:
        action = DEFAULT_FAULT_ACTION
    return {
        CONF_FAULT_ACTION: action,
        CONF_MAX_FAULT_RETRIES: int(
            user_input.get(CONF_MAX_FAULT_RETRIES, DEFAULT_MAX_FAULT_RETRIES)
        ),
    }


def _missing_entities(hass: HomeAssistant, user_input: dict[str, Any]) -> dict[str, str]:
    """Return form errors for required entities that do not exist."""
    errors: dict[str, str] = {}
    for key in _REQUIRED_ENTITY_KEYS:
        entity_id = user_input.get(key) or ""
        if not entity_id or hass.states.get(entity_id) is None:
            errors[key] = "entity_not_found"
    return errors


def _check_aux_switches(user_input: dict[str, Any], errors: dict[str, str]) -> None:
    """Add an error when more auxiliary switches are picked than the step form can show."""
    if len(user_input.get(CONF_AUXILIARY_SWITCHES) or []) > MAX_AUX_SWITCHES:
        errors[CONF_AUXILIARY_SWITCHES] = "too_many_switches"


def _is_valid_recipes_file(name: str) -> bool:
    """Accept only a bare file name ending in .yaml or .yml."""
    if not name or "/" in name or "\\" in name or ".." in name:
        return False
    if os.path.isabs(name) or ":" in name:
        return False
    lower = name.lower()
    for ext in (".yaml", ".yml"):
        if lower.endswith(ext) and len(name) > len(ext):
            return True
    return False


def _step_switch_counts(step: dict[str, Any]) -> dict[str, int]:
    """Return {switch: count} of a step; legacy switch / switches count as 1.

    Mirrors the executor: switch_counts wins over switches, which wins over switch.
    """
    switch_counts = step.get("switch_counts")
    if switch_counts:
        return {
            str(entity_id): int(count)
            for entity_id, count in switch_counts.items()
            if count and int(count) > 0
        }
    raw = step.get("switches")
    if raw:
        entities = [raw] if isinstance(raw, str) else list(raw)
        return {str(entity_id): 1 for entity_id in entities if entity_id}
    if step.get("switch"):
        return {str(step["switch"]): 1}
    return {}


class CoffeeRecipeManagerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle config flow for Coffee Recipe Manager."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialise the flow."""
        self._data: dict[str, Any] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 1: Machine entities."""
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")

        errors: dict[str, str] = {}

        if user_input is not None:
            errors = _missing_entities(self.hass, user_input)
            _check_aux_switches(user_input, errors)
            if not errors:
                self._data = dict(user_input)
                self._data.setdefault(CONF_AUXILIARY_SWITCHES, [])
                return await self.async_step_drinks()

        schema = vol.Schema({
            vol.Required(
                CONF_MACHINE_DRINK_SELECT,
                default=DEFAULT_DRINK_SELECT,
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="select")
            ),
            vol.Required(
                CONF_MACHINE_START_SWITCH,
                default=DEFAULT_START_SWITCH,
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="switch")
            ),
            vol.Optional(CONF_MACHINE_DOUBLE_SWITCH): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="switch")
            ),
            vol.Optional(
                CONF_AUXILIARY_SWITCHES,
                description={"suggested_value": DEFAULT_AUXILIARY_SWITCHES},
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="switch", multiple=True)
            ),
        })
        if user_input is not None:
            schema = self.add_suggested_values_to_schema(schema, user_input)

        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "docs_url": DOCS_URL,
                "max_switches": str(MAX_AUX_SWITCHES),
            },
        )

    async def async_step_drinks(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 2: Available drinks."""
        if user_input is not None:
            self._data.update(user_input)
            return await self.async_step_faults()

        available = _get_machine_drink_options(
            self.hass, self._data.get(CONF_MACHINE_DRINK_SELECT)
        )
        options = [selector.SelectOptionDict(value=d, label=d) for d in available]
        schema = vol.Schema({
            vol.Required(
                CONF_DRINK_OPTIONS,
                default=available,
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=options,
                    multiple=True,
                    mode=selector.SelectSelectorMode.LIST,
                )
            ),
        })

        return self.async_show_form(step_id="drinks", data_schema=schema)

    async def async_step_faults(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 3: Fault sensors and what to do when a fault interrupts a recipe."""
        if user_input is not None:
            self._data[CONF_FAULT_SENSORS] = user_input.get(CONF_FAULT_SENSORS) or []
            self._data[CONF_MAX_FAULT_WAIT] = int(
                user_input.get(CONF_MAX_FAULT_WAIT, DEFAULT_MAX_FAULT_WAIT)
            )
            self._data.update(_fault_policy(user_input))
            return await self.async_step_notify()

        schema = vol.Schema({
            vol.Optional(
                CONF_FAULT_SENSORS,
                description={"suggested_value": DEFAULT_FAULT_SENSORS},
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain="binary_sensor",
                    multiple=True,
                )
            ),
            vol.Required(
                CONF_MAX_FAULT_WAIT,
                default=DEFAULT_MAX_FAULT_WAIT,
            ): _max_fault_wait_selector(),
            vol.Required(
                CONF_FAULT_ACTION,
                default=DEFAULT_FAULT_ACTION,
            ): _fault_action_selector(),
            vol.Required(
                CONF_MAX_FAULT_RETRIES,
                default=DEFAULT_MAX_FAULT_RETRIES,
            ): _max_fault_retries_selector(),
        })

        return self.async_show_form(
            step_id="faults",
            data_schema=schema,
        )

    async def async_step_notify(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 4: Notification service + recipes file."""
        errors: dict[str, str] = {}

        if user_input is not None:
            recipes_file = (user_input.get(CONF_RECIPES_FILE) or "").strip()
            notify_service = _normalise_notify_service(user_input.get(CONF_NOTIFY_SERVICE))
            if notify_service is None:
                errors[CONF_NOTIFY_SERVICE] = "invalid_notify_service"
            if not _is_valid_recipes_file(recipes_file):
                errors[CONF_RECIPES_FILE] = "invalid_recipes_file"
            if not errors:
                self._data[CONF_NOTIFY_SERVICE] = notify_service
                self._data[CONF_RECIPES_FILE] = recipes_file
                return self.async_create_entry(
                    title="Coffee Recipe Manager",
                    data=self._data,
                )

        schema = vol.Schema({
            vol.Optional(
                CONF_NOTIFY_SERVICE,
                default=NOTIFY_NONE,
            ): _notify_selector(self.hass),
            vol.Required(
                CONF_RECIPES_FILE,
                default=DEFAULT_RECIPES_FILE,
            ): str,
        })
        if user_input is not None:
            schema = self.add_suggested_values_to_schema(schema, user_input)

        return self.async_show_form(
            step_id="notify",
            data_schema=schema,
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return options flow."""
        return CoffeeRecipeManagerOptionsFlow()


class CoffeeRecipeManagerOptionsFlow(OptionsFlow):
    """Handle options for Coffee Recipe Manager.

    Settings steps merge their fields into the existing options. Recipe steps
    write only to the recipes file and finish with the options unchanged, so
    the config entry is not reloaded (which would abort a running recipe).

    Recipes are built in memory: recipe_add / recipe_edit collect the name,
    then the recipe_steps overview adds, edits, deletes and reorders steps
    (each one entered in recipe_step) until the user saves.
    """

    def __init__(self) -> None:
        """Initialise the recipe builder state."""
        self._edit_key: str | None = None
        self._new_key: str | None = None
        self._recipe_name: str = ""
        self._recipe_description: str = ""
        self._recipe_steps: list[dict] = []
        # Index of the step open in recipe_step; None while a new step is appended.
        self._editing_index: int | None = None
        # Step preselected in the overview's "step" field.
        self._selected_index: int = 0
        # Drinks used by the recipe being edited that are not in the configured
        # drink list (e.g. a recipe written by hand in YAML).
        self._extra_drinks: list[str] = []
        # True while recipe_add is shown again to rename a new recipe whose key
        # was taken at save time; its steps are kept.
        self._keep_steps = False

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _current_config(self) -> dict[str, Any]:
        return {**self.config_entry.data, **self.config_entry.options}

    def _get_storage(self) -> RecipeStorage:
        return self.hass.data[DOMAIN][self.config_entry.entry_id]["storage"]

    def _finish_unchanged(self) -> ConfigFlowResult:
        """Close the flow keeping the options exactly as they are (no reload)."""
        return self.async_create_entry(data=dict(self.config_entry.options))

    def _finish_merged(self, changes: dict[str, Any]) -> ConfigFlowResult:
        """Close the flow merging the given fields into the existing options."""
        return self.async_create_entry(data={**self.config_entry.options, **changes})

    def _recipe_options(self) -> list[selector.SelectOptionDict]:
        storage = self._get_storage()
        return [
            selector.SelectOptionDict(
                value=key, label=f"{data.get('name', key)} ({key})"
            )
            for key, data in storage.recipes.items()
        ]

    def _configured_drinks(self, current: dict[str, Any]) -> list[str]:
        drinks = current.get(CONF_DRINK_OPTIONS)
        if drinks:
            return list(drinks)
        return _get_machine_drink_options(
            self.hass, current.get(CONF_MACHINE_DRINK_SELECT)
        )

    def _reset_builder(self) -> None:
        self._recipe_steps = []
        self._editing_index = None
        self._selected_index = 0
        self._extra_drinks = []

    def _step_lines(self) -> list[str]:
        return [
            format_step(index, step, self.hass)
            for index, step in enumerate(self._recipe_steps, 1)
        ]

    def _switch_layout(self, existing: dict[str, int]) -> tuple[list[str], list[str]]:
        """Return (switches shown as count fields, switches kept but not shown).

        The configured auxiliary switches come first, then the other switches
        the step already uses. Fields past MAX_AUX_SWITCHES have no translated
        label, so those switches are not shown and their counts stay unchanged.
        """
        configured = [
            str(entity_id)
            for entity_id in _current(
                self._current_config(), CONF_AUXILIARY_SWITCHES, DEFAULT_AUXILIARY_SWITCHES
            )
        ]
        combined = list(dict.fromkeys(configured + list(existing)))
        return combined[:MAX_AUX_SWITCHES], combined[MAX_AUX_SWITCHES:]

    async def _save_current_recipe(self) -> ConfigFlowResult | str:
        """Validate and save the recipe being built.

        Returns the flow result, or an error key to show on the overview form
        for a problem the user can fix without losing the entered steps.
        """
        storage = self._get_storage()
        key = self._edit_key or self._new_key
        if not key:
            return self.async_abort(reason="recipe_save_failed")

        # Pick up hand edits so the checks below see what is on disk.
        await storage.async_refresh_if_changed()
        if storage.load_error is not None:
            return self.async_abort(reason="recipes_file_error")
        if self._edit_key is None:
            # The key was taken in the file meanwhile: ask for another name and
            # keep the entered steps.
            if key in storage.recipes:
                return self._show_recipe_rename_form("recipe_exists")
            if storage.has_key(key):
                return self._show_recipe_rename_form("recipe_key_invalid_in_file")

        recipe = {
            "name": self._recipe_name,
            "description": self._recipe_description,
            "steps": copy.deepcopy(self._recipe_steps),
        }

        # Validate drinks against the configured list plus drinks the edited
        # recipe already used (last resort; the step form should prevent it).
        allowed = self._current_config().get(CONF_DRINK_OPTIONS)
        if allowed:
            invalid = RecipeStorage.validate_drinks(
                recipe, list(allowed) + self._extra_drinks
            )
            if invalid:
                return "invalid_drink_in_recipe"

        try:
            success = await storage.save_recipe(key, recipe)
        except RecipeFileError as exc:
            _LOGGER.error("Cannot save recipe '%s': %s", key, exc)
            return self.async_abort(reason="recipes_file_error")
        if not success:
            return "recipe_save_failed"
        return self._finish_unchanged()

    # ------------------------------------------------------------------
    # Root menu
    # ------------------------------------------------------------------

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Root menu: machine settings or recipe management."""
        return self.async_show_menu(
            step_id="init",
            menu_options=["machine_settings", "machine_drinks", "recipes_menu"],
        )

    # ------------------------------------------------------------------
    # Machine settings
    # ------------------------------------------------------------------

    async def async_step_machine_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Options: update machine settings."""
        errors: dict[str, str] = {}

        if user_input is not None:
            errors = _missing_entities(self.hass, user_input)
            _check_aux_switches(user_input, errors)
            notify_service = _normalise_notify_service(user_input.get(CONF_NOTIFY_SERVICE))
            if notify_service is None:
                errors[CONF_NOTIFY_SERVICE] = "invalid_notify_service"
            if not errors:
                return self._finish_merged({
                    CONF_MACHINE_DRINK_SELECT: user_input[CONF_MACHINE_DRINK_SELECT],
                    CONF_MACHINE_START_SWITCH: user_input[CONF_MACHINE_START_SWITCH],
                    # A cleared optional entity is stored as None so it
                    # overrides the value saved in entry.data.
                    CONF_MACHINE_DOUBLE_SWITCH: (
                        user_input.get(CONF_MACHINE_DOUBLE_SWITCH) or None
                    ),
                    CONF_FAULT_SENSORS: user_input.get(CONF_FAULT_SENSORS) or [],
                    CONF_MAX_FAULT_WAIT: int(
                        user_input.get(CONF_MAX_FAULT_WAIT, DEFAULT_MAX_FAULT_WAIT)
                    ),
                    **_fault_policy(user_input),
                    CONF_NOTIFY_SERVICE: notify_service,
                    CONF_AUXILIARY_SWITCHES: (
                        user_input.get(CONF_AUXILIARY_SWITCHES) or []
                    ),
                })

        current = self._current_config()
        suggested = user_input if user_input is not None else {
            CONF_MACHINE_DRINK_SELECT: _current(
                current, CONF_MACHINE_DRINK_SELECT, DEFAULT_DRINK_SELECT
            ),
            CONF_MACHINE_START_SWITCH: _current(
                current, CONF_MACHINE_START_SWITCH, DEFAULT_START_SWITCH
            ),
            CONF_MACHINE_DOUBLE_SWITCH: current.get(CONF_MACHINE_DOUBLE_SWITCH),
            CONF_FAULT_SENSORS: _current(
                current, CONF_FAULT_SENSORS, DEFAULT_FAULT_SENSORS
            ),
            CONF_MAX_FAULT_WAIT: int(
                _current(current, CONF_MAX_FAULT_WAIT, DEFAULT_MAX_FAULT_WAIT)
            ),
            CONF_FAULT_ACTION: _current(current, CONF_FAULT_ACTION, DEFAULT_FAULT_ACTION),
            CONF_MAX_FAULT_RETRIES: int(
                _current(current, CONF_MAX_FAULT_RETRIES, DEFAULT_MAX_FAULT_RETRIES)
            ),
            CONF_NOTIFY_SERVICE: _current(current, CONF_NOTIFY_SERVICE, NOTIFY_NONE),
            CONF_AUXILIARY_SWITCHES: _current(
                current, CONF_AUXILIARY_SWITCHES, DEFAULT_AUXILIARY_SWITCHES
            ),
        }

        schema = vol.Schema({
            vol.Required(CONF_MACHINE_DRINK_SELECT): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="select")
            ),
            vol.Required(CONF_MACHINE_START_SWITCH): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="switch")
            ),
            vol.Optional(CONF_MACHINE_DOUBLE_SWITCH): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="switch")
            ),
            vol.Optional(CONF_FAULT_SENSORS): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="binary_sensor", multiple=True)
            ),
            vol.Required(
                CONF_MAX_FAULT_WAIT, default=DEFAULT_MAX_FAULT_WAIT
            ): _max_fault_wait_selector(),
            vol.Required(
                CONF_FAULT_ACTION, default=DEFAULT_FAULT_ACTION
            ): _fault_action_selector(),
            vol.Required(
                CONF_MAX_FAULT_RETRIES, default=DEFAULT_MAX_FAULT_RETRIES
            ): _max_fault_retries_selector(),
            vol.Optional(CONF_NOTIFY_SERVICE): _notify_selector(self.hass),
            vol.Optional(CONF_AUXILIARY_SWITCHES): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="switch", multiple=True)
            ),
        })

        suggested = {k: v for k, v in suggested.items() if v is not None}
        return self.async_show_form(
            step_id="machine_settings",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
            description_placeholders={"max_switches": str(MAX_AUX_SWITCHES)},
        )

    async def async_step_machine_drinks(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Options: update available drinks."""
        if user_input is not None:
            return self._finish_merged(
                {CONF_DRINK_OPTIONS: list(user_input.get(CONF_DRINK_OPTIONS) or [])}
            )

        current = self._current_config()
        available = _get_machine_drink_options(
            self.hass, current.get(CONF_MACHINE_DRINK_SELECT)
        )
        configured = current.get(CONF_DRINK_OPTIONS) or available
        # Keep already configured drinks selectable even if the machine
        # entity no longer reports them.
        choices = available + [d for d in configured if d not in available]
        options = [selector.SelectOptionDict(value=d, label=d) for d in choices]
        schema = vol.Schema({
            vol.Required(
                CONF_DRINK_OPTIONS,
                default=list(configured),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=options,
                    multiple=True,
                    mode=selector.SelectSelectorMode.LIST,
                )
            ),
        })
        return self.async_show_form(step_id="machine_drinks", data_schema=schema)

    # ------------------------------------------------------------------
    # Recipe management menu
    # ------------------------------------------------------------------

    async def async_step_recipes_menu(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Recipe sub-menu: add / edit / delete.

        The recipes file is checked first, so a broken file is reported before
        the user types a whole recipe, and hand edits show up in the lists.
        """
        storage = self._get_storage()
        await storage.async_refresh_if_changed()
        if storage.load_error is not None:
            return self.async_abort(reason="recipes_file_error")
        return self.async_show_menu(
            step_id="recipes_menu",
            menu_options=["recipe_add", "recipe_edit_select", "recipe_delete_select"],
        )

    # ------------------------------------------------------------------
    # Add recipe: name + description, then the first step
    # ------------------------------------------------------------------

    async def async_step_recipe_add(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add recipe: collect name and description.

        Also shown again from the steps overview when the new recipe's key was
        taken in the file meanwhile; the entered steps are kept then.
        """
        errors: dict[str, str] = {}

        if user_input is None:
            # Opened from the menu: a fresh recipe.
            self._keep_steps = False
        else:
            storage = self._get_storage()
            name = (user_input.get("name") or "").strip()
            key = recipe_key_from_name(name) if name else ""
            if not key:
                errors["name"] = "invalid_recipe_name"
            elif key in storage.recipes:
                errors["name"] = "recipe_exists"
            elif storage.has_key(key):
                errors["name"] = "recipe_key_invalid_in_file"
            else:
                self._recipe_name = name
                self._recipe_description = user_input.get("description") or ""
                self._edit_key = None
                self._new_key = key
                if self._keep_steps and self._recipe_steps:
                    self._keep_steps = False
                    self._editing_index = None
                    return await self.async_step_recipe_steps()
                self._keep_steps = False
                self._reset_builder()
                return await self.async_step_recipe_step()

        return self._show_recipe_add_form(user_input, errors)

    def _show_recipe_rename_form(self, error: str) -> ConfigFlowResult:
        """Show recipe_add again for a new recipe whose key is now taken.

        The name and description are prefilled and the entered steps are kept;
        after a free name is accepted the steps overview opens again.
        """
        self._keep_steps = True
        return self._show_recipe_add_form(
            {"name": self._recipe_name, "description": self._recipe_description},
            {"name": error},
        )

    def _show_recipe_add_form(
        self, user_input: dict[str, Any] | None, errors: dict[str, str]
    ) -> ConfigFlowResult:
        """Show the recipe_add form, prefilled with user_input when given."""
        schema = vol.Schema({
            vol.Required("name"): selector.TextSelector(),
            vol.Optional("description"): selector.TextSelector(),
        })
        if user_input is not None:
            schema = self.add_suggested_values_to_schema(schema, user_input)
        key_placeholder = ""
        if user_input is not None:
            key_placeholder = recipe_key_from_name((user_input.get("name") or "").strip())
        return self.async_show_form(
            step_id="recipe_add",
            data_schema=schema,
            errors=errors,
            description_placeholders={"recipe_key": key_placeholder},
        )

    # ------------------------------------------------------------------
    # Steps overview (add + edit)
    # ------------------------------------------------------------------

    async def async_step_recipe_steps(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """List the steps; add, edit, delete, reorder them or save the recipe."""
        errors: dict[str, str] = {}
        steps = self._recipe_steps

        if user_input is not None:
            action = user_input.get("action") or STEPS_ACTION_SAVE
            index: int | None = None
            if action in _STEP_TARGET_ACTIONS:
                try:
                    index = int(user_input.get("step", ""))
                except (TypeError, ValueError):
                    index = None
                if index is None or not 0 <= index < len(steps):
                    errors["step"] = "recipe_step_required"
                    action = ""

            if action == STEPS_ACTION_SAVE:
                if not steps:
                    errors["base"] = "recipe_no_steps"
                else:
                    result = await self._save_current_recipe()
                    if not isinstance(result, str):
                        return result
                    errors["base"] = result
            elif action == STEPS_ACTION_ADD:
                self._editing_index = None
                return await self.async_step_recipe_step()
            elif index is not None:
                if action == STEPS_ACTION_EDIT:
                    self._editing_index = index
                    self._selected_index = index
                    return await self.async_step_recipe_step()
                if action == STEPS_ACTION_DELETE:
                    del steps[index]
                    self._selected_index = max(min(index, len(steps) - 1), 0)
                elif action == STEPS_ACTION_MOVE_UP:
                    target = max(index - 1, 0)
                    steps[index], steps[target] = steps[target], steps[index]
                    self._selected_index = target
                elif action == STEPS_ACTION_MOVE_DOWN:
                    target = min(index + 1, len(steps) - 1)
                    steps[index], steps[target] = steps[target], steps[index]
                    self._selected_index = target

        lines = self._step_lines()
        actions = list(STEPS_ACTIONS) if steps else [STEPS_ACTION_SAVE, STEPS_ACTION_ADD]
        schema_dict: dict = {
            vol.Required("action", default=STEPS_ACTION_SAVE): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=actions,
                    mode=selector.SelectSelectorMode.LIST,
                    translation_key="recipe_steps_action",
                )
            ),
        }
        if steps:
            selected = min(max(self._selected_index, 0), len(steps) - 1)
            schema_dict[vol.Optional("step", default=str(selected))] = (
                selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(value=str(i), label=line)
                            for i, line in enumerate(lines)
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                )
            )

        return self.async_show_form(
            step_id="recipe_steps",
            data_schema=vol.Schema(schema_dict),
            errors=errors,
            description_placeholders={
                "recipe_name": self._recipe_name,
                "recipe_key": self._edit_key or self._new_key or "",
                "steps":"\n".join(lines) if lines else "—",
            },
        )

    # ------------------------------------------------------------------
    # One step (new or edited)
    # ------------------------------------------------------------------

    async def async_step_recipe_step(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Enter one step; returns to the overview (or loops for a new step)."""
        errors: dict[str, str] = {}
        editing = self._editing_index
        if editing is not None and not 0 <= editing < len(self._recipe_steps):
            editing = self._editing_index = None
        prefill: dict = self._recipe_steps[editing] if editing is not None else {}
        existing_counts = _step_switch_counts(prefill)
        shown, hidden = self._switch_layout(existing_counts)

        if user_input is not None:
            raw_drink = user_input.get("drink", "none")
            drink = "" if (not raw_drink or raw_drink == "none") else raw_drink
            double = bool(user_input.get("double", False))
            timeout = int(user_input.get("timeout", DEFAULT_STEP_TIMEOUT))

            counts: dict[str, int] = {}
            for i, entity_id in enumerate(shown):
                raw = user_input.get(f"switch_count_{i}", 0)
                counts[entity_id] = int(raw) if raw else 0
            for entity_id in hidden:
                counts[entity_id] = existing_counts.get(entity_id, 0)
            # Keep the step's own switch order, then the newly set switches.
            switch_counts: dict[str, int] = {}
            for entity_id in list(existing_counts) + shown:
                if counts.get(entity_id, 0) > 0 and entity_id not in switch_counts:
                    switch_counts[entity_id] = counts[entity_id]

            if not drink and not switch_counts:
                errors["drink"] = "step_no_action"
            else:
                step: dict = {"timeout": timeout}
                if drink:
                    step["drink"] = drink
                    step["double"] = double
                if switch_counts:
                    step["switch_counts"] = switch_counts
                if editing is not None:
                    self._recipe_steps[editing] = step
                    self._selected_index = editing
                else:
                    self._recipe_steps.append(step)
                    self._selected_index = len(self._recipe_steps) - 1
                    if user_input.get("add_another", False):
                        return await self.async_step_recipe_step()
                self._editing_index = None
                return await self.async_step_recipe_steps()

        current_config = self._current_config()

        # Drink choices: configured drinks plus any drink the edited recipe
        # already uses, so a prefilled YAML-authored step stays valid.
        configured_drinks = self._configured_drinks(current_config)
        choices = configured_drinks + [
            d for d in self._extra_drinks if d not in configured_drinks
        ]
        drink_options = [
            selector.SelectOptionDict(value="none", label="— None —"),
        ] + [selector.SelectOptionDict(value=d, label=d) for d in choices]

        default_drink = "none"
        prefill_drink = prefill.get("drink")
        if prefill_drink:
            lowered = {d.lower(): d for d in choices}
            default_drink = lowered.get(str(prefill_drink).lower(), "none")

        # Every label placeholder the translations mention gets a value.
        sw_name_placeholders: dict[str, str] = {
            f"sw_name_{i}": "" for i in range(MAX_AUX_SWITCHES)
        }
        for i, entity_id in enumerate(shown):
            sw_name_placeholders[f"sw_name_{i}"] = switch_display_name(entity_id, self.hass)

        schema_dict: dict = {
            vol.Optional("drink", default=default_drink):
                selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=drink_options,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
            vol.Optional("double", default=bool(prefill.get("double", False))):
                selector.BooleanSelector(),
        }

        for i, entity_id in enumerate(shown):
            default_count = min(
                max(int(existing_counts.get(entity_id, 0) or 0), 0),
                MAX_SWITCH_COUNT,
            )
            schema_dict[vol.Optional(f"switch_count_{i}", default=default_count)] = (
                selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0, max=MAX_SWITCH_COUNT, step=1,
                        mode=selector.NumberSelectorMode.BOX,
                    )
                )
            )

        default_timeout = min(
            max(int(prefill.get("timeout", DEFAULT_STEP_TIMEOUT)), MIN_STEP_TIMEOUT),
            MAX_STEP_TIMEOUT,
        )
        schema_dict[vol.Optional("timeout", default=default_timeout)] = (
            selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=MIN_STEP_TIMEOUT, max=MAX_STEP_TIMEOUT, step=10,
                    unit_of_measurement="s",
                    mode=selector.NumberSelectorMode.BOX,
                )
            )
        )
        if editing is None:
            schema_dict[vol.Optional("add_another", default=False)] = (
                selector.BooleanSelector()
            )

        step_num = editing + 1 if editing is not None else len(self._recipe_steps) + 1
        return self.async_show_form(
            step_id="recipe_step",
            data_schema=vol.Schema(schema_dict),
            errors=errors,
            description_placeholders={
                "step_num": str(step_num),
                "recipe_name": self._recipe_name,
                **sw_name_placeholders,
            },
        )

    # ------------------------------------------------------------------
    # Edit recipe
    # ------------------------------------------------------------------

    async def async_step_recipe_edit_select(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Select which recipe to edit."""
        options = self._recipe_options()
        if not options:
            return self.async_abort(reason="no_recipes")

        if user_input is not None:
            self._edit_key = user_input["recipe_key"]
            self._new_key = None
            return await self.async_step_recipe_edit()

        schema = vol.Schema({
            vol.Required("recipe_key"): selector.SelectSelector(
                selector.SelectSelectorConfig(options=options)
            ),
        })
        return self.async_show_form(step_id="recipe_edit_select", data_schema=schema)

    async def async_step_recipe_edit(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit: collect updated name and description, then show the steps."""
        storage = self._get_storage()
        existing = storage.get_recipe(self._edit_key or "")
        if existing is None:
            return self.async_abort(reason="recipe_not_found")
        errors: dict[str, str] = {}

        if user_input is not None:
            name = (user_input.get("name") or "").strip()
            if not name:
                errors["name"] = "invalid_recipe_name"
            else:
                self._recipe_name = name
                self._recipe_description = user_input.get("description") or ""
                self._reset_builder()
                self._recipe_steps = copy.deepcopy(list(existing.get("steps", [])))
                configured = {
                    d.lower() for d in self._configured_drinks(self._current_config())
                }
                for step in self._recipe_steps:
                    drink = step.get("drink")
                    if (
                        drink
                        and str(drink).lower() not in configured
                        and drink not in self._extra_drinks
                    ):
                        self._extra_drinks.append(str(drink))
                return await self.async_step_recipe_steps()

        schema = vol.Schema({
            vol.Required("name"): selector.TextSelector(),
            vol.Optional("description"): selector.TextSelector(),
        })
        suggested = user_input if user_input is not None else {
            "name": existing.get("name", ""),
            "description": existing.get("description", ""),
        }
        return self.async_show_form(
            step_id="recipe_edit",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
            description_placeholders={"recipe_key": self._edit_key or ""},
        )

    # ------------------------------------------------------------------
    # Delete recipe
    # ------------------------------------------------------------------

    async def async_step_recipe_delete_select(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Select and delete a recipe."""
        options = self._recipe_options()
        if not options:
            return self.async_abort(reason="no_recipes")

        if user_input is not None:
            key = user_input["recipe_key"]
            try:
                deleted = await self._get_storage().delete_recipe(key)
            except RecipeFileError as exc:
                _LOGGER.error("Cannot delete recipe '%s': %s", key, exc)
                return self.async_abort(reason="recipes_file_error")
            if not deleted:
                return self.async_abort(reason="recipe_not_found")
            return self._finish_unchanged()

        schema = vol.Schema({
            vol.Required("recipe_key"): selector.SelectSelector(
                selector.SelectSelectorConfig(options=options)
            ),
        })
        return self.async_show_form(
            step_id="recipe_delete_select",
            data_schema=schema,
        )
