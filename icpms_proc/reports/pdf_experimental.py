"""Auto-generated PDF experimental report populated directly from Conditions.pdf & QM.pdf."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


@dataclass
class ExperimentalMetadata:
    """Instrument and method metadata extracted from Syngistix Conditions.pdf & QM.pdf."""

    method_file: str = ""
    conditions_file: str = ""
    detector_mode: str = ""
    rf_power_w: str = ""
    plasma_gas_l_min: str = ""
    aux_gas_l_min: str = ""
    neb_gas_l_min: str = ""
    cell_gas_a_ml_min: str = ""
    cell_gas_b_ml_min: str = ""
    analog_stage_v: str = ""
    pulse_stage_v: str = ""
    sweeps_per_reading: str = ""
    readings_per_replicate: str = ""
    num_replicates: str = ""
    dwell_time: str = ""
    blank_subtraction: str = ""
    analytes: list[tuple[str, str, str, str]] = field(default_factory=list)  # (name, mass, mode, dwell)


def _extract_pdf_text(path: Path | None) -> str:
    if path is None or not path.exists():
        return ""
    reader = PdfReader(str(path))
    return "\n".join((pg.extract_text() or "") for pg in reader.pages)


def _search(pattern: str, text: str) -> str:
    m = re.search(pattern, text, re.IGNORECASE)
    return m.group(1).strip() if m else ""


def parse_instrument_pdfs(
    conditions_pdf: str | Path | None = None,
    qm_pdf: str | Path | None = None,
) -> ExperimentalMetadata:
    """Extract live instrument parameters from Syngistix Conditions.pdf and QM.pdf."""
    cond_txt = _extract_pdf_text(Path(conditions_pdf) if conditions_pdf else None)
    qm_txt = _extract_pdf_text(Path(qm_pdf) if qm_pdf else None)

    meta = ExperimentalMetadata(
        conditions_file=_search(r"File Name:\s*([^\n]+)", cond_txt),
        method_file=_search(r"File Name:\s*([^\n]+)", qm_txt),
        detector_mode=_search(r"Detector Mode:\s*([^\n]+)", qm_txt),
        rf_power_w=_search(r"ICP RF Power\s*([0-9.+-]+)", cond_txt),
        plasma_gas_l_min=_search(r"Plasma Gas Flow\s*([0-9.+-]+)", cond_txt),
        aux_gas_l_min=_search(r"Auxiliary Gas Flow\s*([0-9.+-]+)", cond_txt),
        neb_gas_l_min=_search(r"Nebulizer Gas Flow STD/KED \[NEB\]\s*([0-9.+-]+)", cond_txt),
        cell_gas_a_ml_min=_search(r"Ammonia DRC - Cell Gas A\s*([0-9.+-]+)", cond_txt),
        cell_gas_b_ml_min=_search(r"Helium KED - Cell Gas B\s*([0-9.+-]+)", cond_txt),
        analog_stage_v=_search(r"Analog Stage\s*([0-9.+-]+)", cond_txt),
        pulse_stage_v=_search(r"Pulse Stage\s*([0-9.+-]+)", cond_txt),
        sweeps_per_reading=_search(r"Sweeps/Reading:\s*(\d+)", qm_txt),
        readings_per_replicate=_search(r"Readings/Replicate:\s*(\d+)", qm_txt),
        num_replicates=_search(r"Number of Replicates:\s*(\d+)", qm_txt),
        blank_subtraction=_search(r"Blank Subtraction:\s*([^\n]+)", qm_txt),
    )

    # Parse analyte rows from QM.pdf: "<name> <mass> Peak Hopping <mca> <dwell> ms <mode> ..."
    row_re = re.compile(
        r"^([A-Za-z][A-Za-z0-9\s\(\)-]{0,18}?)\s+(\d+\.\d+)\s+Peak Hopping\s+\d+\s+([0-9.]+\s*ms)\s+(Standard|KED|DRC)",
        re.MULTILINE,
    )
    for m in row_re.finditer(qm_txt):
        meta.analytes.append((m.group(1).strip(), m.group(2), m.group(4), m.group(3)))
    if meta.analytes:
        meta.dwell_time = meta.analytes[0][3]

    return meta


def write_experimental_pdf(
    path: str | Path,
    *,
    project_id: str,
    meta: ExperimentalMetadata,
    prep_summary: str,
    calibration_stocks: Sequence[str],
    stock_statuses: dict[str, str] | None = None,
    selected_units: dict[str, str] | None = None,
    k_factor: float = 2.0,
    sigfig_rounding_mode: str = "ROUND_HALF_UP",
    equipment_status: str = "default_unverified",
    qc_summary: str = "",
) -> Path:
    """Generate a clean PDF experimental report directly from verified metadata."""
    out = Path(path)
    doc = SimpleDocTemplate(
        str(out),
        pagesize=letter,
        leftMargin=0.7 * inch,
        rightMargin=0.7 * inch,
        topMargin=0.65 * inch,
        bottomMargin=0.65 * inch,
        title=f"{project_id} ICP-MS Experimental Report",
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "TitleCustom",
        parent=styles["Heading1"],
        fontSize=15,
        textColor=colors.HexColor("#1F3A5F"),
        spaceAfter=4,
    )
    h2_style = ParagraphStyle(
        "H2Custom",
        parent=styles["Heading2"],
        fontSize=11,
        textColor=colors.HexColor("#1F3A5F"),
        spaceBefore=10,
        spaceAfter=4,
    )
    body_style = ParagraphStyle(
        "BodyCustom",
        parent=styles["Normal"],
        fontSize=9,
        leading=12.5,
        textColor=colors.HexColor("#1E293B"),
    )

    story = [
        Paragraph(f"Project {project_id} — ICP-MS Experimental Report", title_style),
        Paragraph(
            "PerkinElmer NexION 300D / Syngistix v3.4 (Auto-generated from instrument PDFs)",
            ParagraphStyle("Sub", parent=body_style, textColor=colors.HexColor("#64748B")),
        ),
        Spacer(1, 10),
    ]

    story.append(Paragraph("Instrument Conditions & Acquisition Parameters", h2_style))
    param_rows = [
        ["Parameter", "Value", "Parameter", "Value"],
        ["Method File", meta.method_file or "N/A", "Conditions File", meta.conditions_file or "N/A"],
        ["Detector Mode", meta.detector_mode or "N/A", "ICP RF Power (W)", meta.rf_power_w or "N/A"],
        ["Plasma Gas (L/min)", meta.plasma_gas_l_min or "N/A", "Aux Gas (L/min)", meta.aux_gas_l_min or "N/A"],
        ["Nebulizer Gas (L/min)", meta.neb_gas_l_min or "N/A", "Helium KED Gas B (mL/min)", meta.cell_gas_b_ml_min or "N/A"],
        ["Sweeps / Reading", meta.sweeps_per_reading or "N/A", "Readings / Replicate", meta.readings_per_replicate or "N/A"],
        ["Replicates", meta.num_replicates or "N/A", "Dwell Time", meta.dwell_time or "N/A"],
        ["Analog Stage (V)", meta.analog_stage_v or "N/A", "Pulse Stage (V)", meta.pulse_stage_v or "N/A"],
    ]
    t = Table(param_rows, colWidths=[1.55 * inch, 1.9 * inch, 1.65 * inch, 1.9 * inch])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F3A5F")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(t)

    if meta.analytes:
        story.append(Paragraph(f"Configured Analytes & Internal Standards ({len(meta.analytes)})", h2_style))
        a_rows = [["Analyte", "Exact Mass (amu)", "Gas Mode", "Dwell Time"]]
        for name, mass, mode, dwell in meta.analytes:
            a_rows.append([name, mass, mode, dwell])
        at = Table(a_rows, colWidths=[2.2 * inch, 1.6 * inch, 1.5 * inch, 1.7 * inch])
        at.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E9EFF5")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#1F3A5F")),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#CBD5E1")),
            ("TOPPADDING", (0, 0), (-1, -1), 2.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
        ]))
        story.append(at)

    story.append(Paragraph("Sample Preparation & Calibration", h2_style))
    story.append(Paragraph(prep_summary, body_style))
    story.append(Spacer(1, 4))
    if calibration_stocks:
        parts = [
            f"{s} ({stock_statuses.get(s, 'unknown')})" if stock_statuses else s
            for s in calibration_stocks
        ]
        stock_str = ", ".join(parts)
    else:
        stock_str = "N/A"
    story.append(Paragraph(f"<b>Calibration Stocks:</b> {stock_str}", body_style))
    if selected_units:
        unit_pairs = [f"{k}: {v}" for k, v in selected_units.items()]
        story.append(Spacer(1, 3))
        story.append(Paragraph("<b>Selected Reporting Units:</b> " + ", ".join(unit_pairs), body_style))
    if meta.blank_subtraction:
        story.append(Paragraph(f"<b>Blank Subtraction:</b> {meta.blank_subtraction}", body_style))

    story.append(Paragraph("Uncertainty Methodology, Rounding & QA/QC Status", h2_style))
    story.append(Paragraph(
        f"Combined standard uncertainties (u_c) are calculated via GUM Root-Sum-of-Squares (RSS) "
        f"propagation of replicate Type A RSD, calibration stock standard uncertainty, calibration fit, "
        f"sample preparation tolerances, and blank/recovery components where applicable. Expanded "
        f"uncertainty is reported as U = k * u_c with coverage factor k = {k_factor:g}.",
        body_style,
    ))
    story.append(Spacer(1, 4))
    story.append(Paragraph(
        f"<b>Significant Figures Policy:</b> 35-rule ({sigfig_rounding_mode} for uncertainty): "
        "2 significant digits when leading digits are 10–34; 1 significant digit when >= 35. "
        "Measured values are rounded to the exact same decimal place as the reported uncertainty.",
        body_style,
    ))
    story.append(Spacer(1, 4))
    story.append(Paragraph(
        f"<b>Equipment Certificate Status:</b> {equipment_status}. "
        + ("(Conservative unverified defaults applied; verify against active calibration certificates before accreditation release.)"
           if equipment_status == "default_unverified" else "(All referenced equipment certificates verified.)"),
        body_style,
    ))
    if qc_summary:
        story.append(Spacer(1, 4))
        story.append(Paragraph(f"<b>QC Evaluation Summary:</b> {qc_summary}", body_style))

    doc.build(story)
    return out
