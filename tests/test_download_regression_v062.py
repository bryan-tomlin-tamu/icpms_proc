"""v0.6.1 regression tests for Flask bundle download 500 fix."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path

from icpms_proc import __version__
from icpms_proc.storage import SQLiteStore
from icpms_proc.web.service import ProjectService

FIXTURE_27039 = (
    Path(__file__).resolve().parents[1].parent
    / "fixtures"
    / "27-039"
    / "27-039"
    / "27-039 DataP.xls"
)


class TestDownloadRegressionV061(unittest.TestCase):
    def test_version_is_061(self) -> None:
        self.assertEqual(__version__, "0.6.2")

    def test_relative_storage_dir_resolves_to_absolute_paths(self) -> None:
        """Relative storage_dir must resolve to absolute paths so Flask send_file finds the zip."""
        if not FIXTURE_27039.exists():
            self.skipTest("27-039 fixture not present")

        orig_cwd = Path.cwd()
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td).resolve()
            os.chdir(td_path)
            try:
                store = SQLiteStore("rel_db.sqlite3")
                svc = ProjectService(store, "rel_storage")
                self.assertTrue(svc.storage_dir.is_absolute())

                svc.ingest_project_files(
                    "27-039",
                    {"datamanager_xls": FIXTURE_27039},
                    stock_ids=["IV-ICPMS-71A", "IV-ICPMS-71B", "IV-ICPMS-71D"],
                    global_unit_override="auto",
                    target_unit="auto",
                )
                files = store.list_project_files("27-039")
                self.assertTrue(Path(files["datamanager_xls"]["stored_path"]).is_absolute())

                zp = svc.build_bundle_zip("27-039")
                self.assertTrue(zp.is_absolute())
                self.assertTrue(zp.is_file())
                with zipfile.ZipFile(zp, "r") as zf:
                    names = set(zf.namelist())
                self.assertIn("27-039_Report.xlsx", names)
                self.assertIn("27-039_QC_Uncertainty_Summary.xlsx", names)
                self.assertIn("27-039_Experimental.pdf", names)
                self.assertIn("audit_log.json", names)
                self.assertIn("manifest.json", names)
            finally:
                os.chdir(orig_cwd)

    def test_missing_optional_files_and_blank_stock_ids_in_bundle(self) -> None:
        """Bundle generation succeeds with only DataP.xls, empty stock entry, and stale optional path."""
        if not FIXTURE_27039.exists():
            self.skipTest("27-039 fixture not present")

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            store = SQLiteStore(td_path / "db.sqlite3")
            svc = ProjectService(store, td_path / "storage")
            svc.ingest_project_files(
                "27-039-min",
                {"datamanager_xls": FIXTURE_27039},
                stock_ids=["", "IV-ICPMS-71A"],
                global_unit_override="auto",
                target_unit="auto",
            )
            # Simulate a stale/deleted optional PDF path in SQLite
            store.add_project_file(
                "27-039-min",
                role="conditions_pdf",
                filename="missing.pdf",
                stored_path=str(td_path / "does_not_exist.pdf"),
                sha256="0" * 64,
                size_bytes=0,
            )
            zp = svc.build_bundle_zip("27-039-min")
            self.assertTrue(zp.is_absolute())
            self.assertTrue(zp.is_file())

    def test_download_route_handler_passes_absolute_path_and_handles_errors(self) -> None:
        """Verify download_bundle passes absolute path, mimetype, and handles missing project/file."""
        if not FIXTURE_27039.exists():
            self.skipTest("27-039 fixture not present")

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td).resolve()
            store = SQLiteStore(td_path / "db.sqlite3")
            svc = ProjectService(store, "rel_storage_route")
            try:
                svc.ingest_project_files(
                    "27-039-rt",
                    {"datamanager_xls": FIXTURE_27039},
                    stock_ids=["IV-ICPMS-71A"],
                )

                captured: dict[str, object] = {}
                flashed: list[tuple[str, str]] = []

                class _FakeBlueprint:
                    def __init__(self, *a, **kw):
                        pass

                    def route(self, *a, **kw):
                        return lambda fn: fn

                fake_flask = types.ModuleType("flask")
                fake_flask.Blueprint = _FakeBlueprint
                fake_flask.Flask = object
                fake_flask.current_app = types.SimpleNamespace(
                    config={
                        "ICPMS_STORE": store,
                        "ICPMS_SERVICE": svc,
                        "ICPMS_STORAGE_DIR": str(svc.storage_dir),
                    }
                )
                fake_flask.flash = lambda msg, cat="": flashed.append((msg, cat))
                fake_flask.redirect = lambda loc: ("redirect", loc)
                fake_flask.render_template = lambda *a, **kw: ""
                fake_flask.request = types.SimpleNamespace()
                fake_flask.url_for = lambda ep, **kw: f"/{ep}/{kw.get('project_id', '')}"

                def _fake_send_file(path, *, mimetype=None, as_attachment=False, download_name=None):
                    captured["path"] = Path(path)
                    captured["mimetype"] = mimetype
                    captured["as_attachment"] = as_attachment
                    captured["download_name"] = download_name
                    return ("sent", str(path))

                fake_flask.send_file = _fake_send_file

                fake_werk = types.ModuleType("werkzeug")
                fake_werk_utils = types.ModuleType("werkzeug.utils")
                fake_werk_utils.secure_filename = lambda s: s

                saved_mods = {
                    k: sys.modules.get(k)
                    for k in ("flask", "werkzeug", "werkzeug.utils", "icpms_proc.web.app")
                }
                try:
                    sys.modules["flask"] = fake_flask
                    sys.modules["werkzeug"] = fake_werk
                    sys.modules["werkzeug.utils"] = fake_werk_utils
                    sys.modules.pop("icpms_proc.web.app", None)
                    import icpms_proc.web.app as web_app

                    # 1. Valid download
                    res = web_app.download_bundle("27-039-rt")
                    self.assertEqual(res[0], "sent")
                    self.assertTrue(captured["path"].is_absolute())
                    self.assertTrue(captured["path"].is_file())
                    self.assertEqual(captured["mimetype"], "application/zip")
                    self.assertTrue(captured["as_attachment"])
                    self.assertEqual(captured["download_name"], "27-039-rt_bundle.zip")

                    # 2. Unknown project -> 404
                    res_404 = web_app.download_bundle("does-not-exist")
                    self.assertEqual(res_404, ("Project not found", 404))

                    # 3. Deleted source DataP.xls -> flash + redirect (no 500)
                    dm_stored = Path(store.list_project_files("27-039-rt")["datamanager_xls"]["stored_path"])
                    dm_stored.unlink()
                    res_miss = web_app.download_bundle("27-039-rt")
                    self.assertEqual(res_miss[0], "redirect")
                    self.assertTrue(any(cat == "error" for _, cat in flashed))
                finally:
                    for k, v in saved_mods.items():
                        if v is None:
                            sys.modules.pop(k, None)
                        else:
                            sys.modules[k] = v
            finally:
                shutil.rmtree(Path("rel_storage_route"), ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
