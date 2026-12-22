"""Project bundle orchestrator producing the single approved deliverable .zip."""

from __future__ import annotations

import tempfile
import zipfile
from pathlib import Path
from typing import Mapping, Sequence

from . import __version__
from .audit import AuditLog, generate_manifest, save_manifest
from .calc import calculate_pql, calculate_rl, convert_unit
from .equipment import EquipmentRegistry
from .mode_select import select_duplicate_modes
from .models import extract_element_symbol
from .parsers import parse_balance_dat, parse_datamanager_xls
from .prep import DirectLiquid, GravimetricDigest, PrepPipeline, VolumetricDilution
from .qc import QCProfile, evaluate_run_qc
from .reports.excel_report import (
    SampleAnalyteResult,
    write_customer_report_xlsx,
    write_qc_uncertainty_xlsx,
)
from .reports.pdf_experimental import parse_instrument_pdfs, write_experimental_pdf
from .sigfigs import ROUND_HALF_UP
from .uncertainty import compute_uncertainty_budget
from .units import select_adaptive_unit


def build_project_bundle(
    output_zip_path: str | Path,
    *,
    project_id: str,
    datamanager_xls: str | Path,
    conditions_pdf: str | Path | None = None,
    qm_pdf: str | Path | None = None,
    balance_dat: str | Path | None = None,
    sample_prefix: str | None = None,
    target_unit: str = "ng/g",
    stock_id: str = "IV-ICPMS-71A",
    stock_ids: Sequence[str] | None = None,
    analyte_stock_map: Mapping[str, str] | None = None,
    global_unit_override: str | None = None,
    analyte_unit_overrides: Mapping[str, str] | None = None,
    adaptive_units: bool = False,
    qc_profile: QCProfile | None = None,
    registry: EquipmentRegistry | None = None,
    audit_log: AuditLog | None = None,
    unc_rounding: str = ROUND_HALF_UP,
    k_factor: float = 2.0,
) -> Path:
    """Build the complete single approved project .zip bundle."""
    out_zip = Path(output_zip_path)
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    prof = qc_profile or QCProfile()
    reg = registry or EquipmentRegistry.with_defaults()
    log = audit_log or AuditLog(project_id=project_id)

    effective_stocks = [s for s in (stock_ids or []) if s] or [stock_id]
    primary_stock = effective_stocks[0]
    stock_map = dict(analyte_stock_map or {})
    unit_overrides = dict(analyte_unit_overrides or {})

    # Determine effective global override (preserve Phase 3 backward compatibility when adaptive_units=False)
    eff_global_override: str | None = global_unit_override
    if eff_global_override is None and not adaptive_units and (target_unit or "auto").strip().lower() != "auto":
        eff_global_override = target_unit

    dm_path = Path(datamanager_xls)
    run = parse_datamanager_xls(dm_path)
    qc_eval = evaluate_run_qc(run, prof)
    mode_selections = select_duplicate_modes(run)
    meta = parse_instrument_pdfs(conditions_pdf=conditions_pdf, qm_pdf=qm_pdf)

    bal_log = parse_balance_dat(balance_dat) if balance_dat and Path(balance_dat).exists() else None

    # Determine PQL per analyte from warmup blanks + lowest cal standard (any 71[A-Z]-* stock)
    warmup_samples = [s for s in run.samples if s.sample_id.strip().lower().startswith("warmup")]
    pql_by_analyte: dict[str, float] = {}
    for analyte in run.analyte_names:
        low_c, low_i = None, None
        for s in run.samples:
            sid = s.sample_id.strip()
            if len(sid) >= 4 and sid[:2].upper() == "71" and sid[2].isalpha() and sid[3] == "-":
                try:
                    c = float(sid.split("-", 1)[1])
                except ValueError:
                    continue
                rv = s.readings[analyte].raw_intensity.value
                if c > 0 and rv is not None and rv > 0 and (low_c is None or c < low_c):
                    low_c, low_i = c, rv
        w_vals = [
            s.readings[analyte].raw_intensity.value
            for s in warmup_samples
            if s.readings[analyte].raw_intensity.value is not None
        ]
        if len(w_vals) >= 2 and low_c is not None and low_i is not None:
            pql_by_analyte[analyte] = calculate_pql(w_vals, low_c, low_i)

    # Select customer samples
    pfx = sample_prefix or f"{project_id}-"
    customer_samples = [s for s in run.samples if s.sample_id.startswith(pfx)]
    if not customer_samples:
        customer_samples = [
            s for s in run.samples
            if not s.sample_id.strip().lower().startswith(("warmup", "cal", "blank", "71a", "71b", "71c", "71d"))
        ]

    # Exclude losing duplicate gas modes
    excluded_modes: set[str] = set()
    for sel in mode_selections.values():
        for cand in sel.candidates:
            if cand.analyte_name != sel.selected:
                excluded_modes.add(cand.analyte_name)
    report_analytes = [a for a in run.analyte_names if a not in excluded_modes]

    input_files: list[Path] = [dm_path]
    if conditions_pdf and Path(conditions_pdf).exists():
        input_files.append(Path(conditions_pdf))
    if qm_pdf and Path(qm_pdf).exists():
        input_files.append(Path(qm_pdf))
    if balance_dat and Path(balance_dat).exists():
        input_files.append(Path(balance_dat))

    dry_entries = bal_log.by_stage.get("Dry Sample", []) if bal_log else []
    dig_entries = bal_log.by_stage.get("Digest", []) if bal_log else []
    aliq_entries = bal_log.by_stage.get("Aliquot 1 mL", []) if bal_log else []

    # Precompute sample prep pipelines and base-unit values for adaptive SI unit voting
    sample_pipes: list[PrepPipeline] = []
    sample_preps = []
    for idx in range(len(customer_samples)):
        if bal_log and idx < len(dry_entries) and idx < len(dig_entries) and idx < len(aliq_entries):
            pipe = PrepPipeline([
                GravimetricDigest(
                    dry_sample_mass_g=dry_entries[idx].net_g,
                    digest_mass_g=dig_entries[idx].net_g,
                    aliquot_mass_g=aliq_entries[idx].net_g,
                    aliquot_vol_ml=1.0,
                ),
                VolumetricDilution(aliquot_vol_ml=1.0, final_vol_ml=10.0),
            ])
        else:
            pipe = PrepPipeline([DirectLiquid(1.0)])
        sample_pipes.append(pipe)
        sample_preps.append(pipe.compute())

    # Select ONE reporting unit per analyte column (strictly no mixed units per column)
    selected_unit_by_analyte: dict[str, str] = {}
    selected_unit_summary: dict[str, str] = {}
    for analyte in report_analytes:
        sym = extract_element_symbol(analyte)
        a_override = unit_overrides.get(analyte) or unit_overrides.get(sym)
        base_unit = "ng/g" if (sample_preps and sample_preps[0].unit == "mL/g") else "ng/mL"
        pql = pql_by_analyte.get(analyte)
        rl_base_list: list[float] = []
        vals_base: list[float | None] = []
        for idx, sample in enumerate(customer_samples):
            reading = sample.readings[analyte]
            prep_res = sample_preps[idx]
            if pql is not None:
                rl_base_list.append(calculate_rl(pql, prep_res.factor))
            if reading.is_saturated or reading.concentration.value is None:
                vals_base.append(None)
            else:
                vals_base.append(reading.concentration.value * prep_res.factor)
        rep_rl = rl_base_list[0] if rl_base_list else None
        sel_u = select_adaptive_unit(
            vals_base,
            base_unit,
            rl_base=rep_rl,
            global_override=eff_global_override,
            analyte_override=a_override,
        )
        selected_unit_by_analyte[analyte] = sel_u.unit
        selected_unit_summary[sym] = sel_u.unit

    # Build final SampleAnalyteResult entries in each analyte's single chosen unit
    results: list[SampleAnalyteResult] = []
    for idx, sample in enumerate(customer_samples):
        pipe = sample_pipes[idx]
        prep_res = sample_preps[idx]
        base_unit = "ng/g" if prep_res.unit == "mL/g" else "ng/mL"

        for analyte in report_analytes:
            sym = extract_element_symbol(analyte)
            col_unit = selected_unit_by_analyte[analyte]
            reading = sample.readings[analyte]
            pql = pql_by_analyte.get(analyte)
            rl_base = calculate_rl(pql, prep_res.factor) if pql is not None else None
            rl_target = convert_unit(rl_base, base_unit, col_unit) if rl_base is not None else None

            if reading.is_saturated:
                results.append(
                    SampleAnalyteResult(
                        sample_id=sample.sample_id,
                        analyte=analyte,
                        value=None,
                        budget=None,
                        unit=col_unit,
                        rl=rl_target,
                        is_saturated=True,
                    )
                )
                continue

            inst_conc = reading.concentration.value
            if inst_conc is None:
                results.append(
                    SampleAnalyteResult(
                        sample_id=sample.sample_id,
                        analyte=analyte,
                        value=None,
                        budget=None,
                        unit=col_unit,
                        rl=rl_target,
                    )
                )
                continue

            val_base = inst_conc * prep_res.factor
            val_target = convert_unit(val_base, base_unit, col_unit)
            rsd_frac = reading.concentration_rsd.value or 0.0
            is_brl = (rl_target is not None and val_target < rl_target)
            mapped_stock = stock_map.get(analyte) or stock_map.get(sym) or primary_stock
            budget = compute_uncertainty_budget(
                val_target,
                col_unit,
                replicate_rsd_fraction=rsd_frac,
                registry=reg,
                stock_id=mapped_stock,
                stock_ids=effective_stocks,
                prep_pipeline=pipe,
                k_factor=k_factor,
            )
            results.append(
                SampleAnalyteResult(
                    sample_id=sample.sample_id,
                    analyte=analyte,
                    value=val_target,
                    budget=budget,
                    unit=col_unit,
                    rl=rl_target,
                    is_below_rl=is_brl,
                )
            )

    stock_statuses = {
        sid: (reg.get(sid).status if reg.get(sid) else "default_unverified")
        for sid in effective_stocks
    }
    unverified_ids = [item.item_id for item in reg.list_unverified()]
    eq_status = "default_unverified" if unverified_ids else "verified"
    prep_desc = (
        "3-stage gravimetric acid digestion followed by 1:10 volumetric dilution."
        if bal_log
        else "Direct liquid introduction (1:1 dilution factor; aqueous matrix)."
    )
    qc_summary = (
        f"Profile={prof.name}; PASS={qc_eval.pass_count}, "
        f"WARN={qc_eval.warn_count}, FAIL={qc_eval.fail_count}."
    )

    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        report_xlsx = write_customer_report_xlsx(
            td / f"{project_id}_Report.xlsx",
            project_id=project_id,
            analytes=report_analytes,
            results=results,
            sample_order=[s.sample_id for s in customer_samples],
            unc_rounding=unc_rounding,
            notes=[
                f"Expanded uncertainty reported as k = {k_factor:g}.",
                f"Calibration stocks: {', '.join(effective_stocks)}.",
                f"Equipment certificate status: {eq_status}.",
                f"QC summary: {qc_summary}",
            ],
        )
        internal_xlsx = write_qc_uncertainty_xlsx(
            td / f"{project_id}_QC_Uncertainty_Summary.xlsx",
            project_id=project_id,
            results=results,
            qc_eval=qc_eval,
            mode_selections=mode_selections,
        )
        exp_pdf = write_experimental_pdf(
            td / f"{project_id}_Experimental.pdf",
            project_id=project_id,
            meta=meta,
            prep_summary=prep_desc,
            calibration_stocks=effective_stocks,
            stock_statuses=stock_statuses,
            selected_units=selected_unit_summary,
            k_factor=k_factor,
            sigfig_rounding_mode=unc_rounding,
            equipment_status=eq_status,
            qc_summary=qc_summary,
        )
        audit_path = td / "audit_log.json"
        log.save(audit_path)

        manifest_dict = generate_manifest(
            project_id=project_id,
            software_version=__version__,
            input_files=input_files,
            output_files=[report_xlsx, exp_pdf, internal_xlsx, audit_path],
            qc_profile_name=prof.name,
            equipment_unverified_ids=unverified_ids,
            sigfig_rounding_mode=unc_rounding,
            calibration_stocks=effective_stocks,
            selected_units=selected_unit_summary,
        )
        manifest_path = td / "manifest.json"
        save_manifest(manifest_dict, manifest_path)

        with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for f in (report_xlsx, exp_pdf, internal_xlsx, audit_path, manifest_path):
                zf.write(f, arcname=f.name)

    return out_zip.resolve()
