"""Phase 4 end-to-end tests for SQLiteStore, ProjectService, Jinja2 templates, and Flask blueprint."""

from __future__ import annotations

import os
import tempfile
import unittest
import zipfile
from pathlib import Path

import openpyxl
from jinja2 import Environment, FileSystemLoader

from icpms_proc.equipment import EquipmentItem
from icpms_proc.storage import SQLiteStore
from icpms_proc.web.service import ProjectService

try:
    from icpms_proc.web.app import create_app
    HAS_FLASK = True
except ImportError:
    create_app = None
    HAS_FLASK = False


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
TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "icpms_proc" / "web" / "templates"


class TestPhase4StorageAndService(unittest.TestCase):
    def test_end_to_end_26_154_and_27_028_workflow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test.sqlite3"
            storage_dir = Path(tmp) / "storage"
            store = SQLiteStore(db_path)
            svc = ProjectService(store, storage_dir)

            # 1. Seeded default equipment registry
            reg = store.load_equipment_registry()
            self.assertEqual(len(reg.list_unverified()), 10)

            # 2. Ingest real 26-154 project
            counts_26 = svc.ingest_project_files(
                "26-154",
                {
                    "datamanager_xls": DIR_26_154 / "26-154 DataP.xls",
                    "balance_dat": DIR_26_154 / "26-154.dat",
                    "conditions_pdf": DIR_26_154 / "26-154 Conditions.pdf",
                    "qm_pdf": DIR_26_154 / "26-154 QM.pdf",
                },
                prep_workflow="GravimetricDigest",
                target_unit="ng/g",
                stock_id="IV-ICPMS-71B",
            )
            self.assertGreaterEqual(counts_26["MISSING_QC"], 1)

            # 3. Ingest real 27-028 project
            counts_27 = svc.ingest_project_files(
                "27-028",
                {
                    "datamanager_xls": DIR_27_028 / "27-028 DataP.xls",
                    "comprehensive_csv": DIR_27_028 / "27-028.csv",
                    "conditions_pdf": DIR_27_028 / "27-028 Conditions.pdf",
                    "qm_pdf": DIR_27_028 / "27-028 QM.pdf",
                },
                prep_workflow="DirectLiquid",
                target_unit="ng/mL",
                stock_id="IV-ICPMS-71A",
            )
            self.assertEqual(counts_27["PULSE_SATURATED"], 55)
            self.assertGreaterEqual(counts_27["MISSING_QC"], 1)

            # 4. High-RSD diagnostics linked to 27-028.csv
            diags = svc.get_high_rsd_diagnostics("27-028", rsd_threshold_pct=50.0)
            self.assertGreater(len(diags), 0)

            # 5. Logged manual mode override (Zn -1 -> Zn 66) & audit chain check
            selections_before = svc.get_mode_selections("27-028")
            self.assertEqual(selections_before["Zn 66"].selected, "Zn -1 66 Helium KED")
            store.record_mode_override(
                "27-028",
                element_isotope="Zn 66",
                old_mode="Zn -1 66 Helium KED",
                new_mode="Zn 66",
                analyst="A. Chemist",
                reason="Historical STD continuity requested.",
            )
            selections_after = svc.get_mode_selections("27-028")
            self.assertEqual(selections_after["Zn 66"].selected, "Zn 66")
            self.assertTrue(store.get_audit_log("27-028").verify_chain())

            # 6. Update equipment certificate -> default_unverified -> verified
            store.upsert_equipment_item(
                EquipmentItem(
                    item_id="IV-ICPMS-71A",
                    category="stock_standard",
                    name="Inorganic Ventures IV-ICPMS-71A",
                    status="verified",
                    cal_date="2026-01-10",
                    expiry_date="2027-01-10",
                    specs={"nominal_conc_ug_ml": 10.0, "certified_rel_unc_pct": 0.4},
                ),
                analyst="A. Chemist",
                reason="Lot CoA verified.",
            )
            self.assertEqual(store.load_equipment_registry().get("IV-ICPMS-71A").status, "verified")
            self.assertTrue(store.get_audit_log("SYSTEM").verify_chain())

            # 7. Approve project & generate downloadable bundle zip
            store.approve_project("27-028", analyst="A. Chemist", notes="Ready for release.")
            self.assertEqual(store.get_project("27-028")["status"], "approved")
            self.assertTrue(store.get_audit_log("27-028").verify_chain())

            bundle_zip = svc.build_bundle_zip("27-028")
            self.assertTrue(bundle_zip.exists())
            with zipfile.ZipFile(bundle_zip, "r") as zf:
                expected = {
                    "27-028_Report.xlsx",
                    "27-028_Experimental.pdf",
                    "27-028_QC_Uncertainty_Summary.xlsx",
                    "audit_log.json",
                    "manifest.json",
                }
                self.assertEqual(set(zf.namelist()), expected)
                rep_p = Path(tmp) / "27-028_Report.xlsx"
                rep_p.write_bytes(zf.read("27-028_Report.xlsx"))
                wb = openpyxl.load_workbook(rep_p)
                ws = wb["Results"]
                hdrs = [ws.cell(4, c).value for c in range(2, ws.max_column + 1, 3)]
                self.assertEqual(len(hdrs), 16)
                for h in hdrs:
                    self.assertRegex(h, r"^[A-Z][a-z]?$")

    def test_jinja2_templates_parse_cleanly(self) -> None:
        env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)))
        for name in ("base.html", "index.html", "project.html", "modes.html", "diagnostics.html", "equipment.html", "audit.html"):
            tmpl = env.get_template(name)
            self.assertIsNotNone(tmpl)


@unittest.skipUnless(HAS_FLASK, "Flask is not installed in this environment (install with pip install -e '.[web]').")
class TestPhase4FlaskClient(unittest.TestCase):
    def test_flask_routes_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(
                db_path=Path(tmp) / "flask.sqlite3",
                storage_dir=Path(tmp) / "flask_storage",
            )
            app.config["TESTING"] = True
            client = app.test_client()

            # Index page
            resp = client.get("/")
            self.assertEqual(resp.status_code, 200)

            # Upload 27-028
            with (
                open(DIR_27_028 / "27-028 DataP.xls", "rb") as f_dm,
                open(DIR_27_028 / "27-028.csv", "rb") as f_csv,
                open(DIR_27_028 / "27-028 Conditions.pdf", "rb") as f_cond,
                open(DIR_27_028 / "27-028 QM.pdf", "rb") as f_qm,
            ):
                resp = client.post(
                    "/projects/upload",
                    data={
                        "project_id": "27-028",
                        "prep_workflow": "DirectLiquid",
                        "target_unit": "ng/mL",
                        "stock_id": "IV-ICPMS-71A",
                        "datamanager_xls": (f_dm, "27-028 DataP.xls"),
                        "comprehensive_csv": (f_csv, "27-028.csv"),
                        "conditions_pdf": (f_cond, "27-028 Conditions.pdf"),
                        "qm_pdf": (f_qm, "27-028 QM.pdf"),
                    },
                    content_type="multipart/form-data",
                    follow_redirects=True,
                )
                self.assertEqual(resp.status_code, 200)
                self.assertIn(b"MISSING_QC", resp.data)

            # Mode override
            resp = client.post(
                "/projects/27-028/modes",
                data={
                    "element_isotope": "Zn 66",
                    "old_mode": "Zn -1 66 Helium KED",
                    "new_mode": "Zn 66",
                    "analyst": "A. Chemist",
                    "reason": "Flask test override",
                },
                follow_redirects=True,
            )
            self.assertEqual(resp.status_code, 200)

            # Equipment cert update
            resp = client.post(
                "/equipment",
                data={
                    "item_id": "IV-ICPMS-71A",
                    "category": "stock_standard",
                    "name": "IV-ICPMS-71A",
                    "status": "verified",
                    "analyst": "A. Chemist",
                    "reason": "CoA updated",
                },
                follow_redirects=True,
            )
            self.assertEqual(resp.status_code, 200)
            self.assertIn(b"verified", resp.data)

            # Approve + download bundle
            resp = client.post(
                "/projects/27-028/audit",
                data={"analyst": "A. Chemist", "notes": "Approved"},
                follow_redirects=True,
            )
            self.assertEqual(resp.status_code, 200)
            self.assertIn(b"VALID", resp.data)

            resp = client.get("/projects/27-028/download")
            self.assertEqual(resp.status_code, 200)
            zpath = Path(tmp) / "dl.zip"
            zpath.write_bytes(resp.data)
            with zipfile.ZipFile(zpath, "r") as zf:
                self.assertEqual(len(zf.namelist()), 5)


if __name__ == "__main__":
    unittest.main()
