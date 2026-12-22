"""High-RSD replicate diagnostics connecting DataManager XLS to Comprehensive CSV.

v0.6.0 adds RL-gated tiering and absolute metrological noise-floor checks for
blanks, below-RL samples, and lowest calibrators while preserving every entry
for audit traceability.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from typing import Mapping, Sequence

from .models import ComprehensiveReport, ComprehensiveSampleBlock, DataManagerRun
from .qc import QCProfile, QCType, _compute_run_pqls, classify_sample

# Two-sided Grubbs critical values (alpha = 0.05) for n = 3..20
_GRUBBS_CRIT_95: dict[int, float] = {
    3: 1.1543,
    4: 1.4812,
    5: 1.7150,
    6: 1.8871,
    7: 2.0200,
    8: 2.1266,
    9: 2.2150,
    10: 2.2900,
    11: 2.3547,
    12: 2.4116,
    13: 2.4620,
    14: 2.5073,
    15: 2.5483,
    16: 2.5857,
    17: 2.6199,
    18: 2.6516,
    19: 2.6809,
    20: 2.7082,
}

# Two-sided Dixon Q-test critical values (alpha = 0.05) for n = 3..7
_DIXON_Q_CRIT_95: dict[int, float] = {
    3: 0.970,
    4: 0.829,
    5: 0.710,
    6: 0.625,
    7: 0.568,
}

_BLANK_QC_TYPES = frozenset({
    QCType.WARMUP,
    QCType.CAL_BLK,
    QCType.UNKNOWN_BLANK,
    QCType.CCB,
    QCType.ICB,
    QCType.MB,
})


@dataclass
class OutlierTestResult:
    """Result of Grubbs or Dixon outlier evaluation."""

    test_name: str
    is_outlier: bool
    statistic: float
    critical_value: float
    flagged_index: int | None = None
    flagged_value: float | None = None


@dataclass
class ReplicateDiagnostic:
    """Full diagnostic report for one high-RSD sample/analyte pair."""

    sample_id: str
    analyte: str
    dm_conc: float | None
    dm_conc_rsd_pct: float
    metric_used: str  # "concentration" or "net_intensity" or "meas_intensity"
    values: list[float]
    mean: float
    sd: float
    rsd_pct: float
    grubbs: OutlierTestResult | None = None
    dixon_q: OutlierTestResult | None = None
    low_precision_csv: bool = False
    excluded_index: int | None = None
    recalc_mean: float | None = None
    recalc_sd: float | None = None
    recalc_rsd_pct: float | None = None
    delta_pct: float | None = None
    warnings: list[str] = field(default_factory=list)
    # v0.6.0 RL-gated tiering fields
    tier: str = "QUANTIFIED_HIGH_RSD"
    severity: str = "FAIL"  # "INFO", "WARN", or "FAIL"
    qc_type: str = "SAMPLE"
    conc_vs_rl: float | None = None
    tier_reason: str = ""

    @property
    def is_actionable(self) -> bool:
        """True when a quantified sample (>= low_level_rl_factor * RL) exceeds RSD limit."""
        return self.severity == "FAIL"


@dataclass
class DiagnosticSummary:
    """Summary counts broken down by RL-gated diagnostic tier."""

    actionable_count: int
    warn_count: int
    info_low_level_count: int
    total_count: int
    diagnostics: list[ReplicateDiagnostic] = field(default_factory=list)


def summarize_diagnostics(diagnostics: Sequence[ReplicateDiagnostic]) -> DiagnosticSummary:
    """Aggregate ReplicateDiagnostic entries into tier/severity summary counts."""
    diag_list = list(diagnostics)
    actionable = sum(1 for d in diag_list if d.severity == "FAIL")
    warn = sum(1 for d in diag_list if d.severity == "WARN")
    info = sum(1 for d in diag_list if d.severity == "INFO")
    return DiagnosticSummary(
        actionable_count=actionable,
        warn_count=warn,
        info_low_level_count=info,
        total_count=len(diag_list),
        diagnostics=diag_list,
    )


def grubbs_test(values: Sequence[float]) -> OutlierTestResult | None:
    """Perform a two-sided Grubbs outlier test at alpha = 0.05."""
    n = len(values)
    if n < 3 or n not in _GRUBBS_CRIT_95:
        return None
    sd = statistics.stdev(values)
    if sd == 0:
        return OutlierTestResult(
            test_name="Grubbs (alpha=0.05, two-sided)",
            is_outlier=False,
            statistic=0.0,
            critical_value=_GRUBBS_CRIT_95[n],
        )
    mean = statistics.mean(values)
    diffs = [abs(v - mean) for v in values]
    max_idx = max(range(n), key=lambda i: diffs[i])
    g_stat = diffs[max_idx] / sd
    crit = _GRUBBS_CRIT_95[n]
    return OutlierTestResult(
        test_name="Grubbs (alpha=0.05, two-sided)",
        is_outlier=g_stat > crit,
        statistic=g_stat,
        critical_value=crit,
        flagged_index=max_idx if g_stat > crit else None,
        flagged_value=values[max_idx] if g_stat > crit else None,
    )


def dixon_q_test(values: Sequence[float]) -> OutlierTestResult | None:
    """Perform a two-sided Dixon Q-test at alpha = 0.05 for n = 3..7."""
    n = len(values)
    if n not in _DIXON_Q_CRIT_95:
        return None
    indexed = sorted(enumerate(values), key=lambda p: p[1])
    span = indexed[-1][1] - indexed[0][1]
    crit = _DIXON_Q_CRIT_95[n]
    if span == 0:
        return OutlierTestResult(
            test_name="Dixon Q (alpha=0.05, two-sided)",
            is_outlier=False,
            statistic=0.0,
            critical_value=crit,
        )
    q_low = (indexed[1][1] - indexed[0][1]) / span
    q_high = (indexed[-1][1] - indexed[-2][1]) / span
    if q_high >= q_low:
        q_stat = q_high
        cand_idx, cand_val = indexed[-1]
    else:
        q_stat = q_low
        cand_idx, cand_val = indexed[0]
    return OutlierTestResult(
        test_name="Dixon Q (alpha=0.05, two-sided)",
        is_outlier=q_stat > crit,
        statistic=q_stat,
        critical_value=crit,
        flagged_index=cand_idx if q_stat > crit else None,
        flagged_value=cand_val if q_stat > crit else None,
    )


def analyze_replicates(
    values: Sequence[float],
    *,
    sample_id: str = "",
    analyte: str = "",
    dm_conc: float | None = None,
    dm_conc_rsd_pct: float = 0.0,
    metric_used: str = "concentration",
) -> ReplicateDiagnostic:
    """Run Grubbs & Dixon outlier checks on replicate values without auto-excluding."""
    vals = list(values)
    warnings: list[str] = []
    if len(vals) < 2:
        raise ValueError("At least 2 replicate values are required for diagnostics.")

    mean = statistics.mean(vals)
    sd = statistics.stdev(vals)
    rsd_pct = (sd / abs(mean) * 100.0) if mean != 0 else 0.0

    # Detect LOW_PRECISION_CSV when rounding/truncation collapses distinct replicates
    unique_count = len(set(vals))
    low_precision = (unique_count <= 2 and dm_conc_rsd_pct >= 5.0) or (
        sd == 0 and dm_conc_rsd_pct > 0.5
    )
    if low_precision:
        warnings.append(
            "LOW_PRECISION_CSV: CSV rounding/truncation may mask true replicate spread "
            f"(unique values={unique_count}, DM RSD={dm_conc_rsd_pct:.1f}%)."
        )

    g_res = grubbs_test(vals)
    d_res = dixon_q_test(vals)

    # What-if recalculation (never auto-excluded without analyst approval)
    exc_idx: int | None = None
    if g_res and g_res.is_outlier:
        exc_idx = g_res.flagged_index
    elif d_res and d_res.is_outlier:
        exc_idx = d_res.flagged_index

    recalc_mean = recalc_sd = recalc_rsd = delta_pct = None
    if exc_idx is not None and len(vals) > 2:
        kept = [v for i, v in enumerate(vals) if i != exc_idx]
        recalc_mean = statistics.mean(kept)
        recalc_sd = statistics.stdev(kept)
        recalc_rsd = (recalc_sd / abs(recalc_mean) * 100.0) if recalc_mean != 0 else 0.0
        if mean != 0:
            delta_pct = (recalc_mean - mean) / abs(mean) * 100.0

    return ReplicateDiagnostic(
        sample_id=sample_id,
        analyte=analyte,
        dm_conc=dm_conc,
        dm_conc_rsd_pct=dm_conc_rsd_pct,
        metric_used=metric_used,
        values=vals,
        mean=mean,
        sd=sd,
        rsd_pct=rsd_pct,
        grubbs=g_res,
        dixon_q=d_res,
        low_precision_csv=low_precision,
        excluded_index=exc_idx,
        recalc_mean=recalc_mean,
        recalc_sd=recalc_sd,
        recalc_rsd_pct=recalc_rsd,
        delta_pct=delta_pct,
        warnings=warnings,
    )


def _match_csv_blocks(
    report: ComprehensiveReport,
    dataset_file: str,
    sample_id: str,
) -> list[ComprehensiveSampleBlock]:
    exact = [
        b for b in report.blocks
        if b.dataset_file == dataset_file and b.sample_id == sample_id
    ]
    if exact:
        return exact
    return [b for b in report.blocks if b.sample_id == sample_id]


def _extract_analyte_symbol_mass(dm_analyte: str) -> tuple[str, str]:
    clean = dm_analyte.replace(" Helium KED", "").strip()
    parts = clean.split()
    if len(parts) >= 2:
        return parts[0], parts[-1]
    return clean, ""


def _classify_diagnostic_tier(
    *,
    diag: ReplicateDiagnostic,
    qc_type: QCType,
    is_low_cal: bool,
    expected_conc: float | None,
    raw_cps: float | None,
    raw_sd_cps: float | None,
    w_mean_cps: float | None,
    w_sd_cps: float | None,
    rl: float | None,
    run: DataManagerRun,
    profile: QCProfile,
) -> None:
    """Populate tier, severity, qc_type, conc_vs_rl, and tier_reason in place."""
    diag.qc_type = qc_type.value
    if rl is not None and rl > 0 and diag.dm_conc is not None:
        diag.conc_vs_rl = abs(diag.dm_conc) / rl

    # 1. Blanks: check absolute SD against warmup blank SD floor
    if qc_type in _BLANK_QC_TYPES:
        abs_sd = raw_sd_cps if raw_sd_cps is not None else (
            diag.sd if diag.metric_used in ("meas_intensity", "net_intensity") else None
        )
        if (
            abs_sd is not None
            and w_sd_cps is not None
            and w_sd_cps > 0
            and abs_sd > profile.sample_abs_sd_multiplier * w_sd_cps
        ):
            diag.tier = "NOISE_FLOOR_EXCEEDED"
            diag.severity = "WARN"
            diag.tier_reason = (
                f"Blank {qc_type.value} absolute SD ({abs_sd:.2f} cps) exceeds "
                f"{profile.sample_abs_sd_multiplier:.1f}x warmup SD ({w_sd_cps:.2f} cps)."
            )
            return
        diag.tier = "EXPECTED_LOW_LEVEL_RSD"
        diag.severity = "INFO"
        diag.tier_reason = (
            f"Blank ({qc_type.value}): high RSD ({diag.dm_conc_rsd_pct:.1f}%) is expected "
            "counting/subtraction noise near zero."
        )
        return

    # 2. Rinse samples
    if qc_type == QCType.RINSE:
        diag.tier = "EXPECTED_LOW_LEVEL_RSD"
        diag.severity = "INFO"
        diag.tier_reason = "Rinse solution: high RSD is expected near background."
        return

    # 3. Lowest calibrator: evaluate S/B ratio and back-calculated residual
    if qc_type == QCType.CAL_STD and is_low_cal:
        if raw_cps is not None and w_mean_cps is not None and w_mean_cps > 0:
            sb = raw_cps / w_mean_cps
            if sb < profile.low_cal_min_sb_ratio:
                diag.tier = "LOW_CAL_LOW_SB"
                diag.severity = "WARN"
                diag.tier_reason = (
                    f"Lowest calibrator S/B = {sb:.2f} is below minimum "
                    f"{profile.low_cal_min_sb_ratio:.1f}."
                )
                return
        if expected_conc is not None:
            curve = run.calibration_curves.get(diag.analyte) or run.calibration_curves.get(
                diag.analyte.replace(" Helium KED", "").strip()
            )
            if curve and curve.points:
                cand_pts = [
                    pt for pt in curve.points
                    if pt.std_conc is not None
                    and abs(pt.std_conc - expected_conc) < 1e-6
                    and pt.residual_err_pct is not None
                ]
                if cand_pts:
                    re_pct = abs(cand_pts[0].residual_err_pct)
                    if re_pct > profile.low_cal_max_abs_residual_pct:
                        diag.tier = "LOW_CAL_RESIDUAL"
                        diag.severity = "WARN"
                        diag.tier_reason = (
                            f"Lowest calibrator |%RE| = {re_pct:.1f}% exceeds limit "
                            f"{profile.low_cal_max_abs_residual_pct:.1f}%."
                        )
                        return
        diag.tier = "EXPECTED_LOW_LEVEL_RSD"
        diag.severity = "INFO"
        diag.tier_reason = (
            "Lowest calibrator passes S/B and residual checks; elevated RSD reflects "
            "near-blank counting noise."
        )
        return

    # 4. Samples and other calibrators: RL-gated tiering
    if rl is not None and rl > 0 and diag.dm_conc is not None:
        ratio = abs(diag.dm_conc) / rl
        if ratio < 1.0:
            abs_sd = raw_sd_cps if raw_sd_cps is not None else (
                diag.sd if diag.metric_used in ("meas_intensity", "net_intensity") else None
            )
            if (
                abs_sd is not None
                and w_sd_cps is not None
                and w_sd_cps > 0
                and abs_sd > profile.sample_abs_sd_multiplier * w_sd_cps
            ):
                diag.tier = "NOISE_FLOOR_EXCEEDED"
                diag.severity = "WARN"
                diag.tier_reason = (
                    f"Below-RL sample ({ratio:.2f}x RL) absolute SD ({abs_sd:.2f} cps) exceeds "
                    f"{profile.sample_abs_sd_multiplier:.1f}x warmup SD ({w_sd_cps:.2f} cps)."
                )
                return
            diag.tier = "EXPECTED_LOW_LEVEL_RSD"
            diag.severity = "INFO"
            diag.tier_reason = (
                f"Below RL ({diag.dm_conc:.4g} < {rl:.4g}): high RSD is expected "
                "near the detection/reporting limit."
            )
            return

        if ratio < profile.low_level_rl_factor:
            diag.tier = "QUANTIFIED_HIGH_RSD"
            diag.severity = "WARN"
            diag.tier_reason = (
                f"Low quantified concentration ({ratio:.2f}x RL, < "
                f"{profile.low_level_rl_factor:.1f}x RL) with RSD {diag.dm_conc_rsd_pct:.1f}%."
            )
            return

        diag.tier = "QUANTIFIED_HIGH_RSD"
        diag.severity = "FAIL"
        diag.tier_reason = (
            f"Quantified sample ({ratio:.1f}x RL, >= {profile.low_level_rl_factor:.1f}x RL) "
            f"exceeds RSD threshold ({diag.dm_conc_rsd_pct:.1f}%)."
        )
        return

    # Fallback when RL or dm_conc is unavailable
    diag.tier = "QUANTIFIED_HIGH_RSD"
    diag.severity = "FAIL"
    diag.tier_reason = (
        f"High RSD ({diag.dm_conc_rsd_pct:.1f}%) with no RL baseline available for gating."
    )


def diagnose_high_rsd(
    run: DataManagerRun,
    report: ComprehensiveReport,
    *,
    rsd_threshold_pct: float = 20.0,
    profile: QCProfile | None = None,
    rl_by_analyte: Mapping[str, float] | None = None,
) -> list[ReplicateDiagnostic]:
    """Find high-RSD cells in DataManagerRun, join to ComprehensiveReport replicates,
    and classify each entry with RL-gated tiers and absolute noise-floor checks."""
    prof = profile or QCProfile()
    classified = [classify_sample(s.sample_id) for s in run.samples]
    cls_by_idx = {i: c for i, c in enumerate(classified)}

    # Warmup blank CPS baselines (mean and SD)
    warmup_samples = [s for s, c in zip(run.samples, classified) if c.qc_type == QCType.WARMUP]
    warmup_mean_cps: dict[str, float] = {}
    warmup_sd_cps: dict[str, float] = {}
    for analyte in run.analyte_names:
        w_vals = [
            s.readings[analyte].raw_intensity.value
            for s in warmup_samples
            if analyte in s.readings and s.readings[analyte].raw_intensity.value is not None
        ]
        if w_vals:
            warmup_mean_cps[analyte] = statistics.mean(w_vals)
            warmup_sd_cps[analyte] = statistics.stdev(w_vals) if len(w_vals) >= 2 else 0.0

    # PQL/RL lookup (with DF=1 unless overridden by rl_by_analyte)
    rls: dict[str, float] = (
        dict(rl_by_analyte)
        if rl_by_analyte is not None
        else _compute_run_pqls(run, classified)
    )

    # Identify lowest calibrator sample index per stock_id
    low_cal_by_stock: dict[str, tuple[int, float]] = {}
    for idx, (s, c) in enumerate(zip(run.samples, classified)):
        if c.qc_type == QCType.CAL_STD and c.expected_conc is not None and c.expected_conc > 0:
            sk = c.stock_id or "DEFAULT"
            if sk not in low_cal_by_stock or c.expected_conc < low_cal_by_stock[sk][1]:
                low_cal_by_stock[sk] = (idx, c.expected_conc)
    low_cal_indices = {pair[0] for pair in low_cal_by_stock.values()}

    diagnostics: list[ReplicateDiagnostic] = []

    for s_idx, sample in enumerate(run.samples):
        cls = cls_by_idx[s_idx]
        is_low_cal = s_idx in low_cal_indices
        for analyte in run.analyte_names:
            reading = sample.readings.get(analyte)
            if reading is None or reading.is_saturated:
                continue
            rsd_frac = reading.concentration_rsd.value
            if rsd_frac is None or not math.isfinite(rsd_frac):
                continue
            rsd_pct = rsd_frac * 100.0
            if rsd_pct < rsd_threshold_pct:
                continue

            blocks = _match_csv_blocks(report, sample.dataset_file, sample.sample_id)
            if not blocks:
                continue

            sym, mass = _extract_analyte_symbol_mass(analyte)
            chosen_vals: list[float] = []
            chosen_metric = "concentration"
            raw_sd_cps: float | None = None
            for blk in blocks:
                conc_vals: list[float] = []
                net_vals: list[float] = []
                meas_vals: list[float] = []
                for rep_no in sorted(blk.replicates.keys()):
                    for rr in blk.replicates[rep_no]:
                        if rr.analyte == sym and (not mass or rr.mass == mass):
                            if rr.concentration is not None:
                                conc_vals.append(rr.concentration)
                            if rr.net_intensity is not None:
                                net_vals.append(rr.net_intensity)
                            if rr.meas_intensity is not None:
                                meas_vals.append(rr.meas_intensity)
                if len(meas_vals) >= 2:
                    raw_sd_cps = statistics.stdev(meas_vals)
                elif len(net_vals) >= 2 and raw_sd_cps is None:
                    raw_sd_cps = statistics.stdev(net_vals)
                if len(conc_vals) >= 3:
                    chosen_vals = conc_vals
                    chosen_metric = "concentration"
                    break
                if len(net_vals) >= 3 and not chosen_vals:
                    chosen_vals = net_vals
                    chosen_metric = "net_intensity"
                elif len(meas_vals) >= 3 and not chosen_vals:
                    chosen_vals = meas_vals
                    chosen_metric = "meas_intensity"

            if len(chosen_vals) >= 3:
                diag = analyze_replicates(
                    chosen_vals,
                    sample_id=sample.sample_id,
                    analyte=analyte,
                    dm_conc=reading.concentration.value,
                    dm_conc_rsd_pct=rsd_pct,
                    metric_used=chosen_metric,
                )
                # Fall back to DM raw intensity SD if CSV had no intensity replicates
                if raw_sd_cps is None:
                    dm_raw = reading.raw_intensity.value
                    dm_raw_rsd = reading.raw_intensity_rsd.value
                    if dm_raw is not None and dm_raw_rsd is not None and math.isfinite(dm_raw_rsd):
                        raw_sd_cps = abs(dm_raw) * dm_raw_rsd
                _classify_diagnostic_tier(
                    diag=diag,
                    qc_type=cls.qc_type,
                    is_low_cal=is_low_cal,
                    expected_conc=cls.expected_conc,
                    raw_cps=reading.raw_intensity.value,
                    raw_sd_cps=raw_sd_cps,
                    w_mean_cps=warmup_mean_cps.get(analyte),
                    w_sd_cps=warmup_sd_cps.get(analyte),
                    rl=rls.get(analyte),
                    run=run,
                    profile=prof,
                )
                diagnostics.append(diag)

    return diagnostics
