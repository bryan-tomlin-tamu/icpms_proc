# icpms_proc (Phases 1–4)

Standalone Python library and lightweight local Flask review UI for PerkinElmer NexION 300D / Syngistix v3.4 ICP-MS exports.

## Local Launch (One Command)

```bash
pip install -e ".[web]"
python -m icpms_proc.web
# or via console script:
icpms-proc-web --host 127.0.0.1 --port 5000
```

Open `http://127.0.0.1:5000` in your browser. Zero frontend build step required — pure HTML/CSS/Jinja2 backed by a local SQLite database (`icpms_proc.sqlite3`) and file storage directory (`icpms_storage/`).

## Workflow Walkthrough

1. **Upload & Setup (`/`)**: Enter a Project ID, choose prep workflow (`DirectLiquid`, `GravimetricDigest`, `VolumetricDilution`, `SerialDilution`, `MoistureCorrection`), target unit, calibration stock (`IV-ICPMS-71A`/`71B`), 35-rule rounding mode (`ROUND_HALF_UP` or conservative `ROUND_UP`), coverage factor `k` (default `2.0`), and upload DataManager `.xls` plus optional `.csv`, `.dat`, `Conditions.pdf`, and `QM.pdf`.
2. **QC Review (`/projects/<id>`)**: Inspect summary counts (`PASS`, `WARN`, `FAIL`, `MISSING_QC`, `PULSE_SATURATED`) and filter `QCFinding` rows by severity or rule.
3. **Gas-Mode Selection (`/projects/<id>/modes`)**: Compare duplicate gas-mode analytes side by side (e.g., `Zn 66` STD vs. `Zn -1 66 Helium KED`) and submit audited manual overrides (analyst name + reason appended to the SHA-256 hash-chained audit trail).
4. **High-RSD Diagnostics (`/projects/<id>/diagnostics`)**: Review high-RSD cells joined to Comprehensive `.csv` replicates, Grubbs/Dixon Q-tests, `LOW_PRECISION_CSV` warnings, what-if recalculations, and log keep/exclude decisions.
5. **Equipment & Certificate Registry (`/equipment`)**: Inspect all balances, pipettes, volumetric flasks, and calibration stock standards (`default_unverified` and `EXPIRED` badges highlighted), and add/update certificates (logs `CERT_UPDATE`).
6. **Audit Trail, Approval & Download (`/projects/<id>/audit`)**: Verify the SHA-256 hash chain badge, approve the project (`PROJECT_APPROVAL`), and download `<project>_bundle.zip` containing:
   - `<project>_Report.xlsx` (customer-facing, bare element symbols only, 35-rule rounded)
   - `<project>_Experimental.pdf` (auto-generated from `Conditions.pdf` / `QM.pdf`)
   - `<project>_QC_Uncertainty_Summary.xlsx` (internal audit workbook preserving full nuclide/gas-mode names)
   - `audit_log.json` & `manifest.json`

## Merging into the TAMU EAL Flask / PostgreSQL Dashboard

The web UI is packaged as a standard Flask Blueprint (`from icpms_proc.web import bp`) with all database operations isolated behind `icpms_proc/storage.py` (`SQLiteStore`). To integrate into the existing Flask + SQLAlchemy 2.0 + PostgreSQL dashboard:

1. Register `bp` on the host Flask app (`app.register_blueprint(bp, url_prefix="/icpms")`).
2. Replace `app.config["ICPMS_STORE"]` with a SQLAlchemy 2.0 repository implementing the same method interface as `SQLiteStore`.
3. Reuse the existing `ProjectService` in `icpms_proc/web/service.py` unchanged.

## Running Tests

```bash
export ICPMS_FIXTURES_DIR=/path/to/fixtures
python3 -m unittest discover -s tests -v
```
# icpms_proc
