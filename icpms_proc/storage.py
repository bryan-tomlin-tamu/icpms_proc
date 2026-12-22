"""SQLite persistence layer for icpms_proc Phase 4.

Structured cleanly around repository methods so it can be swapped for
SQLAlchemy 2.0 / PostgreSQL inside the TAMU EAL dashboard without changing
route or calculation logic.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .audit import VALID_AUDIT_ACTIONS, AuditEntry, AuditLog, _compute_entry_hash
from .equipment import EquipmentItem, EquipmentRegistry
from .qc import QCFinding, QCSeverity

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS projects (
    project_id TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'draft',
    prep_workflow TEXT NOT NULL DEFAULT 'DirectLiquid',
    target_unit TEXT NOT NULL DEFAULT 'ng/mL',
    stock_id TEXT NOT NULL DEFAULT 'IV-ICPMS-71A',
    stock_ids_json TEXT NOT NULL DEFAULT '["IV-ICPMS-71A"]',
    analyte_stock_map_json TEXT NOT NULL DEFAULT '{}',
    global_unit_override TEXT NOT NULL DEFAULT 'auto',
    analyte_unit_overrides_json TEXT NOT NULL DEFAULT '{}',
    sigfig_rounding TEXT NOT NULL DEFAULT 'ROUND_HALF_UP',
    k_factor REAL NOT NULL DEFAULT 2.0,
    qc_profile_name TEXT NOT NULL DEFAULT 'TAMU-EAL-Default',
    approved_by TEXT,
    approved_at TEXT,
    approval_notes TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS project_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL,
    role TEXT NOT NULL,
    filename TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    uploaded_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS qc_findings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL,
    rule TEXT NOT NULL,
    severity TEXT NOT NULL,
    sample_id TEXT NOT NULL,
    analyte TEXT NOT NULL,
    measured_value REAL,
    limit_text TEXT NOT NULL,
    message TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS mode_overrides (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL,
    element_isotope TEXT NOT NULL,
    old_mode TEXT NOT NULL,
    new_mode TEXT NOT NULL,
    analyst TEXT NOT NULL,
    reason TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS audit_log_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    timestamp TEXT NOT NULL,
    analyst TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL,
    old_value TEXT NOT NULL,
    new_value TEXT NOT NULL,
    reason TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    entry_hash TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS equipment_items (
    item_id TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    name TEXT NOT NULL,
    status TEXT NOT NULL,
    cal_date TEXT,
    expiry_date TEXT,
    specs_json TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT ''
);
"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SQLiteStore:
    """Repository wrapper around SQLite for projects, QC, overrides, audit, and equipment."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        self._seed_default_equipment_if_empty()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA_SQL)
            # Safe migration for pre-v0.5 SQLite databases
            existing_cols = {
                r["name"] for r in conn.execute("PRAGMA table_info(projects)").fetchall()
            }
            migrations = [
                ("stock_ids_json", """TEXT NOT NULL DEFAULT '["IV-ICPMS-71A"]'"""),
                ("analyte_stock_map_json", "TEXT NOT NULL DEFAULT '{}'"),
                ("global_unit_override", "TEXT NOT NULL DEFAULT 'auto'"),
                ("analyte_unit_overrides_json", "TEXT NOT NULL DEFAULT '{}'"),
            ]
            for col, ddl in migrations:
                if col not in existing_cols:
                    conn.execute(f"ALTER TABLE projects ADD COLUMN {col} {ddl}")

    def _seed_default_equipment_if_empty(self) -> None:
        with self._connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM equipment_items").fetchone()[0]
        if count == 0:
            defaults = EquipmentRegistry.with_defaults()
            for item in defaults.items.values():
                self.upsert_equipment_item(item)

    # ── Projects ──────────────────────────────────────────────────────────────

    def create_or_update_project(
        self,
        project_id: str,
        *,
        prep_workflow: str = "DirectLiquid",
        target_unit: str = "ng/mL",
        stock_id: str = "IV-ICPMS-71A",
        stock_ids: list[str] | None = None,
        analyte_stock_map: dict[str, str] | None = None,
        global_unit_override: str = "auto",
        analyte_unit_overrides: dict[str, str] | None = None,
        sigfig_rounding: str = "ROUND_HALF_UP",
        k_factor: float = 2.0,
        qc_profile_name: str = "TAMU-EAL-Default",
    ) -> dict[str, Any]:
        eff_stocks = list(stock_ids) if stock_ids else [stock_id]
        primary_stock = eff_stocks[0]
        s_json = json.dumps(eff_stocks)
        m_json = json.dumps(analyte_stock_map or {})
        u_json = json.dumps(analyte_unit_overrides or {})
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT project_id FROM projects WHERE project_id = ?", (project_id,)
            ).fetchone()
            if existing:
                conn.execute(
                    """UPDATE projects
                       SET prep_workflow=?, target_unit=?, stock_id=?,
                           stock_ids_json=?, analyte_stock_map_json=?,
                           global_unit_override=?, analyte_unit_overrides_json=?,
                           sigfig_rounding=?, k_factor=?, qc_profile_name=?
                       WHERE project_id=?""",
                    (prep_workflow, target_unit, primary_stock, s_json, m_json,
                     global_unit_override, u_json, sigfig_rounding, float(k_factor), qc_profile_name, project_id),
                )
            else:
                conn.execute(
                    """INSERT INTO projects
                       (project_id, status, prep_workflow, target_unit, stock_id,
                        stock_ids_json, analyte_stock_map_json,
                        global_unit_override, analyte_unit_overrides_json,
                        sigfig_rounding, k_factor, qc_profile_name, created_at)
                       VALUES (?, 'draft', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (project_id, prep_workflow, target_unit, primary_stock, s_json, m_json,
                     global_unit_override, u_json, sigfig_rounding, float(k_factor), qc_profile_name, _utc_now()),
                )
        return self.get_project(project_id)  # type: ignore[return-value]

    def list_projects(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM projects ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM projects WHERE project_id = ?", (project_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["stock_ids"] = json.loads(d.get("stock_ids_json") or f'["{d.get("stock_id", "IV-ICPMS-71A")}"]')
        d["analyte_stock_map"] = json.loads(d.get("analyte_stock_map_json") or "{}")
        d["analyte_unit_overrides"] = json.loads(d.get("analyte_unit_overrides_json") or "{}")
        return d

    def approve_project(self, project_id: str, analyst: str, notes: str = "") -> None:
        ts = _utc_now()
        with self._connect() as conn:
            conn.execute(
                """UPDATE projects
                   SET status='approved', approved_by=?, approved_at=?, approval_notes=?
                   WHERE project_id=?""",
                (analyst.strip(), ts, notes.strip(), project_id),
            )
        self.append_audit_entry(
            project_id=project_id,
            analyst=analyst,
            action="PROJECT_APPROVAL",
            target=project_id,
            old_value="draft",
            new_value="approved",
            reason=notes.strip() or "Approved project for deliverable bundle release.",
            timestamp=ts,
        )

    # ── Files ─────────────────────────────────────────────────────────────────

    def add_project_file(
        self,
        project_id: str,
        *,
        role: str,
        filename: str,
        stored_path: str,
        sha256: str,
        size_bytes: int,
    ) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM project_files WHERE project_id=? AND role=?", (project_id, role))
            conn.execute(
                """INSERT INTO project_files
                   (project_id, role, filename, stored_path, sha256, size_bytes, uploaded_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (project_id, role, filename, stored_path, sha256, int(size_bytes), _utc_now()),
            )

    def list_project_files(self, project_id: str) -> dict[str, dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM project_files WHERE project_id = ? ORDER BY role", (project_id,)
            ).fetchall()
        return {r["role"]: dict(r) for r in rows}

    # ── QC Findings ───────────────────────────────────────────────────────────

    def replace_qc_findings(self, project_id: str, findings: list[QCFinding]) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM qc_findings WHERE project_id = ?", (project_id,))
            conn.executemany(
                """INSERT INTO qc_findings
                   (project_id, rule, severity, sample_id, analyte, measured_value, limit_text, message)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (
                        project_id,
                        f.rule,
                        f.severity.value,
                        f.sample_id,
                        f.analyte,
                        f.measured_value,
                        f.limit,
                        f.message,
                    )
                    for f in findings
                ],
            )

    def list_qc_findings(
        self,
        project_id: str,
        *,
        severity: str | None = None,
        rule: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["project_id = ?"]
        params: list[Any] = [project_id]
        if severity:
            clauses.append("severity = ?")
            params.append(severity.upper())
        if rule:
            clauses.append("rule = ?")
            params.append(rule.upper())
        sql = f"SELECT * FROM qc_findings WHERE {' AND '.join(clauses)} ORDER BY id ASC"
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def qc_summary_counts(self, project_id: str) -> dict[str, int]:
        findings = self.list_qc_findings(project_id)
        return {
            "PASS": sum(1 for f in findings if f["severity"] == QCSeverity.PASS.value),
            "WARN": sum(1 for f in findings if f["severity"] == QCSeverity.WARN.value),
            "FAIL": sum(1 for f in findings if f["severity"] == QCSeverity.FAIL.value),
            "MISSING_QC": sum(1 for f in findings if f["rule"] == "MISSING_QC"),
            "PULSE_SATURATED": sum(1 for f in findings if f["rule"] == "PULSE_SATURATED"),
            "BLANK_CPS_CHECK": sum(1 for f in findings if f["rule"] == "BLANK_CPS_CHECK"),
            "BLANK_CPS_FAIL": sum(
                1 for f in findings if f["rule"] == "BLANK_CPS_CHECK" and f["severity"] == QCSeverity.FAIL.value
            ),
            "LOW_CAL_SB_RATIO": sum(1 for f in findings if f["rule"] == "LOW_CAL_SB_RATIO"),
            "LOW_CAL_SB_WARN": sum(
                1 for f in findings if f["rule"] == "LOW_CAL_SB_RATIO" and f["severity"] == QCSeverity.WARN.value
            ),
            "LOW_CAL_RESIDUAL": sum(1 for f in findings if f["rule"] == "LOW_CAL_RESIDUAL"),
            "LOW_CAL_RESIDUAL_WARN": sum(
                1 for f in findings if f["rule"] == "LOW_CAL_RESIDUAL" and f["severity"] == QCSeverity.WARN.value
            ),
            "TOTAL": len(findings),
        }

    # ── Mode Overrides ────────────────────────────────────────────────────────

    def record_mode_override(
        self,
        project_id: str,
        *,
        element_isotope: str,
        old_mode: str,
        new_mode: str,
        analyst: str,
        reason: str,
    ) -> None:
        if not analyst.strip():
            raise ValueError("Analyst name is required.")
        if not reason.strip():
            raise ValueError("Override reason is required.")
        ts = _utc_now()
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO mode_overrides
                   (project_id, element_isotope, old_mode, new_mode, analyst, reason, timestamp)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (project_id, element_isotope, old_mode, new_mode, analyst.strip(), reason.strip(), ts),
            )
        self.append_audit_entry(
            project_id=project_id,
            analyst=analyst,
            action="MODE_OVERRIDE",
            target=element_isotope,
            old_value=old_mode,
            new_value=new_mode,
            reason=reason,
            timestamp=ts,
        )

    def list_mode_overrides(self, project_id: str) -> dict[str, dict[str, Any]]:
        """Return latest override per element_isotope."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM mode_overrides WHERE project_id = ? ORDER BY id ASC", (project_id,)
            ).fetchall()
        latest: dict[str, dict[str, Any]] = {}
        for r in rows:
            latest[r["element_isotope"]] = dict(r)
        return latest


    def record_unit_override(
        self,
        project_id: str,
        *,
        scope: str,  # "global" or element symbol / analyte name
        new_unit: str,
        analyst: str,
        reason: str,
    ) -> None:
        if not analyst.strip():
            raise ValueError("Analyst name is required.")
        if not reason.strip():
            raise ValueError("Reason is required for unit override.")
        proj = self.get_project(project_id)
        if proj is None:
            raise KeyError(f"Unknown project_id: {project_id!r}")
        if scope == "global":
            old_val = proj.get("global_unit_override", "auto")
            with self._connect() as conn:
                conn.execute(
                    "UPDATE projects SET global_unit_override=? WHERE project_id=?",
                    (new_unit, project_id),
                )
        else:
            overrides = json.loads(proj.get("analyte_unit_overrides_json") or "{}")
            old_val = overrides.get(scope, "auto")
            if new_unit == "auto":
                overrides.pop(scope, None)
            else:
                overrides[scope] = new_unit
            with self._connect() as conn:
                conn.execute(
                    "UPDATE projects SET analyte_unit_overrides_json=? WHERE project_id=?",
                    (json.dumps(overrides), project_id),
                )
        self.append_audit_entry(
            project_id=project_id,
            analyst=analyst,
            action="UNIT_OVERRIDE",
            target=f"unit:{scope}",
            old_value=old_val,
            new_value=new_unit,
            reason=reason,
        )

    # ── Audit Log (SHA-256 hash-chained) ──────────────────────────────────────

    def append_audit_entry(
        self,
        *,
        project_id: str,
        analyst: str,
        action: str,
        target: str,
        old_value: Any,
        new_value: Any,
        reason: str,
        timestamp: str | None = None,
    ) -> AuditEntry:
        if action not in VALID_AUDIT_ACTIONS:
            raise ValueError(f"Invalid audit action: {action!r}")
        ts = timestamp or _utc_now()
        with self._connect() as conn:
            last = conn.execute(
                "SELECT sequence, entry_hash FROM audit_log_entries WHERE project_id = ? ORDER BY sequence DESC LIMIT 1",
                (project_id,),
            ).fetchone()
            seq = (int(last["sequence"]) + 1) if last else 1
            prev_hash = str(last["entry_hash"]) if last else ("0" * 64)
            payload = {
                "sequence": seq,
                "timestamp": ts,
                "analyst": analyst.strip(),
                "action": action,
                "target": target,
                "old_value": old_value,
                "new_value": new_value,
                "reason": reason.strip(),
                "prev_hash": prev_hash,
            }
            entry_hash = _compute_entry_hash(payload)
            conn.execute(
                """INSERT INTO audit_log_entries
                   (project_id, sequence, timestamp, analyst, action, target,
                    old_value, new_value, reason, prev_hash, entry_hash)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    project_id,
                    seq,
                    ts,
                    analyst.strip(),
                    action,
                    target,
                    json.dumps(old_value, default=str),
                    json.dumps(new_value, default=str),
                    reason.strip(),
                    prev_hash,
                    entry_hash,
                ),
            )
        return AuditEntry(entry_hash=entry_hash, **payload)

    def get_audit_log(self, project_id: str) -> AuditLog:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_log_entries WHERE project_id = ? ORDER BY sequence ASC",
                (project_id,),
            ).fetchall()
        entries = [
            AuditEntry(
                sequence=int(r["sequence"]),
                timestamp=r["timestamp"],
                analyst=r["analyst"],
                action=r["action"],
                target=r["target"],
                old_value=json.loads(r["old_value"]),
                new_value=json.loads(r["new_value"]),
                reason=r["reason"],
                prev_hash=r["prev_hash"],
                entry_hash=r["entry_hash"],
            )
            for r in rows
        ]
        return AuditLog(project_id=project_id, entries=entries)

    # ── Equipment Registry ────────────────────────────────────────────────────

    def upsert_equipment_item(self, item: EquipmentItem, *, analyst: str | None = None, reason: str | None = None) -> None:
        old_status: str | None = None
        with self._connect() as conn:
            prev = conn.execute(
                "SELECT status FROM equipment_items WHERE item_id = ?", (item.item_id,)
            ).fetchone()
            old_status = prev["status"] if prev else None
            conn.execute(
                """INSERT INTO equipment_items
                   (item_id, category, name, status, cal_date, expiry_date, specs_json, notes)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(item_id) DO UPDATE SET
                     category=excluded.category,
                     name=excluded.name,
                     status=excluded.status,
                     cal_date=excluded.cal_date,
                     expiry_date=excluded.expiry_date,
                     specs_json=excluded.specs_json,
                     notes=excluded.notes""",
                (
                    item.item_id,
                    item.category,
                    item.name,
                    item.status,
                    item.cal_date,
                    item.expiry_date,
                    json.dumps(item.specs),
                    item.notes,
                ),
            )
        if analyst:
            self.append_audit_entry(
                project_id="SYSTEM",
                analyst=analyst,
                action="CERT_UPDATE",
                target=item.item_id,
                old_value=old_status or "new",
                new_value=item.status,
                reason=reason or f"Updated equipment certificate for {item.item_id}.",
            )

    def load_equipment_registry(self) -> EquipmentRegistry:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM equipment_items ORDER BY category, item_id").fetchall()
        items = {
            r["item_id"]: EquipmentItem(
                item_id=r["item_id"],
                category=r["category"],
                name=r["name"],
                status=r["status"],
                cal_date=r["cal_date"],
                expiry_date=r["expiry_date"],
                specs=json.loads(r["specs_json"]),
                notes=r["notes"],
            )
            for r in rows
        }
        return EquipmentRegistry(items=items)
