"""Recipe storage - load and save recipes to YAML."""
from __future__ import annotations

import asyncio
import copy
import hashlib
import logging
import os
import shutil
import tempfile
from collections.abc import Callable
from typing import Any

import voluptuous as vol
import yaml
from homeassistant.core import HomeAssistant, valid_entity_id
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
    "# https://github.com/VahaC/CoffeeRecipeManager#recipes-via-yaml\n"
)

# (size, SHA-256 hex digest) of the recipes file content; None when the file
# does not exist. Content based, so an edit that keeps the size and lands within
# the filesystem's mtime granularity is still noticed.
Fingerprint = tuple[int, str] | None

# When a changed file suddenly holds no recipes while recipes are in memory, it
# may be caught in the middle of an in-place save (truncated, not yet written):
# wait this long (seconds) and read it again before adopting it.
_EMPTY_FILE_RECHECK_DELAY = 0.5

# Slugify returns this value when nothing usable is left of the input.
_SLUGIFY_EMPTY = "unknown"


class RecipeFileError(HomeAssistantError):
    """The recipes file cannot be safely written."""


class RecipeKeyInUseError(HomeAssistantError):
    """A new recipe was to be saved under a key the recipes file already uses."""

    def __init__(self, key: str, existing_name: str | None) -> None:
        super().__init__(f"Recipe key '{key}' is already in use")
        self.key = key
        # Name of the valid recipe that has the key; None when the key belongs
        # to a recipe that failed validation (kept in the file unchanged).
        self.existing_name = existing_name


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


_STEP_KEYS = ("drink", "double", "timeout", "switch_counts", "switch", "switches")


def _check_step_keys(step: Any) -> Any:
    """Reject a step with unknown keys, naming them and the allowed ones."""
    if not isinstance(step, dict):
        raise vol.Invalid(f"a step must be a mapping, got {type(step).__name__}")
    unknown = [str(key) for key in step if key not in _STEP_KEYS]
    if unknown:
        raise vol.Invalid(
            "unknown step key(s): "
            + ", ".join(f"'{key}'" for key in unknown)
            + "; allowed keys: "
            + ", ".join(_STEP_KEYS)
        )
    return step


def _switch_entity_id(value: Any) -> str:
    """Validate a switch entity id (switch.<object_id>) and return it lowercased."""
    if isinstance(value, str):
        entity_id = value.strip().lower()
        if valid_entity_id(entity_id) and entity_id.startswith("switch."):
            return entity_id
    raise vol.Invalid(
        f"'{value}' is not a switch entity id; expected switch.<object_id>, "
        "e.g. switch.coffee_machine_milkfrothing"
    )


def _legacy_switches(value: Any) -> Any:
    """Validate the legacy "switches" value: one entity id or a list of them."""
    if isinstance(value, str):
        return _switch_entity_id(value) if value.strip() else value
    if isinstance(value, list):
        return [_switch_entity_id(item) for item in value]
    raise vol.Invalid("'switches' must be an entity id or a list of entity ids")


def _legacy_switch(value: Any) -> str:
    """Validate the legacy "switch" value; an empty string means no switch."""
    if isinstance(value, str) and not value.strip():
        return value
    return _switch_entity_id(value)


_SWITCH_COUNT = vol.All(vol.Coerce(int), vol.Range(min=0, max=MAX_SWITCH_COUNT))


def _switch_counts(value: Any) -> dict[str, int]:
    """Validate switch_counts: {switch entity id: repeat count}."""
    if not isinstance(value, dict):
        raise vol.Invalid(
            f"'switch_counts' must be a mapping of entity id -> count, "
            f"got {type(value).__name__}"
        )
    result: dict[str, int] = {}
    for key, count in value.items():
        entity_id = _switch_entity_id(key)
        try:
            result[entity_id] = _SWITCH_COUNT(count)
        except vol.Invalid as exc:
            raise vol.Invalid(f"count for {entity_id}: {exc.msg}") from exc
    return result


def _check_step_action(step: dict) -> dict:
    """Reject a step that would do nothing.

    Mirrors the executor: switch_counts wins over switches, which wins over switch.
    """
    if "drink" in step:
        return step
    switch_counts = step.get("switch_counts")
    if switch_counts:
        has_switch = any(count >= 1 for count in switch_counts.values())
    elif step.get("switches"):
        has_switch = True
    else:
        has_switch = bool(step.get("switch"))
    if not has_switch:
        raise vol.Invalid(
            "step has no action: set a drink or a switch "
            "(switch_counts with a count of at least 1)"
        )
    return step


_STEP_FIELDS_SCHEMA = vol.Schema(
    {
        vol.Optional("drink"): vol.Any(str, None),
        vol.Optional("double", default=False): bool,
        vol.Optional("timeout", default=DEFAULT_STEP_TIMEOUT): vol.All(
            vol.Coerce(int), vol.Range(min=MIN_STEP_TIMEOUT, max=MAX_STEP_TIMEOUT)
        ),
        # v0.3.3: per-switch repeat counts  {entity_id: N}
        vol.Optional("switch_counts"): _switch_counts,
        # Legacy formats (v0.3.0-v0.3.2), kept for backward compatibility
        vol.Optional("switch"): _legacy_switch,
        vol.Optional("switches"): _legacy_switches,
    },
)

STEP_SCHEMA = vol.All(
    _check_step_keys, _STEP_FIELDS_SCHEMA, _normalise_step, _check_step_action
)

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


def _read_file_bytes(filepath: str) -> bytes | None:
    """Return the raw file content, or None when the file does not exist (executor).

    Raises _FileParseError when the file exists but cannot be read.
    """
    try:
        with open(filepath, "rb") as file:
            return file.read()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise _FileParseError(str(exc)) from exc


def _parse_recipes(content: bytes) -> dict[Any, Any]:
    """Parse the raw recipes mapping from the file content.

    Returns {} when it holds no recipes. Raises _FileParseError when it cannot
    be used.
    """
    try:
        raw = yaml.safe_load(content.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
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


def _read_recipes_file(filepath: str) -> dict[Any, Any] | None:
    """Read the raw recipes mapping from disk (executor).

    Returns None when the file does not exist, {} when it holds no recipes.
    Raises _FileParseError when it cannot be used.
    """
    content = _read_file_bytes(filepath)
    if content is None:
        return None
    return _parse_recipes(content)


def _content_fingerprint(content: bytes) -> Fingerprint:
    """Return the fingerprint of the given file content."""
    return (len(content), hashlib.sha256(content).hexdigest())


def _read_recipes_file_with_fingerprint(
    filepath: str, known: Fingerprint = None
) -> tuple[Fingerprint, dict[Any, Any] | None, str | None]:
    """Read the recipes file and its fingerprint (executor).

    The file is read once and the fingerprint is taken from exactly the bytes
    that were parsed. Returns (fingerprint, recipes, parse error); fingerprint
    and recipes are None when the file does not exist. When the fingerprint
    equals known, the content is not parsed and recipes is None.
    """
    try:
        content = _read_file_bytes(filepath)
    except _FileParseError as exc:
        return None, None, str(exc)
    if content is None:
        return None, None, None
    fingerprint = _content_fingerprint(content)
    if known is not None and fingerprint == known:
        return fingerprint, None, None
    try:
        return fingerprint, _parse_recipes(content), None
    except _FileParseError as exc:
        return fingerprint, None, str(exc)


def _write_recipes_file(
    filepath: str, data: dict[str, Any], make_backup: bool
) -> tuple[bool, Fingerprint]:
    """Atomically write the recipes file (executor).

    Returns (True when a backup of the previous file was created, fingerprint
    of the written file).
    """
    backup_made = False
    if make_backup and os.path.exists(filepath):
        backup = f"{filepath}.bak"
        if not os.path.exists(backup):
            shutil.copy2(filepath, backup)
            backup_made = True

    content = (
        FILE_HEADER
        + "\n"
        + yaml.safe_dump(
            data, allow_unicode=True, sort_keys=False, default_flow_style=False
        )
    ).encode("utf-8")

    directory = os.path.dirname(os.path.abspath(filepath))
    fd, tmp_path = tempfile.mkstemp(
        prefix=f".{os.path.basename(filepath)}.", suffix=".tmp", dir=directory
    )
    try:
        # Binary mode: the bytes on disk are exactly the ones fingerprinted below.
        with os.fdopen(fd, "wb") as file:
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
    # Fingerprint of what was written, not a re-read: a hand edit landing right
    # after the replace is then still seen as a change.
    return backup_made, _content_fingerprint(content)


async def _wait_before_recheck() -> None:
    """Wait before reading a file that suddenly holds no recipes again."""
    await asyncio.sleep(_EMPTY_FILE_RECHECK_DELAY)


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
        # Why the file could not be used, without the file path (see load_error).
        self.load_error_detail: str | None = None
        self.on_recipes_changed: Callable[[], None] | None = None
        # Called after every load attempt (also a failed one) and every save or
        # delete, so problem reports (load_error, invalid_recipes) stay current.
        self.on_status_changed: Callable[[], None] | None = None
        self._backup_checked = False
        # File state after the last load or write; a different state on disk
        # means it was edited by hand and must be reloaded before writing.
        self._fingerprint: Fingerprint = None
        self._lock = asyncio.Lock()

    @property
    def recipes(self) -> dict[str, dict]:
        return self._recipes

    @property
    def filepath(self) -> str:
        """Full path of the recipes file."""
        return self._filepath

    def get_recipe_names(self) -> list[str]:
        return list(self._recipes.keys())

    def get_recipe(self, key: str) -> dict | None:
        return self._recipes.get(key)

    async def load(self) -> None:
        """Load recipes from the YAML file."""
        async with self._lock:
            await self._load_locked()

    def has_key(self, key: str) -> bool:
        """Return True when key is used by a valid or a kept-but-invalid recipe."""
        return key in self._recipes or key in self._invalid_raw

    async def async_refresh_if_changed(self) -> bool:
        """Reload the file when it changed on disk since the last load or write.

        Returns True when a reload happened. Never raises for a broken file: the
        error is left in load_error, like load(). A missing file is not reloaded
        (that would write the example recipes); the next save writes it again.
        """
        async with self._lock:
            return await self._refresh_locked()

    async def _refresh_locked(self) -> bool:
        """Reload when the file on disk differs from the last known state (lock held)."""
        result = await self._read_locked(self._fingerprint)
        if not self._is_change(result):
            return False
        _fingerprint, recipes_raw, error = result
        if (
            error is None
            and recipes_raw is not None
            and not recipes_raw
            and (self._recipes or self._invalid_raw)
        ):
            # Possibly an editor saving in place: truncated, not written yet.
            # Adopting it now would make the next save wipe every recipe.
            _LOGGER.info(
                "%s changed on disk and holds no recipes; checking again in %s s "
                "in case it is still being written",
                self._filepath,
                _EMPTY_FILE_RECHECK_DELAY,
            )
            await _wait_before_recheck()
            result = await self._read_locked(self._fingerprint)
            if not self._is_change(result):
                return False
        _LOGGER.info(
            "%s changed on disk since it was last loaded, reloading it", self._filepath
        )
        await self._apply_read_locked(*result)
        return True

    async def _read_locked(
        self, known: Fingerprint = None
    ) -> tuple[Fingerprint, dict[Any, Any] | None, str | None]:
        """Read the recipes file in the executor (lock held).

        Content matching the known fingerprint is not parsed.
        """
        return await self.hass.async_add_executor_job(
            _read_recipes_file_with_fingerprint, self._filepath, known
        )

    def _is_change(
        self, result: tuple[Fingerprint, dict[Any, Any] | None, str | None]
    ) -> bool:
        """Return True when a read result differs from the last known file state."""
        fingerprint, _recipes_raw, error = result
        if fingerprint is None:
            # Missing file: not reloaded (that would write the example recipes).
            # Unreadable file: reported once, until it changes again.
            return error is not None and not (
                self._fingerprint is None and self.load_error is not None
            )
        return fingerprint != self._fingerprint

    async def _load_locked(self) -> None:
        await self._apply_read_locked(*await self._read_locked())

    async def _apply_read_locked(
        self,
        fingerprint: Fingerprint,
        recipes_raw: dict[Any, Any] | None,
        error: str | None,
    ) -> None:
        """Adopt the result of a file read (lock held)."""
        if error is not None:
            # Remember the broken file so it is not re-read until it changes again.
            self._fingerprint = fingerprint
            self.load_error = f"Cannot read {self._filepath}: {error}"
            self.load_error_detail = error
            _LOGGER.error(
                "%s. Keeping the %d recipes from the last successful load; "
                "saving and deleting recipes is blocked until the file is fixed "
                "and recipes are reloaded",
                self.load_error,
                len(self._recipes),
            )
            self._notify_status()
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
        self.load_error_detail = None
        self._fingerprint = fingerprint
        _LOGGER.info(
            "Loaded %d recipes from %s (%d invalid)",
            len(loaded),
            self._filepath,
            len(invalid),
        )
        self._notify_changed()

    async def save_recipe(self, key: str, recipe: dict, *, create: bool = False) -> bool:
        """Add or update a recipe and save to file.

        With *create* the recipe must be new: a key that is already used by a
        valid or a kept-but-invalid recipe raises RecipeKeyInUseError instead
        of replacing that recipe.

        Returns False when the recipe fails validation.
        Raises RecipeFileError when the file cannot be safely written.
        """
        try:
            validated = RECIPE_SCHEMA(recipe)
        except vol.Invalid as exc:
            _LOGGER.error("Invalid recipe data for '%s': %s", key, exc)
            return False

        async with self._lock:
            # Pick up hand edits first so the rewrite does not drop them.
            await self._refresh_locked()
            self._ensure_writable()
            if create and self.has_key(key):
                existing = self._recipes.get(key)
                raise RecipeKeyInUseError(key, existing["name"] if existing else None)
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
            # Pick up hand edits first so the rewrite does not drop them and the
            # key is looked up in what is really on disk.
            if await self._refresh_locked():
                self._ensure_writable()
            if not self.has_key(key):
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
            backup_made, fingerprint = await self.hass.async_add_executor_job(
                _write_recipes_file, self._filepath, data, make_backup
            )
        except (OSError, yaml.YAMLError) as exc:
            _LOGGER.error("Failed to write recipes to %s: %s", self._filepath, exc)
            raise RecipeFileError(
                f"Failed to write recipes to {self._filepath}: {exc}"
            ) from exc
        self._backup_checked = True
        self._fingerprint = fingerprint
        if backup_made:
            _LOGGER.info(
                "Saved a copy of the original recipes file to %s.bak", self._filepath
            )
        _LOGGER.debug("Saved recipes to %s", self._filepath)

    def _notify_changed(self) -> None:
        """Call the on_recipes_changed and on_status_changed callbacks if set."""
        if self.on_recipes_changed is not None:
            try:
                self.on_recipes_changed()
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Error in recipes changed callback")
        self._notify_status()

    def _notify_status(self) -> None:
        """Call on_status_changed callback if set."""
        if self.on_status_changed is not None:
            try:
                self.on_status_changed()
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Error in recipes status callback")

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
