"""Append-only reviewer/audit log with SHA-256 hash chaining and manifest generator."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .calc import sha256_file

VALID_AUDIT_ACTIONS = frozenset({
    "MODE_OVERRIDE",
    "OUTLIER_EXCLUSION",
    "MANUAL_VALUE_EDIT",
    "SIGFIG_ROUNDING_MODE",
    "CERT_UPDATE",
    "UNIT_OVERRIDE",
    "PROJECT_APPROVAL",
})


@dataclass(frozen=True)
class AuditEntry:
    """Single immutable audit trail record linked by SHA-256 hash chain."""

    sequence: int
    timestamp: str
    analyst: str
    action: str
    target: str
    old_value: Any
    new_value: Any
    reason: str
    prev_hash: str
    entry_hash: str


def _compute_entry_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


@dataclass
class AuditLog:
    """Append-only audit log supporting JSON export and chain integrity verification."""

    project_id: str
    entries: list[AuditEntry] = field(default_factory=list)

    def append(
        self,
        *,
        analyst: str,
        action: str,
        target: str,
        old_value: Any,
        new_value: Any,
        reason: str,
        timestamp: str | None = None,
    ) -> AuditEntry:
        if action not in VALID_AUDIT_ACTIONS:
            raise ValueError(f"Invalid audit action {action!r}; must be one of {sorted(VALID_AUDIT_ACTIONS)}.")
        if not analyst.strip():
            raise ValueError("analyst name is required.")
        if not reason.strip():
            raise ValueError("reason is required for audit traceability.")
        seq = len(self.entries) + 1
        prev_hash = self.entries[-1].entry_hash if self.entries else "0" * 64
        ts = timestamp or datetime.now(timezone.utc).isoformat()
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
        entry = AuditEntry(entry_hash=entry_hash, **payload)
        self.entries.append(entry)
        return entry

    def verify_chain(self) -> bool:
        expected_prev = "0" * 64
        for idx, entry in enumerate(self.entries, start=1):
            if entry.sequence != idx or entry.prev_hash != expected_prev:
                return False
            payload = {
                "sequence": entry.sequence,
                "timestamp": entry.timestamp,
                "analyst": entry.analyst,
                "action": entry.action,
                "target": entry.target,
                "old_value": entry.old_value,
                "new_value": entry.new_value,
                "reason": entry.reason,
                "prev_hash": entry.prev_hash,
            }
            if _compute_entry_hash(payload) != entry.entry_hash:
                return False
            expected_prev = entry.entry_hash
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "entry_count": len(self.entries),
            "chain_valid": self.verify_chain(),
            "entries": [asdict(e) for e in self.entries],
        }

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), indent=2, default=str), encoding="utf-8")


def generate_manifest(
    *,
    project_id: str,
    software_version: str,
    input_files: Iterable[str | Path],
    output_files: Iterable[str | Path],
    qc_profile_name: str,
    equipment_unverified_ids: list[str],
    sigfig_rounding_mode: str = "ROUND_HALF_UP",
    calibration_stocks: list[str] | None = None,
    selected_units: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Generate a manifest.json dictionary with SHA-256 hashes for full provenance."""
    def _hash_list(paths: Iterable[str | Path]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for p in paths:
            fp = Path(p)
            if fp.exists():
                out.append({
                    "filename": fp.name,
                    "sha256": sha256_file(fp),
                    "size_bytes": fp.stat().st_size,
                })
        return out

    return {
        "project_id": project_id,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "software": "icpms_proc",
        "software_version": software_version,
        "qc_profile": qc_profile_name,
        "sigfig_rounding_mode": sigfig_rounding_mode,
        "calibration_stocks": calibration_stocks or [],
        "selected_units": selected_units or {},
        "equipment_status": "default_unverified" if equipment_unverified_ids else "verified",
        "equipment_unverified_ids": equipment_unverified_ids,
        "inputs": _hash_list(input_files),
        "outputs": _hash_list(output_files),
    }


def save_manifest(manifest: dict[str, Any], path: str | Path) -> None:
    Path(path).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
