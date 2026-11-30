"""Config flow for Coffee Recipe Manager."""
from __future__ import annotations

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
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector

from .const import (
    CONF_AUXILIARY_SWITCHES,
    CONF_DRINK_OPTIONS,
    CONF_FAULT_SENSORS,
    CONF_MACHINE_DOUBLE_SWITCH,
    CONF_MACHINE_DRINK_SELECT,
    CONF_MACHINE_START_SWITCH,
    CONF_MAX_FAULT_WAIT,
    CONF_NOTIFY_SERVICE,
    CONF_RECIPES_FILE,
    DEFAULT_AUXILIARY_SWITCHES,
    DEFAULT_DRINK_SELECT,
    DEFAULT_FAULT_SENSORS,
    DEFAULT_MAX_FAULT_WAIT,
    DEFAULT_RECIPES_FILE,
    DEFAULT_START_SWITCH,
    DEFAULT_STEP_TIMEOUT,
    DOMAIN,
    DRINK_OPTIONS,
    MAX_STEP_TIMEOUT,
    MAX_SWITCH_COUNT,
    MIN_STEP_TIMEOUT,
)
from .storage import RecipeFileError, RecipeStorage, recipe_key_from_name

_LOGGER = logging.getLogger(__name__)

DOCS_URL = "https://github.com/VahaC/CoffeeRecipeManager"

MAX_FAULT_WAIT_MINUTES = 1440  # upper bound of the "max fault wait" field

# Entity ids the runtime cannot work without; checked for existence.
_REQUIRED_ENTITY_KEYS = (CONF_MACHINE_DRINK_SELECT, CONF_MACHINE_START_SWITCH)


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


def _missing_entities(hass: HomeAssistant, user_input: dict[str, Any]) -> dict[str, str]:
    """Return form errors for required entities that do not exist."""
    errors: dict[str, str] = {}
    for key in _REQUIRED_ENTITY_KEYS:
        entity_id = user_input.get(key) or ""
        if not entity_id or hass.states.get(entity_id) is None:
            errors[key] = "entity_not_found"
    return errors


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
            description_placeholders={"docs_url": DOCS_URL},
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
        """Step 3: Fault sensors and how long to wait for a fault to clear."""
        if user_input is not None:
            self._data[CONF_FAULT_SENSORS] = user_input.get(CONF_FAULT_SENSORS) or []
            self._data[CONF_MAX_FAULT_WAIT] = int(
                user_input.get(CONF_MAX_FAULT_WAIT, DEFAULT_MAX_FAULT_WAIT)
            )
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
            if not _is_valid_recipes_file(recipes_file):
                errors[CONF_RECIPES_FILE] = "invalid_recipes_file"
            else:
                self._data[CONF_NOTIFY_SERVICE] = (
                    (user_input.get(CONF_NOTIFY_SERVICE) or "").strip() or "none"
                )
                self._data[CONF_RECIPES_FILE] = recipes_file
                return self.async_create_entry(
                    title="Coffee Recipe Manager",
                    data=self._data,
                )

        schema = vol.Schema({
            vol.Optional(
                CONF_NOTIFY_SERVICE,
                default="none",
            ): str,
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
    """

    def __init__(self) -> None:
        """Initialise the recipe builder state."""
        self._edit_key: str | None = None
        self._new_key: str | None = None
        self._recipe_name: str = ""
        self._recipe_description: str = ""
        self._recipe_steps: list[dict] = []
        self._step_prefill: list[dict] = []  # existing steps when editing
        self._step_index: int = 0
        # Drinks used by the recipe being edited that are not in the configured
        # drink list (e.g. a recipe written by hand in YAML).
        self._extra_drinks: list[str] = []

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
        self._step_prefill = []
        self._step_index = 0
        self._extra_drinks = []

    async def _save_current_recipe(self) -> ConfigFlowResult:
        """Validate drinks then save the accumulated recipe."""
        storage = self._get_storage()
        key = self._edit_key or self._new_key
        if not key:
            return self.async_abort(reason="recipe_save_failed")
        if self._edit_key is None and key in storage.recipes:
            return self.async_abort(reason="recipe_exists")

        recipe = {
            "name": self._recipe_name,
            "description": self._recipe_description,
            "steps": self._recipe_steps,
        }

        # Validate drinks against the configured list plus drinks the edited
        # recipe already used (last resort; the step form should prevent it).
        allowed = self._current_config().get(CONF_DRINK_OPTIONS)
        if allowed:
            invalid = RecipeStorage.validate_drinks(
                recipe, list(allowed) + self._extra_drinks
            )
            if invalid:
                return self.async_abort(reason="invalid_drink_in_recipe")

        try:
            success = await storage.save_recipe(key, recipe)
        except RecipeFileError as exc:
            _LOGGER.error("Cannot save recipe '%s': %s", key, exc)
            return self.async_abort(reason="recipes_file_error")
        if not success:
            return self.async_abort(reason="recipe_save_failed")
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
                    CONF_NOTIFY_SERVICE: (
                        (user_input.get(CONF_NOTIFY_SERVICE) or "").strip() or "none"
                    ),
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
            CONF_NOTIFY_SERVICE: _current(current, CONF_NOTIFY_SERVICE, "none"),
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
            vol.Optional(CONF_NOTIFY_SERVICE): str,
            vol.Optional(CONF_AUXILIARY_SWITCHES): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="switch", multiple=True)
            ),
        })

        suggested = {k: v for k, v in suggested.items() if v is not None}
        return self.async_show_form(
            step_id="machine_settings",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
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
        """Recipe sub-menu: add / edit / delete."""
        return self.async_show_menu(
            step_id="recipes_menu",
            menu_options=["recipe_add", "recipe_edit_select", "recipe_delete_select"],
        )

    # ------------------------------------------------------------------
    # Add recipe — step 1: name + description
    # ------------------------------------------------------------------

    async def async_step_recipe_add(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add recipe: collect name and description."""
        errors: dict[str, str] = {}

        if user_input is not None:
            name = (user_input.get("name") or "").strip()
            key = recipe_key_from_name(name) if name else ""
            if not key:
                errors["name"] = "invalid_recipe_name"
            elif key in self._get_storage().recipes:
                errors["name"] = "recipe_exists"
            else:
                self._recipe_name = name
                self._recipe_description = user_input.get("description") or ""
                self._reset_builder()
                self._edit_key = None
                self._new_key = key
                return await self.async_step_recipe_step()

        schema = vol.Schema({
            vol.Required("name"): selector.TextSelector(),
            vol.Optional("description"): selector.TextSelector(),
        })
        if user_input is not None:
            schema = self.add_suggested_values_to_schema(schema, user_input)
        return self.async_show_form(
            step_id="recipe_add", data_schema=schema, errors=errors
        )

    # ------------------------------------------------------------------
    # Shared step builder (add + edit reuse this)
    # ------------------------------------------------------------------

    async def async_step_recipe_step(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Collect one step, optionally loop for more."""
        errors: dict[str, str] = {}

        # Resolved auxiliary switch list for this machine config
        current_config = self._current_config()
        aux_switches: list[str] = list(
            _current(current_config, CONF_AUXILIARY_SWITCHES, DEFAULT_AUXILIARY_SWITCHES)
        )

        if user_input is not None:
            raw_drink = user_input.get("drink", "none")
            drink = "" if (not raw_drink or raw_drink == "none") else raw_drink
            double = bool(user_input.get("double", False))
            timeout = int(user_input.get("timeout", DEFAULT_STEP_TIMEOUT))

            # Collect per-switch counts
            switch_counts: dict[str, int] = {}
            for i, entity_id in enumerate(aux_switches):
                raw = user_input.get(f"switch_count_{i}", 0)
                count = int(raw) if raw else 0
                if count > 0:
                    switch_counts[entity_id] = count

            # At least one action required
            if not drink and not switch_counts:
                errors["drink"] = "step_no_action"
            else:
                step: dict = {"timeout": timeout}
                if drink:
                    step["drink"] = drink
                    step["double"] = double
                if switch_counts:
                    step["switch_counts"] = switch_counts
                self._recipe_steps.append(step)
                self._step_index += 1
                if user_input.get("add_another", False):
                    return await self.async_step_recipe_step()
                return await self._save_current_recipe()

        # Pre-fill with existing step when editing
        prefill: dict = {}
        if self._step_prefill and self._step_index < len(self._step_prefill):
            prefill = self._step_prefill[self._step_index]

        more_exist = bool(
            self._step_prefill
            and self._step_index + 1 < len(self._step_prefill)
        )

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

        # Prefill switch counts (support old switch/switches format)
        existing_switch_counts: dict[str, int] = {}
        if prefill.get("switch_counts"):
            existing_switch_counts = dict(prefill["switch_counts"])
        elif prefill.get("switches"):
            raw = prefill["switches"]
            entities = [raw] if isinstance(raw, str) else list(raw)
            for e in entities:
                existing_switch_counts[e] = 1
        elif prefill.get("switch"):
            existing_switch_counts[prefill["switch"]] = 1

        # Build per-switch friendly name placeholders for data_description
        sw_name_placeholders: dict[str, str] = {}
        for i, entity_id in enumerate(aux_switches):
            state = self.hass.states.get(entity_id)
            if state and state.name:
                friendly = state.name
            else:
                friendly = entity_id.split(".")[-1].replace("_", " ").title()
            sw_name_placeholders[f"sw_name_{i}"] = friendly

        # Build schema dynamically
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

        for i, entity_id in enumerate(aux_switches):
            default_count = min(
                max(int(existing_switch_counts.get(entity_id, 0) or 0), 0),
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
        schema_dict[vol.Optional("add_another", default=more_exist)] = (
            selector.BooleanSelector()
        )

        return self.async_show_form(
            step_id="recipe_step",
            data_schema=vol.Schema(schema_dict),
            errors=errors,
            description_placeholders={
                "step_num": str(self._step_index + 1),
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
        """Edit: collect updated name and description, then step through steps."""
        storage = self._get_storage()
        existing = storage.get_recipe(self._edit_key) or {}
        errors: dict[str, str] = {}

        if user_input is not None:
            name = (user_input.get("name") or "").strip()
            if not name:
                errors["name"] = "invalid_recipe_name"
            else:
                self._recipe_name = name
                self._recipe_description = user_input.get("description") or ""
                self._reset_builder()
                self._step_prefill = list(existing.get("steps", []))
                configured = {
                    d.lower() for d in self._configured_drinks(self._current_config())
                }
                for step in self._step_prefill:
                    drink = step.get("drink")
                    if (
                        drink
                        and str(drink).lower() not in configured
                        and drink not in self._extra_drinks
                    ):
                        self._extra_drinks.append(str(drink))
                return await self.async_step_recipe_step()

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
