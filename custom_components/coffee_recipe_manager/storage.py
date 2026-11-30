"""Recipe storage - load and save recipes to YAML."""
from __future__ import annotations

import asyncio
import copy
import logging
import os
import shutil
import tempfile
from collections.abc import Callable
from typing import Any

import voluptuous as vol
import yaml
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import slugify

from .const import (
    DEFAULT_STEP_TIMEOUT,
    MAX_STEP_TIMEOUT,
    MAX_SWITCH_COUNT,
    MIN_STEP_TIMEOUT,
)

_LOGGER = logging.getLogger(__name__)

FILE_HEADER = (
    "# Coffee Recipe Manager recipes.\n"
    "# This file is managed by the integration: it is rewritten whenever recipes are\n"
    "# added, edited or deleted from Home Assistant, and comments are not kept.\n"
    "# A copy of the original hand-written file is kept next to it as <file>.bak.\n"
    "# Format: see README.md, section \"Recipes via YAML\":\n"
    "# https://github.com/vahac/coffee-recipe-manager#recipes-via-yaml\n"
)

# Slugify returns this value when nothing usable is left of the input.
_SLUGIFY_EMPTY = "unknown"


class RecipeFileError(HomeAssistantError):
    """The recipes file cannot be safely written."""


def recipe_key_from_name(name: str) -> str:
    """Return a recipe key for a display name, or "" when none can be made."""
    if not isinstance(name, str) or not name.strip():
        return ""
    key = slugify(name, separator="_").strip("_")
    if key == _SLUGIFY_EMPTY and _SLUGIFY_EMPTY not in name.lower():
        return ""
    return key


def _is_empty_drink(drink: Any) -> bool:
    """Return True for a drink value that means "no drink in this step"."""
    if drink is None:
        return True
    if isinstance(drink, str):
        value = drink.strip()
        return not value or value.lower() == "none"
    return False


def _normalise_step(step: dict) -> dict:
    """Drop an empty / "none" drink so the executor never sees it."""
    if "drink" in step and _is_empty_drink(step["drink"]):
        step = dict(step)
        del step["drink"]
    return step


_STEP_FIELDS_SCHEMA = vol.Schema(
    {
        vol.Optional("drink"): vol.Any(str, None),
        vol.Optional("double", default=False): bool,
        vol.Optional("timeout", default=DEFAULT_STEP_TIMEOUT): vol.All(
            vol.Coerce(int), vol.Range(min=MIN_STEP_TIMEOUT, max=MAX_STEP_TIMEOUT)
        ),
        # v0.3.3: per-switch repeat counts  {entity_id: N}
        vol.Optional("switch_counts"): {
            str: vol.All(vol.Coerce(int), vol.Range(min=0, max=MAX_SWITCH_COUNT))
        },
        # Legacy formats (v0.3.0-v0.3.2), kept for backward compatibility
        vol.Optional("switch"): str,
        vol.Optional("switches"): vol.Any(str, [str]),
    },
    extra=vol.ALLOW_EXTRA,
)

STEP_SCHEMA = vol.All(_STEP_FIELDS_SCHEMA, _normalise_step)

RECIPE_SCHEMA = vol.Schema({
    vol.Required("name"): str,
    vol.Required("steps"): vol.All(
        list,
        vol.Length(min=1, msg="a recipe needs at least one step"),
        [STEP_SCHEMA],
    ),
    vol.Optional("description", default=""): str,
})


class _FileParseError(Exception):
    """The recipes file could not be parsed or has an unexpected shape."""


def _read_recipes_file(filepath: str) -> dict[Any, Any] | None:
    """Read the raw recipes mapping from disk (executor).

    Returns None when the file does not exist, {} when it holds no recipes.
    Raises _FileParseError when it cannot be used.
    """
    if not os.path.exists(filepath):
        return None
    try:
        with open(filepath, encoding="utf-8") as file:
            raw = yaml.safe_load(file)
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise _FileParseError(str(exc)) from exc

    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise _FileParseError(
            f"top level must be a mapping with a 'recipes' key, got {type(raw).__name__}"
        )
    if "recipes" not in raw:
        if raw:
            raise _FileParseError(
                "no top-level 'recipes' key (found: "
                + ", ".join(str(key) for key in raw)
                + ")"
            )
        return {}
    recipes = raw["recipes"]
    if recipes is None:
        return {}
    if not isinstance(recipes, dict):
        raise _FileParseError(
            f"'recipes' must be a mapping of key -> recipe, got {type(recipes).__name__}"
        )
    return recipes


def _write_recipes_file(filepath: str, data: dict[str, Any], make_backup: bool) -> bool:
    """Atomically write the recipes file (executor).

    Returns True when a backup of the previous file was created.
    """
    backup_made = False
    if make_backup and os.path.exists(filepath):
        backup = f"{filepath}.bak"
        if not os.path.exists(backup):
            shutil.copy2(filepath, backup)
            backup_made = True

    content = FILE_HEADER + "\n" + yaml.safe_dump(
        data, allow_unicode=True, sort_keys=False, default_flow_style=False
    )

    directory = os.path.dirname(os.path.abspath(filepath))
    fd, tmp_path = tempfile.mkstemp(
        prefix=f".{os.path.basename(filepath)}.", suffix=".tmp", dir=directory
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        if os.path.exists(filepath):
            try:
                shutil.copymode(filepath, tmp_path)
            except OSError:
                pass
        os.replace(tmp_path, filepath)
    except BaseException:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise
    return backup_made


class RecipeStorage:
    """Manages loading and saving recipes from/to YAML."""

    def __init__(self, hass: HomeAssistant, filepath: str) -> None:
        self.hass = hass
        self._filepath = filepath
        self._recipes: dict[str, dict] = {}
        # Raw data of recipes that failed validation; written back unchanged.
        self._invalid_raw: dict[str, Any] = {}
        self.invalid_recipes: dict[str, str] = {}
        self.load_error: str | None = None
        self.on_recipes_changed: Callable[[], None] | None = None
        self._backup_checked = False
        self._lock = asyncio.Lock()

    @property
    def recipes(self) -> dict[str, dict]:
        return self._recipes

    def get_recipe_names(self) -> list[str]:
        return list(self._recipes.keys())

    def get_recipe(self, key: str) -> dict | None:
        return self._recipes.get(key)

    async def load(self) -> None:
        """Load recipes from the YAML file."""
        async with self._lock:
            await self._load_locked()

    async def _load_locked(self) -> None:
        try:
            recipes_raw = await self.hass.async_add_executor_job(
                _read_recipes_file, self._filepath
            )
        except _FileParseError as exc:
            self.load_error = f"Cannot read {self._filepath}: {exc}"
            _LOGGER.error(
                "%s. Keeping the %d recipes from the last successful load; "
                "saving and deleting recipes is blocked until the file is fixed "
                "and recipes are reloaded",
                self.load_error,
                len(self._recipes),
            )
            return

        if recipes_raw is None:
            _LOGGER.info(
                "No recipes file found at %s, writing an example", self._filepath
            )
            await self._write_example()
            return

        loaded: dict[str, dict] = {}
        invalid_raw: dict[str, Any] = {}
        invalid: dict[str, str] = {}
        for raw_key, recipe in recipes_raw.items():
            key = str(raw_key)
            try:
                loaded[key] = RECIPE_SCHEMA(recipe)
                _LOGGER.debug("Loaded recipe: %s", key)
            except vol.Invalid as exc:
                invalid_raw[key] = copy.deepcopy(recipe)
                invalid[key] = str(exc)
                _LOGGER.error(
                    "Invalid recipe '%s' in %s: %s. It is skipped but kept in the "
                    "file unchanged",
                    key,
                    self._filepath,
                    exc,
                )

        self._recipes = loaded
        self._invalid_raw = invalid_raw
        self.invalid_recipes = invalid
        self.load_error = None
        _LOGGER.info(
            "Loaded %d recipes from %s (%d invalid)",
            len(loaded),
            self._filepath,
            len(invalid),
        )
        self._notify_changed()

    async def save_recipe(self, key: str, recipe: dict) -> bool:
        """Add or update a recipe and save to file.

        Returns False when the recipe fails validation.
        Raises RecipeFileError when the file cannot be safely written.
        """
        try:
            validated = RECIPE_SCHEMA(recipe)
        except vol.Invalid as exc:
            _LOGGER.error("Invalid recipe data for '%s': %s", key, exc)
            return False

        async with self._lock:
            self._ensure_writable()
            recipes = dict(self._recipes)
            recipes[key] = validated
            invalid_raw = {k: v for k, v in self._invalid_raw.items() if k != key}
            await self._save_all(recipes, invalid_raw)
            self._recipes = recipes
            self._invalid_raw = invalid_raw
            self.invalid_recipes.pop(key, None)
        self._notify_changed()
        return True

    async def delete_recipe(self, key: str) -> bool:
        """Delete a recipe (valid or invalid).

        Returns False when there is no such key.
        Raises RecipeFileError when the file cannot be safely written.
        """
        async with self._lock:
            if key not in self._recipes and key not in self._invalid_raw:
                return False
            self._ensure_writable()
            recipes = {k: v for k, v in self._recipes.items() if k != key}
            invalid_raw = {k: v for k, v in self._invalid_raw.items() if k != key}
            await self._save_all(recipes, invalid_raw)
            self._recipes = recipes
            self._invalid_raw = invalid_raw
            self.invalid_recipes.pop(key, None)
        self._notify_changed()
        return True

    def _ensure_writable(self) -> None:
        """Refuse to write while the file on disk failed to parse."""
        if self.load_error is not None:
            raise RecipeFileError(
                f"{self.load_error}. Fix the file and reload recipes before "
                "saving or deleting recipes; nothing was written"
            )

    async def _save_all(
        self, recipes: dict[str, dict], invalid_raw: dict[str, Any]
    ) -> None:
        """Write valid and invalid recipes to the YAML file."""
        data = {"recipes": {**recipes, **invalid_raw}}
        make_backup = not self._backup_checked
        try:
            backup_made = await self.hass.async_add_executor_job(
                _write_recipes_file, self._filepath, data, make_backup
            )
        except (OSError, yaml.YAMLError) as exc:
            _LOGGER.error("Failed to write recipes to %s: %s", self._filepath, exc)
            raise RecipeFileError(
                f"Failed to write recipes to {self._filepath}: {exc}"
            ) from exc
        self._backup_checked = True
        if backup_made:
            _LOGGER.info(
                "Saved a copy of the original recipes file to %s.bak", self._filepath
            )
        _LOGGER.debug("Saved recipes to %s", self._filepath)

    def _notify_changed(self) -> None:
        """Call on_recipes_changed callback if set."""
        if self.on_recipes_changed is not None:
            try:
                self.on_recipes_changed()
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Error in recipes changed callback")

    @staticmethod
    def validate_drinks(recipe: dict, allowed_drinks: list[str]) -> list[str]:
        """Return drink names in recipe steps that are not in allowed_drinks.

        Comparison is case-insensitive; empty and "none" drinks are ignored.
        """
        allowed = {str(drink).lower() for drink in allowed_drinks}
        invalid = []
        for step in recipe.get("steps", []):
            if not isinstance(step, dict):
                continue
            drink = step.get("drink")
            if _is_empty_drink(drink):
                continue
            if str(drink).strip().lower() not in allowed:
                invalid.append(drink)
        return invalid

    async def _write_example(self) -> None:
        """Write the example recipes file and load it (lock must be held)."""
        example = {
            "recipes": {
                "macchiato_americano": {
                    "name": "Macchiato + Americano",
                    "description": "Double shot macchiato followed by americano",
                    "steps": [
                        {"drink": "LatteMacchiato", "double": False, "timeout": 300},
                        {"drink": "Americano", "double": False, "timeout": 300},
                    ],
                },
                "double_espresso_cappuccino": {
                    "name": "Double Espresso + Cappuccino",
                    "description": "Strong double espresso then a cappuccino",
                    "steps": [
                        {"drink": "Espresso", "double": True, "timeout": 180},
                        {"drink": "Cappuccino", "double": False, "timeout": 300},
                    ],
                },
            }
        }
        try:
            await self.hass.async_add_executor_job(
                _write_recipes_file, self._filepath, example, False
            )
        except (OSError, yaml.YAMLError) as exc:
            _LOGGER.error(
                "Failed to write example recipes to %s: %s", self._filepath, exc
            )
            return
        await self._load_locked()
