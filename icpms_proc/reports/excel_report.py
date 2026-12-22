"""Formatted, copy/paste-friendly customer Excel report and internal QC/uncertainty workbook."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from ..calc import normalize_unit
from ..mode_select import ModeSelectionResult
from ..models import extract_element_symbol
from ..qc import QCEvaluation, QCSeverity
from ..sigfigs import ROUND_HALF_UP, apply_35_rule, format_below_rl
from ..uncertainty import UncertaintyBudget

_HEADER_FILL = PatternFill("solid", fgColor="1F3A5F")
_SUBHEADER_FILL = PatternFill("solid", fgColor="E9EFF5")
_ALT_ROW_FILL = PatternFill("solid", fgColor="F7F9FB")
_WARN_FILL = PatternFill("solid", fgColor="FFF4E0")
_FAIL_FILL = PatternFill("solid", fgColor="FDECEA")
_PASS_FILL = PatternFill("solid", fgColor="E8F5E9")
_HEADER_FONT = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
_TITLE_FONT = Font(name="Calibri", size=13, bold=True, color="1F3A5F")
_BODY_FONT = Font(name="Calibri", size=10, color="1A1A1A")
_BOLD_FONT = Font(name="Calibri", size=10, bold=True, color="1A1A1A")
_THIN = Side(border_style="thin", color="CBD5E1")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)


@dataclass
class SampleAnalyteResult:
    """Single unrounded sample × analyte result paired with its GUM budget and RL."""

    sample_id: str
    analyte: str
    value: float | None
    budget: UncertaintyBudget | None
    unit: str
    rl: float | None = None
    is_saturated: bool = False
    is_below_rl: bool = False


def _autofit_columns(ws, min_width: float = 9.0, max_width: float = 34.0) -> None:
    for col_idx in range(1, ws.max_column + 1):
        letter = get_column_letter(col_idx)
        max_len = 0
        for row_idx in range(1, min(ws.max_row, 200) + 1):
            val = ws.cell(row_idx, col_idx).value
            if val is not None:
                max_len = max(max_len, len(str(val)))
        ws.column_dimensions[letter].width = min(max_width, max(min_width, max_len + 2.5))


def write_customer_report_xlsx(
    path: str | Path,
    *,
    project_id: str,
    analytes: Sequence[str],
    results: Sequence[SampleAnalyteResult],
    sample_order: Sequence[str],
    unc_rounding: str = ROUND_HALF_UP,
    notes: Sequence[str] | None = None,
) -> Path:
    """Write a clean, copy/paste-friendly customer Excel report using the 35-rule."""
    out = Path(path)
    wb = Workbook()
    ws = wb.active
    ws.title = "Results"
    ws.views.sheetView[0].showGridLines = True

    # Title banner
    ws.cell(1, 1, f"{project_id} — ICP-MS Analytical Results (Expanded Uncertainty, k = 2)").font = _TITLE_FONT
    ws.cell(2, 1, "Rounded per 35-rule (2 sig. figs. for uncertainty leading digits 10–34; 1 sig. fig. for >= 35). Copy/paste friendly values.").font = Font(name="Calibri", size=9, italic=True, color="475569")

    header_row = 4
    ws.cell(header_row, 1, "Sample ID")
    col = 2
    for analyte in analytes:
        display_symbol = extract_element_symbol(analyte)
        ws.cell(header_row, col, display_symbol)
        ws.cell(header_row, col + 1, "± U (k=2)")
        ws.cell(header_row, col + 2, "Units")
        col += 3

    for c in range(1, col):
        cell = ws.cell(header_row, c)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = _BORDER
    ws.row_dimensions[header_row].height = 22

    # Index results by (sample_id, analyte)
    lookup: dict[tuple[str, str], SampleAnalyteResult] = {
        (r.sample_id, r.analyte): r for r in results
    }

    for row_offset, sid in enumerate(sample_order):
        r_idx = header_row + 1 + row_offset
        fill = _ALT_ROW_FILL if row_offset % 2 == 1 else None
        id_cell = ws.cell(r_idx, 1, sid)
        id_cell.font = _BOLD_FONT
        id_cell.border = _BORDER
        id_cell.alignment = Alignment(horizontal="left", vertical="center")
        if fill:
            id_cell.fill = fill

        c_ptr = 2
        for analyte in analytes:
            item = lookup.get((sid, analyte))
            v_cell = ws.cell(r_idx, c_ptr)
            u_cell = ws.cell(r_idx, c_ptr + 1)
            unit_cell = ws.cell(r_idx, c_ptr + 2)

            if item is None:
                v_cell.value = "N/A"
                u_cell.value = "-"
                unit_cell.value = ""
            elif item.is_saturated:
                v_cell.value = "S"
                u_cell.value = "-"
                unit_cell.value = normalize_unit(item.unit)
                v_cell.fill = _WARN_FILL
            elif item.is_below_rl or (item.value is not None and item.rl is not None and item.value < item.rl):
                fmt = format_below_rl(item.rl)
                v_cell.value = fmt.value_str
                u_cell.value = fmt.unc_str
                unit_cell.value = normalize_unit(item.unit)
                v_cell.number_format = "@"
            elif item.value is not None and item.budget is not None:
                fmt = apply_35_rule(item.value, item.budget.abs_expanded_u, unc_rounding=unc_rounding)
                # Write numeric values with exact matching Excel number formats so copy/paste stays clean
                v_cell.value = float(fmt.value_str)
                v_cell.number_format = fmt.excel_number_format
                u_cell.value = float(fmt.unc_str)
                u_cell.number_format = fmt.excel_number_format
                unit_cell.value = normalize_unit(item.unit)
            else:
                v_cell.value = "N/A"
                u_cell.value = "-"
                unit_cell.value = normalize_unit(item.unit)

            for cell, align_h in ((v_cell, "right"), (u_cell, "right"), (unit_cell, "center")):
                cell.font = _BODY_FONT
                cell.border = _BORDER
                cell.alignment = Alignment(horizontal=align_h, vertical="center")
                if fill and cell.fill.fill_type is None:
                    cell.fill = fill
            c_ptr += 3

    if notes:
        note_row = header_row + len(sample_order) + 2
        ws.cell(note_row, 1, "Notes:").font = _BOLD_FONT
        for i, note in enumerate(notes, start=1):
            ws.cell(note_row + i, 1, f"• {note}").font = Font(name="Calibri", size=9, color="475569")

    ws.freeze_panes = "B5"
    _autofit_columns(ws)
    wb.save(out)
    return out


def write_qc_uncertainty_xlsx(
    path: str | Path,
    *,
    project_id: str,
    results: Sequence[SampleAnalyteResult],
    qc_eval: QCEvaluation,
    mode_selections: dict[str, ModeSelectionResult] | None = None,
) -> Path:
    """Write internal audit workbook with unrounded numbers, variance breakdown, mode scores, and QC findings."""
    out = Path(path)
    wb = Workbook()

    # Sheet 1: Unrounded Uncertainty Budget
    ws_u = wb.active
    ws_u.title = "Uncertainty Budget"
    u_headers = [
        "Sample ID", "Analyte", "Value (unrounded)", "Unit", "RL",
        "u_c (rel %)", "U (k=2, abs)", "U (k=2, rel %)",
        "Dominant Contributor", "Cert Status", "Flag",
    ]
    for c, h in enumerate(u_headers, start=1):
        cell = ws_u.cell(1, c, h)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center")
        cell.border = _BORDER

    for r_idx, item in enumerate(results, start=2):
        b = item.budget
        flag = "PULSE_SATURATED" if item.is_saturated else ("BELOW_RL" if item.is_below_rl else "OK")
        row_vals = [
            item.sample_id,
            item.analyte,
            item.value,
            normalize_unit(item.unit),
            item.rl,
            (b.rel_u_c * 100.0) if b else None,
            b.abs_expanded_u if b else None,
            (b.rel_expanded_u * 100.0) if b else None,
            b.dominant_contributor if b else "",
            b.status if b else "",
            flag,
        ]
        for c, v in enumerate(row_vals, start=1):
            cell = ws_u.cell(r_idx, c, v)
            cell.font = _BODY_FONT
            cell.border = _BORDER
    ws_u.freeze_panes = "A2"
    _autofit_columns(ws_u)

    # Sheet 2: QC Findings
    ws_q = wb.create_sheet("QC Findings")
    q_headers = ["Rule", "Severity", "Sample ID", "Analyte", "Measured Value", "Limit", "Message"]
    for c, h in enumerate(q_headers, start=1):
        cell = ws_q.cell(1, c, h)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center")
        cell.border = _BORDER

    for r_idx, f in enumerate(qc_eval.findings, start=2):
        vals = [f.rule, f.severity.value, f.sample_id, f.analyte, f.measured_value, f.limit, f.message]
        for c, v in enumerate(vals, start=1):
            cell = ws_q.cell(r_idx, c, v)
            cell.font = _BODY_FONT
            cell.border = _BORDER
            if c == 2:
                if f.severity == QCSeverity.PASS:
                    cell.fill = _PASS_FILL
                elif f.severity == QCSeverity.WARN:
                    cell.fill = _WARN_FILL
                elif f.severity == QCSeverity.FAIL:
                    cell.fill = _FAIL_FILL
    ws_q.freeze_panes = "A2"
    _autofit_columns(ws_q, max_width=64.0)

    # Sheet 3: Mode Selection
    if mode_selections:
        ws_m = wb.create_sheet("Mode Selection")
        m_headers = [
            "Element/Isotope", "Candidate", "Gas Mode", "Total Score",
            "Warmup Mean (cps)", "PQL (ng/mL)", "Sat Count", "R^2",
            "IS RSD %", "Selected", "Override Analyst", "Reason",
        ]
        for c, h in enumerate(m_headers, start=1):
            cell = ws_m.cell(1, c, h)
            cell.fill = _HEADER_FILL
            cell.font = _HEADER_FONT
            cell.alignment = Alignment(horizontal="center")
            cell.border = _BORDER
        r_idx = 2
        for key, sel in mode_selections.items():
            for cand in sel.candidates:
                vals = [
                    key,
                    cand.analyte_name,
                    cand.gas_mode.value,
                    cand.total_score,
                    cand.warmup_mean_cps,
                    cand.pql_ng_ml,
                    cand.saturation_count,
                    cand.r_squared,
                    cand.is_rsd_pct,
                    "YES" if cand.analyte_name == sel.selected else "NO",
                    sel.override.analyst if sel.override else "",
                    sel.reason if cand.analyte_name == sel.selected else "",
                ]
                for c, v in enumerate(vals, start=1):
                    cell = ws_m.cell(r_idx, c, v)
                    cell.font = _BODY_FONT
                    cell.border = _BORDER
                r_idx += 1
        ws_m.freeze_panes = "A2"
        _autofit_columns(ws_m, max_width=56.0)

    wb.save(out)
    return out
