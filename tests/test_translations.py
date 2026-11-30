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
    """services.yaml defines every registered service; both languages name them all."""
    import yaml

    services = yaml.safe_load((COMPONENT / "services.yaml").read_text(encoding="utf-8"))
    const = (COMPONENT / "const.py").read_text(encoding="utf-8")
    registered = set(re.findall(r'^SERVICE_\w+ = "(\w+)"', const, re.MULTILINE))
    assert registered == set(services)

    for language in ("en.json", "uk.json"):
        translated = _load(language)["services"]
        assert set(translated) == set(services), language
        for service, schema in services.items():
            texts = translated[service]
            assert texts["name"] and texts["description"], (language, service)
            fields = (schema or {}).get("fields", {})
            assert set(texts.get("fields", {})) == set(fields), (language, service)
            for field in fields:
                field_texts = texts["fields"][field]
                assert field_texts["name"] and field_texts["description"], (
                    language, service, field,
                )
            # The texts live in the translations only (one source of truth).
            assert "name" not in (schema or {}) and "description" not in (schema or {})
            for field_schema in fields.values():
                assert "name" not in field_schema and "description" not in field_schema


def _code() -> str:
    return "\n".join(
        path.read_text(encoding="utf-8") for path in sorted(COMPONENT.glob("*.py"))
    )


def test_translation_keys_used_in_code_exist() -> None:
    """Every message, exception and issue key used in the code is in en.json."""
    source = _code()
    en = _load("en.json")
    used = set(re.findall(r'translation_key="(\w+)"', source))
    used |= set(re.findall(r'message\(\s*\w+(?:\.\w+)?,\s*"(\w+)"', source))
    used |= set(re.findall(r'_text\(\s*"(\w+)"', source))
    used |= set(re.findall(r'_fail\(\s*"(\w+)"', source))
    used |= set(re.findall(r'_Reason\("(\w+)"', source))
    issue_keys = set(re.findall(r'^ISSUE_\w+ = "(\w+)"', source, re.MULTILINE))
    # Selector translation keys live in their own section.
    selector_keys = set(en["selector"])
    assert len(used) > 30
    assert issue_keys == set(en["issues"])
    assert used - selector_keys <= set(en["exceptions"]), (
        used - selector_keys - set(en["exceptions"])
    )


def test_no_single_quoted_placeholders() -> None:
    """hassfest rejects placeholders wrapped in single quotes."""
    for language in ("en.json", "uk.json"):
        for key, text in _flat(_load(language)).items():
            assert not re.search(r"'\{\w+\}'", text), (language, key)


def _flat(data: dict, prefix: str = "") -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in data.items():
        if isinstance(value, dict):
            result.update(_flat(value, f"{prefix}{key}."))
        else:
            result[prefix + key] = value
    return result
