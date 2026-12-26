"""Helpers for retaining hard request constraints across Genie conversation turns."""

from __future__ import annotations

from typing import Any


def tighten_limit(existing: Any, requested: int | None) -> int | None:
    """Intersect two optional upper bounds; a later request cannot loosen one."""
    if requested is None:
        return existing
    try:
        current = int(existing) if existing is not None else requested
    except (TypeError, ValueError):
        current = requested
    return min(current, requested)


def merge_request_constraints(
    existing: dict[str, Any] | None,
    requested: dict[str, Any],
) -> dict[str, Any]:
    """Keep hard constraints sticky across multi-turn edits; never silently relax them."""
    previous = existing or {}
    allergens = sorted(
        set(previous.get("avoid_allergens", [])) | set(requested.get("avoid_allergens", []))
    )
    return {
        "budget": tighten_limit(previous.get("budget"), requested.get("budget")),
        "max_eta_minutes": tighten_limit(
            previous.get("max_eta_minutes"), requested.get("max_eta_minutes")
        ),
        "vegetarian_only": bool(previous.get("vegetarian_only") or requested.get("vegetarian_only")),
        "avoid_allergens": allergens,
        # The most recently explicit quantity carries through follow-up edits.
        "quantity": requested.get("quantity") if requested.get("quantity") is not None else previous.get("quantity"),
    }
