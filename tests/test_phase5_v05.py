"""Phase 5 (v0.5.0) automated tests: 27-039 archive, multi-stock, and adaptive SI units."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path

import openpyxl
from pypdf import PdfReader

from icpms_proc import (
    EquipmentRegistry,
    build_project_bundle,
    classify_sample,
    compute_uncertainty_budget,
    parse_comprehensive_csv,
    parse_datamanager_xls,
    select_adaptive_unit,
)
from icpms_proc.storage import SQLiteStore
from icpms_proc.web.service import ProjectService


def _find_fixtures_root() -> Path:
    env = os.environ.get("ICPMS_FIXTURES_DIR")
    if env:
        return Path(env)
    candidate = Path(__file__).resolve().parent.parent.parent / "fixtures"
    if candidate.exists():
        return candidate
    raise FileNotFoundError(
        "Fixture directory not found. Set ICPMS_FIXTURES_DIR to the folder containing 27-039/."
    )


FIXTURES = _find_fixtures_root()
DIR_27_039 = FIXTURES / "27-039" / "27-039"


class TestAdaptiveSIUnits(unittest.TestCase):
    def test_step_up_majority_vote_tie_break_and_below_rl(self) -> None:
        # 1. > 1000 ng/mL steps up to µg/mL
        res_hi = select_adaptive_unit([2500.0, 4200.0, 12000.0], "ng/mL")
        self.assertEqual(res_hi.unit, "µg/mL")
        self.assertEqual(res_hi.source, "adaptive")

        # 2. Ultra-trace (< 1 ng/mL) steps down to pg/mL
        res_lo = select_adaptive_unit([0.005, 0.012, 0.045], "ng/mL")
        self.assertEqual(res_lo.unit, "pg/mL")

        # 3. Majority vote picks single column unit (no mixed units)
        res_maj = select_adaptive_unit([5.0, 10.0, 20.0, 5000.0], "ng/mL")
        self.assertEqual(res_maj.unit, "ng/mL")
        self.assertEqual(res_maj.vote_counts["ng/mL"], 3)
        self.assertEqual(res_maj.vote_counts["µg/mL"], 1)

        # 4. Exact tie breaks toward HIGHER SI unit
        res_tie = select_adaptive_unit([5.0, 10.0, 2500.0, 5000.0], "ng/mL")
        self.assertEqual(res_tie.unit, "µg/mL")

        # 5. All samples below RL fallback picks cleanest RL unit
        res_brl = select_adaptive_unit([0.01, 0.02], "ng/mL", rl_base=0.05)
        self.assertEqual(res_brl.unit, "pg/mL")
        self.assertEqual(res_brl.source, "fallback_rl")

        # 6. Global override beats adaptive; per-analyte override beats global
        res_g = select_adaptive_unit([2500.0, 4200.0], "ng/mL", global_override="ng/mL")
        self.assertEqual(res_g.unit, "ng/mL")
        self.assertEqual(res_g.source, "global_override")

        res_a = select_adaptive_unit(
            [2500.0, 4200.0],
            "ng/mL",
            global_override="ng/mL",
            analyte_override="mg/mL",
        )
        self.assertEqual(res_a.unit, "mg/mL")
        self.assertEqual(res_a.source, "analyte_override")

        # 7. Solid ladder supports wt% via manual override
        res_wt = select_adaptive_unit([1e7, 2e7], "ng/g", analyte_override="wt%")
        self.assertEqual(res_wt.unit, "wt%")


class Test27039AndMultiStock(unittest.TestCase):
    def test_27_039_parsing_and_71d_classification(self) -> None:
        rd = parse_datamanager_xls(DIR_27_039 / "27-039 DataD.xls")
        rp = parse_datamanager_xls(DIR_27_039 / "27-039 DataP.xls")
        self.assertEqual(rd.sample_count, 142)
        self.assertEqual(len(rd.analyte_names), 44)
        self.assertEqual(rp.saturation_counts["Raw Intensities"], 269)
        self.assertEqual(rd.saturation_counts["Raw Intensities"], 13)

        # 71D-* must classify as CAL_STD with stock_id='71D'
        c71d = classify_sample("71D-10")
        self.assertEqual(c71d.qc_type.value, "CAL_STD")
        self.assertEqual(c71d.stock_id, "71D")
        self.assertEqual(c71d.expected_conc, 10.0)

        # Verify uppercase .CSV parses cleanly
        csv_rep = parse_comprehensive_csv(DIR_27_039 / "27-039 71A, 71B, 71D CSV.CSV")
        self.assertEqual(len(csv_rep.blocks), 739)
        self.assertEqual(len(csv_rep.index), 739)
        self.assertEqual(csv_rep.pass_count, 6)
        self.assertEqual(csv_rep.warnings, [])

    def test_multi_stock_registry_storage_and_unit_override_audit(self) -> None:
        reg = EquipmentRegistry.with_defaults()
        for sid in ("IV-ICPMS-71A", "IV-ICPMS-71B", "IV-ICPMS-71C", "IV-ICPMS-71D", "MSLI-10PPM", "CMS-1", "MSHG10PPM"):
            self.assertIsNotNone(reg.get(sid), msg=f"Missing default stock {sid}")
            self.assertEqual(reg.get(sid).status, "default_unverified")

        budget = compute_uncertainty_budget(
            100.0,
            "ng/mL",
            replicate_rsd_fraction=0.02,
            registry=reg,
            stock_id="IV-ICPMS-71D",
            stock_ids=["IV-ICPMS-71A", "IV-ICPMS-71B", "IV-ICPMS-71D"],
        )
        self.assertEqual(budget.status, "default_unverified")

        with tempfile.TemporaryDirectory() as tmp:
            store = SQLiteStore(Path(tmp) / "v05.sqlite3")
            svc = ProjectService(store, Path(tmp) / "storage")
            svc.ingest_project_files(
                "27-039",
                {
                    "datamanager_xls": DIR_27_039 / "27-039 DataD.xls",
                    "conditions_pdf": DIR_27_039 / "27-039 Conditions.pdf",
                    "qm_pdf": DIR_27_039 / "27-039 QM.pdf",
                },
                prep_workflow="DirectLiquid",
                target_unit="auto",
                stock_ids=["IV-ICPMS-71A", "IV-ICPMS-71B", "IV-ICPMS-71D"],
                analyte_stock_map={"Ti": "IV-ICPMS-71B", "Sc": "IV-ICPMS-71D"},
            )
            proj = store.get_project("27-039")
            self.assertEqual(proj["stock_ids"], ["IV-ICPMS-71A", "IV-ICPMS-71B", "IV-ICPMS-71D"])
            self.assertEqual(proj["analyte_stock_map"]["Sc"], "IV-ICPMS-71D")

            # Log global and per-analyte unit overrides -> audit trail must remain valid
            store.record_unit_override("27-039", scope="global", new_unit="auto", analyst="A. Chemist", reason="Adaptive SI default.")
            store.record_unit_override("27-039", scope="Fe", new_unit="µg/mL", analyst="A. Chemist", reason="Client prefers µg/mL for Fe.")
            log = store.get_audit_log("27-039")
            self.assertTrue(log.verify_chain())
            self.assertTrue(any(e.action == "UNIT_OVERRIDE" and e.target == "unit:Fe" for e in log.entries))

            bundle = svc.build_bundle_zip("27-039")
            with zipfile.ZipFile(bundle, "r") as zf:
                manifest = json.loads(zf.read("manifest.json"))
                self.assertEqual(manifest["calibration_stocks"], ["IV-ICPMS-71A", "IV-ICPMS-71B", "IV-ICPMS-71D"])
                self.assertEqual(manifest["selected_units"]["Fe"], "µg/mL")
                # Verify Ca (high-conc) adapted up to µg/mL
                self.assertEqual(manifest["selected_units"]["Ca"], "µg/mL")

                # Verify single unit per analyte column in Report.xlsx (zero mixed units)
                rep_p = Path(tmp) / "27-039_Report.xlsx"
                rep_p.write_bytes(zf.read("27-039_Report.xlsx"))
                wb = openpyxl.load_workbook(rep_p)
                ws = wb["Results"]
                for col_start in range(2, ws.max_column + 1, 3):
                    units_in_col = {
                        ws.cell(r, col_start + 2).value
                        for r in range(5, ws.max_row + 1)
                        if ws.cell(r, col_start + 2).value
                    }
                    self.assertLessEqual(len(units_in_col), 1)

                # Verify PDF lists all 3 stocks
                pdf_p = Path(tmp) / "27-039_Experimental.pdf"
                pdf_p.write_bytes(zf.read("27-039_Experimental.pdf"))
                pdf_txt = "\n".join((pg.extract_text() or "") for pg in PdfReader(str(pdf_p)).pages)
                for sid in ("IV-ICPMS-71A", "IV-ICPMS-71B", "IV-ICPMS-71D"):
                    self.assertIn(sid, pdf_txt)


if __name__ == "__main__":
    unittest.main()
