"""Core data models for icpms_proc."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class ReadingFlag(str, Enum):
    """Status flags attached to analyte or internal standard readings."""

    OK = "OK"
    PULSE_SATURATED = "PULSE_SATURATED"
    MISSING = "MISSING"
    BELOW_RL = "BELOW_RL"
    NON_NUMERIC = "NON_NUMERIC"


class DetectorMode(str, Enum):
    """Syngistix DataManager detector export mode."""

    PULSE = "P"
    ANALOG = "A"
    DUAL = "D"
    UNKNOWN = "UNKNOWN"


class GasMode(str, Enum):
    """Collision/reaction cell gas mode."""

    STANDARD = "STD"
    HELIUM_KED = "KED"
    OTHER = "OTHER"


@dataclass(frozen=True)
class FileHashRecord:
    """SHA-256 provenance entry for an input file."""

    path: str
    filename: str
    sha256: str
    size_bytes: int


@dataclass
class ParseWarning:
    """Non-fatal warning emitted during parsing."""

    source: str
    line_number: int | None
    message: str
    raw_content: str = ""


@dataclass
class AnalyteInfo:
    """Normalized metadata for an analyte or internal standard column."""

    raw_header: str
    name: str
    isotope: str | None = None
    symbol: str | None = None
    gas_mode: GasMode = GasMode.STANDARD
    is_internal_standard: bool = False
    is_label: str | None = None
    unit: str | None = None


@dataclass
class ValueWithFlag:
    """Scalar measurement with explicit unit, saturation/error flag, and raw string."""

    value: float | None = None
    unit: str | None = None
    flag: ReadingFlag = ReadingFlag.OK
    raw: Any = None


@dataclass
class AnalyteReading:
    """Complete DataManager reading bundle for one sample and one analyte."""

    analyte: str
    gas_mode: GasMode = GasMode.STANDARD
    raw_intensity: ValueWithFlag = field(default_factory=lambda: ValueWithFlag(unit="cps"))
    raw_intensity_rsd: ValueWithFlag = field(default_factory=lambda: ValueWithFlag(unit="fraction"))
    net_intensity: ValueWithFlag = field(default_factory=lambda: ValueWithFlag(unit="cps"))
    net_intensity_rsd: ValueWithFlag = field(default_factory=lambda: ValueWithFlag(unit="fraction"))
    concentration: ValueWithFlag = field(default_factory=lambda: ValueWithFlag(unit="ng/mL"))
    concentration_rsd: ValueWithFlag = field(default_factory=lambda: ValueWithFlag(unit="fraction"))
    unfactored_concentration: ValueWithFlag = field(default_factory=lambda: ValueWithFlag(unit="ng/mL"))

    @property
    def is_saturated(self) -> bool:
        return any(
            v.flag == ReadingFlag.PULSE_SATURATED
            for v in (
                self.raw_intensity,
                self.net_intensity,
                self.concentration,
                self.unfactored_concentration,
            )
        )


@dataclass
class InternalStandardReading:
    """Internal standard recovery ratio from the Internal Standards sheet."""

    name: str
    ratio: float | None = None
    flag: ReadingFlag = ReadingFlag.OK
    raw: Any = None


@dataclass
class SampleBlock:
    """A single acquisition row from a DataManager export."""

    row_index: int
    sample_id: str
    r_flag: str = ""
    acquisition_time: datetime | None = None
    acquisition_time_raw: str = ""
    qc_status: str = ""
    dataset_file: str = ""
    method_file: str = ""
    readings: dict[str, AnalyteReading] = field(default_factory=dict)
    internal_standards: dict[str, InternalStandardReading] = field(default_factory=dict)


@dataclass
class CalibrationPoint:
    """Single row within a Syngistix Calibration Curves table."""

    label: str
    net_intensity: float | None
    rsd_pct: float | None
    std_conc: float | None
    apparent_conc: float | None
    residual: float | None
    residual_err_pct: float | None
    unit: str = "ng/mL"
    flags: list[ReadingFlag] = field(default_factory=list)


@dataclass
class CalibrationCurve:
    """Parsed calibration table and regression summary for an analyte."""

    analyte: str
    points: list[CalibrationPoint] = field(default_factory=list)
    corr_coeff: float | None = None
    slope: float | None = None
    intercept: float | None = None
    slope_sd: float | None = None
    intercept_sd: float | None = None
    bec: float | None = None
    dl: float | None = None
    conc_unit: str = "ng/mL"


@dataclass
class RunMetadata:
    """Run-level provenance metadata."""

    source_file: str
    detector_mode: DetectorMode = DetectorMode.UNKNOWN
    method_file: str = ""
    sha256: str = ""
    sheet_names: list[str] = field(default_factory=list)
    file_hashes: list[FileHashRecord] = field(default_factory=list)


@dataclass
class DataManagerRun:
    """Parsed Syngistix DataManager OLE2/BIFF .xls workbook."""

    metadata: RunMetadata
    analytes: list[AnalyteInfo] = field(default_factory=list)
    internal_standard_names: list[str] = field(default_factory=list)
    samples: list[SampleBlock] = field(default_factory=list)
    qc_rows: list[dict[str, Any]] = field(default_factory=list)
    calibration_curves: dict[str, CalibrationCurve] = field(default_factory=dict)
    warnings: list[ParseWarning] = field(default_factory=list)
    saturation_counts: dict[str, int] = field(default_factory=dict)

    @property
    def sample_count(self) -> int:
        return len(self.samples)

    @property
    def analyte_names(self) -> list[str]:
        return [a.name for a in self.analytes if not a.is_internal_standard]


@dataclass
class BalanceEntry:
    """Single weighing entry from a fixed-width .dat balance log."""

    stage: str
    sample_id: str
    gross_g: float
    tare_g: float
    net_g: float
    line_number: int


@dataclass
class BalanceLog:
    """Parsed fixed-width balance weighing log."""

    source_file: str
    sha256: str
    entries: list[BalanceEntry] = field(default_factory=list)
    by_stage: dict[str, list[BalanceEntry]] = field(default_factory=dict)
    warnings: list[ParseWarning] = field(default_factory=list)


@dataclass
class PrepStepResult:
    """Factor produced by one prep/dilution step with explicit units."""

    step_name: str
    factor: float
    unit: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class ReplicateReading:
    """Per-replicate measurement from a Syngistix Comprehensive CSV."""

    replicate_number: int
    is_name: str
    analyte: str
    mass: str
    meas_intensity: float | None
    net_intensity: float | None
    concentration: float | None
    sample_unit: str
    flags: list[ReadingFlag] = field(default_factory=list)


@dataclass
class ComprehensiveSummaryRow:
    """Summary - Mean Data row from a Syngistix Comprehensive CSV."""

    is_name: str
    analyte: str
    mass: str
    intensity: float | None
    intensity_rsd_pct: float | None
    concentration: float | None
    sd: float | None
    conc_rsd_pct: float | None
    units: str
    blank_intensity: float | None
    mode: str
    flags: list[ReadingFlag] = field(default_factory=list)


@dataclass
class ComprehensiveSampleBlock:
    """Single sample pass block inside a Syngistix Comprehensive CSV."""

    pass_index: int
    sample_id: str
    dataset_file: str
    report_datetime: str
    calibration_file: str
    sample_datetime: str = ""
    method_file: str = ""
    solution_type: str = ""
    sample_type: str = ""
    summary_rows: list[ComprehensiveSummaryRow] = field(default_factory=list)
    replicates: dict[int, list[ReplicateReading]] = field(default_factory=dict)

    @property
    def composite_key(self) -> tuple[str, str, str, str]:
        return (self.dataset_file, self.sample_id, self.report_datetime, self.calibration_file)


@dataclass
class ComprehensiveReport:
    """Parsed Syngistix Comprehensive Report .csv overlay."""

    source_file: str
    sha256: str
    blocks: list[ComprehensiveSampleBlock] = field(default_factory=list)
    index: dict[tuple[str, str, str, str], ComprehensiveSampleBlock] = field(default_factory=dict)
    pass_count: int = 0
    warnings: list[ParseWarning] = field(default_factory=list)


def extract_element_symbol(label: str) -> str:
    """Return bare element symbol from a Syngistix analyte header or name.

    Examples:
        "Zn -1 66 Helium KED" -> "Zn"
        "Fe 56 Helium KED "   -> "Fe"
        "Mo 98"               -> "Mo"
        "B 11"                -> "B"
    """
    import re
    clean = " ".join(label.replace("\U0001d707", "µ").replace("\u03bc", "µ").split())
    clean = re.sub(r"\s+(?:Helium\s+KED|KED|DRC|STD|Standard)\b.*$", "", clean, flags=re.IGNORECASE).strip()
    m = re.match(r"^([A-Z][a-z]?)(?:\s+-?\d+)*$", clean)
    if m:
        return m.group(1)
    first = clean.split()[0] if clean else ""
    return first
