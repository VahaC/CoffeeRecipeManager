"""Consistency checks for translations and strings used by the code."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

COMPONENT = Path(__file__).parent.parent / "custom_components" / "coffee_recipe_manager"
TRANSLATIONS = COMPONENT / "translations"


def _load(name: str) -> dict:
    return json.loads((TRANSLATIONS / name).read_text(encoding="utf-8"))


def _keys(data: dict, prefix: str = "") -> set[str]:
    keys: set[str] = set()
    for key, value in data.items():
        keys.add(prefix + key)
        if isinstance(value, dict):
            keys |= _keys(value, f"{prefix}{key}.")
    return keys


def _placeholders(data: dict, prefix: str = "") -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for key, value in data.items():
        if isinstance(value, dict):
            result.update(_placeholders(value, f"{prefix}{key}."))
        else:
            result[prefix + key] = set(re.findall(r"\{(\w+)\}", value))
    return result


def test_translation_files_have_same_keys() -> None:
    """en.json and uk.json define exactly the same keys and placeholders."""
    en, uk = _load("en.json"), _load("uk.json")
    assert _keys(en) == _keys(uk)
    assert _placeholders(en) == _placeholders(uk)


@pytest.mark.parametrize("kind", ["errors", "abort"])
def test_flow_reasons_are_translated(kind: str) -> None:
    """Every error / abort key used in config_flow.py exists in en.json."""
    source = (COMPONENT / "config_flow.py").read_text(encoding="utf-8")
    en = _load("en.json")
    if kind == "errors":
        used = set(re.findall(r"errors\[[^\]]+\]\s*=\s*\"(\w+)\"", source))
        available = set(en["config"]["error"]) | set(en["options"]["error"])
    else:
        used = set(re.findall(r"async_abort\(reason=\"(\w+)\"\)", source))
        available = set(en["config"]["abort"]) | set(en["options"]["abort"])
    assert used, f"no {kind} found in config_flow.py"
    assert used <= available, used - available


def test_options_flow_steps_are_translated() -> None:
    """Every options / config flow step has a title in en.json."""
    source = (COMPONENT / "config_flow.py").read_text(encoding="utf-8")
    en = _load("en.json")
    steps = set(re.findall(r"async_step_(\w+)\(", source))
    translated = set(en["config"]["step"]) | set(en["options"]["step"])
    assert steps <= translated, steps - translated


def test_services_have_no_translation_gaps() -> None:
    """services.yaml defines every service registered in __init__.py."""
    import yaml

    services = yaml.safe_load((COMPONENT / "services.yaml").read_text(encoding="utf-8"))
    const = (COMPONENT / "const.py").read_text(encoding="utf-8")
    registered = set(re.findall(r'^SERVICE_\w+ = "(\w+)"', const, re.MULTILINE))
    assert registered == set(services)
