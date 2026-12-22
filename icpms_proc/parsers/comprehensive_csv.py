"""Optional replicate-diagnostic overlay parser for Syngistix Comprehensive Report CSVs."""

from __future__ import annotations

import csv
import math
from pathlib import Path

from ..calc import normalize_unit, sha256_file
from ..models import (
    ComprehensiveReport,
    ComprehensiveSampleBlock,
    ComprehensiveSummaryRow,
    ParseWarning,
    ReadingFlag,
    ReplicateReading,
)


def _parse_opt_float(raw: str) -> tuple[float | None, list[ReadingFlag]]:
    text = raw.strip()
    if not text:
        return None, []
    if text.upper() == "S":
        return None, [ReadingFlag.PULSE_SATURATED]
    try:
        val = float(text)
    except ValueError:
        return None, [ReadingFlag.NON_NUMERIC]
    if not math.isfinite(val):
        return None, [ReadingFlag.NON_NUMERIC]
    return val, []


def _join_value_fields(row: list[str]) -> str:
    """Rejoin fields split by commas inside Syngistix date/time strings."""
    if len(row) <= 1:
        return ""
    return ",".join(part for part in row[1:]).strip()


def parse_comprehensive_csv(path: str | Path) -> ComprehensiveReport:
    """Parse a Syngistix Comprehensive Report .csv file.

    Handles:
    - Duplicate 'RSD' headers in 'Summary - Mean Data' (intensity RSD % vs. conc RSD %).
    - Multi-pass concatenated detector modes by indexing on composite key
      (Dataset File, Sample ID, Report Date/Time, Calibration File).
    - Per-replicate extraction for high-RSD troubleshooting.
    """
    file_path = Path(path)
    digest = sha256_file(file_path)

    blocks: list[ComprehensiveSampleBlock] = []
    index: dict[tuple[str, str, str, str], ComprehensiveSampleBlock] = {}
    warnings: list[ParseWarning] = []

    with open(file_path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
        rows = list(csv.reader(f))

    cur_meta: dict[str, str] | None = None
    cur_block: ComprehensiveSampleBlock | None = None
    section: str = ""
    current_rep: int | None = None
    summary_header_seen = False
    rep_header_seen = False
    pass_counter = 0
    seen_dataset_in_pass: set[str] = set()

    def _finalize_block() -> None:
        nonlocal cur_block, cur_meta, section, current_rep, summary_header_seen, rep_header_seen
        if cur_block is None:
            return
        key = cur_block.composite_key
        if key in index:
            warnings.append(
                ParseWarning(
                    source=file_path.name,
                    line_number=None,
                    message=f"Duplicate composite key detected: {key!r}",
                )
            )
        else:
            index[key] = cur_block
        blocks.append(cur_block)
        cur_block = None
        cur_meta = None
        section = ""
        current_rep = None
        summary_header_seen = False
        rep_header_seen = False

    for line_no, row in enumerate(rows, start=1):
        if not row or not any(cell.strip() for cell in row):
            continue
        first = row[0].strip()

        if first == "Quantitative Analysis - Comprehensive Report":
            _finalize_block()
            cur_meta = {}
            section = "meta"
            summary_header_seen = False
            rep_header_seen = False
            current_rep = None
            continue

        if section == "meta" and cur_meta is not None:
            if first == "Summary - Mean Data":
                dataset_file = cur_meta.get("Dataset File:", "")
                # Detect new concatenated detector pass when Dataset File repeats
                if dataset_file and dataset_file in seen_dataset_in_pass:
                    pass_counter += 1
                    seen_dataset_in_pass = set()
                if dataset_file:
                    seen_dataset_in_pass.add(dataset_file)

                cur_block = ComprehensiveSampleBlock(
                    pass_index=pass_counter,
                    sample_id=cur_meta.get("Sample ID:", ""),
                    dataset_file=dataset_file,
                    report_datetime=cur_meta.get("Report Date/Time:", ""),
                    calibration_file=cur_meta.get("Calibration File:", ""),
                    sample_datetime=cur_meta.get("Sample Date/Time:", ""),
                    method_file=cur_meta.get("Method File:", ""),
                    solution_type=cur_meta.get("Solution Type:", ""),
                    sample_type=cur_meta.get("Sample Type:", ""),
                )
                section = "summary"
                summary_header_seen = False
                continue
            if first.endswith(":"):
                if first in ("Sample Date/Time:", "Report Date/Time:"):
                    cur_meta[first] = _join_value_fields(row)
                else:
                    cur_meta[first] = row[1].strip() if len(row) > 1 else ""
            continue

        if cur_block is None:
            continue

        if first == "Replicates":
            section = "replicates"
            rep_header_seen = False
            current_rep = None
            continue

        if section == "summary":
            if not summary_header_seen and first == "IS" and "RSD" in row:
                # Header layout: IS, Analyte, Mass, Intensity, RSD, Conc., SD, RSD, Units, Blank Intensity, Mode
                summary_header_seen = True
                continue
            if summary_header_seen and len(row) >= 11:
                intensity, f1 = _parse_opt_float(row[3])
                int_rsd, f2 = _parse_opt_float(row[4])
                conc, f3 = _parse_opt_float(row[5])
                sd, f4 = _parse_opt_float(row[6])
                conc_rsd, f5 = _parse_opt_float(row[7])
                blank_int, f6 = _parse_opt_float(row[9])
                cur_block.summary_rows.append(
                    ComprehensiveSummaryRow(
                        is_name=row[0].strip(),
                        analyte=row[1].strip(),
                        mass=row[2].strip(),
                        intensity=intensity,
                        intensity_rsd_pct=int_rsd,
                        concentration=conc,
                        sd=sd,
                        conc_rsd_pct=conc_rsd,
                        units=normalize_unit(row[8]),
                        blank_intensity=blank_int,
                        mode=row[10].strip(),
                        flags=f1 + f2 + f3 + f4 + f5 + f6,
                    )
                )
            continue

        if section == "replicates":
            if first == "Replicate" and len(row) > 1:
                try:
                    current_rep = int(row[1].strip())
                except ValueError:
                    current_rep = None
                    warnings.append(
                        ParseWarning(
                            source=file_path.name,
                            line_number=line_no,
                            message=f"Could not parse replicate index: {row[1]!r}",
                        )
                    )
                rep_header_seen = False
                continue
            if not rep_header_seen and first == "IS":
                rep_header_seen = True
                continue
            if rep_header_seen and current_rep is not None and len(row) >= 7:
                meas_int, f1 = _parse_opt_float(row[3])
                net_int, f2 = _parse_opt_float(row[4])
                conc, f3 = _parse_opt_float(row[5])
                cur_block.replicates.setdefault(current_rep, []).append(
                    ReplicateReading(
                        replicate_number=current_rep,
                        is_name=row[0].strip(),
                        analyte=row[1].strip(),
                        mass=row[2].strip(),
                        meas_intensity=meas_int,
                        net_intensity=net_int,
                        concentration=conc,
                        sample_unit=normalize_unit(row[6]),
                        flags=f1 + f2 + f3,
                    )
                )

    _finalize_block()

    return ComprehensiveReport(
        source_file=str(file_path),
        sha256=digest,
        blocks=blocks,
        index=index,
        pass_count=(pass_counter + 1) if blocks else 0,
        warnings=warnings,
    )
