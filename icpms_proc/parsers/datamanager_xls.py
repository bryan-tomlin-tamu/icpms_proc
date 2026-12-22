"""Parser for PerkinElmer Syngistix v3.4 DataManager OLE2/BIFF .xls exports."""

from __future__ import annotations

import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import xlrd

from ..calc import normalize_unit, sha256_file
from ..models import (
    AnalyteInfo,
    AnalyteReading,
    CalibrationCurve,
    CalibrationPoint,
    DataManagerRun,
    DetectorMode,
    FileHashRecord,
    GasMode,
    InternalStandardReading,
    ParseWarning,
    ReadingFlag,
    RunMetadata,
    SampleBlock,
    ValueWithFlag,
)

_DATETIME_FORMATS = (
    "%m/%d/%Y %H:%M:%S",
    "%m/%d/%Y %I:%M:%S %p",
    "%Y-%m-%d %H:%M:%S",
)

_MODE_RE = re.compile(r"Data([PAD])\.xls$", re.IGNORECASE)
_META_COLS = 7  # cols 0..6: index, Sample Id, R, Acquisition Time, QC Status, Dataset File, Method File


def _infer_detector_mode(path: Path) -> DetectorMode:
    m = _MODE_RE.search(path.name)
    if not m:
        return DetectorMode.UNKNOWN
    code = m.group(1).upper()
    return {
        "P": DetectorMode.PULSE,
        "A": DetectorMode.ANALOG,
        "D": DetectorMode.DUAL,
    }.get(code, DetectorMode.UNKNOWN)


def _normalize_text(val: Any) -> str:
    if val is None:
        return ""
    text = str(val).replace("\U0001d707", "µ").replace("\u03bc", "µ")
    return text


def _parse_datetime(raw: Any) -> tuple[datetime | None, str]:
    raw_str = _normalize_text(raw).strip()
    if not raw_str:
        return None, ""
    for fmt in _DATETIME_FORMATS:
        try:
            return datetime.strptime(raw_str, fmt), raw_str
        except ValueError:
            continue
    return None, raw_str


def _parse_analyte_header(raw_header: str) -> AnalyteInfo:
    """Parse a DataManager column header into normalized AnalyteInfo.

    Examples:
        'Mo 98\\n(cps)' -> name='Mo 98', isotope='98', symbol='Mo', gas_mode=STD, unit='cps'
        'Fe 56\\nHelium KED\\n(cps)' -> name='Fe 56 Helium KED', gas_mode=KED, unit='cps'
        'Rh (IS1) 103 (IS)\\n(cps)' -> is_internal_standard=True, name='Rh (IS1) 103'
    """
    normalized = _normalize_text(raw_header)
    lines = [" ".join(line.split()) for line in normalized.splitlines() if line.strip()]
    unit: str | None = None
    if lines and lines[-1].startswith("(") and lines[-1].endswith(")"):
        unit = normalize_unit(lines[-1][1:-1])
        lines = lines[:-1]

    gas_mode = GasMode.STANDARD
    name_parts: list[str] = []
    for line in lines:
        if "helium ked" in line.lower() or line.lower() == "ked":
            gas_mode = GasMode.HELIUM_KED
        else:
            name_parts.append(line)

    base = " ".join(name_parts).strip()
    is_is = "(IS)" in base
    clean_base = base.replace("(IS)", "").strip()
    clean_base = " ".join(clean_base.split())

    is_label: str | None = None
    is_match = re.search(r"\((IS\d+)\)", clean_base)
    if is_match:
        is_label = is_match.group(1)

    symbol: str | None = None
    isotope: str | None = None
    sym_match = re.match(r"^([A-Z][a-z]?)(?:\s+-?\d+)?\s+(\d+)$", clean_base)
    if sym_match:
        symbol = sym_match.group(1)
        isotope = sym_match.group(2)
    else:
        toks = clean_base.split()
        if toks and re.match(r"^[A-Z][a-z]?$", toks[0]):
            symbol = toks[0]
        if toks and re.match(r"^\d+$", toks[-1]):
            isotope = toks[-1]

    display_name = clean_base
    if gas_mode == GasMode.HELIUM_KED and "Helium KED" not in display_name:
        display_name = f"{clean_base} Helium KED"

    return AnalyteInfo(
        raw_header=raw_header,
        name=display_name,
        isotope=isotope,
        symbol=symbol,
        gas_mode=gas_mode,
        is_internal_standard=is_is,
        is_label=is_label,
        unit=unit,
    )


def _parse_numeric_cell(raw: Any, unit: str | None = None) -> ValueWithFlag:
    """Parse a DataManager cell, cleanly separating 'S' saturation markers."""
    if raw is None:
        return ValueWithFlag(value=None, unit=unit, flag=ReadingFlag.MISSING, raw=raw)
    if isinstance(raw, str):
        stripped = raw.strip()
        if stripped == "":
            return ValueWithFlag(value=None, unit=unit, flag=ReadingFlag.MISSING, raw=raw)
        if stripped.upper() == "S":
            return ValueWithFlag(value=None, unit=unit, flag=ReadingFlag.PULSE_SATURATED, raw=raw)
        try:
            num = float(stripped)
        except ValueError:
            return ValueWithFlag(value=None, unit=unit, flag=ReadingFlag.NON_NUMERIC, raw=raw)
        if not math.isfinite(num):
            return ValueWithFlag(value=None, unit=unit, flag=ReadingFlag.NON_NUMERIC, raw=raw)
        return ValueWithFlag(value=num, unit=unit, flag=ReadingFlag.OK, raw=raw)

    if isinstance(raw, (int, float)):
        num = float(raw)
        if not math.isfinite(num):
            return ValueWithFlag(value=None, unit=unit, flag=ReadingFlag.NON_NUMERIC, raw=raw)
        return ValueWithFlag(value=num, unit=unit, flag=ReadingFlag.OK, raw=raw)

    return ValueWithFlag(value=None, unit=unit, flag=ReadingFlag.NON_NUMERIC, raw=raw)


def _safe_float(raw: Any) -> tuple[float | None, list[ReadingFlag]]:
    if raw is None:
        return None, [ReadingFlag.MISSING]
    if isinstance(raw, str):
        stripped = raw.strip()
        if stripped == "":
            return None, [ReadingFlag.MISSING]
        if stripped.upper() == "S":
            return None, [ReadingFlag.PULSE_SATURATED]
        try:
            num = float(stripped)
        except ValueError:
            return None, [ReadingFlag.NON_NUMERIC]
        if not math.isfinite(num):
            return None, [ReadingFlag.NON_NUMERIC]
        return num, []
    if isinstance(raw, (int, float)):
        num = float(raw)
        if not math.isfinite(num):
            return None, [ReadingFlag.NON_NUMERIC]
        return num, []
    return None, [ReadingFlag.NON_NUMERIC]


def _extract_row_index(raw: Any, fallback: int) -> int:
    if isinstance(raw, (int, float)) and math.isfinite(float(raw)):
        return int(round(float(raw)))
    if isinstance(raw, str) and raw.strip():
        try:
            return int(round(float(raw.strip())))
        except ValueError:
            pass
    return fallback


def _parse_sheet_grid(
    wb: xlrd.book.Book,
    sheet_name: str,
) -> tuple[list[AnalyteInfo], dict[int, dict[str, ValueWithFlag]], list[dict[str, Any]], int]:
    """Parse one standard measurement sheet into analyte infos and row-indexed readings."""
    if sheet_name not in wb.sheet_names():
        return [], {}, [], 0
    sh = wb.sheet_by_name(sheet_name)
    if sh.nrows == 0 or sh.ncols <= _META_COLS:
        return [], {}, [], 0

    headers = [_parse_analyte_header(str(sh.cell_value(0, c))) for c in range(_META_COLS, sh.ncols)]
    by_row: dict[int, dict[str, ValueWithFlag]] = {}
    meta_rows: list[dict[str, Any]] = []
    sat_count = 0

    for r in range(1, sh.nrows):
        row_idx = _extract_row_index(sh.cell_value(r, 0), r)
        sample_id = _normalize_text(sh.cell_value(r, 1)).strip()
        if not sample_id and not str(sh.cell_value(r, 5)).strip():
            continue
        meta_rows.append(
            {
                "row_index": row_idx,
                "sample_id": sample_id,
                "r_flag": _normalize_text(sh.cell_value(r, 2)).strip(),
                "acquisition_time_raw": _normalize_text(sh.cell_value(r, 3)).strip(),
                "qc_status": _normalize_text(sh.cell_value(r, 4)).strip(),
                "dataset_file": _normalize_text(sh.cell_value(r, 5)).strip(),
                "method_file": _normalize_text(sh.cell_value(r, 6)).strip(),
            }
        )
        row_dict: dict[str, ValueWithFlag] = {}
        for offset, info in enumerate(headers):
            raw_val = sh.cell_value(r, _META_COLS + offset)
            cell = _parse_numeric_cell(raw_val, unit=info.unit)
            if cell.flag == ReadingFlag.PULSE_SATURATED:
                sat_count += 1
            row_dict[info.name] = cell
        by_row[row_idx] = row_dict

    return headers, by_row, meta_rows, sat_count


def _parse_internal_standards(wb: xlrd.book.Book) -> tuple[list[str], dict[int, dict[str, InternalStandardReading]]]:
    if "Internal Standards" not in wb.sheet_names():
        return [], {}
    sh = wb.sheet_by_name("Internal Standards")
    if sh.nrows == 0 or sh.ncols < 2:
        return [], {}

    names = [" ".join(_normalize_text(sh.cell_value(0, c)).split()) for c in range(1, sh.ncols)]
    by_row: dict[int, dict[str, InternalStandardReading]] = {}
    for r in range(1, sh.nrows):
        row_idx = _extract_row_index(sh.cell_value(r, 0), r)
        entry: dict[str, InternalStandardReading] = {}
        for offset, name in enumerate(names):
            raw = sh.cell_value(r, 1 + offset)
            val = _parse_numeric_cell(raw, unit="ratio")
            entry[name] = InternalStandardReading(
                name=name,
                ratio=val.value,
                flag=val.flag,
                raw=raw,
            )
        by_row[row_idx] = entry
    return names, by_row


def _parse_qc_sheet(wb: xlrd.book.Book) -> list[dict[str, Any]]:
    if "QC" not in wb.sheet_names():
        return []
    sh = wb.sheet_by_name("QC")
    if sh.nrows <= 1 or sh.ncols == 0:
        return []
    headers = [" ".join(_normalize_text(sh.cell_value(0, c)).split()) for c in range(sh.ncols)]
    rows: list[dict[str, Any]] = []
    for r in range(1, sh.nrows):
        rows.append({headers[c]: sh.cell_value(r, c) for c in range(sh.ncols)})
    return rows


def _parse_calibration_curves(wb: xlrd.book.Book) -> dict[str, CalibrationCurve]:
    curves: dict[str, CalibrationCurve] = {}
    cal_sheets = [s for s in wb.sheet_names() if s.lower().startswith("calibration curves")]
    if not cal_sheets:
        return curves

    sh = wb.sheet_by_name(cal_sheets[0])
    r = 0
    while r < sh.nrows:
        first_cell = _normalize_text(sh.cell_value(r, 0)).strip()
        if first_cell.startswith("Calibration Table -"):
            analyte_name = first_cell.split("Calibration Table -", 1)[1].strip()
            curve = CalibrationCurve(analyte=analyte_name)
            r += 1
            # Advance to column header row containing "Net Intensity"
            while r < sh.nrows:
                hdr_row = [_normalize_text(sh.cell_value(r, c)) for c in range(sh.ncols)]
                if any("Net Intensity" in h for h in hdr_row):
                    if len(hdr_row) > 3 and "(" in hdr_row[3] and ")" in hdr_row[3]:
                        unit_part = hdr_row[3].split("(", 1)[1].rsplit(")", 1)[0]
                        curve.conc_unit = normalize_unit(unit_part)
                    r += 1
                    break
                r += 1

            # Read calibration points until blank row or Cor.Coeff.
            while r < sh.nrows:
                lbl = _normalize_text(sh.cell_value(r, 0)).strip()
                if not lbl:
                    r += 1
                    continue
                if lbl.lower().startswith("cor.coeff"):
                    if r + 1 < sh.nrows:
                        stats_row = r + 1
                        curve.corr_coeff = _safe_float(sh.cell_value(stats_row, 0))[0]
                        curve.slope = _safe_float(sh.cell_value(stats_row, 1))[0] if sh.ncols > 1 else None
                        curve.intercept = _safe_float(sh.cell_value(stats_row, 2))[0] if sh.ncols > 2 else None
                        curve.slope_sd = _safe_float(sh.cell_value(stats_row, 3))[0] if sh.ncols > 3 else None
                        curve.intercept_sd = _safe_float(sh.cell_value(stats_row, 4))[0] if sh.ncols > 4 else None
                        curve.bec = _safe_float(sh.cell_value(stats_row, 5))[0] if sh.ncols > 5 else None
                        curve.dl = _safe_float(sh.cell_value(stats_row, 6))[0] if sh.ncols > 6 else None
                        r = stats_row + 1
                    break

                net_int, f1 = _safe_float(sh.cell_value(r, 1)) if sh.ncols > 1 else (None, [])
                rsd_pct, f2 = _safe_float(sh.cell_value(r, 2)) if sh.ncols > 2 else (None, [])
                std_conc, f3 = _safe_float(sh.cell_value(r, 3)) if sh.ncols > 3 else (None, [])
                app_conc, f4 = _safe_float(sh.cell_value(r, 4)) if sh.ncols > 4 else (None, [])
                residual, f5 = _safe_float(sh.cell_value(r, 5)) if sh.ncols > 5 else (None, [])
                re_pct, f6 = _safe_float(sh.cell_value(r, 6)) if sh.ncols > 6 else (None, [])
                curve.points.append(
                    CalibrationPoint(
                        label=lbl,
                        net_intensity=net_int,
                        rsd_pct=rsd_pct,
                        std_conc=std_conc,
                        apparent_conc=app_conc,
                        residual=residual,
                        residual_err_pct=re_pct,
                        unit=curve.conc_unit,
                        flags=f1 + f2 + f3 + f4 + f5 + f6,
                    )
                )
                r += 1
            curves[analyte_name] = curve
        else:
            r += 1

    return curves


def parse_datamanager_xls(path: str | Path) -> DataManagerRun:
    """Parse a Syngistix v3.4 DataManager OLE2/BIFF .xls file."""
    file_path = Path(path)
    digest = sha256_file(file_path)
    wb = xlrd.open_workbook(str(file_path))
    sheet_names = wb.sheet_names()
    warnings: list[ParseWarning] = []

    raw_headers, raw_int, meta_rows, raw_sat = _parse_sheet_grid(wb, "Raw Intensities")
    _, raw_rsd, _, raw_rsd_sat = _parse_sheet_grid(wb, "Raw Intensities RSDs")
    _, net_int, _, net_sat = _parse_sheet_grid(wb, "Net Intensities")
    _, net_rsd, _, net_rsd_sat = _parse_sheet_grid(wb, "Net Intensities RSDs")
    conc_headers, conc, _, conc_sat = _parse_sheet_grid(wb, "Concentrations")
    _, conc_rsd, _, conc_rsd_sat = _parse_sheet_grid(wb, "Concentrations RSDs")
    _, unfactored_conc, _, unf_sat = _parse_sheet_grid(wb, "Unfactored Concentrations")

    is_names, is_by_row = _parse_internal_standards(wb)
    qc_rows = _parse_qc_sheet(wb)
    cal_curves = _parse_calibration_curves(wb)

    saturation_counts = {
        "Raw Intensities": raw_sat,
        "Raw Intensities RSDs": raw_rsd_sat,
        "Net Intensities": net_sat,
        "Net Intensities RSDs": net_rsd_sat,
        "Concentrations": conc_sat,
        "Concentrations RSDs": conc_rsd_sat,
        "Unfactored Concentrations": unf_sat,
    }

    # Build ordered list of analyte info (using Raw Intensities headers; unit from Concentrations if present)
    conc_units_by_name = {h.name: h.unit for h in conc_headers}
    samples: list[SampleBlock] = []
    method_file = ""

    for meta in meta_rows:
        r_idx = meta["row_index"]
        acq_dt, acq_raw = _parse_datetime(meta["acquisition_time_raw"])
        if acq_raw and acq_dt is None:
            warnings.append(
                ParseWarning(
                    source=file_path.name,
                    line_number=r_idx,
                    message=f"Could not parse Acquisition Time: {acq_raw!r}",
                    raw_content=acq_raw,
                )
            )
        if not method_file and meta["method_file"]:
            method_file = meta["method_file"]

        readings: dict[str, AnalyteReading] = {}
        for info in raw_headers:
            name = info.name
            conc_unit = conc_units_by_name.get(name) or "ng/mL"
            r_raw = raw_int.get(r_idx, {}).get(name, ValueWithFlag(unit=info.unit or "cps", flag=ReadingFlag.MISSING))
            r_raw_rsd = raw_rsd.get(r_idx, {}).get(name, ValueWithFlag(unit="fraction", flag=ReadingFlag.MISSING))
            r_net = net_int.get(r_idx, {}).get(name, ValueWithFlag(unit=info.unit or "cps", flag=ReadingFlag.MISSING))
            r_net_rsd = net_rsd.get(r_idx, {}).get(name, ValueWithFlag(unit="fraction", flag=ReadingFlag.MISSING))
            r_conc = conc.get(r_idx, {}).get(name, ValueWithFlag(unit=conc_unit, flag=ReadingFlag.MISSING))
            r_conc_rsd = conc_rsd.get(r_idx, {}).get(name, ValueWithFlag(unit="fraction", flag=ReadingFlag.MISSING))
            r_unf = unfactored_conc.get(r_idx, {}).get(name, ValueWithFlag(unit=conc_unit, flag=ReadingFlag.MISSING))

            # Ensure RSD sheets carry explicit 'fraction' unit tag (DataManager exports decimal RSDs)
            if r_raw_rsd.unit is None:
                r_raw_rsd.unit = "fraction"
            if r_net_rsd.unit is None:
                r_net_rsd.unit = "fraction"
            if r_conc_rsd.unit is None:
                r_conc_rsd.unit = "fraction"

            readings[name] = AnalyteReading(
                analyte=name,
                gas_mode=info.gas_mode,
                raw_intensity=r_raw,
                raw_intensity_rsd=r_raw_rsd,
                net_intensity=r_net,
                net_intensity_rsd=r_net_rsd,
                concentration=r_conc,
                concentration_rsd=r_conc_rsd,
                unfactored_concentration=r_unf,
            )

        samples.append(
            SampleBlock(
                row_index=r_idx,
                sample_id=meta["sample_id"],
                r_flag=meta["r_flag"],
                acquisition_time=acq_dt,
                acquisition_time_raw=acq_raw,
                qc_status=meta["qc_status"],
                dataset_file=meta["dataset_file"],
                method_file=meta["method_file"],
                readings=readings,
                internal_standards=is_by_row.get(r_idx, {}),
            )
        )

    metadata = RunMetadata(
        source_file=str(file_path),
        detector_mode=_infer_detector_mode(file_path),
        method_file=method_file,
        sha256=digest,
        sheet_names=sheet_names,
        file_hashes=[
            FileHashRecord(
                path=str(file_path),
                filename=file_path.name,
                sha256=digest,
                size_bytes=file_path.stat().st_size,
            )
        ],
    )

    return DataManagerRun(
        metadata=metadata,
        analytes=raw_headers,
        internal_standard_names=is_names,
        samples=samples,
        qc_rows=qc_rows,
        calibration_curves=cal_curves,
        warnings=warnings,
        saturation_counts=saturation_counts,
    )
