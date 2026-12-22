"""Phase 3 automated verification suite for icpms_proc.

Tests the 35-rule Decimal formatter, GUM RSS uncertainty budgets wired to
EquipmentRegistry, SHA-256 chained AuditLog, PDF experimental report extraction,
and full end-to-end project .zip bundle generation on 26-154 and 27-028.
"""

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
    AuditLog,
    EquipmentRegistry,
    GravimetricDigest,
    PrepPipeline,
    ROUND_HALF_UP,
    ROUND_UP,
    VolumetricDilution,
    apply_35_rule,
    build_project_bundle,
    compute_uncertainty_budget,
    extract_element_symbol,
    format_below_rl,
    parse_instrument_pdfs,
)


def _find_fixtures_root() -> Path:
    env = os.environ.get("ICPMS_FIXTURES_DIR")
    if env:
        return Path(env)
    candidate = Path(__file__).resolve().parent.parent.parent / "fixtures"
    if candidate.exists():
        return candidate
    raise FileNotFoundError(
        "Fixture directory not found. Set ICPMS_FIXTURES_DIR to the folder containing 26-154/ and 27-028/."
    )


FIXTURES = _find_fixtures_root()
DIR_26_154 = FIXTURES / "26-154" / "26-154"
DIR_27_028 = FIXTURES / "27-028" / "27-028"


class TestSigFigs35Rule(unittest.TestCase):
    def test_exact_35_rule_boundaries(self) -> None:
        cases = [
            # (value, unc, expected_val, expected_unc, expected_sigfigs)
            (1.20, 0.05, "1.20", "0.05", 1),        # leading 50 >= 35 -> 1 sig fig
            (12.34, 0.34, "12.34", "0.34", 2),      # leading 34 < 35 -> 2 sig figs
            (12.34, 0.35, "12.3", "0.4", 1),        # leading 35 >= 35 -> 1 sig fig
            (12.34, 0.349, "12.3", "0.4", 1),       # 0.349 -> 0.35 carry -> re-check -> 0.4
            (1234, 34, "1234", "34", 2),            # integer 34 < 35
            (1234, 35, "1230", "40", 1),            # integer 35 >= 35
            (1.2345, 0.0034, "1.2345", "0.0034", 2),
            (1.2345, 0.0035, "1.235", "0.004", 1),
            (10.0, 0.99, "10.0", "1.0", 1),           # 99 >= 35 -> 1 sig fig
            (10.0, 0.10, "10.00", "0.10", 2),       # leading 10 < 35 -> 2 sig figs
            (1.234, 0.0996, "1.23", "0.10", 2),     # carry 0.0996 -> 0.10 (leading 10 < 35)
            (-12.34, 0.35, "-12.3", "0.4", 1),      # negative measurand
        ]
        for val, unc, exp_v, exp_u, exp_sf in cases:
            res = apply_35_rule(val, unc, unc_rounding=ROUND_HALF_UP)
            self.assertEqual(res.value_str, exp_v, msg=f"value mismatch for ({val}, {unc})")
            self.assertEqual(res.unc_str, exp_u, msg=f"unc mismatch for ({val}, {unc})")
            self.assertEqual(res.unc_sig_figs, exp_sf, msg=f"sigfig mismatch for ({val}, {unc})")

    def test_conservative_round_up_vs_half_up(self) -> None:
        half = apply_35_rule(12.34, 0.312, unc_rounding=ROUND_HALF_UP)
        up = apply_35_rule(12.34, 0.312, unc_rounding=ROUND_UP)
        self.assertEqual(half.unc_str, "0.31")
        self.assertEqual(up.unc_str, "0.32")

    def test_below_rl_and_special_values(self) -> None:
        brl = format_below_rl(0.0433)
        self.assertEqual(brl.value_str, "< 0.044")
        self.assertEqual(brl.unc_str, "-")
        self.assertTrue(brl.below_rl)
        self.assertEqual(apply_35_rule(None, 0.1).value_str, "N/A")
        self.assertEqual(apply_35_rule(float("nan"), 0.1).value_str, "N/A")
        self.assertEqual(apply_35_rule(5.0, 0.0).unc_str, "0")


class TestUncertaintyAndAudit(unittest.TestCase):
    def test_gum_budget_sums_to_100_pct_and_flags_unverified(self) -> None:
        reg = EquipmentRegistry.with_defaults()
        pipe = PrepPipeline([
            GravimetricDigest(dry_sample_mass_g=0.06014, digest_mass_g=10.51185, aliquot_mass_g=1.05630),
            VolumetricDilution(aliquot_vol_ml=1.0, final_vol_ml=10.0),
        ])
        budget = compute_uncertainty_budget(
            139.37,
            "ng/g",
            replicate_rsd_fraction=0.025,
            registry=reg,
            stock_id="IV-ICPMS-71B",
            prep_pipeline=pipe,
            blank_abs_sd=0.5,
            recovery_rel_unc=0.02,
            k_factor=2.0,
        )
        total_pct = sum(c.variance_pct for c in budget.components)
        self.assertAlmostEqual(total_pct, 100.0, places=6)
        self.assertEqual(budget.status, "default_unverified")
        self.assertAlmostEqual(budget.abs_expanded_u, 2.0 * budget.abs_u_c, places=9)

    def test_audit_log_hash_chain(self) -> None:
        log = AuditLog(project_id="27-028")
        log.append(
            analyst="A. Chemist",
            action="MODE_OVERRIDE",
            target="Zn 66",
            old_value="Zn -1 66 Helium KED",
            new_value="Zn 66",
            reason="Continuity with prior study.",
        )
        log.append(
            analyst="A. Chemist",
            action="PROJECT_APPROVAL",
            target="27-028",
            old_value="draft",
            new_value="approved",
            reason="Reviewed QC and uncertainty budgets.",
        )
        self.assertTrue(log.verify_chain())


class TestPhase3Bundles(unittest.TestCase):
    def test_pdf_metadata_extraction_no_mo_drift(self) -> None:
        meta27 = parse_instrument_pdfs(
            DIR_27_028 / "27-028 Conditions.pdf",
            DIR_27_028 / "27-028 QM.pdf",
        )
        self.assertEqual(meta27.rf_power_w, "1600.00")
        self.assertEqual(meta27.detector_mode, "Dual")
        self.assertEqual(meta27.num_replicates, "5")
        self.assertTrue(any(a[0] == "Zn -1" and a[2] == "KED" for a in meta27.analytes))
        self.assertFalse(any(a[0] == "Mo" for a in meta27.analytes))

    def test_full_bundle_generation_26_154_and_27_028(self) -> None:
        configs = [
            ("26-154", DIR_26_154 / "26-154 DataP.xls", DIR_26_154 / "26-154 Conditions.pdf",
             DIR_26_154 / "26-154 QM.pdf", DIR_26_154 / "26-154.dat", "ng/g", "IV-ICPMS-71B"),
            ("27-028", DIR_27_028 / "27-028 DataD.xls", DIR_27_028 / "27-028 Conditions.pdf",
             DIR_27_028 / "27-028 QM.pdf", None, "ng/mL", "IV-ICPMS-71A"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for proj, dm, cond, qm, dat, unit, stock in configs:
                out_zip = Path(tmp) / f"{proj}_bundle.zip"
                build_project_bundle(
                    out_zip,
                    project_id=proj,
                    datamanager_xls=dm,
                    conditions_pdf=cond,
                    qm_pdf=qm,
                    balance_dat=dat,
                    target_unit=unit,
                    stock_id=stock,
                )
                self.assertTrue(out_zip.exists())
                with zipfile.ZipFile(out_zip, "r") as zf:
                    names = set(zf.namelist())
                    expected = {
                        f"{proj}_Report.xlsx",
                        f"{proj}_Experimental.pdf",
                        f"{proj}_QC_Uncertainty_Summary.xlsx",
                        "audit_log.json",
                        "manifest.json",
                    }
                    self.assertEqual(names, expected)

                    # Verify customer Excel loads cleanly and has no U+1D707
                    rep_bytes = zf.read(f"{proj}_Report.xlsx")
                    rep_p = Path(tmp) / f"{proj}_rep_check.xlsx"
                    rep_p.write_bytes(rep_bytes)
                    wb = openpyxl.load_workbook(rep_p)
                    self.assertIn("Results", wb.sheetnames)
                    ws = wb["Results"]
                    self.assertGreater(ws.max_row, 10)
                    for row in ws.iter_rows(values_only=True):
                        for cell in row:
                            if isinstance(cell, str):
                                self.assertNotIn("\U0001d707", cell)

                    # Verify internal audit Excel
                    qc_p = Path(tmp) / f"{proj}_qc_check.xlsx"
                    qc_p.write_bytes(zf.read(f"{proj}_QC_Uncertainty_Summary.xlsx"))
                    wb_qc = openpyxl.load_workbook(qc_p)
                    self.assertIn("Uncertainty Budget", wb_qc.sheetnames)
                    self.assertIn("QC Findings", wb_qc.sheetnames)

                    # Verify PDF parses and contains project ID
                    pdf_p = Path(tmp) / f"{proj}_exp_check.pdf"
                    pdf_p.write_bytes(zf.read(f"{proj}_Experimental.pdf"))
                    reader = PdfReader(str(pdf_p))
                    pdf_text = "\n".join((pg.extract_text() or "") for pg in reader.pages)
                    self.assertIn(proj, pdf_text)
                    self.assertIn("35-rule", pdf_text)
                    if proj == "27-028":
                        self.assertNotIn("Molybdenum", pdf_text)

                    # Verify manifest JSON & audit log JSON
                    manifest = json.loads(zf.read("manifest.json"))
                    self.assertEqual(manifest["project_id"], proj)
                    self.assertEqual(manifest["equipment_status"], "default_unverified")
                    self.assertEqual(len(manifest["outputs"]), 4)
                    audit = json.loads(zf.read("audit_log.json"))
                    self.assertTrue(audit["chain_valid"])


    def test_customer_report_headers_bare_element_symbols(self) -> None:
        self.assertEqual(extract_element_symbol("Zn -1 66 Helium KED"), "Zn")
        self.assertEqual(extract_element_symbol("Mo 98"), "Mo")
        self.assertEqual(extract_element_symbol("B 11"), "B")
        self.assertEqual(extract_element_symbol("Fe 56 Helium KED  "), "Fe")
        self.assertEqual(extract_element_symbol("U 238"), "U")

        with tempfile.TemporaryDirectory() as tmp:
            out_zip = Path(tmp) / "27-028_check.zip"
            build_project_bundle(
                out_zip,
                project_id="27-028",
                datamanager_xls=DIR_27_028 / "27-028 DataD.xls",
                conditions_pdf=DIR_27_028 / "27-028 Conditions.pdf",
                qm_pdf=DIR_27_028 / "27-028 QM.pdf",
                target_unit="ng/mL",
                stock_id="IV-ICPMS-71A",
            )
            with zipfile.ZipFile(out_zip, "r") as zf:
                rep_p = Path(tmp) / "rep.xlsx"
                rep_p.write_bytes(zf.read("27-028_Report.xlsx"))
                wb = openpyxl.load_workbook(rep_p)
                ws = wb["Results"]
                # Repeating [Analyte, ± U (k=2), Units] starts at col 2
                element_headers = [
                    ws.cell(4, c).value
                    for c in range(2, ws.max_column + 1, 3)
                ]
                self.assertEqual(len(element_headers), 16)
                self.assertEqual(len(set(element_headers)), 16)
                for h in element_headers:
                    self.assertRegex(h, r"^[A-Z][a-z]?$", msg=f"Header not bare symbol: {h!r}")
                self.assertIn("Zn", element_headers)
                self.assertIn("Fe", element_headers)

                # Confirm internal audit workbook preserves full nuclide/gas-mode names
                qc_p = Path(tmp) / "qc.xlsx"
                qc_p.write_bytes(zf.read("27-028_QC_Uncertainty_Summary.xlsx"))
                wb_qc = openpyxl.load_workbook(qc_p)
                ws_u = wb_qc["Uncertainty Budget"]
                internal_analytes = {ws_u.cell(r, 2).value for r in range(2, ws_u.max_row + 1)}
                self.assertIn("Zn -1 66 Helium KED", internal_analytes)
                self.assertIn("Fe 56 Helium KED", internal_analytes)


if __name__ == "__main__":
    unittest.main()
