"""User-specified 35-rule significant figures formatter using exact Decimal arithmetic."""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_HALF_UP, ROUND_UP, Decimal, InvalidOperation


def _to_decimal(val: float | int | str | Decimal) -> Decimal:
    if isinstance(val, Decimal):
        return val
    if isinstance(val, float):
        if not math.isfinite(val):
            raise ValueError(f"Non-finite value: {val!r}")
        # repr(float) preserves exact shortest round-trip decimal representation in Python 3
        return Decimal(repr(val))
    return Decimal(str(val))


def _format_fixed(d: Decimal, lsb_exp: int) -> str:
    """Format a quantized Decimal without scientific notation, preserving trailing zeros."""
    if lsb_exp >= 0:
        return f"{d:.0f}"
    decimals = -lsb_exp
    return f"{d:.{decimals}f}"


@dataclass(frozen=True)
class FormattedPair:
    """35-rule rounded value/uncertainty strings alongside exact Decimal metadata."""

    value_str: str
    unc_str: str
    lsb_exp: int
    unc_sig_figs: int
    excel_number_format: str
    below_rl: bool = False


def excel_format_for_exp(lsb_exp: int) -> str:
    """Return an Excel number format string matching the rounded decimal precision."""
    if lsb_exp >= 0:
        return "0"
    return "0." + ("0" * (-lsb_exp))


def format_below_rl(
    rl: float | int | Decimal | None,
    *,
    decimals: int | None = None,
) -> FormattedPair:
    """Format a below-Reporting-Limit result cleanly as '< <RL>' with uncertainty '-'."""
    if rl is None or (isinstance(rl, float) and not math.isfinite(rl)):
        return FormattedPair(
            value_str="< RL",
            unc_str="-",
            lsb_exp=0,
            unc_sig_figs=0,
            excel_number_format="@",
            below_rl=True,
        )
    d_rl = _to_decimal(abs(rl))
    if d_rl == 0:
        return FormattedPair(
            value_str="< 0",
            unc_str="-",
            lsb_exp=0,
            unc_sig_figs=0,
            excel_number_format="@",
            below_rl=True,
        )
    if decimals is None:
        # Pick 2 significant figures for RL, rounded UP conservatively
        exp = d_rl.adjusted()
        lsb_exp = exp - 1
    else:
        lsb_exp = -decimals
    quant = Decimal(1).scaleb(lsb_exp)
    rounded_up = d_rl.quantize(quant, rounding=ROUND_CEILING)
    return FormattedPair(
        value_str=f"< {_format_fixed(rounded_up, lsb_exp)}",
        unc_str="-",
        lsb_exp=lsb_exp,
        unc_sig_figs=2 if decimals is None else max(1, decimals),
        excel_number_format="@",
        below_rl=True,
    )


def apply_35_rule(
    value: float | int | str | Decimal | None,
    uncertainty: float | int | str | Decimal | None,
    *,
    unc_rounding: str = ROUND_HALF_UP,
    value_rounding: str = ROUND_HALF_UP,
) -> FormattedPair:
    """Format (value, uncertainty) according to the 35-rule.

    Rules:
    - Inspect the leading 2 significant digits of ``uncertainty`` (using Decimal,
      with zero binary float artifacts).
    - If the leading 2 digits are ``>= 35``, round uncertainty to **1 significant digit**.
    - If the leading 2 digits are ``10–34``, keep **2 significant digits**.
    - Boundary carry check: if rounding a ``34.x`` value (e.g. ``0.349``) to 2 sig figs
      carries it to ``0.35`` (leading digits ``35 >= 35``), re-apply the threshold and
      round to **1 significant digit** (``0.4``).
    - Round ``value`` to the exact same decimal place as the least significant digit
      of the rounded uncertainty, preserving trailing zeros.
    - ``unc_rounding`` defaults to ``ROUND_HALF_UP``; pass ``ROUND_UP`` or
      ``ROUND_CEILING`` for conservative metrological rounding.
    """
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return FormattedPair("N/A", "-", 0, 0, "@")
    if uncertainty is None or (isinstance(uncertainty, float) and not math.isfinite(uncertainty)):
        d_val = _to_decimal(value)
        return FormattedPair(str(d_val), "-", 0, 0, "General")

    try:
        d_val = _to_decimal(value)
        d_unc = abs(_to_decimal(uncertainty))
    except InvalidOperation:
        return FormattedPair("N/A", "-", 0, 0, "@")

    if d_unc == 0:
        # Degenerate zero uncertainty: preserve value as-is with 0 unc
        return FormattedPair(str(d_val), "0", 0, 1, "General")

    exp = d_unc.adjusted()
    # Tentatively round to 2 significant digits using unc_rounding
    q2 = Decimal(1).scaleb(exp - 1)
    u2 = d_unc.quantize(q2, rounding=unc_rounding)
    u2_exp = u2.adjusted()
    leading2 = int(u2.scaleb(1 - u2_exp))

    if leading2 >= 35:
        # Use 1 significant digit
        sig_figs = 1
        lsb_exp = u2_exp
        q1 = Decimal(1).scaleb(lsb_exp)
        u_rounded = u2.quantize(q1, rounding=unc_rounding)
        # If 1-sig-fig rounding carried up a power of 10 (e.g. 9.6 -> 10), keep lsb_exp
        if u_rounded.adjusted() > u2_exp:
            # 10, 100, etc.: keep the same quantum (10 -> "10", 0.96 -> "1.0" if 2 sig figs,
            # here 1 sig fig for 0.96 is "1" or "1.0"; keeping lsb_exp = u2_exp gives "1.0"
            # wait: for 0.0996, u2 = 0.10 -> leading2 = 10 < 35 -> 2 sig figs branch below!
            lsb_exp = u2_exp
    else:
        # Keep 2 significant digits (handles 0.0996 -> 0.10 automatically with leading2=10)
        sig_figs = 2
        lsb_exp = u2_exp - 1
        q_final = Decimal(1).scaleb(lsb_exp)
        u_rounded = u2.quantize(q_final, rounding=unc_rounding)

    val_quant = Decimal(1).scaleb(lsb_exp)
    v_rounded = d_val.quantize(val_quant, rounding=value_rounding)
    # Normalize -0 to 0 for clean display
    if v_rounded == 0:
        v_rounded = Decimal(0).quantize(val_quant)

    return FormattedPair(
        value_str=_format_fixed(v_rounded, lsb_exp),
        unc_str=_format_fixed(u_rounded, lsb_exp),
        lsb_exp=lsb_exp,
        unc_sig_figs=sig_figs,
        excel_number_format=excel_format_for_exp(lsb_exp),
    )


__all__ = [
    "FormattedPair",
    "ROUND_CEILING",
    "ROUND_HALF_UP",
    "ROUND_UP",
    "apply_35_rule",
    "excel_format_for_exp",
    "format_below_rl",
]
