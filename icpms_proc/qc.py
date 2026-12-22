"""Standardized QC sample classification, rule profiles, and evaluation engine."""

from __future__ import annotations

import json
import math
import statistics
import re
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Mapping

from .calc import calculate_pql, calculate_rl
from .models import DataManagerRun, ReadingFlag


class QCType(str, Enum):
    """Standardized QC sample roles."""

    CAL_BLK = "CAL_BLK"
    CAL_STD = "CAL_STD"
    ICV = "ICV"
    ICB = "ICB"
    CCV = "CCV"
    CCB = "CCB"
    RINSE = "RINSE"
    WARMUP = "WARMUP"
    MB = "MB"
    LCS = "LCS"
    CRM = "CRM"
    DUP = "DUP"
    MS = "MS"
    MSD = "MSD"
    CAL_CURVES = "CAL_CURVES"
    UNKNOWN_BLANK = "UNKNOWN_BLANK"
    SAMPLE = "SAMPLE"


class QCSeverity(str, Enum):
    """Audit severity level for QC findings."""

    PASS = "PASS"
    WARN = "WARN"
    FAIL = "FAIL"
    INFO = "INFO"


@dataclass(frozen=True)
class ClassifiedSample:
    """Result of classifying a SampleBlock sample_id."""

    sample_id: str
    qc_type: QCType
    expected_conc: float | None = None
    parent_id: str | None = None
    stock_id: str | None = None
    dup_kind: str | None = None


@dataclass
class QCProfile:
    """Configurable method QC acceptance criteria."""

    name: str = "TAMU-EAL-Default"
    ccv_recovery_low_pct: float = 90.0
    ccv_recovery_high_pct: float = 110.0
    icv_recovery_low_pct: float = 90.0
    icv_recovery_high_pct: float = 110.0
    lcs_ms_msd_recovery_low_pct: float = 80.0
    lcs_ms_msd_recovery_high_pct: float = 120.0
    dup_rpd_max_pct: float = 20.0
    is_recovery_low_pct: float = 70.0
    is_recovery_high_pct: float = 130.0
    min_r_squared: float = 0.995
    blank_limit_mode: str = "pql"  # "pql" or "half_rl"
    blank_rl_multiplier: float = 0.5
    blank_cps_multiplier: float = 3.0
    low_level_rl_factor: float = 5.0
    sample_abs_sd_multiplier: float = 3.0
    low_cal_min_sb_ratio: float = 3.0
    low_cal_max_abs_residual_pct: float = 20.0
    required_qc_types: list[str] = field(
        default_factory=lambda: ["CCV", "CCB", "ICV", "CRM", "DUP"]
    )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "QCProfile":
        valid = {f for f in cls.__dataclass_fields__}
        filtered = {k: v for k, v in data.items() if k in valid}
        return cls(**filtered)

    def save(self, path: str | Path) -> None:
        out = Path(path)
        text = json.dumps(self.to_dict(), indent=2)
        if out.suffix.lower() in (".yaml", ".yml"):
            try:
                import yaml  # type: ignore
                out.write_text(yaml.safe_dump(self.to_dict(), sort_keys=False), encoding="utf-8")
                return
            except ImportError:
                pass
        out.write_text(text, encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "QCProfile":
        inp = Path(path)
        raw = inp.read_text(encoding="utf-8")
        if inp.suffix.lower() in (".yaml", ".yml"):
            try:
                import yaml  # type: ignore
                return cls.from_dict(yaml.safe_load(raw) or {})
            except ImportError:
                pass
        return cls.from_dict(json.loads(raw))


@dataclass
class QCFinding:
    """Single audit-ready QC finding."""

    rule: str
    severity: QCSeverity
    sample_id: str
    analyte: str
    measured_value: float | None
    limit: str
    message: str


@dataclass
class QCEvaluation:
    """Complete QC evaluation result for a DataManagerRun."""

    profile_name: str
    classified_samples: list[ClassifiedSample] = field(default_factory=list)
    findings: list[QCFinding] = field(default_factory=list)
    present_qc_types: set[QCType] = field(default_factory=set)

    @property
    def fail_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == QCSeverity.FAIL)

    @property
    def warn_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == QCSeverity.WARN)

    @property
    def pass_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == QCSeverity.PASS)


# Regex patterns for standardized QC & legacy calibration naming
_RE_CAL_BLK = re.compile(r"^(?:CAL[\s._-]*BLK|CAL\.?\s*BLANK)$", re.IGNORECASE)
_RE_CAL_STOCK_CONC = re.compile(
    r"^(?:CAL[\s._-]+)?(71[A-Z]|[\w]+)[-_](\d+(?:\.\d+)?)$", re.IGNORECASE
)
_RE_CAL_PREFIX = re.compile(r"^CAL[-_]([A-Za-z0-9]+)[-_](\d+(?:\.\d+)?)$", re.IGNORECASE)
_RE_ICV = re.compile(r"^ICV[-_\s]*(\d+(?:\.\d+)?)$", re.IGNORECASE)
_RE_ICB = re.compile(r"^ICB(?:[-_\s].*)?$", re.IGNORECASE)
_RE_CCV = re.compile(r"^CCV[-_\s]*(\d+(?:\.\d+)?)$", re.IGNORECASE)
_RE_CCB = re.compile(r"^CCB(?:[-_\s].*)?$", re.IGNORECASE)
_RE_RINSE = re.compile(r"^RINSE(?:[-_\s].*)?$", re.IGNORECASE)
_RE_WARMUP = re.compile(r"^WARMUP(?:\s+BLANK)?$", re.IGNORECASE)
_RE_MB = re.compile(r"^(?:MB|METHOD\s+BLANK)(?:[-_\s].*)?$", re.IGNORECASE)
_RE_LCS = re.compile(r"^LCS[-_\s]*(\d+(?:\.\d+)?)$", re.IGNORECASE)
_RE_CRM = re.compile(r"^(?:CRM|SRM)[-_](.+)$", re.IGNORECASE)
_RE_DUP = re.compile(r"^(P?DUP|LDUP)[-_](.+)$", re.IGNORECASE)
_RE_MSD = re.compile(r"^MSD[-_](.+)-(\d+(?:\.\d+)?)$", re.IGNORECASE)
_RE_MS = re.compile(r"^MS[-_](.+)-(\d+(?:\.\d+)?)$", re.IGNORECASE)
_RE_CAL_CURVES = re.compile(r"^CALIBRATION\s+CURVES$", re.IGNORECASE)
_RE_BLANK_CHECK = re.compile(r"^BLANK(?:\s+CHECK)?$", re.IGNORECASE)


def classify_sample(sample_id: str) -> ClassifiedSample:
    """Classify a sample ID into a standardized QC role and extract metadata tokens."""
    sid = " ".join(sample_id.strip().split())
    if not sid:
        return ClassifiedSample(sample_id=sample_id, qc_type=QCType.SAMPLE)

    if _RE_WARMUP.match(sid):
        return ClassifiedSample(sample_id=sid, qc_type=QCType.WARMUP)
    if _RE_RINSE.match(sid):
        return ClassifiedSample(sample_id=sid, qc_type=QCType.RINSE)
    if _RE_CAL_BLK.match(sid):
        return ClassifiedSample(sample_id=sid, qc_type=QCType.CAL_BLK)
    if _RE_CAL_CURVES.match(sid):
        return ClassifiedSample(sample_id=sid, qc_type=QCType.CAL_CURVES)

    m = _RE_CAL_PREFIX.match(sid)
    if m:
        return ClassifiedSample(
            sample_id=sid,
            qc_type=QCType.CAL_STD,
            stock_id=m.group(1),
            expected_conc=float(m.group(2)),
        )

    m = _RE_CAL_STOCK_CONC.match(sid)
    if m and re.match(r"^71[A-Z]$", m.group(1).upper()):
        return ClassifiedSample(
            sample_id=sid,
            qc_type=QCType.CAL_STD,
            stock_id=m.group(1).upper(),
            expected_conc=float(m.group(2)),
        )

    m = _RE_ICV.match(sid)
    if m:
        return ClassifiedSample(sample_id=sid, qc_type=QCType.ICV, expected_conc=float(m.group(1)))
    if _RE_ICB.match(sid):
        return ClassifiedSample(sample_id=sid, qc_type=QCType.ICB)

    m = _RE_CCV.match(sid)
    if m:
        return ClassifiedSample(sample_id=sid, qc_type=QCType.CCV, expected_conc=float(m.group(1)))
    if _RE_CCB.match(sid):
        return ClassifiedSample(sample_id=sid, qc_type=QCType.CCB)

    if _RE_MB.match(sid):
        return ClassifiedSample(sample_id=sid, qc_type=QCType.MB)
    if _RE_BLANK_CHECK.match(sid):
        return ClassifiedSample(sample_id=sid, qc_type=QCType.UNKNOWN_BLANK)

    m = _RE_LCS.match(sid)
    if m:
        return ClassifiedSample(sample_id=sid, qc_type=QCType.LCS, expected_conc=float(m.group(1)))
    m = _RE_CRM.match(sid)
    if m:
        return ClassifiedSample(sample_id=sid, qc_type=QCType.CRM, parent_id=m.group(1).strip())
    m = _RE_MSD.match(sid)
    if m:
        return ClassifiedSample(
            sample_id=sid,
            qc_type=QCType.MSD,
            parent_id=m.group(1).strip(),
            expected_conc=float(m.group(2)),
        )
    m = _RE_MS.match(sid)
    if m:
        return ClassifiedSample(
            sample_id=sid,
            qc_type=QCType.MS,
            parent_id=m.group(1).strip(),
            expected_conc=float(m.group(2)),
        )
    m = _RE_DUP.match(sid)
    if m:
        return ClassifiedSample(
            sample_id=sid,
            qc_type=QCType.DUP,
            dup_kind=m.group(1).upper(),
            parent_id=m.group(2).strip(),
        )

    return ClassifiedSample(sample_id=sid, qc_type=QCType.SAMPLE)


def _rpd_pct(a: float, b: float) -> float | None:
    denom = 0.5 * (abs(a) + abs(b))
    if denom == 0:
        return 0.0
    return abs(a - b) / denom * 100.0


def _compute_run_pqls(run: DataManagerRun, classified: list[ClassifiedSample]) -> dict[str, float]:
    warmup_samples = [s for s, c in zip(run.samples, classified) if c.qc_type == QCType.WARMUP]
    cal_stds = [
        (s, c)
        for s, c in zip(run.samples, classified)
        if c.qc_type == QCType.CAL_STD and c.expected_conc is not None and c.expected_conc > 0
    ]
    if len(warmup_samples) < 2 or not cal_stds:
        return {}
    cal_stds.sort(key=lambda pair: pair[1].expected_conc or math.inf)
    low_sample, low_cls = cal_stds[0]
    pqls: dict[str, float] = {}
    for analyte in run.analyte_names:
        w_vals = [
            s.readings[analyte].raw_intensity.value
            for s in warmup_samples
            if analyte in s.readings and s.readings[analyte].raw_intensity.value is not None
        ]
        i_low = (
            low_sample.readings[analyte].raw_intensity.value
            if analyte in low_sample.readings
            else None
        )
        if len(w_vals) >= 2 and i_low is not None and i_low > 0 and low_cls.expected_conc:
            pqls[analyte] = calculate_pql(w_vals, low_cls.expected_conc, i_low)
    return pqls


def evaluate_run_qc(
    run: DataManagerRun,
    profile: QCProfile | None = None,
    *,
    pql_by_analyte: Mapping[str, float] | None = None,
    dilution_factors: Mapping[str, float] | None = None,
) -> QCEvaluation:
    """Evaluate all configured QC rules on a parsed DataManagerRun."""
    prof = profile or QCProfile()
    classified = [classify_sample(s.sample_id) for s in run.samples]
    present = {c.qc_type for c in classified}
    evaluation = QCEvaluation(
        profile_name=prof.name,
        classified_samples=classified,
        present_qc_types=present,
    )

    pqls = dict(pql_by_analyte) if pql_by_analyte is not None else _compute_run_pqls(run, classified)
    sample_by_id: dict[str, int] = {s.sample_id: i for i, s in enumerate(run.samples)}

    # 1. Missing required QC notice
    missing_types = [t for t in prof.required_qc_types if QCType(t) not in present]
    if missing_types:
        evaluation.findings.append(
            QCFinding(
                rule="MISSING_QC",
                severity=QCSeverity.WARN,
                sample_id="<RUN>",
                analyte="*",
                measured_value=None,
                limit=f"required={prof.required_qc_types}",
                message=(
                    f"MISSING_QC nonconformance: run is missing required QC sample type(s): "
                    f"{', '.join(missing_types)}."
                ),
            )
        )

    # 2. Calibration linearity (R^2)
    for analyte, curve in run.calibration_curves.items():
        if curve.corr_coeff is None:
            continue
        r2 = curve.corr_coeff ** 2
        if r2 >= prof.min_r_squared:
            evaluation.findings.append(
                QCFinding(
                    rule="CAL_LINEARITY",
                    severity=QCSeverity.PASS,
                    sample_id="<CAL>",
                    analyte=analyte,
                    measured_value=r2,
                    limit=f">= {prof.min_r_squared:.4f}",
                    message=f"Calibration R^2 = {r2:.6f} meets minimum {prof.min_r_squared:.4f}.",
                )
            )
        else:
            evaluation.findings.append(
                QCFinding(
                    rule="CAL_LINEARITY",
                    severity=QCSeverity.FAIL,
                    sample_id="<CAL>",
                    analyte=analyte,
                    measured_value=r2,
                    limit=f">= {prof.min_r_squared:.4f}",
                    message=f"Calibration R^2 = {r2:.6f} is below minimum {prof.min_r_squared:.4f}.",
                )
            )


    # 2b. Compute warmup blank CPS baselines (mean, SD) and identify lowest calibrator per stock
    warmup_samples_all = [s for s, c in zip(run.samples, classified) if c.qc_type == QCType.WARMUP]
    warmup_mean_cps: dict[str, float] = {}
    warmup_sd_cps: dict[str, float] = {}
    for analyte in run.analyte_names:
        w_vals = [
            s.readings[analyte].raw_intensity.value
            for s in warmup_samples_all
            if analyte in s.readings and s.readings[analyte].raw_intensity.value is not None
        ]
        if w_vals:
            warmup_mean_cps[analyte] = statistics.mean(w_vals)
            warmup_sd_cps[analyte] = statistics.stdev(w_vals) if len(w_vals) >= 2 else 0.0

    # Lowest calibrator sample index per stock_id
    low_cal_by_stock: dict[str, tuple[int, float]] = {}
    for idx, (s, c) in enumerate(zip(run.samples, classified)):
        if c.qc_type == QCType.CAL_STD and c.expected_conc is not None and c.expected_conc > 0:
            sk = c.stock_id or "DEFAULT"
            if sk not in low_cal_by_stock or c.expected_conc < low_cal_by_stock[sk][1]:
                low_cal_by_stock[sk] = (idx, c.expected_conc)
    low_cal_indices = {pair[0] for pair in low_cal_by_stock.values()}

    # 3. Sample-level QC checks
    for sample, cls in zip(run.samples, classified):
        # 3a. Internal standard recovery (DataManager stores fractional ratio, e.g. 0.95 = 95%)
        for is_name, is_read in sample.internal_standards.items():
            if is_read.ratio is None:
                continue
            pct = is_read.ratio * 100.0
            ok = prof.is_recovery_low_pct <= pct <= prof.is_recovery_high_pct
            evaluation.findings.append(
                QCFinding(
                    rule="IS_RECOVERY",
                    severity=QCSeverity.PASS if ok else QCSeverity.FAIL,
                    sample_id=sample.sample_id,
                    analyte=is_name,
                    measured_value=pct,
                    limit=f"{prof.is_recovery_low_pct:.1f}-{prof.is_recovery_high_pct:.1f}%",
                    message=(
                        f"Internal standard {is_name} recovery {pct:.1f}% "
                        f"{'within' if ok else 'outside'} "
                        f"{prof.is_recovery_low_pct:.1f}-{prof.is_recovery_high_pct:.1f}%."
                    ),
                )
            )

        for analyte in run.analyte_names:
            reading = sample.readings.get(analyte)
            if reading is None:
                continue

            # 3b. Pulse saturation handling
            if reading.is_saturated:
                evaluation.findings.append(
                    QCFinding(
                        rule="PULSE_SATURATED",
                        severity=QCSeverity.WARN,
                        sample_id=sample.sample_id,
                        analyte=analyte,
                        measured_value=None,
                        limit="not saturated",
                        message=f"{sample.sample_id} ({analyte}) flagged 'S' (pulse saturated).",
                    )
                )
                continue

            # 3b-bis. Absolute blank CPS contamination check (catches high CPS even at low RSD%)
            if cls.qc_type in (QCType.CAL_BLK, QCType.UNKNOWN_BLANK, QCType.CCB, QCType.ICB, QCType.MB):
                raw_cps = reading.raw_intensity.value
                w_mean = warmup_mean_cps.get(analyte)
                w_sd = warmup_sd_cps.get(analyte, 0.0)
                if raw_cps is not None and w_mean is not None and w_mean >= 0:
                    mult = prof.blank_cps_multiplier
                    cps_limit = max(w_mean + mult * w_sd, mult * w_mean) if w_mean > 0 else mult * w_sd
                    if cps_limit > 0:
                        ok_cps = raw_cps <= cps_limit
                        evaluation.findings.append(
                            QCFinding(
                                rule="BLANK_CPS_CHECK",
                                severity=QCSeverity.PASS if ok_cps else QCSeverity.FAIL,
                                sample_id=sample.sample_id,
                                analyte=analyte,
                                measured_value=raw_cps,
                                limit=f"<= {cps_limit:.2f} cps",
                                message=(
                                    f"Blank {sample.sample_id} ({analyte}) raw intensity {raw_cps:.2f} cps "
                                    f"{'within' if ok_cps else 'exceeds'} absolute limit {cps_limit:.2f} cps "
                                    f"(warmup mean={w_mean:.2f}, SD={w_sd:.2f})."
                                ),
                            )
                        )

            # 3b-ter. Lowest calibrator S/B ratio and back-calculated residual check
            sample_idx = sample_by_id.get(sample.sample_id, -1)
            if cls.qc_type == QCType.CAL_STD and cls.expected_conc is not None:
                is_low_cal = any(
                    run.samples[i].sample_id == sample.sample_id
                    for i in low_cal_indices
                )
                if is_low_cal:
                    raw_cps = reading.raw_intensity.value
                    w_mean = warmup_mean_cps.get(analyte)
                    if raw_cps is not None and w_mean is not None and w_mean > 0:
                        sb = raw_cps / w_mean
                        ok_sb = sb >= prof.low_cal_min_sb_ratio
                        evaluation.findings.append(
                            QCFinding(
                                rule="LOW_CAL_SB_RATIO",
                                severity=QCSeverity.PASS if ok_sb else QCSeverity.WARN,
                                sample_id=sample.sample_id,
                                analyte=analyte,
                                measured_value=sb,
                                limit=f">= {prof.low_cal_min_sb_ratio:.1f}",
                                message=(
                                    f"Lowest cal {sample.sample_id} ({analyte}) S/B = {sb:.2f} "
                                    f"({'PASS' if ok_sb else 'WARN'}, limit >= {prof.low_cal_min_sb_ratio:.1f})."
                                ),
                            )
                        )
                    # Residual check from calibration curve (match point closest to expected_conc)
                    curve = run.calibration_curves.get(analyte) or run.calibration_curves.get(
                        analyte.replace(" Helium KED", "").strip()
                    )
                    if curve and curve.points:
                        cand_pts = [
                            pt for pt in curve.points
                            if pt.std_conc is not None and abs(pt.std_conc - cls.expected_conc) < 1e-6
                            and pt.residual_err_pct is not None
                        ]
                        if cand_pts:
                            re_pct = abs(cand_pts[0].residual_err_pct)
                            ok_re = re_pct <= prof.low_cal_max_abs_residual_pct
                            evaluation.findings.append(
                                QCFinding(
                                    rule="LOW_CAL_RESIDUAL",
                                    severity=QCSeverity.PASS if ok_re else QCSeverity.WARN,
                                    sample_id=sample.sample_id,
                                    analyte=analyte,
                                    measured_value=re_pct,
                                    limit=f"<= {prof.low_cal_max_abs_residual_pct:.1f}%",
                                    message=(
                                        f"Lowest cal {sample.sample_id} ({analyte}) |%RE| = {re_pct:.1f}% "
                                        f"({'PASS' if ok_re else 'WARN'}, limit <= {prof.low_cal_max_abs_residual_pct:.1f}%)."
                                    ),
                                )
                            )

            conc = reading.concentration.value
            if conc is None:
                continue

            # 3c. CCV / ICV recovery
            if cls.qc_type in (QCType.CCV, QCType.ICV) and cls.expected_conc and cls.expected_conc > 0:
                low = prof.ccv_recovery_low_pct if cls.qc_type == QCType.CCV else prof.icv_recovery_low_pct
                high = prof.ccv_recovery_high_pct if cls.qc_type == QCType.CCV else prof.icv_recovery_high_pct
                rec = (conc / cls.expected_conc) * 100.0
                ok = low <= rec <= high
                evaluation.findings.append(
                    QCFinding(
                        rule=f"{cls.qc_type.value}_RECOVERY",
                        severity=QCSeverity.PASS if ok else QCSeverity.FAIL,
                        sample_id=sample.sample_id,
                        analyte=analyte,
                        measured_value=rec,
                        limit=f"{low:.1f}-{high:.1f}%",
                        message=(
                            f"{cls.qc_type.value} recovery for {analyte} is {rec:.1f}% "
                            f"(expected {cls.expected_conc:g}, measured {conc:.4g}); "
                            f"{'within' if ok else 'outside'} {low:.1f}-{high:.1f}%."
                        ),
                    )
                )

            # 3d. CCB / ICB / MB blank threshold
            elif cls.qc_type in (QCType.CCB, QCType.ICB, QCType.MB):
                pql = pqls.get(analyte)
                if pql is not None:
                    df = (dilution_factors or {}).get(sample.sample_id, 1.0)
                    rl = calculate_rl(pql, df)
                    threshold = (
                        prof.blank_rl_multiplier * rl
                        if prof.blank_limit_mode == "half_rl"
                        else pql
                    )
                    ok = abs(conc) < threshold
                    lim_label = f"< {threshold:.4g} ({'half_RL' if prof.blank_limit_mode == 'half_rl' else 'PQL'})"
                    evaluation.findings.append(
                        QCFinding(
                            rule=f"{cls.qc_type.value}_BLANK",
                            severity=QCSeverity.PASS if ok else QCSeverity.FAIL,
                            sample_id=sample.sample_id,
                            analyte=analyte,
                            measured_value=conc,
                            limit=lim_label,
                            message=(
                                f"{cls.qc_type.value} {analyte} = {conc:.4g} "
                                f"{'below' if ok else 'exceeds'} threshold {lim_label}."
                            ),
                        )
                    )

            # 3e. LCS recovery
            elif cls.qc_type == QCType.LCS and cls.expected_conc and cls.expected_conc > 0:
                low, high = prof.lcs_ms_msd_recovery_low_pct, prof.lcs_ms_msd_recovery_high_pct
                rec = (conc / cls.expected_conc) * 100.0
                ok = low <= rec <= high
                evaluation.findings.append(
                    QCFinding(
                        rule="LCS_RECOVERY",
                        severity=QCSeverity.PASS if ok else QCSeverity.FAIL,
                        sample_id=sample.sample_id,
                        analyte=analyte,
                        measured_value=rec,
                        limit=f"{low:.1f}-{high:.1f}%",
                        message=(
                            f"LCS recovery for {analyte} is {rec:.1f}% "
                            f"{'within' if ok else 'outside'} {low:.1f}-{high:.1f}%."
                        ),
                    )
                )

            # 3f. Duplicate RPD
            elif cls.qc_type == QCType.DUP and cls.parent_id and cls.parent_id in sample_by_id:
                parent_sample = run.samples[sample_by_id[cls.parent_id]]
                p_read = parent_sample.readings.get(analyte)
                if p_read and p_read.concentration.value is not None:
                    rpd = _rpd_pct(p_read.concentration.value, conc)
                    if rpd is not None:
                        ok = rpd <= prof.dup_rpd_max_pct
                        evaluation.findings.append(
                            QCFinding(
                                rule="DUP_RPD",
                                severity=QCSeverity.PASS if ok else QCSeverity.FAIL,
                                sample_id=sample.sample_id,
                                analyte=analyte,
                                measured_value=rpd,
                                limit=f"<= {prof.dup_rpd_max_pct:.1f}%",
                                message=(
                                    f"Duplicate RPD vs {cls.parent_id} for {analyte} is {rpd:.1f}% "
                                    f"({'PASS' if ok else 'FAIL'}, limit <= {prof.dup_rpd_max_pct:.1f}%)."
                                ),
                            )
                        )

            # 3g. Matrix Spike / Matrix Spike Duplicate recovery
            elif cls.qc_type in (QCType.MS, QCType.MSD) and cls.parent_id and cls.expected_conc and cls.expected_conc > 0:
                if cls.parent_id in sample_by_id:
                    parent_sample = run.samples[sample_by_id[cls.parent_id]]
                    p_read = parent_sample.readings.get(analyte)
                    if p_read and p_read.concentration.value is not None:
                        spike_rec = ((conc - p_read.concentration.value) / cls.expected_conc) * 100.0
                        low, high = prof.lcs_ms_msd_recovery_low_pct, prof.lcs_ms_msd_recovery_high_pct
                        ok = low <= spike_rec <= high
                        evaluation.findings.append(
                            QCFinding(
                                rule=f"{cls.qc_type.value}_RECOVERY",
                                severity=QCSeverity.PASS if ok else QCSeverity.FAIL,
                                sample_id=sample.sample_id,
                                analyte=analyte,
                                measured_value=spike_rec,
                                limit=f"{low:.1f}-{high:.1f}%",
                                message=(
                                    f"{cls.qc_type.value} recovery vs {cls.parent_id} for {analyte} "
                                    f"is {spike_rec:.1f}% ({'within' if ok else 'outside'} "
                                    f"{low:.1f}-{high:.1f}%)."
                                ),
                            )
                        )

    return evaluation
