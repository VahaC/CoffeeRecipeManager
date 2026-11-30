"""Tests for recipe storage."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
import voluptuous as vol
import yaml
from homeassistant.core import HomeAssistant

from custom_components.coffee_recipe_manager import storage as storage_module
from custom_components.coffee_recipe_manager.storage import (
    FILE_HEADER,
    RECIPE_SCHEMA,
    STEP_SCHEMA,
    RecipeFileError,
    RecipeStorage,
    _read_recipes_file,
    recipe_key_from_name,
)

from .conftest import MILK_SWITCH, SAMPLE_RECIPES_YAML


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("Ранкова кава", "rankova_kava"),
        ("☕", ""),
        ("", ""),
        ("   ", ""),
        ("Morning Coffee", "morning_coffee"),
        ("Flat White #2", "flat_white_2"),
        ("Unknown", "unknown"),
    ],
)
def test_recipe_key_from_name(name: str, key: str) -> None:
    """Keys are transliterated slugs; names with nothing usable give ""."""
    assert recipe_key_from_name(name) == key


def _read(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


async def _storage(hass: HomeAssistant, path: Path) -> RecipeStorage:
    storage = RecipeStorage(hass, str(path))
    await storage.load()
    return storage


async def test_missing_file_writes_example(hass: HomeAssistant, recipes_path: Path) -> None:
    """A missing file is created with example recipes."""
    storage = await _storage(hass, recipes_path)
    assert recipes_path.exists()
    assert set(storage.recipes) == {"macchiato_americano", "double_espresso_cappuccino"}
    assert storage.load_error is None
    assert not Path(f"{recipes_path}.bak").exists()


async def test_load_sample(hass: HomeAssistant, sample_recipes: Path) -> None:
    """Valid recipes load with defaults filled in."""
    storage = await _storage(hass, sample_recipes)
    assert storage.get_recipe_names() == ["morning", "americano"]
    americano = storage.get_recipe("americano")
    assert americano["description"] == ""
    assert americano["steps"] == [{"drink": "Americano", "double": False, "timeout": 300}]
    assert storage.invalid_recipes == {}


@pytest.mark.parametrize(
    "content",
    [
        "recipes: [unclosed\n",
        "- just\n- a list\n",
        "something_else:\n  a: 1\n",
        "recipes:\n  - a\n  - b\n",
    ],
)
async def test_broken_file_blocks_writes(
    hass: HomeAssistant, recipes_path: Path, content: str
) -> None:
    """A file that cannot be parsed sets load_error and is never overwritten."""
    recipes_path.write_text(content, encoding="utf-8")
    before = recipes_path.read_bytes()
    storage = await _storage(hass, recipes_path)
    assert storage.load_error is not None

    with pytest.raises(RecipeFileError):
        await storage.save_recipe(
            "new", {"name": "New", "steps": [{"drink": "Espresso"}]}
        )
    storage._recipes["existing"] = {"name": "Existing", "steps": [{"drink": "Espresso"}]}
    with pytest.raises(RecipeFileError):
        await storage.delete_recipe("existing")

    assert recipes_path.read_bytes() == before
    assert not Path(f"{recipes_path}.bak").exists()


async def test_broken_file_keeps_last_good_recipes(
    hass: HomeAssistant, sample_recipes: Path
) -> None:
    """A reload of a broken file keeps the recipes of the last good load."""
    storage = await _storage(hass, sample_recipes)
    sample_recipes.write_text("recipes: [oops\n", encoding="utf-8")
    await storage.load()
    assert storage.load_error is not None
    assert set(storage.recipes) == {"morning", "americano"}

    sample_recipes.write_text(
        "recipes:\n  solo:\n    name: Solo\n    steps:\n      - drink: Espresso\n",
        encoding="utf-8",
    )
    await storage.load()
    assert storage.load_error is None
    assert set(storage.recipes) == {"solo"}


async def test_invalid_recipes_kept_across_saves(
    hass: HomeAssistant, recipes_path: Path
) -> None:
    """Individually invalid recipes stay in the file and are reported."""
    recipes_path.write_text(
        "recipes:\n"
        "  good:\n    name: Good\n    steps:\n      - drink: Espresso\n"
        "  empty:\n    name: Empty\n    steps: []\n"
        "  bad_timeout:\n    name: Bad\n    steps:\n      - drink: Espresso\n        timeout: 1\n",
        encoding="utf-8",
    )
    storage = await _storage(hass, recipes_path)
    assert set(storage.recipes) == {"good"}
    assert set(storage.invalid_recipes) == {"empty", "bad_timeout"}

    assert await storage.save_recipe(
        "added", {"name": "Added", "steps": [{"drink": "Americano"}]}
    )
    data = _read(recipes_path)["recipes"]
    assert set(data) == {"good", "added", "empty", "bad_timeout"}
    assert data["empty"] == {"name": "Empty", "steps": []}
    assert data["bad_timeout"]["steps"][0]["timeout"] == 1
    assert set(storage.invalid_recipes) == {"empty", "bad_timeout"}

    # Reload: still reported
    await storage.load()
    assert set(storage.invalid_recipes) == {"empty", "bad_timeout"}

    # Overwriting an invalid recipe with a valid one fixes it
    assert await storage.save_recipe(
        "empty", {"name": "Empty", "steps": [{"drink": "Espresso"}]}
    )
    assert "empty" not in storage.invalid_recipes
    assert "empty" in storage.recipes

    # Deleting an invalid recipe removes it from the file
    assert await storage.delete_recipe("bad_timeout")
    assert "bad_timeout" not in _read(recipes_path)["recipes"]
    assert storage.invalid_recipes == {}


async def test_atomic_write_and_one_time_backup(
    hass: HomeAssistant, sample_recipes: Path
) -> None:
    """The first write keeps a .bak of the hand-written file; later ones do not touch it."""
    original = sample_recipes.read_bytes()
    storage = await _storage(hass, sample_recipes)
    backup = Path(f"{sample_recipes}.bak")

    assert await storage.save_recipe("one", {"name": "One", "steps": [{"drink": "Espresso"}]})
    assert backup.read_bytes() == original
    assert await storage.save_recipe("two", {"name": "Two", "steps": [{"drink": "Espresso"}]})
    assert await storage.delete_recipe("one")
    assert backup.read_bytes() == original

    # A new storage instance (restart) does not replace an existing backup.
    storage2 = await _storage(hass, sample_recipes)
    assert await storage2.save_recipe(
        "three", {"name": "Three", "steps": [{"drink": "Espresso"}]}
    )
    assert backup.read_bytes() == original

    leftovers = [p.name for p in sample_recipes.parent.iterdir() if p.suffix == ".tmp"]
    assert leftovers == []
    content = sample_recipes.read_text(encoding="utf-8")
    assert content.startswith("# Coffee Recipe Manager recipes.")
    assert set(_read(sample_recipes)["recipes"]) == {"morning", "americano", "two", "three"}


async def test_failed_write_leaves_file_untouched(
    hass: HomeAssistant, sample_recipes: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An error while writing raises RecipeFileError and keeps the old file and state."""
    storage = await _storage(hass, sample_recipes)
    before = sample_recipes.read_bytes()

    def _boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(
        "custom_components.coffee_recipe_manager.storage.os.replace", _boom
    )
    with pytest.raises(RecipeFileError):
        await storage.save_recipe("x", {"name": "X", "steps": [{"drink": "Espresso"}]})
    assert sample_recipes.read_bytes() == before
    assert "x" not in storage.recipes
    leftovers = [p.name for p in sample_recipes.parent.iterdir() if p.suffix == ".tmp"]
    assert leftovers == []


@pytest.mark.parametrize("drink", ["none", "None", "", "  ", None])
async def test_empty_drink_not_stored(
    hass: HomeAssistant, recipes_path: Path, drink
) -> None:
    """A step with drink none / "" / None is stored without a drink key."""
    recipes_path.write_text("recipes: {}\n", encoding="utf-8")
    storage = await _storage(hass, recipes_path)
    assert await storage.save_recipe(
        "aux",
        {"name": "Aux", "steps": [{"drink": drink, "switch_counts": {MILK_SWITCH: 2}}]},
    )
    step = storage.get_recipe("aux")["steps"][0]
    assert "drink" not in step
    stored = _read(recipes_path)["recipes"]["aux"]["steps"][0]
    assert "drink" not in stored
    assert stored["switch_counts"] == {MILK_SWITCH: 2}


async def test_zero_step_recipe_invalid(hass: HomeAssistant, recipes_path: Path) -> None:
    """A recipe without steps is rejected."""
    recipes_path.write_text("recipes: {}\n", encoding="utf-8")
    storage = await _storage(hass, recipes_path)
    assert not await storage.save_recipe("empty", {"name": "Empty", "steps": []})
    assert "empty" not in storage.recipes
    assert "empty" not in (_read(recipes_path)["recipes"] or {})


async def test_empty_file_loads_no_recipes(hass: HomeAssistant, recipes_path: Path) -> None:
    """An empty file is valid and holds no recipes."""
    recipes_path.write_text("", encoding="utf-8")
    storage = await _storage(hass, recipes_path)
    assert storage.recipes == {}
    assert storage.load_error is None


def test_validate_drinks_case_insensitive() -> None:
    """validate_drinks ignores case and empty drinks."""
    recipe = {
        "steps": [
            {"drink": "espresso"},
            {"drink": "AMERICANO"},
            {"drink": "none"},
            {"switch_counts": {MILK_SWITCH: 1}},
            {"drink": "Mocha"},
        ]
    }
    assert RecipeStorage.validate_drinks(recipe, ["Espresso", "Americano"]) == ["Mocha"]


async def test_recipes_changed_callback(hass: HomeAssistant, sample_recipes: Path) -> None:
    """Every change calls on_recipes_changed; a failing callback is contained."""
    storage = RecipeStorage(hass, str(sample_recipes))
    calls: list[int] = []
    storage.on_recipes_changed = lambda: calls.append(1)
    await storage.load()
    await storage.save_recipe("x", {"name": "X", "steps": [{"drink": "Espresso"}]})
    await storage.delete_recipe("x")
    assert len(calls) == 3

    def _raise() -> None:
        raise RuntimeError("boom")

    storage.on_recipes_changed = _raise
    await storage.load()  # must not raise


async def test_file_io_guard_detects_loop_io(
    hass: HomeAssistant, sample_recipes: Path, no_file_io_in_event_loop: list[str]
) -> None:
    """Sanity check: the I/O guard used by every test catches file I/O in the loop."""
    with pytest.raises(AssertionError):
        _read_recipes_file(str(sample_recipes))
    assert no_file_io_in_event_loop
    no_file_io_in_event_loop.clear()


async def test_delete_unknown_key(hass: HomeAssistant, sample_recipes: Path) -> None:
    """Deleting an unknown key returns False and does not write."""
    storage = await _storage(hass, sample_recipes)
    before = sample_recipes.read_bytes()
    assert not await storage.delete_recipe("nope")
    assert sample_recipes.read_bytes() == before


# Every hand edit below changes the file length, so it is detected even when the
# filesystem gives it the same mtime as the previous write.
HAND_ADDED = "  hand:\n    name: Hand\n    steps:\n      - drink: Cappuccino\n"


def _append_hand_recipe(path: Path) -> None:
    content = path.read_text(encoding="utf-8")
    path.write_text(content + HAND_ADDED, encoding="utf-8")


async def test_hand_edit_kept_on_save(hass: HomeAssistant, sample_recipes: Path) -> None:
    """A hand edit without reload_recipes is merged in before a save rewrites the file."""
    storage = RecipeStorage(hass, str(sample_recipes))
    calls: list[int] = []
    storage.on_recipes_changed = lambda: calls.append(1)
    await storage.load()
    # First write: the file is now in the integration's own format.
    assert await storage.save_recipe("one", {"name": "One", "steps": [{"drink": "Espresso"}]})
    calls.clear()

    _append_hand_recipe(sample_recipes)
    assert await storage.save_recipe("two", {"name": "Two", "steps": [{"drink": "Americano"}]})

    expected = {"morning", "americano", "one", "hand", "two"}
    assert set(_read(sample_recipes)["recipes"]) == expected
    assert set(storage.recipes) == expected
    assert storage.get_recipe("hand")["steps"][0]["drink"] == "Cappuccino"
    assert calls  # reload and save both notify
    # The one-time backup still holds the original hand-written file only.
    assert "hand:" not in Path(f"{sample_recipes}.bak").read_text(encoding="utf-8")


async def test_hand_edit_kept_on_delete(hass: HomeAssistant, sample_recipes: Path) -> None:
    """A delete also merges a pending hand edit instead of dropping it."""
    storage = await _storage(hass, sample_recipes)
    _append_hand_recipe(sample_recipes)
    assert await storage.delete_recipe("americano")
    assert set(_read(sample_recipes)["recipes"]) == {"morning", "hand"}
    assert set(storage.recipes) == {"morning", "hand"}


async def test_hand_deleted_recipe_delete_returns_false(
    hass: HomeAssistant, sample_recipes: Path
) -> None:
    """A recipe removed from the file by hand is gone for delete_recipe too."""
    storage = await _storage(hass, sample_recipes)
    assert "americano" in storage.recipes
    sample_recipes.write_text(
        "recipes:\n  morning:\n    name: Morning\n    steps:\n      - drink: Espresso\n",
        encoding="utf-8",
    )
    before = sample_recipes.read_bytes()
    assert not await storage.delete_recipe("americano")
    assert "americano" not in storage.recipes
    assert set(storage.recipes) == {"morning"}
    assert sample_recipes.read_bytes() == before


@pytest.mark.parametrize("action", ["save", "delete"])
async def test_hand_edit_breaking_file_blocks_write(
    hass: HomeAssistant, sample_recipes: Path, action: str
) -> None:
    """A hand edit that breaks the YAML is detected at write time; nothing is written."""
    storage = await _storage(hass, sample_recipes)
    sample_recipes.write_text(
        sample_recipes.read_text(encoding="utf-8") + "  broken: [oops\n", encoding="utf-8"
    )
    before = sample_recipes.read_bytes()
    with pytest.raises(RecipeFileError):
        if action == "save":
            await storage.save_recipe("x", {"name": "X", "steps": [{"drink": "Espresso"}]})
        else:
            await storage.delete_recipe("americano")
    assert sample_recipes.read_bytes() == before
    assert storage.load_error is not None
    assert set(storage.recipes) == {"morning", "americano"}
    assert not Path(f"{sample_recipes}.bak").exists()

    # Fixing the file by hand is enough: the next write picks it up.
    sample_recipes.write_text(SAMPLE_FIXED, encoding="utf-8")
    assert await storage.save_recipe("x", {"name": "X", "steps": [{"drink": "Espresso"}]})
    assert storage.load_error is None
    assert set(_read(sample_recipes)["recipes"]) == {"solo", "x"}


SAMPLE_FIXED = "recipes:\n  solo:\n    name: Solo\n    steps:\n      - drink: Espresso\n"


async def test_refresh_if_changed(hass: HomeAssistant, sample_recipes: Path) -> None:
    """async_refresh_if_changed reloads only after a change and never raises."""
    storage = await _storage(hass, sample_recipes)
    assert not await storage.async_refresh_if_changed()

    assert await storage.save_recipe("one", {"name": "One", "steps": [{"drink": "Espresso"}]})
    assert not await storage.async_refresh_if_changed()  # own write is not a change

    _append_hand_recipe(sample_recipes)
    assert await storage.async_refresh_if_changed()
    assert "hand" in storage.recipes
    assert not await storage.async_refresh_if_changed()

    before = "recipes: [oops\n"
    sample_recipes.write_text(before, encoding="utf-8")
    assert await storage.async_refresh_if_changed()  # must not raise
    assert storage.load_error is not None
    assert "hand" in storage.recipes  # last good load kept
    assert not await storage.async_refresh_if_changed()  # broken file not re-read
    assert sample_recipes.read_text(encoding="utf-8") == before


async def test_refresh_if_changed_missing_file(
    hass: HomeAssistant, sample_recipes: Path
) -> None:
    """A removed file is not reloaded (no example recipes are written)."""
    storage = await _storage(hass, sample_recipes)
    sample_recipes.unlink()
    assert not await storage.async_refresh_if_changed()
    assert not sample_recipes.exists()
    assert set(storage.recipes) == {"morning", "americano"}


async def test_save_after_file_removed(hass: HomeAssistant, sample_recipes: Path) -> None:
    """A removed file is rewritten from memory without the example recipes."""
    storage = await _storage(hass, sample_recipes)
    sample_recipes.unlink()
    assert await storage.save_recipe("x", {"name": "X", "steps": [{"drink": "Espresso"}]})
    assert set(_read(sample_recipes)["recipes"]) == {"morning", "americano", "x"}
    assert set(storage.recipes) == {"morning", "americano", "x"}
    assert not await storage.async_refresh_if_changed()


def test_header_points_to_repository() -> None:
    """The file header links to the real repository."""
    assert "https://github.com/VahaC/CoffeeRecipeManager#recipes-via-yaml" in FILE_HEADER
    assert "vahac/coffee-recipe-manager" not in FILE_HEADER


async def test_written_header_has_repository_url(
    hass: HomeAssistant, recipes_path: Path
) -> None:
    """The header written to disk carries the repository URL."""
    await _storage(hass, recipes_path)
    content = recipes_path.read_text(encoding="utf-8")
    assert "https://github.com/VahaC/CoffeeRecipeManager#recipes-via-yaml" in content


async def test_has_key(hass: HomeAssistant, recipes_path: Path) -> None:
    """has_key covers valid and kept-but-invalid recipes."""
    recipes_path.write_text(
        "recipes:\n"
        "  good:\n    name: Good\n    steps:\n      - drink: Espresso\n"
        "  bad:\n    name: Bad\n    steps: []\n",
        encoding="utf-8",
    )
    storage = await _storage(hass, recipes_path)
    assert storage.has_key("good")
    assert storage.has_key("bad")
    assert "bad" not in storage.recipes
    assert not storage.has_key("unknown")


def _step_error(step: dict) -> str:
    with pytest.raises(vol.Invalid) as err:
        RECIPE_SCHEMA({"name": "R", "steps": [step]})
    return str(err.value)


def test_step_unknown_key_rejected() -> None:
    """A typo in a step key is rejected with the key and the allowed keys."""
    message = _step_error({"drnk": "Espresso"})
    assert "'drnk'" in message
    for key in ("drink", "double", "timeout", "switch_counts", "switch", "switches"):
        assert key in message


@pytest.mark.parametrize(
    "step",
    [
        {},
        {"timeout": 60},
        {"drink": "none", "double": True},
        {"drink": ""},
        {"switch_counts": {MILK_SWITCH: 0}},
        {"drink": None, "switch_counts": {MILK_SWITCH: 0, "switch.other": 0}},
        {"switches": []},
        {"switch": ""},
    ],
)
def test_step_without_action_rejected(step: dict) -> None:
    """A step that would do nothing is rejected."""
    assert "step has no action" in _step_error(step)


@pytest.mark.parametrize(
    "step",
    [
        {"switch_counts": {"light.kitchen": 1}},
        {"switch_counts": {"milk": 1}},
        {"switch": "light.kitchen"},
        {"switches": ["switch.ok", "nonsense"]},
        {"drink": "Espresso", "switch": "switch."},
    ],
)
def test_step_bad_entity_id_rejected(step: dict) -> None:
    """Switch entity ids must look like switch.<object_id>."""
    assert "switch.<object_id>" in _step_error(step)


@pytest.mark.parametrize(
    "step",
    [
        {"drink": "none", "switch_counts": {MILK_SWITCH: 1}},
        {"drink": "", "switch_counts": {MILK_SWITCH: 2, "switch.other": 0}},
        {"switch": MILK_SWITCH},
        {"switches": MILK_SWITCH},
        {"switches": [MILK_SWITCH, "switch.other"]},
        {"drink": "Espresso", "switch": ""},
        {"drink": "Espresso"},
    ],
)
def test_step_valid_forms(step: dict) -> None:
    """Drink-less switch steps and the legacy switch formats stay valid."""
    recipe = RECIPE_SCHEMA({"name": "R", "steps": [step]})
    validated = recipe["steps"][0]
    assert validated["double"] is False
    assert validated["timeout"] == 300
    assert "drink" not in validated or validated["drink"] == "Espresso"


def test_step_schema_is_voluptuous_validator() -> None:
    """STEP_SCHEMA (used by the add_recipe service) raises vol.Invalid."""
    with pytest.raises(vol.Invalid):
        STEP_SCHEMA({"drnk": "Espresso"})
    with pytest.raises(vol.Invalid):
        STEP_SCHEMA("Espresso")
    assert STEP_SCHEMA({"drink": "Espresso"})["drink"] == "Espresso"


async def test_invalid_step_recipe_kept_in_file(
    hass: HomeAssistant, recipes_path: Path
) -> None:
    """A recipe with a bad step is skipped, reported and kept unchanged in the file."""
    recipes_path.write_text(
        "recipes:\n"
        "  good:\n    name: Good\n    steps:\n      - drink: Espresso\n"
        "  typo:\n    name: Typo\n    steps:\n      - drnk: Espresso\n"
        "  idle:\n    name: Idle\n    steps:\n      - switch_counts:\n"
        f"          {MILK_SWITCH}: 0\n"
        "  wrong_entity:\n    name: Wrong\n    steps:\n      - switch: milk\n",
        encoding="utf-8",
    )
    storage = await _storage(hass, recipes_path)
    assert set(storage.recipes) == {"good"}
    assert set(storage.invalid_recipes) == {"typo", "idle", "wrong_entity"}
    assert "'drnk'" in storage.invalid_recipes["typo"]
    assert "no action" in storage.invalid_recipes["idle"]
    assert "switch.<object_id>" in storage.invalid_recipes["wrong_entity"]

    assert await storage.save_recipe("new", {"name": "New", "steps": [{"drink": "Espresso"}]})
    data = _read(recipes_path)["recipes"]
    assert data["typo"] == {"name": "Typo", "steps": [{"drnk": "Espresso"}]}
    assert data["idle"]["steps"][0]["switch_counts"] == {MILK_SWITCH: 0}
    assert data["wrong_entity"]["steps"][0]["switch"] == "milk"


async def test_status_callback_after_every_load_and_change(
    hass: HomeAssistant, sample_recipes: Path
) -> None:
    """on_status_changed also fires for a failed load; on_recipes_changed does not."""
    storage = await _storage(hass, sample_recipes)
    status_calls: list[str | None] = []
    recipe_calls: list[bool] = []
    storage.on_status_changed = lambda: status_calls.append(storage.load_error)
    storage.on_recipes_changed = lambda: recipe_calls.append(True)

    sample_recipes.write_text("recipes: [oops\n", encoding="utf-8")
    await storage.load()
    assert len(status_calls) == 1
    assert status_calls[0] is not None
    assert storage.load_error == (
        f"Cannot read {storage.filepath}: {storage.load_error_detail}"
    )
    assert recipe_calls == []

    sample_recipes.write_text(
        "recipes:\n  solo:\n    name: Solo\n    steps:\n      - drink: Espresso\n",
        encoding="utf-8",
    )
    assert await storage.async_refresh_if_changed()
    assert status_calls[-1] is None
    assert storage.load_error_detail is None
    assert len(recipe_calls) == 1

    assert await storage.save_recipe("two", {"name": "Two", "steps": [{"drink": "Espresso"}]})
    assert await storage.delete_recipe("two")
    assert len(status_calls) == 4
    assert len(recipe_calls) == 3

    # A failing callback is logged, not raised.
    storage.on_status_changed = lambda: 1 / 0
    await storage.load()


# ----------------------------------------------------------------------
# A file caught empty in the middle of an in-place save
# ----------------------------------------------------------------------


@pytest.mark.parametrize("extra", ["", HAND_ADDED])
async def test_truncated_file_restored_during_recheck(
    hass: HomeAssistant,
    sample_recipes: Path,
    monkeypatch: pytest.MonkeyPatch,
    extra: str,
) -> None:
    """A file seen empty mid-save is read again; nothing is lost on the next save."""
    storage = await _storage(hass, sample_recipes)
    waits: list[int] = []

    async def _finish_editor_save() -> None:
        waits.append(1)
        # The editor finishes writing (unchanged, or with a hand edit).
        sample_recipes.write_text(SAMPLE_RECIPES_YAML + extra, encoding="utf-8")

    monkeypatch.setattr(storage_module, "_wait_before_recheck", _finish_editor_save)
    sample_recipes.write_text("", encoding="utf-8")  # editor truncated the file

    assert await storage.save_recipe("x", {"name": "X", "steps": [{"drink": "Espresso"}]})
    expected = {"morning", "americano", "x"} | ({"hand"} if extra else set())
    assert waits == [1]
    assert set(_read(sample_recipes)["recipes"]) == expected
    assert set(storage.recipes) == expected


async def test_file_emptied_on_purpose_is_accepted_after_recheck(
    hass: HomeAssistant, sample_recipes: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file that stays empty is a real edit: the save writes only the new recipe."""
    storage = await _storage(hass, sample_recipes)
    monkeypatch.setattr(storage_module, "_EMPTY_FILE_RECHECK_DELAY", 0)
    sample_recipes.write_text("", encoding="utf-8")

    assert await storage.save_recipe("x", {"name": "X", "steps": [{"drink": "Espresso"}]})
    assert set(_read(sample_recipes)["recipes"]) == {"x"}
    assert set(storage.recipes) == {"x"}


async def test_explicit_load_of_empty_file_not_delayed(
    hass: HomeAssistant, sample_recipes: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """load() (setup, reload_recipes) adopts an empty file at once."""
    storage = await _storage(hass, sample_recipes)

    async def _no_wait() -> None:
        raise AssertionError("load() must not wait")

    monkeypatch.setattr(storage_module, "_wait_before_recheck", _no_wait)
    sample_recipes.write_text("", encoding="utf-8")
    await storage.load()
    assert storage.recipes == {}
    assert storage.load_error is None

    # Nothing in memory: an empty file is adopted without waiting too.
    sample_recipes.write_text("recipes: {}\n", encoding="utf-8")
    assert await storage.async_refresh_if_changed()


# ----------------------------------------------------------------------
# Content-based change detection
# ----------------------------------------------------------------------


async def test_same_size_same_mtime_edit_detected(
    hass: HomeAssistant, sample_recipes: Path
) -> None:
    """An edit that keeps the size and the mtime is still seen as a change."""
    storage = await _storage(hass, sample_recipes)
    stat = os.stat(sample_recipes)
    content = sample_recipes.read_bytes()
    edited = content.replace(b"Espresso then milk", b"Espresso then MILK")
    assert len(edited) == len(content) and edited != content
    sample_recipes.write_bytes(edited)
    os.utime(sample_recipes, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert os.stat(sample_recipes).st_mtime_ns == stat.st_mtime_ns

    assert await storage.async_refresh_if_changed()
    assert storage.get_recipe("morning")["description"] == "Espresso then MILK"

    # The next save keeps the edit instead of overwriting it.
    assert await storage.save_recipe("x", {"name": "X", "steps": [{"drink": "Espresso"}]})
    assert _read(sample_recipes)["recipes"]["morning"]["description"] == "Espresso then MILK"


async def test_own_write_is_not_a_hand_edit(
    hass: HomeAssistant, sample_recipes: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The integration's own writes never trigger a "changed on disk" reload."""
    storage = await _storage(hass, sample_recipes)
    parsed: list[int] = []
    original = storage_module._parse_recipes

    def _counting_parse(content: bytes) -> dict:
        parsed.append(1)
        return original(content)

    monkeypatch.setattr(storage_module, "_parse_recipes", _counting_parse)
    reloads: list[int] = []
    storage.on_recipes_changed = lambda: reloads.append(1)

    assert await storage.save_recipe("x", {"name": "X", "steps": [{"drink": "Espresso"}]})
    assert await storage.save_recipe("y", {"name": "Y", "steps": [{"drink": "Espresso"}]})
    assert await storage.delete_recipe("x")
    assert not await storage.async_refresh_if_changed()
    assert parsed == []  # the file was never re-parsed
    assert reloads == [1, 1, 1]  # one notification per write, none for a reload
    assert set(_read(sample_recipes)["recipes"]) == {"morning", "americano", "y"}
