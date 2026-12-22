"""Automated STD vs. KED gas-mode scoring, selection, and audited manual overrides."""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .calc import calculate_pql
from .models import AnalyteInfo, DataManagerRun, GasMode


@dataclass(frozen=True)
class OverrideRecord:
    """Audited manual override replacing an automated gas-mode selection."""

    analyst: str
    timestamp: str
    element_isotope: str
    old_mode: str
    new_mode: str
    reason: str

    @classmethod
    def create(
        cls,
        analyst: str,
        element_isotope: str,
        old_mode: str,
        new_mode: str,
        reason: str,
        timestamp: str | None = None,
    ) -> "OverrideRecord":
        if not analyst.strip():
            raise ValueError("Override analyst name is required.")
        if not reason.strip():
            raise ValueError("Override reason is required for audit traceability.")
        ts = timestamp or datetime.now(timezone.utc).isoformat()
        return cls(
            analyst=analyst.strip(),
            timestamp=ts,
            element_isotope=element_isotope,
            old_mode=old_mode,
            new_mode=new_mode,
            reason=reason.strip(),
        )


@dataclass
class ModeCandidateScore:
    """Transparent per-metric score breakdown for one gas-mode candidate."""

    analyte_name: str
    gas_mode: GasMode
    r_squared: float | None = None
    warmup_mean_cps: float | None = None
    pql_ng_ml: float | None = None
    saturation_count: int = 0
    is_rsd_pct: float | None = None
    component_scores: dict[str, float] = field(default_factory=dict)
    total_score: float = 0.0


@dataclass
class ModeSelectionResult:
    """Winner, breakdown, rationale, and optional audited override for duplicate modes."""

    element_isotope: str
    candidates: list[ModeCandidateScore]
    auto_selected: str
    selected: str
    reason: str
    override: OverrideRecord | None = None

    def apply_override(
        self,
        new_mode: str,
        analyst: str,
        reason: str,
        timestamp: str | None = None,
    ) -> "ModeSelectionResult":
        valid = {c.analyte_name for c in self.candidates}
        if new_mode not in valid:
            raise ValueError(f"Requested override mode {new_mode!r} not in candidates {sorted(valid)}.")
        rec = OverrideRecord.create(
            analyst=analyst,
            element_isotope=self.element_isotope,
            old_mode=self.selected,
            new_mode=new_mode,
            reason=reason,
            timestamp=timestamp,
        )
        return ModeSelectionResult(
            element_isotope=self.element_isotope,
            candidates=self.candidates,
            auto_selected=self.auto_selected,
            selected=new_mode,
            reason=f"Manual override by {rec.analyst}: {rec.reason} (auto winner was {self.auto_selected}).",
            override=rec,
        )


def _match_calibration_curve(run: DataManagerRun, info: AnalyteInfo):
    if info.name in run.calibration_curves:
        return run.calibration_curves[info.name]
    stripped = info.name.replace(" Helium KED", "").strip()
    if stripped in run.calibration_curves:
        return run.calibration_curves[stripped]
    return None


def _is_name_for_mode(run: DataManagerRun, gas_mode: GasMode) -> str | None:
    if not run.internal_standard_names:
        return None
    if gas_mode == GasMode.HELIUM_KED:
        for name in run.internal_standard_names:
            if "IS3" in name or "KED" in name.upper():
                return name
    return run.internal_standard_names[0]


def _score_candidate(
    run: DataManagerRun,
    info: AnalyteInfo,
) -> ModeCandidateScore:
    curve = _match_calibration_curve(run, info)
    r2 = (curve.corr_coeff ** 2) if (curve and curve.corr_coeff is not None) else None

    warm_vals = [
        s.readings[info.name].raw_intensity.value
        for s in run.samples
        if s.sample_id.strip().lower().startswith("warmup")
        and info.name in s.readings
        and s.readings[info.name].raw_intensity.value is not None
    ]
    warmup_mean = statistics.mean(warm_vals) if warm_vals else None

    # Find lowest calibration standard (e.g. 71A-1, 71B-0.1) for PQL estimation
    pql_val: float | None = None
    low_conc = math.inf
    low_raw: float | None = None
    for s in run.samples:
        sid = s.sample_id.strip()
        if len(sid) >= 4 and sid[:3].upper().startswith("71") and sid[2].isalpha() and sid[3] == "-":
            try:
                c = float(sid.split("-", 1)[1])
            except ValueError:
                continue
            r_raw = s.readings[info.name].raw_intensity.value if info.name in s.readings else None
            if c > 0 and r_raw is not None and r_raw > 0 and c < low_conc:
                low_conc = c
                low_raw = r_raw
    if len(warm_vals) >= 2 and low_raw is not None and math.isfinite(low_conc):
        pql_val = calculate_pql(warm_vals, low_conc, low_raw)

    sat_count = sum(
        1
        for s in run.samples
        if info.name in s.readings and s.readings[info.name].is_saturated
    )

    is_name = _is_name_for_mode(run, info.gas_mode)
    is_rsd_pct: float | None = None
    if is_name:
        ratios = [
            s.internal_standards[is_name].ratio
            for s in run.samples
            if is_name in s.internal_standards and s.internal_standards[is_name].ratio is not None
        ]
        if len(ratios) >= 2 and statistics.mean(ratios) > 0:
            is_rsd_pct = (statistics.stdev(ratios) / statistics.mean(ratios)) * 100.0

    return ModeCandidateScore(
        analyte_name=info.name,
        gas_mode=info.gas_mode,
        r_squared=r2,
        warmup_mean_cps=warmup_mean,
        pql_ng_ml=pql_val,
        saturation_count=sat_count,
        is_rsd_pct=is_rsd_pct,
    )


def select_best_mode(
    run: DataManagerRun,
    candidates: list[AnalyteInfo],
    element_isotope: str,
) -> ModeSelectionResult:
    """Score duplicate gas-mode candidates and select the optimal mode."""
    scored = [_score_candidate(run, info) for info in candidates]

    # Relative normalized scoring (total 100 points):
    #   linearity (R^2):         25 pts
    #   background CPS (lower):  30 pts
    #   PQL (lower):             15 pts
    #   saturation count (0):    20 pts
    #   IS stability (lower RSD):10 pts
    max_bg = max((c.warmup_mean_cps for c in scored if c.warmup_mean_cps is not None), default=0.0)
    min_bg = min((c.warmup_mean_cps for c in scored if c.warmup_mean_cps is not None), default=0.0)
    max_pql = max((c.pql_ng_ml for c in scored if c.pql_ng_ml is not None), default=0.0)
    min_pql = min((c.pql_ng_ml for c in scored if c.pql_ng_ml is not None), default=0.0)
    max_is_rsd = max((c.is_rsd_pct for c in scored if c.is_rsd_pct is not None), default=0.0)
    min_is_rsd = min((c.is_rsd_pct for c in scored if c.is_rsd_pct is not None), default=0.0)

    for c in scored:
        # 1. Linearity (0..25)
        if c.r_squared is None:
            lin_pts = 0.0
        else:
            # Map [0.990, 1.000] -> [0, 25]
            lin_pts = max(0.0, min(25.0, (c.r_squared - 0.990) / 0.010 * 25.0))

        # 2. Background CPS (0..30, lower is better)
        if c.warmup_mean_cps is None:
            bg_pts = 15.0
        elif max_bg == min_bg:
            bg_pts = 30.0
        else:
            # Log-scaled comparison handles multi-order-of-magnitude background drops cleanly
            lo = math.log10(max(min_bg, 1e-6))
            hi = math.log10(max(max_bg, 1e-6))
            cur = math.log10(max(c.warmup_mean_cps, 1e-6))
            bg_pts = 30.0 * (hi - cur) / (hi - lo) if hi > lo else 30.0

        # 3. PQL (0..15, lower is better)
        if c.pql_ng_ml is None:
            pql_pts = 7.5
        elif max_pql == min_pql:
            pql_pts = 15.0
        else:
            pql_pts = 15.0 * (max_pql - c.pql_ng_ml) / (max_pql - min_pql)

        # 4. Saturation count (0..20, penalty 5 pts per saturated cell capped at 20)
        sat_pts = max(0.0, 20.0 - 5.0 * c.saturation_count)

        # 5. Internal standard stability (0..10, lower RSD% is better)
        if c.is_rsd_pct is None:
            is_pts = 5.0
        elif max_is_rsd == min_is_rsd:
            is_pts = 10.0
        else:
            is_pts = 10.0 * (max_is_rsd - c.is_rsd_pct) / (max_is_rsd - min_is_rsd)

        c.component_scores = {
            "linearity": round(lin_pts, 2),
            "background_cps": round(bg_pts, 2),
            "pql": round(pql_pts, 2),
            "saturation": round(sat_pts, 2),
            "is_stability": round(is_pts, 2),
        }
        c.total_score = round(sum(c.component_scores.values()), 2)

    ranked = sorted(scored, key=lambda c: c.total_score, reverse=True)
    winner = ranked[0]
    runner_up = ranked[1] if len(ranked) > 1 else None
    reason_parts = [f"Selected {winner.analyte_name} (score {winner.total_score:.2f}/100)"]
    if runner_up is not None:
        reason_parts.append(
            f"over {runner_up.analyte_name} ({runner_up.total_score:.2f}/100): "
            f"bg={winner.warmup_mean_cps:.1f} vs {runner_up.warmup_mean_cps:.1f} cps, "
            f"sat={winner.saturation_count} vs {runner_up.saturation_count}"
            + (
                f", R^2={winner.r_squared:.6f} vs {runner_up.r_squared:.6f}"
                if winner.r_squared is not None and runner_up.r_squared is not None
                else ""
            )
        )
    return ModeSelectionResult(
        element_isotope=element_isotope,
        candidates=ranked,
        auto_selected=winner.analyte_name,
        selected=winner.analyte_name,
        reason="; ".join(reason_parts),
    )


def select_duplicate_modes(run: DataManagerRun) -> dict[str, ModeSelectionResult]:
    """Automatically detect and score all duplicate element/isotope modes in a run."""
    groups: dict[str, list[AnalyteInfo]] = {}
    for info in run.analytes:
        if info.is_internal_standard:
            continue
        if info.symbol and info.isotope:
            key = f"{info.symbol} {info.isotope}"
        else:
            key = info.name
        groups.setdefault(key, []).append(info)

    results: dict[str, ModeSelectionResult] = {}
    for key, infos in groups.items():
        if len(infos) > 1:
            results[key] = select_best_mode(run, infos, element_isotope=key)
    return results
