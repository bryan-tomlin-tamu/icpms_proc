"""Core analytical calculations, unit-safe conversions, and SHA-256 manifest helpers."""

from __future__ import annotations

import hashlib
import math
import statistics
from pathlib import Path
from typing import Iterable, Sequence

from .models import FileHashRecord

# Normalize mathematical italic mu (U+1D707), Greek small letter mu (U+03BC),
# and common spacing/alias variations to standard micro sign U+00B5.
_UNIT_REPLACEMENTS = {
    "\U0001d707": "µ",  # 𝜇 -> µ
    "\u03bc": "µ",      # μ -> µ
    "ug": "µg",
    "uL": "µL",
    "ul": "µL",
}

_CANONICAL_UNIT_ALIASES = {
    "pg/g": "pg/g",
    "ppt": "pg/g",
    "ng/g": "ng/g",
    "ppb": "ng/g",
    "µg/g": "µg/g",
    "ppm": "µg/g",
    "mg/kg": "µg/g",
    "mg/g": "mg/g",
    "g/g": "g/g",
    "wt%": "wt%",
    "wt %": "wt%",
    "wt pct": "wt%",
    "%": "wt%",
    "pg/ml": "pg/mL",
    "ng/ml": "ng/mL",
    "µg/ml": "µg/mL",
    "mg/ml": "mg/mL",
    "g/ml": "g/mL",
    "ng/l": "ng/L",
    "µg/l": "µg/L",
    "mg/l": "mg/L",
    "per mil": "mg/mL",
    "‰": "mg/mL",
}

# Conversion factors to base units within each compatible dimension family.
_MASS_FRACTION_TO_NG_G = {
    "pg/g": 1e-3,
    "ng/g": 1.0,
    "µg/g": 1e3,
    "mg/g": 1e6,
    "wt%": 1e7,  # 1 wt% = 1 g / 100 g = 0.01 g/g = 1e7 ng/g
    "g/g": 1e9,
}

_CONC_VOL_TO_NG_ML = {
    "ng/L": 1e-3,
    "µg/L": 1.0,
    "pg/mL": 1e-3,
    "ng/mL": 1.0,
    "µg/mL": 1e3,
    "mg/L": 1e3,
    "mg/mL": 1e6,  # 1 mg/mL = 1 part per mil (w/v, aqueous density ~1 g/mL)
    "g/mL": 1e9,
}


def normalize_unit(unit: str | None) -> str:
    """Normalize Unicode mu characters, whitespace, and unit aliases."""
    if unit is None:
        return ""
    text = unit.strip()
    for src, dst in _UNIT_REPLACEMENTS.items():
        text = text.replace(src, dst)
    # Collapse internal whitespace
    text = " ".join(text.split())
    lower = text.lower()
    if lower in _CANONICAL_UNIT_ALIASES:
        return _CANONICAL_UNIT_ALIASES[lower]
    return text


def _unit_family(unit: str) -> tuple[str, dict[str, float]]:
    norm = normalize_unit(unit)
    if norm in _MASS_FRACTION_TO_NG_G:
        return "mass_fraction", _MASS_FRACTION_TO_NG_G
    if norm in _CONC_VOL_TO_NG_ML:
        return "mass_volume", _CONC_VOL_TO_NG_ML
    raise ValueError(f"Unsupported or unrecognized unit: {unit!r} (normalized: {norm!r})")


def convert_unit(value: float, from_unit: str, to_unit: str) -> float:
    """Convert a scalar concentration or mass fraction between compatible units.

    Raises ValueError if units belong to incompatible dimensions or are unknown.
    """
    src_norm = normalize_unit(from_unit)
    dst_norm = normalize_unit(to_unit)
    if src_norm == dst_norm:
        return float(value)

    src_family, src_table = _unit_family(src_norm)
    dst_family, dst_table = _unit_family(dst_norm)
    if src_family != dst_family:
        raise ValueError(
            f"Incompatible unit conversion: {src_norm!r} ({src_family}) -> {dst_norm!r} ({dst_family})"
        )
    base_val = float(value) * src_table[src_norm]
    return base_val / dst_table[dst_norm]


def propagate_linear_uncertainty(
    value: float,
    rsd_fraction: float,
    value_unit: str,
    target_unit: str,
) -> tuple[float, float]:
    """Convert a value and its 1-sigma uncertainty (from fractional RSD) together.

    Always converts value and uncertainty using the exact same dimensional factor
    to prevent mismatched scaling bugs (e.g. dividing Al uncertainty by 1e7 instead
    of 1e6 in 27-028 Summary (per mil)).

    Returns:
        (converted_value, converted_1s_uncertainty)
    """
    converted_val = convert_unit(value, value_unit, target_unit)
    converted_unc = abs(converted_val) * float(rsd_fraction)
    return converted_val, converted_unc


def calculate_pql(
    warmup_blank_intensities: Sequence[float],
    c_low_std: float,
    i_raw_low_std: float,
    *,
    ddof: int = 1,
) -> float:
    """Calculate Practical Quantitation Limit (PQL).

    Formula (matching TAMU EAL Excel workbooks):
        PQL = 10 * SD(warmup_blanks) * C_low_std / I_raw_low_std

    Uses sample standard deviation (ddof=1, matching Excel STDEV).
    """
    if len(warmup_blank_intensities) < 2:
        raise ValueError("At least 2 warmup blank intensities are required to compute SD.")
    if i_raw_low_std <= 0:
        raise ValueError(f"Low standard raw intensity must be > 0, got {i_raw_low_std}.")
    if c_low_std < 0:
        raise ValueError(f"Low standard concentration must be >= 0, got {c_low_std}.")

    sd = statistics.stdev(warmup_blank_intensities) if ddof == 1 else statistics.pstdev(warmup_blank_intensities)
    return 10.0 * sd * float(c_low_std) / float(i_raw_low_std)


def calculate_rl(pql: float, dilution_factor: float) -> float:
    """Calculate sample-specific Reporting Limit (RL = PQL * dilution_factor)."""
    if pql < 0:
        raise ValueError(f"PQL must be >= 0, got {pql}.")
    if dilution_factor <= 0:
        raise ValueError(f"Dilution factor must be > 0, got {dilution_factor}.")
    return float(pql) * float(dilution_factor)


def below_rl_format(value: float, rl: float, *, decimals: int = 2) -> str:
    """Format a below-RL reading matching workbook '< ROUNDUP(RL, decimals)' convention."""
    if value >= rl:
        return f"{value:.{decimals}f}"
    scale = 10 ** decimals
    rounded_up = math.ceil(rl * scale - 1e-12) / scale
    return f"< {rounded_up:.{decimals}f}"


def sha256_file(path: str | Path) -> str:
    """Compute hex SHA-256 digest of a file."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_sha256_manifest(paths: Iterable[str | Path]) -> list[FileHashRecord]:
    """Build deterministic SHA-256 provenance records for a collection of files."""
    records: list[FileHashRecord] = []
    for p in paths:
        path = Path(p)
        records.append(
            FileHashRecord(
                path=str(path),
                filename=path.name,
                sha256=sha256_file(path),
                size_bytes=path.stat().st_size,
            )
        )
    return records
