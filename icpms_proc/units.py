"""Adaptive SI unit selection per analyte column with global and per-analyte manual overrides."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Mapping, Sequence

from .calc import convert_unit, normalize_unit

LIQUID_LADDER: tuple[str, ...] = ("pg/mL", "ng/mL", "µg/mL", "mg/mL")
SOLID_LADDER: tuple[str, ...] = ("pg/g", "ng/g", "µg/g", "mg/g")
MANUAL_EXTRA_SOLID_UNITS: tuple[str, ...] = ("wt%",)


def ladder_for_unit(base_unit: str) -> tuple[str, ...]:
    """Return the 1000x SI ladder matching a base unit's dimensional family."""
    norm = normalize_unit(base_unit)
    if norm in LIQUID_LADDER or norm in ("ng/L", "µg/L", "mg/L", "g/mL"):
        return LIQUID_LADDER
    if norm in SOLID_LADDER or norm in ("wt%", "g/g"):
        return SOLID_LADDER
    raise ValueError(f"Unsupported base unit for SI ladder selection: {base_unit!r}")


def _best_unit_for_value(value: float, base_unit: str, ladder: tuple[str, ...]) -> str:
    """Choose the smallest ladder unit where abs(value) <= 1000 (and >= 1 when possible)."""
    mag = abs(float(value))
    if mag == 0:
        return "ng/mL" if ladder is LIQUID_LADDER else "ng/g"

    # Prefer the smallest unit where 1 <= converted <= 1000
    for u in ladder:
        c = convert_unit(mag, base_unit, u)
        if 1.0 <= c <= 1000.0:
            return u
    # If larger than 1000 even in highest unit, choose highest
    if convert_unit(mag, base_unit, ladder[-1]) > 1000.0:
        return ladder[-1]
    # If smaller than 1 even in lowest unit, choose lowest
    return ladder[0]


@dataclass(frozen=True)
class UnitSelectionResult:
    """Chosen reporting unit for a single analyte column and its justification."""

    unit: str
    source: str  # "adaptive" | "global_override" | "analyte_override" | "fallback_rl" | "fallback_base"
    vote_counts: dict[str, int] = field(default_factory=dict)
    reason: str = ""


def select_adaptive_unit(
    values_base: Sequence[float | None],
    base_unit: str,
    *,
    rl_base: float | None = None,
    global_override: str | None = None,
    analyte_override: str | None = None,
) -> UnitSelectionResult:
    """Select ONE reporting unit for an entire analyte column (no mixed units).

    Precedence:
      1. ``analyte_override`` (if provided and not ``"auto"``)
      2. ``global_override`` (if provided and not ``"auto"``)
      3. Adaptive majority-vote across quantified samples (``>= rl_base`` when RL provided),
         breaking exact ties toward the **higher** SI unit (keeps more values <= 1000).
      4. All-below-RL fallback: cleanest unit where ``rl_base`` is in ``[1, 1000]``,
         else base unit (``ng/mL`` or ``ng/g``).
    """
    norm_base = normalize_unit(base_unit)
    ladder = ladder_for_unit(norm_base)

    # 1. Per-analyte manual override
    if analyte_override and analyte_override.strip().lower() != "auto":
        chosen = normalize_unit(analyte_override)
        # Validate dimension compatibility
        convert_unit(1.0, norm_base, chosen)
        return UnitSelectionResult(
            unit=chosen,
            source="analyte_override",
            reason=f"Manual per-analyte override to {chosen}.",
        )

    # 2. Global manual override
    if global_override and global_override.strip().lower() != "auto":
        chosen = normalize_unit(global_override)
        convert_unit(1.0, norm_base, chosen)
        return UnitSelectionResult(
            unit=chosen,
            source="global_override",
            reason=f"Manual global override to {chosen}.",
        )

    # 3. Quantified samples voting
    quantified: list[float] = []
    for v in values_base:
        if v is None:
            continue
        if rl_base is not None:
            if v >= rl_base:
                quantified.append(float(v))
        elif v > 0:
            quantified.append(float(v))

    if quantified:
        votes = Counter(_best_unit_for_value(v, norm_base, ladder) for v in quantified)
        # Tie-break toward higher ladder index (larger unit keeps values <= 1000)
        winner = max(
            votes.keys(),
            key=lambda u: (votes[u], ladder.index(u)),
        )
        return UnitSelectionResult(
            unit=winner,
            source="adaptive",
            vote_counts=dict(votes),
            reason=f"Majority vote over {len(quantified)} quantified sample(s): {dict(votes)}.",
        )

    # 4. All below RL fallback
    if rl_base is not None and rl_base > 0:
        rl_unit = _best_unit_for_value(rl_base, norm_base, ladder)
        return UnitSelectionResult(
            unit=rl_unit,
            source="fallback_rl",
            reason=f"All samples below RL; selected {rl_unit} for cleanest RL ({rl_base:.4g} {norm_base}).",
        )

    default_base = "ng/mL" if ladder is LIQUID_LADDER else "ng/g"
    return UnitSelectionResult(
        unit=default_base,
        source="fallback_base",
        reason=f"No quantified samples or RL available; fell back to {default_base}.",
    )
