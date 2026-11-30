"""Tests for recipe storage."""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from homeassistant.core import HomeAssistant

from custom_components.coffee_recipe_manager.storage import (
    RecipeFileError,
    RecipeStorage,
    _read_recipes_file,
    recipe_key_from_name,
)

from .conftest import MILK_SWITCH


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
