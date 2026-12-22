"""Framework-agnostic application services backing the icpms_proc web UI."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Mapping, Sequence

from ..bundle import build_project_bundle
from ..calc import sha256_file
from ..diagnostics import DiagnosticSummary, ReplicateDiagnostic, diagnose_high_rsd, summarize_diagnostics
from ..mode_select import ModeSelectionResult, select_duplicate_modes
from ..models import extract_element_symbol
from ..parsers import parse_comprehensive_csv, parse_datamanager_xls
from ..qc import QCProfile, evaluate_run_qc
from ..storage import SQLiteStore
from ..units import UnitSelectionResult, select_adaptive_unit


class ProjectService:
    """Orchestrates project ingest, QC, mode overrides, unit overrides, diagnostics, and bundle export."""

    def __init__(self, store: SQLiteStore, storage_dir: str | Path) -> None:
        self.store = store
        self.storage_dir = Path(storage_dir).expanduser().resolve()
        self.storage_dir.mkdir(parents=True, exist_ok=True)

    def _project_dir(self, project_id: str) -> Path:
        p = self.storage_dir / project_id
        p.mkdir(parents=True, exist_ok=True)
        return p

    def ingest_project_files(
        self,
        project_id: str,
        file_paths: Mapping[str, str | Path],
        *,
        prep_workflow: str = "DirectLiquid",
        target_unit: str = "auto",
        stock_id: str = "IV-ICPMS-71A",
        stock_ids: Sequence[str] | None = None,
        analyte_stock_map: Mapping[str, str] | None = None,
        global_unit_override: str = "auto",
        analyte_unit_overrides: Mapping[str, str] | None = None,
        sigfig_rounding: str = "ROUND_HALF_UP",
        k_factor: float = 2.0,
        qc_profile_name: str = "TAMU-EAL-Default",
    ) -> dict:
        """Save uploaded project files, compute SHA-256 hashes, and evaluate QC."""
        if "datamanager_xls" not in file_paths:
            raise ValueError("DataManager .xls file ('datamanager_xls') is required.")

        eff_stocks = list(stock_ids) if stock_ids else [stock_id]
        self.store.create_or_update_project(
            project_id,
            prep_workflow=prep_workflow,
            target_unit=target_unit,
            stock_id=eff_stocks[0],
            stock_ids=eff_stocks,
            analyte_stock_map=dict(analyte_stock_map or {}),
            global_unit_override=global_unit_override,
            analyte_unit_overrides=dict(analyte_unit_overrides or {}),
            sigfig_rounding=sigfig_rounding,
            k_factor=k_factor,
            qc_profile_name=qc_profile_name,
        )

        pdir = self._project_dir(project_id)
        for role, src in file_paths.items():
            src_path = Path(src)
            if not src_path.exists():
                continue
            dst = pdir / src_path.name
            if src_path.resolve() != dst.resolve():
                shutil.copy2(src_path, dst)
            self.store.add_project_file(
                project_id,
                role=role,
                filename=dst.name,
                stored_path=str(dst.resolve()),
                sha256=sha256_file(dst),
                size_bytes=dst.stat().st_size,
            )

        files = self.store.list_project_files(project_id)
        run = parse_datamanager_xls(files["datamanager_xls"]["stored_path"])
        qc_eval = evaluate_run_qc(run, QCProfile(name=qc_profile_name))
        self.store.replace_qc_findings(project_id, qc_eval.findings)
        return self.store.qc_summary_counts(project_id)

    def get_mode_selections(self, project_id: str) -> dict[str, ModeSelectionResult]:
        files = self.store.list_project_files(project_id)
        if "datamanager_xls" not in files:
            return {}
        run = parse_datamanager_xls(files["datamanager_xls"]["stored_path"])
        selections = select_duplicate_modes(run)
        overrides = self.store.list_mode_overrides(project_id)
        for key, ov in overrides.items():
            if key in selections:
                selections[key] = selections[key].apply_override(
                    new_mode=ov["new_mode"],
                    analyst=ov["analyst"],
                    reason=ov["reason"],
                    timestamp=ov["timestamp"],
                )
        return selections

    def get_unit_selections(self, project_id: str) -> dict[str, UnitSelectionResult]:
        proj = self.store.get_project(project_id)
        files = self.store.list_project_files(project_id)
        if proj is None or "datamanager_xls" not in files:
            return {}
        run = parse_datamanager_xls(files["datamanager_xls"]["stored_path"])
        base_unit = "ng/g" if proj.get("prep_workflow") == "GravimetricDigest" else "ng/mL"
        g_ov = proj.get("global_unit_override", "auto")
        a_ovs = proj.get("analyte_unit_overrides", {})
        customer_samples = [
            s for s in run.samples if s.sample_id.startswith(f"{project_id}-")
        ] or run.samples
        out: dict[str, UnitSelectionResult] = {}
        for analyte in run.analyte_names:
            sym = extract_element_symbol(analyte)
            vals = [
                s.readings[analyte].concentration.value
                for s in customer_samples
                if analyte in s.readings and not s.readings[analyte].is_saturated
            ]
            out[sym] = select_adaptive_unit(
                vals,
                base_unit,
                global_override=g_ov,
                analyte_override=a_ovs.get(sym) or a_ovs.get(analyte),
            )
        return out

    def get_high_rsd_diagnostics(
        self,
        project_id: str,
        *,
        rsd_threshold_pct: float = 50.0,
    ) -> list[ReplicateDiagnostic]:
        files = self.store.list_project_files(project_id)
        if "datamanager_xls" not in files or "comprehensive_csv" not in files:
            return []
        proj = self.store.get_project(project_id)
        prof = QCProfile(name=proj["qc_profile_name"]) if proj else QCProfile()
        run = parse_datamanager_xls(files["datamanager_xls"]["stored_path"])
        report = parse_comprehensive_csv(files["comprehensive_csv"]["stored_path"])
        return diagnose_high_rsd(run, report, rsd_threshold_pct=rsd_threshold_pct, profile=prof)

    def get_high_rsd_summary(
        self,
        project_id: str,
        *,
        rsd_threshold_pct: float = 50.0,
    ) -> DiagnosticSummary:
        return summarize_diagnostics(
            self.get_high_rsd_diagnostics(project_id, rsd_threshold_pct=rsd_threshold_pct)
        )

    def build_bundle_zip(self, project_id: str) -> Path:
        proj = self.store.get_project(project_id)
        if proj is None:
            raise KeyError(f"Unknown project_id: {project_id!r}")
        files = self.store.list_project_files(project_id)
        if "datamanager_xls" not in files:
            raise ValueError(f"Project {project_id!r} has no DataManager .xls uploaded.")

        out_zip = (self._project_dir(project_id) / f"{project_id}_bundle.zip").resolve()
        g_ov = proj.get("global_unit_override") or "auto"
        target_unit = proj.get("target_unit") or "auto"
        use_adaptive = (g_ov == "auto" or target_unit == "auto")
        dm_path = Path(files["datamanager_xls"]["stored_path"]).expanduser().resolve()
        if not dm_path.is_file():
            raise FileNotFoundError(f"Uploaded DataManager file not found: {dm_path}")

        def _opt_path(role: str) -> Path | None:
            if role not in files:
                return None
            p = Path(files[role]["stored_path"]).expanduser().resolve()
            return p if p.is_file() else None

        stock_id = proj.get("stock_id") or "IV-ICPMS-71A"
        raw_stocks = [s for s in (proj.get("stock_ids") or []) if s]
        eff_stocks = raw_stocks or [stock_id]

        build_project_bundle(
            out_zip,
            project_id=project_id,
            datamanager_xls=dm_path,
            conditions_pdf=_opt_path("conditions_pdf"),
            qm_pdf=_opt_path("qm_pdf"),
            balance_dat=_opt_path("balance_dat"),
            target_unit=target_unit,
            stock_id=stock_id,
            stock_ids=eff_stocks,
            analyte_stock_map=proj.get("analyte_stock_map") or {},
            global_unit_override=None if g_ov == "auto" else g_ov,
            analyte_unit_overrides=proj.get("analyte_unit_overrides") or {},
            adaptive_units=use_adaptive,
            qc_profile=QCProfile(name=proj.get("qc_profile_name") or "TAMU-EAL-Default"),
            registry=self.store.load_equipment_registry(),
            audit_log=self.store.get_audit_log(project_id),
            unc_rounding=proj.get("sigfig_rounding") or "ROUND_HALF_UP",
            k_factor=float(proj.get("k_factor") or 2.0),
        )
        return out_zip.resolve()
