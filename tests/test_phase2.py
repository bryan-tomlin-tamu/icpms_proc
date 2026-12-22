"""Phase 2 automated verification suite for icpms_proc.

Covers real-archive tests on 26-154 and 27-028 plus synthetic QC fixtures
exercising every QC rule path, Grubbs/Dixon outlier tests, equipment registry,
and logged manual gas-mode overrides.

Compatible with both ``pytest`` and ``python3 -m unittest``.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date
from pathlib import Path

from icpms_proc import (
    AnalyteInfo,
    AnalyteReading,
    CalibrationCurve,
    DataManagerRun,
    DetectorMode,
    EquipmentItem,
    EquipmentRegistry,
    GasMode,
    InternalStandardReading,
    QCProfile,
    QCSeverity,
    QCType,
    ReadingFlag,
    RunMetadata,
    SampleBlock,
    ValueWithFlag,
    analyze_replicates,
    classify_sample,
    diagnose_high_rsd,
    dixon_q_test,
    evaluate_run_qc,
    grubbs_test,
    parse_comprehensive_csv,
    parse_datamanager_xls,
    select_duplicate_modes,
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


def _make_sample(
    idx: int,
    sample_id: str,
    conc: float | None,
    raw_cps: float = 1000.0,
    is_ratio: float | None = 1.0,
    saturated: bool = False,
) -> SampleBlock:
    flag = ReadingFlag.PULSE_SATURATED if saturated else ReadingFlag.OK
    val = None if saturated else conc
    return SampleBlock(
        row_index=idx,
        sample_id=sample_id,
        readings={
            "As 75": AnalyteReading(
                analyte="As 75",
                gas_mode=GasMode.STANDARD,
                raw_intensity=ValueWithFlag(value=None if saturated else raw_cps, unit="cps", flag=flag),
                concentration=ValueWithFlag(value=val, unit="ng/mL", flag=flag),
            )
        },
        internal_standards=(
            {"Rh (IS1) 103": InternalStandardReading(name="Rh (IS1) 103", ratio=is_ratio)}
            if is_ratio is not None
            else {}
        ),
    )


def _make_synthetic_run(samples: list[SampleBlock], corr_coeff: float = 0.999) -> DataManagerRun:
    return DataManagerRun(
        metadata=RunMetadata(source_file="synthetic.xls", detector_mode=DetectorMode.PULSE),
        analytes=[AnalyteInfo(raw_header="As 75\n(cps)", name="As 75", symbol="As", isotope="75", unit="cps")],
        internal_standard_names=["Rh (IS1) 103"],
        samples=samples,
        calibration_curves={"As 75": CalibrationCurve(analyte="As 75", corr_coeff=corr_coeff)},
    )


class TestPhase2RealFixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.run_26_154 = parse_datamanager_xls(DIR_26_154 / "26-154 DataP.xls")
        cls.run_27_028 = parse_datamanager_xls(DIR_27_028 / "27-028 DataP.xls")
        cls.csv_27_028 = parse_comprehensive_csv(DIR_27_028 / "27-028.csv")

    def test_qc_classification_real_runs_and_missing_qc(self) -> None:
        self.assertEqual(classify_sample("Warmup Blank").qc_type, QCType.WARMUP)
        self.assertEqual(classify_sample("Cal. Blank").qc_type, QCType.CAL_BLK)
        self.assertEqual(classify_sample("Blank Check").qc_type, QCType.UNKNOWN_BLANK)
        c71a = classify_sample("71A-10")
        self.assertEqual(c71a.qc_type, QCType.CAL_STD)
        self.assertEqual(c71a.stock_id, "71A")
        self.assertEqual(c71a.expected_conc, 10.0)
        c71b = classify_sample("71B-0.1")
        self.assertEqual(c71b.qc_type, QCType.CAL_STD)
        self.assertEqual(c71b.stock_id, "71B")
        self.assertEqual(c71b.expected_conc, 0.1)

        # Evaluate both real runs -> must emit MISSING_QC warning
        for run in (self.run_26_154, self.run_27_028):
            ev = evaluate_run_qc(run)
            missing = [f for f in ev.findings if f.rule == "MISSING_QC"]
            self.assertEqual(len(missing), 1)
            self.assertEqual(missing[0].severity, QCSeverity.WARN)
            self.assertIn("CCV", missing[0].message)
            self.assertIn("CCB", missing[0].message)
            self.assertIn("ICV", missing[0].message)
            self.assertIn("CRM", missing[0].message)
            self.assertIn("DUP", missing[0].message)

        # 27-028 DataP should emit pulse saturation warnings matching its 55 'S' cells
        ev27 = evaluate_run_qc(self.run_27_028)
        sat_findings = [f for f in ev27.findings if f.rule == "PULSE_SATURATED"]
        self.assertEqual(len(sat_findings), 55)

    def test_zn_std_vs_ked_mode_selection_and_manual_override(self) -> None:
        selections = select_duplicate_modes(self.run_27_028)
        self.assertIn("Zn 66", selections)
        zn = selections["Zn 66"]
        self.assertEqual(len(zn.candidates), 2)
        self.assertEqual(zn.auto_selected, "Zn -1 66 Helium KED")
        self.assertEqual(zn.selected, "Zn -1 66 Helium KED")
        winner = zn.candidates[0]
        runner_up = zn.candidates[1]
        self.assertLess(winner.warmup_mean_cps or 1e9, runner_up.warmup_mean_cps or 0.0)
        self.assertEqual(winner.saturation_count, 0)
        self.assertEqual(runner_up.saturation_count, 1)

        # Apply audited manual override
        overridden = zn.apply_override(
            new_mode="Zn 66",
            analyst="A. Chemist",
            reason="Customer requested historical STD mode continuity.",
            timestamp="2026-12-21T11:00:00Z",
        )
        self.assertEqual(overridden.auto_selected, "Zn -1 66 Helium KED")
        self.assertEqual(overridden.selected, "Zn 66")
        self.assertIsNotNone(overridden.override)
        self.assertEqual(overridden.override.analyst, "A. Chemist")
        self.assertEqual(overridden.override.old_mode, "Zn -1 66 Helium KED")
        self.assertEqual(overridden.override.new_mode, "Zn 66")

    def test_high_rsd_diagnostics_join_27_028_csv(self) -> None:
        diags = diagnose_high_rsd(self.run_27_028, self.csv_27_028, rsd_threshold_pct=50.0)
        self.assertGreater(len(diags), 0)
        # Ensure known high-RSD sample (27-028-02 Cd 111) is found and joined to 5 replicates
        cd_diag = next((d for d in diags if d.sample_id == "27-028-02" and d.analyte == "Cd 111"), None)
        self.assertIsNotNone(cd_diag)
        self.assertEqual(len(cd_diag.values), 5)
        self.assertIsNotNone(cd_diag.grubbs)
        self.assertIsNotNone(cd_diag.dixon_q)

    def test_equipment_registry_defaults_and_persistence(self) -> None:
        reg = EquipmentRegistry.with_defaults()
        unverified = reg.list_unverified()
        self.assertEqual(len(unverified), 10)
        self.assertIsNotNone(reg.get("IV-ICPMS-71A"))
        self.assertIsNotNone(reg.get("IV-ICPMS-71B"))
        self.assertFalse(reg.is_expired("IV-ICPMS-71A"))

        # Add certified item with expiry and test round-trip save/import
        reg.add_or_update_item(
            EquipmentItem(
                item_id="BAL-001",
                category="balance",
                name="Mettler Toledo XPR205",
                status="verified",
                cal_date="2025-01-01",
                expiry_date="2026-01-01",
                specs={"readability_g": 0.00001},
            )
        )
        self.assertTrue(reg.is_expired("BAL-001", as_of=date(2026, 6, 1)))
        self.assertFalse(reg.is_expired("BAL-001", as_of=date(2025, 6, 1)))

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "equipment.json"
            reg.save(p)
            loaded = EquipmentRegistry.import_from_file(p)
            self.assertEqual(loaded.get("BAL-001").status, "verified")
            self.assertEqual(len(loaded.list_unverified()), 10)


class TestPhase2SyntheticQC(unittest.TestCase):
    def test_all_qc_classifier_patterns(self) -> None:
        cases = [
            ("CAL-BLK", QCType.CAL_BLK, None, None),
            ("CAL-71A-50", QCType.CAL_STD, 50.0, None),
            ("ICV-25", QCType.ICV, 25.0, None),
            ("ICB", QCType.ICB, None, None),
            ("CCV-50", QCType.CCV, 50.0, None),
            ("CCB", QCType.CCB, None, None),
            ("RINSE", QCType.RINSE, None, None),
            ("MB", QCType.MB, None, None),
            ("LCS-50", QCType.LCS, 50.0, None),
            ("CRM-1640a", QCType.CRM, None, "1640a"),
            ("SRM-1643f", QCType.CRM, None, "1643f"),
            ("DUP-S01", QCType.DUP, None, "S01"),
            ("PDUP-S02", QCType.DUP, None, "S02"),
            ("LDUP-S03", QCType.DUP, None, "S03"),
            ("MS-S01-50", QCType.MS, 50.0, "S01"),
            ("MSD-S01-50", QCType.MSD, 50.0, "S01"),
        ]
        for sid, expected_type, expected_conc, expected_parent in cases:
            c = classify_sample(sid)
            self.assertEqual(c.qc_type, expected_type, msg=f"Failed for {sid}")
            self.assertEqual(c.expected_conc, expected_conc, msg=f"Conc mismatch for {sid}")
            self.assertEqual(c.parent_id, expected_parent, msg=f"Parent mismatch for {sid}")

    def test_synthetic_qc_pass_and_fail_paths(self) -> None:
        samples = [
            _make_sample(1, "Warmup Blank", None, raw_cps=10.0, is_ratio=None),
            _make_sample(2, "Warmup Blank", None, raw_cps=12.0, is_ratio=None),
            _make_sample(3, "CAL-71A-1", 1.0, raw_cps=1000.0, is_ratio=1.0),
            # Passing QC set
            _make_sample(4, "ICV-25", 25.5, is_ratio=1.02),
            _make_sample(5, "ICB", 0.01, is_ratio=0.98),
            _make_sample(6, "CCV-50", 49.0, is_ratio=1.00),
            _make_sample(7, "CCB", 0.005, is_ratio=0.99),
            _make_sample(8, "MB", 0.01, is_ratio=1.01),
            _make_sample(9, "LCS-50", 52.0, is_ratio=1.00),
            _make_sample(10, "CRM-1640a", 10.0, is_ratio=1.00),
            _make_sample(11, "S01", 100.0, is_ratio=1.00),
            _make_sample(12, "DUP-S01", 105.0, is_ratio=1.00),   # RPD = 4.9% PASS
            _make_sample(13, "MS-S01-50", 148.0, is_ratio=1.00),  # rec = 96% PASS
            _make_sample(14, "MSD-S01-50", 155.0, is_ratio=1.00), # rec = 110% PASS
            # Failing QC set
            _make_sample(15, "ICV-25", 18.0, is_ratio=0.62),      # ICV FAIL + IS FAIL
            _make_sample(16, "CCV-50", 60.0, is_ratio=1.35),      # CCV FAIL + IS FAIL
            _make_sample(17, "CCB", 2.0, is_ratio=1.00),          # CCB FAIL (> PQL)
            _make_sample(18, "ICB", 2.0, is_ratio=1.00),          # ICB FAIL
            _make_sample(19, "MB", 2.0, is_ratio=1.00),           # MB FAIL
            _make_sample(20, "LCS-50", 30.0, is_ratio=1.00),      # LCS FAIL (60%)
            _make_sample(21, "DUP-S01", 150.0, is_ratio=1.00),    # RPD = 40% FAIL
            _make_sample(22, "MS-S01-50", 170.0, is_ratio=1.00),  # rec = 140% FAIL
            _make_sample(23, "MSD-S01-50", 130.0, is_ratio=1.00), # rec = 60% FAIL
        ]
        run = _make_synthetic_run(samples, corr_coeff=0.999)
        prof = QCProfile()
        ev = evaluate_run_qc(run, prof)

        def _severities(rule: str) -> list[QCSeverity]:
            return [f.severity for f in ev.findings if f.rule == rule]

        for rule in ("ICV_RECOVERY", "CCV_RECOVERY", "CCB_BLANK", "ICB_BLANK", "MB_BLANK", "LCS_RECOVERY", "DUP_RPD", "MS_RECOVERY", "MSD_RECOVERY"):
            sevs = _severities(rule)
            self.assertIn(QCSeverity.PASS, sevs, msg=f"Expected PASS for {rule}")
            self.assertIn(QCSeverity.FAIL, sevs, msg=f"Expected FAIL for {rule}")

        is_sevs = _severities("IS_RECOVERY")
        self.assertIn(QCSeverity.PASS, is_sevs)
        self.assertEqual(is_sevs.count(QCSeverity.FAIL), 2)
        self.assertEqual([f for f in ev.findings if f.rule == "MISSING_QC"], [])

        # Profile save/load round-trip
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "qc_profile.json"
            prof.save(p)
            loaded = QCProfile.load(p)
            self.assertEqual(loaded.to_dict(), prof.to_dict())

    def test_grubbs_dixon_and_low_precision_warning(self) -> None:
        # Clear outlier at index 4 (spiked replicate)
        spiked = [10.0, 10.2, 9.9, 10.1, 25.0]
        g = grubbs_test(spiked)
        d = dixon_q_test(spiked)
        self.assertIsNotNone(g)
        self.assertTrue(g.is_outlier)
        self.assertEqual(g.flagged_index, 4)
        self.assertIsNotNone(d)
        self.assertTrue(d.is_outlier)
        self.assertEqual(d.flagged_index, 4)

        diag = analyze_replicates(spiked, sample_id="S01", analyte="Cu 63", dm_conc_rsd_pct=52.0)
        self.assertIsNotNone(diag.recalc_mean)
        self.assertAlmostEqual(diag.recalc_mean, 10.05, places=2)
        self.assertLess(diag.recalc_rsd_pct or 100.0, 2.0)
        self.assertLess(diag.delta_pct or 0.0, -20.0)

        # Low-precision rounded CSV warning
        rounded = [1.0, 1.0, 1.0, 1.0, 2.0]
        diag_lp = analyze_replicates(rounded, sample_id="S02", analyte="Cd 111", dm_conc_rsd_pct=35.0)
        self.assertTrue(diag_lp.low_precision_csv)
        self.assertTrue(any("LOW_PRECISION_CSV" in w for w in diag_lp.warnings))


if __name__ == "__main__":
    unittest.main()
