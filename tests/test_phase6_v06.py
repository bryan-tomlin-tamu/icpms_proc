"""v0.6.0 unit and integration tests for RL-gated RSD tiering and absolute QC checks."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from icpms_proc import (
    AnalyteInfo,
    AnalyteReading,
    CalibrationCurve,
    CalibrationPoint,
    ComprehensiveReport,
    ComprehensiveSampleBlock,
    DataManagerRun,
    QCProfile,
    QCSeverity,
    ReplicateReading,
    RunMetadata,
    SampleBlock,
    ValueWithFlag,
    __version__,
    diagnose_high_rsd,
    evaluate_run_qc,
    parse_comprehensive_csv,
    parse_datamanager_xls,
    summarize_diagnostics,
)

FIXTURE_ROOT = Path(__file__).resolve().parents[1].parent / "fixtures"
DM_27039 = FIXTURE_ROOT / "27-039" / "27-039" / "DataP.xls"
CSV_27039 = FIXTURE_ROOT / "27-039" / "27-039" / "27-039 71A, 71B, 71D CSV.CSV"
DM_27028 = FIXTURE_ROOT / "27-028" / "27-028" / "DataP.xls"
CSV_27028 = FIXTURE_ROOT / "27-028" / "27-028" / "27-028.csv"
DM_26154 = FIXTURE_ROOT / "26-154" / "26-154" / "DataP.xls"


def _make_run(
    samples: list[SampleBlock],
    *,
    analyte: str = "Mo 98",
    calibration_curves: dict[str, CalibrationCurve] | None = None,
) -> DataManagerRun:
    return DataManagerRun(
        metadata=RunMetadata(source_file="synthetic.xls"),
        analytes=[AnalyteInfo(raw_header=analyte, name=analyte, isotope=98, symbol="Mo")],
        samples=samples,
        calibration_curves=calibration_curves or {},
    )


def _make_sample(
    sample_id: str,
    *,
    row_index: int = 0,
    analyte: str = "Mo 98",
    raw_cps: float = 10.0,
    raw_rsd: float = 0.05,
    conc: float | None = 0.0,
    conc_rsd: float = 0.05,
    dataset_file: str = "syn.ds",
) -> SampleBlock:
    sb = SampleBlock(row_index=row_index, sample_id=sample_id, dataset_file=dataset_file)
    sb.readings[analyte] = AnalyteReading(
        analyte=analyte,
        raw_intensity=ValueWithFlag(raw_cps, "cps"),
        raw_intensity_rsd=ValueWithFlag(raw_rsd, ""),
        net_intensity=ValueWithFlag(raw_cps, "cps"),
        net_intensity_rsd=ValueWithFlag(raw_rsd, ""),
        concentration=ValueWithFlag(conc, "ng/mL"),
        concentration_rsd=ValueWithFlag(conc_rsd, ""),
    )
    return sb


def _make_csv_block(
    sample_id: str,
    *,
    sym: str = "Mo",
    mass: str = "98",
    concs: list[float] | None = None,
    meas: list[float] | None = None,
    dataset_file: str = "syn.ds",
) -> ComprehensiveSampleBlock:
    blk = ComprehensiveSampleBlock(
        pass_index=0,
        sample_id=sample_id,
        dataset_file=dataset_file,
        report_datetime="",
        calibration_file="",
    )
    n = len(concs or meas or [])
    for i in range(n):
        c = concs[i] if concs is not None else None
        m = meas[i] if meas is not None else None
        blk.replicates[i + 1] = [
            ReplicateReading(
                replicate_number=i + 1,
                is_name="Rh",
                analyte=sym,
                mass=mass,
                meas_intensity=m,
                net_intensity=m,
                concentration=c,
                sample_unit="ng/mL",
            )
        ]
    return blk


class TestPhase6V06(unittest.TestCase):
    def test_version_and_qc_profile_serialization(self) -> None:
        self.assertEqual(__version__, "0.6.2")
        prof = QCProfile(
            name="Test-v06",
            blank_cps_multiplier=4.0,
            low_level_rl_factor=6.0,
            sample_abs_sd_multiplier=2.5,
            low_cal_min_sb_ratio=4.5,
            low_cal_max_abs_residual_pct=15.0,
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "prof.json"
            prof.save(p)
            loaded = QCProfile.load(p)
            self.assertEqual(loaded.blank_cps_multiplier, 4.0)
            self.assertEqual(loaded.low_level_rl_factor, 6.0)
            self.assertEqual(loaded.sample_abs_sd_multiplier, 2.5)
            self.assertEqual(loaded.low_cal_min_sb_ratio, 4.5)
            self.assertEqual(loaded.low_cal_max_abs_residual_pct, 15.0)
            data = json.loads(p.read_text(encoding="utf-8"))
            self.assertIn("low_cal_min_sb_ratio", data)

    def test_synthetic_contaminated_blank_caught_even_at_low_rsd(self) -> None:
        """(a) Contaminated blank (high CPS, low 2% RSD) IS caught by BLANK_CPS_CHECK."""
        run = _make_run([
            _make_sample("Warmup Blank", row_index=0, raw_cps=10.0, conc=0.0, conc_rsd=0.2),
            _make_sample("Warmup Blank", row_index=1, raw_cps=12.0, conc=0.0, conc_rsd=0.2),
            _make_sample("Warmup Blank", row_index=2, raw_cps=8.0, conc=0.0, conc_rsd=0.2),
            _make_sample("CAL-71A-1", row_index=3, raw_cps=1000.0, conc=1.0, conc_rsd=0.02),
            # Contaminated CCB: 500 cps (50x warmup mean) with tiny 2% RSD
            _make_sample("CCB", row_index=4, raw_cps=500.0, raw_rsd=0.02, conc=0.5, conc_rsd=0.02),
        ])
        qc = evaluate_run_qc(run, QCProfile())
        cps_findings = [
            f for f in qc.findings if f.rule == "BLANK_CPS_CHECK" and f.sample_id == "CCB"
        ]
        self.assertEqual(len(cps_findings), 1)
        self.assertEqual(cps_findings[0].severity, QCSeverity.FAIL)
        self.assertGreater(cps_findings[0].measured_value, 100.0)

    def test_synthetic_healthy_noisy_blank_is_info_not_fail(self) -> None:
        """(b) Healthy noisy blank (2 +/- 8 cps, 400% RSD) lands in INFO and does NOT fail."""
        run = _make_run([
            _make_sample("Warmup Blank", row_index=0, raw_cps=2.0, raw_rsd=1.0, conc=0.0, conc_rsd=2.0),
            _make_sample("Warmup Blank", row_index=1, raw_cps=10.0, raw_rsd=1.0, conc=0.0, conc_rsd=2.0),
            _make_sample("Warmup Blank", row_index=2, raw_cps=-6.0, raw_rsd=1.0, conc=0.0, conc_rsd=2.0),
            _make_sample("CAL-71A-1", row_index=3, raw_cps=1000.0, conc=1.0, conc_rsd=0.02),
            _make_sample("Blank Check", row_index=4, raw_cps=2.0, raw_rsd=4.0, conc=0.001, conc_rsd=4.0),
        ])
        qc = evaluate_run_qc(run, QCProfile())
        cps_findings = [
            f for f in qc.findings if f.rule == "BLANK_CPS_CHECK" and f.sample_id == "Blank Check"
        ]
        self.assertEqual(len(cps_findings), 1)
        self.assertEqual(cps_findings[0].severity, QCSeverity.PASS)

        rep = ComprehensiveReport(
            source_file="syn.csv",
            sha256="0" * 64,
            blocks=[
                _make_csv_block("Blank Check", concs=[0.001, -0.002, 0.004], meas=[2.0, -6.0, 10.0])
            ]
        )
        diags = diagnose_high_rsd(run, rep, rsd_threshold_pct=20.0)
        self.assertEqual(len(diags), 1)
        self.assertEqual(diags[0].tier, "EXPECTED_LOW_LEVEL_RSD")
        self.assertEqual(diags[0].severity, "INFO")
        self.assertFalse(diags[0].is_actionable)

    def test_synthetic_below_rl_huge_abs_sd_triggers_noise_floor_exceeded(self) -> None:
        """(c) Below-RL sample with huge absolute SD triggers NOISE_FLOOR_EXCEEDED (WARN)."""
        run = _make_run([
            _make_sample("Warmup Blank", row_index=0, raw_cps=10.0, conc=0.0),
            _make_sample("Warmup Blank", row_index=1, raw_cps=11.0, conc=0.0),
            _make_sample("Warmup Blank", row_index=2, raw_cps=9.0, conc=0.0),
            _make_sample("CAL-71A-1", row_index=3, raw_cps=1000.0, conc=1.0, conc_rsd=0.02),
            _make_sample("S-LOW-NOISY", row_index=4, raw_cps=50.0, conc=0.005, conc_rsd=0.80),
        ])
        rep = ComprehensiveReport(
            source_file="syn.csv",
            sha256="0" * 64,
            blocks=[
                _make_csv_block("S-LOW-NOISY", concs=[0.001, 0.005, 0.009], meas=[10.0, 50.0, 110.0])
            ]
        )
        diags = diagnose_high_rsd(run, rep, rsd_threshold_pct=20.0, rl_by_analyte={"Mo 98": 0.05})
        self.assertEqual(len(diags), 1)
        self.assertEqual(diags[0].tier, "NOISE_FLOOR_EXCEEDED")
        self.assertEqual(diags[0].severity, "WARN")

    def test_synthetic_lowest_cal_poor_sb_and_residual(self) -> None:
        """(d) Lowest calibrator with poor S/B or bad residual triggers WARN."""
        run_sb = _make_run([
            _make_sample("Warmup Blank", row_index=0, raw_cps=100.0, conc=0.0),
            _make_sample("Warmup Blank", row_index=1, raw_cps=105.0, conc=0.0),
            _make_sample("Warmup Blank", row_index=2, raw_cps=95.0, conc=0.0),
            # S/B = 150 / 100 = 1.5 < 3.0
            _make_sample("CAL-71A-1", row_index=3, raw_cps=150.0, conc=1.0, conc_rsd=0.45),
        ])
        qc_sb = evaluate_run_qc(run_sb, QCProfile())
        sb_findings = [f for f in qc_sb.findings if f.rule == "LOW_CAL_SB_RATIO"]
        self.assertEqual(len(sb_findings), 1)
        self.assertEqual(sb_findings[0].severity, QCSeverity.WARN)

        rep_sb = ComprehensiveReport(
            source_file="syn.csv",
            sha256="0" * 64,
            blocks=[_make_csv_block("CAL-71A-1", concs=[0.6, 1.0, 1.4], meas=[110.0, 150.0, 190.0])]
        )
        diags_sb = diagnose_high_rsd(run_sb, rep_sb, rsd_threshold_pct=20.0)
        self.assertEqual(len(diags_sb), 1)
        self.assertEqual(diags_sb[0].tier, "LOW_CAL_LOW_SB")
        self.assertEqual(diags_sb[0].severity, "WARN")

        # Residual failure (good S/B, bad %RE = 35%)
        run_re = _make_run(
            [
                _make_sample("Warmup Blank", row_index=0, raw_cps=10.0, conc=0.0),
                _make_sample("Warmup Blank", row_index=1, raw_cps=12.0, conc=0.0),
                _make_sample("Warmup Blank", row_index=2, raw_cps=8.0, conc=0.0),
                _make_sample("CAL-71A-1", row_index=3, raw_cps=500.0, conc=1.0, conc_rsd=0.35),
            ],
            calibration_curves={
                "Mo 98": CalibrationCurve(
                    analyte="Mo 98",
                    points=[
                        CalibrationPoint(
                            label="Std 1",
                            net_intensity=500.0,
                            rsd_pct=35.0,
                            std_conc=1.0,
                            apparent_conc=0.65,
                            residual=-0.35,
                            residual_err_pct=-35.0,
                        )
                    ],
                )
            },
        )
        qc_re = evaluate_run_qc(run_re, QCProfile())
        re_findings = [f for f in qc_re.findings if f.rule == "LOW_CAL_RESIDUAL"]
        self.assertEqual(len(re_findings), 1)
        self.assertEqual(re_findings[0].severity, QCSeverity.WARN)

        diags_re = diagnose_high_rsd(run_re, rep_sb, rsd_threshold_pct=20.0)
        self.assertEqual(len(diags_re), 1)
        self.assertEqual(diags_re[0].tier, "LOW_CAL_RESIDUAL")
        self.assertEqual(diags_re[0].severity, "WARN")

    def test_synthetic_quantified_high_rsd_tiers(self) -> None:
        """(e) Quantified sample >= 5x RL stays FAIL/ACTIONABLE; RL <= c < 5x RL is WARN."""
        run = _make_run([
            _make_sample("Warmup Blank", row_index=0, raw_cps=10.0, conc=0.0),
            _make_sample("Warmup Blank", row_index=1, raw_cps=10.0, conc=0.0),
            _make_sample("Warmup Blank", row_index=2, raw_cps=10.0, conc=0.0),
            _make_sample("CAL-71A-1", row_index=3, raw_cps=1000.0, conc=1.0, conc_rsd=0.02),
            _make_sample("S-MID", row_index=4, raw_cps=200.0, conc=0.20, conc_rsd=0.35),   # 2x RL -> WARN
            _make_sample("S-HIGH", row_index=5, raw_cps=2000.0, conc=2.0, conc_rsd=0.35),   # 20x RL -> FAIL
        ])
        rep = ComprehensiveReport(
            source_file="syn.csv",
            sha256="0" * 64,
            blocks=[
                _make_csv_block("S-MID", concs=[0.13, 0.20, 0.27]),
                _make_csv_block("S-HIGH", concs=[1.3, 2.0, 2.7]),
            ]
        )
        diags = diagnose_high_rsd(run, rep, rsd_threshold_pct=20.0, rl_by_analyte={"Mo 98": 0.10})
        summary = summarize_diagnostics(diags)
        self.assertEqual(summary.total_count, 2)
        self.assertEqual(summary.warn_count, 1)
        self.assertEqual(summary.actionable_count, 1)
        by_id = {d.sample_id: d for d in diags}
        self.assertEqual(by_id["S-MID"].tier, "QUANTIFIED_HIGH_RSD")
        self.assertEqual(by_id["S-MID"].severity, "WARN")
        self.assertFalse(by_id["S-MID"].is_actionable)
        self.assertEqual(by_id["S-HIGH"].tier, "QUANTIFIED_HIGH_RSD")
        self.assertEqual(by_id["S-HIGH"].severity, "FAIL")
        self.assertTrue(by_id["S-HIGH"].is_actionable)

    def test_real_archives_v06(self) -> None:
        if DM_27039.exists() and CSV_27039.exists():
            run_39 = parse_datamanager_xls(DM_27039)
            rep_39 = parse_comprehensive_csv(CSV_27039)
            qc_39 = evaluate_run_qc(run_39, QCProfile())
            self.assertTrue(any(f.rule == "BLANK_CPS_CHECK" for f in qc_39.findings))
            self.assertTrue(any(f.rule == "LOW_CAL_SB_RATIO" for f in qc_39.findings))
            diags_39 = diagnose_high_rsd(run_39, rep_39, rsd_threshold_pct=50.0)
            sum_39 = summarize_diagnostics(diags_39)
            self.assertEqual(
                sum_39.actionable_count + sum_39.warn_count + sum_39.info_low_level_count,
                sum_39.total_count,
            )
            self.assertLess(sum_39.actionable_count, sum_39.total_count)
            print(
                f"\n[27-039 v0.6.0 @ RSD>=50%] total (before)={sum_39.total_count}, "
                f"actionable FAIL (after)={sum_39.actionable_count}, "
                f"warn={sum_39.warn_count}, info_low_level={sum_39.info_low_level_count}"
            )

        if DM_27028.exists() and CSV_27028.exists():
            run_28 = parse_datamanager_xls(DM_27028)
            rep_28 = parse_comprehensive_csv(CSV_27028)
            qc_28 = evaluate_run_qc(run_28, QCProfile())
            self.assertTrue(any(f.rule == "BLANK_CPS_CHECK" for f in qc_28.findings))
            diags_28 = diagnose_high_rsd(run_28, rep_28, rsd_threshold_pct=50.0)
            sum_28 = summarize_diagnostics(diags_28)
            self.assertEqual(
                sum_28.actionable_count + sum_28.warn_count + sum_28.info_low_level_count,
                sum_28.total_count,
            )

        if DM_26154.exists():
            run_54 = parse_datamanager_xls(DM_26154)
            qc_54 = evaluate_run_qc(run_54, QCProfile())
            self.assertTrue(any(f.rule == "BLANK_CPS_CHECK" for f in qc_54.findings))

    def test_web_templates_render_v06(self) -> None:
        from jinja2 import Environment, FileSystemLoader

        tmpl_dir = Path(__file__).resolve().parents[1] / "icpms_proc" / "web" / "templates"
        env = Environment(loader=FileSystemLoader(str(tmpl_dir)))
        env.globals["url_for"] = lambda endpoint, **kw: f"/{endpoint}"
        env.globals["get_flashed_messages"] = lambda with_categories=False: []

        diag_t = env.get_template("diagnostics.html")
        run = _make_run([_make_sample("Blank Check", row_index=0, raw_cps=2.0, conc=0.0, conc_rsd=2.0)])
        rep = ComprehensiveReport(
            source_file="syn.csv",
            sha256="0" * 64,
            blocks=[_make_csv_block("Blank Check", concs=[0.0, 0.01, -0.01], meas=[1.0, 2.0, 3.0])]
        )
        diags = diagnose_high_rsd(run, rep, rsd_threshold_pct=20.0)
        summary = summarize_diagnostics(diags)
        html_diag = diag_t.render(
            project={"project_id": "27-039"},
            diagnostics=summary.diagnostics,
            primary_diagnostics=[d for d in summary.diagnostics if d.severity in ("FAIL", "WARN")],
            info_diagnostics=[d for d in summary.diagnostics if d.severity == "INFO"],
            summary=summary,
            threshold=50.0,
        )
        self.assertIn("<details>", html_diag)
        self.assertIn("EXPECTED_LOW_LEVEL_RSD", html_diag)

        proj_t = env.get_template("project.html")
        html_proj = proj_t.render(
            project={"project_id": "27-039"},
            counts={
                "PASS": 10,
                "WARN": 2,
                "FAIL": 1,
                "MISSING_QC": 1,
                "PULSE_SATURATED": 0,
                "BLANK_CPS_CHECK": 5,
                "BLANK_CPS_FAIL": 1,
                "LOW_CAL_SB_RATIO": 3,
                "LOW_CAL_SB_WARN": 1,
            },
            findings=[],
            sev_filter="",
            rule_filter="",
        )
        self.assertIn("BLANK_CPS_CHECK", html_proj)
        self.assertIn("LOW_CAL_SB_RATIO", html_proj)


if __name__ == "__main__":
    unittest.main()
