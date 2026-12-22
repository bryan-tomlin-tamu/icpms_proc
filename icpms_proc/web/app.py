"""Flask blueprint and app factory for icpms_proc local review UI."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from typing import Any

from flask import (
    Blueprint,
    Flask,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from werkzeug.utils import secure_filename

from ..equipment import EquipmentItem
from ..glossary import GLOSSARY_ENTRIES, get_glossary_by_category
from ..storage import SQLiteStore
from .service import ProjectService

bp = Blueprint(
    "icpms",
    __name__,
    template_folder="templates",
    static_folder="static",
    static_url_path="/static/icpms",
)


def _store() -> SQLiteStore:
    return current_app.config["ICPMS_STORE"]


def _service() -> ProjectService:
    return current_app.config["ICPMS_SERVICE"]


@bp.route("/")
def index() -> str:
    projects = _store().list_projects()
    return render_template("index.html", projects=projects)


@bp.route("/projects/upload", methods=["POST"])
def upload_project() -> Any:
    project_id = (request.form.get("project_id") or "").strip()
    if not project_id:
        flash("Project ID is required.", "error")
        return redirect(url_for("icpms.index"))

    dm_file = request.files.get("datamanager_xls")
    if not dm_file or not dm_file.filename:
        flash("DataManager .xls file is required.", "error")
        return redirect(url_for("icpms.index"))

    upload_dir = Path(current_app.config["ICPMS_STORAGE_DIR"]).expanduser().resolve() / project_id
    upload_dir.mkdir(parents=True, exist_ok=True)
    saved_paths: dict[str, Path] = {}
    for role in ("datamanager_xls", "comprehensive_csv", "balance_dat", "conditions_pdf", "qm_pdf"):
        fobj = request.files.get(role)
        if fobj and fobj.filename:
            fname = secure_filename(fobj.filename)
            dest = upload_dir / fname
            fobj.save(dest)
            saved_paths[role] = dest

    _service().ingest_project_files(
        project_id,
        saved_paths,
        prep_workflow=request.form.get("prep_workflow", "DirectLiquid"),
        target_unit=request.form.get("target_unit", "ng/mL"),
        stock_ids=request.form.getlist("stock_ids") or [request.form.get("stock_id", "IV-ICPMS-71A")],
        global_unit_override=request.form.get("global_unit_override", "auto"),
        sigfig_rounding=request.form.get("sigfig_rounding", "ROUND_HALF_UP"),
        k_factor=float(request.form.get("k_factor", "2.0")),
        qc_profile_name=request.form.get("qc_profile_name", "TAMU-EAL-Default"),
    )
    flash(f"Project {project_id} ingested and QC evaluated.", "ok")
    return redirect(url_for("icpms.project_detail", project_id=project_id))


@bp.route("/projects/<project_id>")
def project_detail(project_id: str) -> str:
    proj = _store().get_project(project_id)
    if proj is None:
        return "Project not found", 404
    sev_filter = request.args.get("severity") or None
    rule_filter = request.args.get("rule") or None
    counts = _store().qc_summary_counts(project_id)
    findings = _store().list_qc_findings(project_id, severity=sev_filter, rule=rule_filter)
    files = _store().list_project_files(project_id)
    return render_template(
        "project.html",
        project=proj,
        counts=counts,
        findings=findings,
        files=files,
        sev_filter=sev_filter or "",
        rule_filter=rule_filter or "",
    )


@bp.route("/projects/<project_id>/modes", methods=["GET", "POST"])
def project_modes(project_id: str) -> Any:
    proj = _store().get_project(project_id)
    if proj is None:
        return "Project not found", 404
    if request.method == "POST":
        try:
            _store().record_mode_override(
                project_id,
                element_isotope=request.form["element_isotope"],
                old_mode=request.form["old_mode"],
                new_mode=request.form["new_mode"],
                analyst=request.form["analyst"],
                reason=request.form["reason"],
            )
            flash("Gas-mode override logged to audit trail.", "ok")
        except Exception as exc:
            flash(f"Override error: {exc}", "error")
        return redirect(url_for("icpms.project_modes", project_id=project_id))
    selections = _service().get_mode_selections(project_id)
    return render_template("modes.html", project=proj, selections=selections)



@bp.route("/projects/<project_id>/units", methods=["GET", "POST"])
def project_units(project_id: str) -> Any:
    proj = _store().get_project(project_id)
    if proj is None:
        return "Project not found", 404
    if request.method == "POST":
        try:
            _store().record_unit_override(
                project_id,
                scope=request.form["scope"],
                new_unit=request.form["new_unit"],
                analyst=request.form["analyst"],
                reason=request.form["reason"],
            )
            flash("Unit override logged to audit trail.", "ok")
        except Exception as exc:
            flash(f"Unit override error: {exc}", "error")
        return redirect(url_for("icpms.project_units", project_id=project_id))
    unit_selections = _service().get_unit_selections(project_id)
    return render_template("units.html", project=proj, unit_selections=unit_selections)


@bp.route("/projects/<project_id>/diagnostics", methods=["GET", "POST"])
def project_diagnostics(project_id: str) -> Any:
    proj = _store().get_project(project_id)
    if proj is None:
        return "Project not found", 404
    if request.method == "POST":
        try:
            _store().append_audit_entry(
                project_id=project_id,
                analyst=request.form["analyst"],
                action="OUTLIER_EXCLUSION",
                target=f"{request.form['sample_id']} / {request.form['analyte']}",
                old_value=request.form.get("old_value", "included"),
                new_value=request.form.get("decision", "reviewed"),
                reason=request.form["reason"],
            )
            flash("Replicate diagnostic decision logged.", "ok")
        except Exception as exc:
            flash(f"Decision error: {exc}", "error")
        return redirect(url_for("icpms.project_diagnostics", project_id=project_id))
    threshold = float(request.args.get("threshold", "50"))
    summary = _service().get_high_rsd_summary(project_id, rsd_threshold_pct=threshold)
    primary_diagnostics = [d for d in summary.diagnostics if d.severity in ("FAIL", "WARN")]
    info_diagnostics = [d for d in summary.diagnostics if d.severity == "INFO"]
    return render_template(
        "diagnostics.html",
        project=proj,
        diagnostics=summary.diagnostics,
        primary_diagnostics=primary_diagnostics,
        info_diagnostics=info_diagnostics,
        summary=summary,
        threshold=threshold,
    )


@bp.route("/glossary")
def glossary_view() -> str:
    return render_template(
        "glossary.html",
        grouped=get_glossary_by_category(),
        total_count=len(GLOSSARY_ENTRIES),
    )


@bp.route("/equipment", methods=["GET", "POST"])
def equipment_view() -> Any:
    if request.method == "POST":
        try:
            item_id = request.form["item_id"].strip()
            existing = _store().load_equipment_registry().get(item_id)
            specs = dict(existing.specs) if existing else {}
            if request.form.get("certified_rel_unc_pct"):
                specs["certified_rel_unc_pct"] = float(request.form["certified_rel_unc_pct"])
            item = EquipmentItem(
                item_id=item_id,
                category=request.form.get("category", "stock_standard"),
                name=request.form.get("name", item_id).strip(),
                status=request.form.get("status", "verified"),
                cal_date=request.form.get("cal_date") or None,
                expiry_date=request.form.get("expiry_date") or None,
                specs=specs,
                notes=request.form.get("notes", "").strip(),
            )
            _store().upsert_equipment_item(
                item,
                analyst=request.form.get("analyst", "Analyst"),
                reason=request.form.get("reason", "Updated certificate via web UI."),
            )
            flash(f"Updated certificate for {item_id}.", "ok")
        except Exception as exc:
            flash(f"Equipment update error: {exc}", "error")
        return redirect(url_for("icpms.equipment_view"))

    reg = _store().load_equipment_registry()
    today = date.today()
    items = [
        {"item": it, "expired": it.is_expired(today)}
        for it in reg.items.values()
    ]
    return render_template("equipment.html", items=items)


@bp.route("/projects/<project_id>/audit", methods=["GET", "POST"])
def project_audit(project_id: str) -> Any:
    proj = _store().get_project(project_id)
    if proj is None:
        return "Project not found", 404
    if request.method == "POST":
        analyst = (request.form.get("analyst") or "").strip()
        notes = (request.form.get("notes") or "").strip()
        if not analyst:
            flash("Analyst name is required to approve a project.", "error")
        else:
            _store().approve_project(project_id, analyst=analyst, notes=notes)
            flash(f"Project {project_id} approved by {analyst}.", "ok")
        return redirect(url_for("icpms.project_audit", project_id=project_id))

    audit_log = _store().get_audit_log(project_id)
    return render_template(
        "audit.html",
        project=proj,
        audit_log=audit_log,
        chain_valid=audit_log.verify_chain(),
    )


@bp.route("/projects/<project_id>/download")
def download_bundle(project_id: str) -> Any:
    try:
        zip_path = Path(_service().build_bundle_zip(project_id)).expanduser().resolve()
    except KeyError:
        return "Project not found", 404
    except (ValueError, FileNotFoundError) as exc:
        flash(f"Could not generate bundle: {exc}", "error")
        return redirect(url_for("icpms.project_detail", project_id=project_id))
    if not zip_path.is_file():
        flash(f"Generated bundle file was not found: {zip_path.name}", "error")
        return redirect(url_for("icpms.project_detail", project_id=project_id))
    return send_file(
        zip_path,
        mimetype="application/zip",
        as_attachment=True,
        download_name=zip_path.name,
    )


def create_app(
    *,
    db_path: str | Path | None = None,
    storage_dir: str | Path | None = None,
    secret_key: str = "dev-local-icpms-proc",
) -> Flask:
    """Application factory creating a standalone local Flask app for icpms_proc."""
    app = Flask(__name__)
    app.secret_key = os.environ.get("ICPMS_SECRET_KEY", secret_key)

    resolved_db = Path(db_path or os.environ.get("ICPMS_DB_PATH", "icpms_proc.sqlite3")).expanduser().resolve()
    resolved_storage = Path(storage_dir or os.environ.get("ICPMS_STORAGE_DIR", "icpms_storage")).expanduser().resolve()
    store = SQLiteStore(resolved_db)
    service = ProjectService(store, resolved_storage)

    app.config["ICPMS_STORE"] = store
    app.config["ICPMS_SERVICE"] = service
    app.config["ICPMS_STORAGE_DIR"] = str(resolved_storage)
    app.register_blueprint(bp)
    return app
