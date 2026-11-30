"""Human-readable rendering of recipes and recipe steps."""
from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .const import DEFAULT_STEP_TIMEOUT


def switch_display_name(entity_id: str, hass: HomeAssistant | None = None) -> str:
    """Return the friendly name of a switch, or a prettified object id."""
    if hass is not None:
        state = hass.states.get(entity_id)
        if state and state.name:
            return state.name
    return entity_id.split(".")[-1].replace("_", " ").title()


def _step_switches(step: dict[str, Any]) -> list[tuple[str, int | None]]:
    """Return (entity_id, count) pairs for a step; count is None for legacy formats."""
    switch_counts = step.get("switch_counts") or {}
    if switch_counts:
        result: list[tuple[str, int | None]] = []
        for entity_id, count in switch_counts.items():
            count = int(count) if count else 0
            if count > 0:
                result.append((entity_id, count))
        return result
    raw = step.get("switches")
    if raw:
        entities = [raw] if isinstance(raw, str) else list(raw)
        return [(entity_id, None) for entity_id in entities]
    if step.get("switch"):
        return [(step["switch"], None)]
    return []


def format_step(index: int, step: dict[str, Any], hass: HomeAssistant | None = None) -> str:
    """Return one human-readable line for a recipe step."""
    parts: list[str] = []

    drink = step.get("drink")
    if drink and str(drink).lower() != "none":
        double = " (double)" if step.get("double") else ""
        parts.append(f"☕ {drink}{double}")

    for entity_id, count in _step_switches(step):
        times = f" ×{count}" if count is not None else ""
        parts.append(f"⇄ {switch_display_name(entity_id, hass)}{times}")

    timeout = step.get("timeout", DEFAULT_STEP_TIMEOUT)
    content = ", ".join(parts) if parts else "(empty step)"
    return f"{index}. {content} — {timeout}s"


def format_recipe(
    recipe: dict[str, Any],
    key: str | None = None,
    hass: HomeAssistant | None = None,
    heading: str = "###",
) -> str:
    """Return a Markdown block describing a recipe and all of its steps."""
    title = f"{heading} {recipe.get('name', key or '?')}"
    if key:
        title += f" (`{key}`)"
    msg = f"{title}\n"
    description = recipe.get("description", "")
    if description:
        msg += f"*{description}*\n\n"
    steps = recipe.get("steps", [])
    msg += "\n".join(format_step(i, step, hass) for i, step in enumerate(steps, 1))
    return msg
