"""Phase 1 automated verification suite for icpms_proc.

Runs directly against extracted 26-154 and 27-028 project fixtures.
Compatible with both ``pytest`` and ``python3 -m unittest``.

Override fixture directory with environment variable ``ICPMS_FIXTURES_DIR``.
"""

from __future__ import annotations

import math
import os
import unittest
from pathlib import Path

import openpyxl

from icpms_proc import (
    DetectorMode,
    DirectLiquid,
    GasMode,
    GravimetricDigest,
    MoistureCorrection,
    PrepPipeline,
    ReadingFlag,
    SerialDilution,
    VolumetricDilution,
    below_rl_format,
    build_sha256_manifest,
    calculate_pql,
    calculate_rl,
    convert_unit,
    normalize_unit,
    parse_balance_dat,
    parse_comprehensive_csv,
    parse_datamanager_xls,
    propagate_linear_uncertainty,
)


def _find_fixtures_root() -> Path:
    env = os.environ.get("ICPMS_FIXTURES_DIR")
    if env:
        return Path(env)
    # Default relative path inside the workspace sandbox
    candidate = Path(__file__).resolve().parent.parent.parent / "fixtures"
    if candidate.exists():
        return candidate
    raise FileNotFoundError(
        "Fixture directory not found. Set ICPMS_FIXTURES_DIR to the folder containing 26-154/ and 27-028/."
    )


FIXTURES = _find_fixtures_root()
DIR_26_154 = FIXTURES / "26-154" / "26-154"
DIR_27_028 = FIXTURES / "27-028" / "27-028"


class TestPhase1Fixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.run_26_154_p = parse_datamanager_xls(DIR_26_154 / "26-154 DataP.xls")
        cls.run_27_028_p = parse_datamanager_xls(DIR_27_028 / "27-028 DataP.xls")
        cls.run_27_028_a = parse_datamanager_xls(DIR_27_028 / "27-028 DataA.xls")
        cls.run_27_028_d = parse_datamanager_xls(DIR_27_028 / "27-028 DataD.xls")
        cls.dat_26_154 = parse_balance_dat(DIR_26_154 / "26-154.dat")
        cls.csv_26_154 = parse_comprehensive_csv(DIR_26_154 / "26-154.csv")
        cls.csv_27_028 = parse_comprehensive_csv(DIR_27_028 / "27-028.csv")

    def test_datamanager_sample_counts_and_modes(self) -> None:
        self.assertEqual(self.run_26_154_p.metadata.detector_mode, DetectorMode.PULSE)
        self.assertEqual(self.run_26_154_p.sample_count, 67)
        self.assertEqual(self.run_26_154_p.analyte_names, ["Mo 98"])
        self.assertEqual(self.run_26_154_p.internal_standard_names, ["Rh (IS1) 103"])
        self.assertEqual(self.run_26_154_p.warnings, [])

        self.assertEqual(self.run_27_028_p.metadata.detector_mode, DetectorMode.PULSE)
        self.assertEqual(self.run_27_028_a.metadata.detector_mode, DetectorMode.ANALOG)
        self.assertEqual(self.run_27_028_d.metadata.detector_mode, DetectorMode.DUAL)
        for run in (self.run_27_028_p, self.run_27_028_a, self.run_27_028_d):
            self.assertEqual(run.sample_count, 72)
            self.assertEqual(len(run.analyte_names), 17)
            self.assertEqual(run.internal_standard_names, ["In (IS1) 115", "In (IS3) 115"])
            self.assertEqual(run.warnings, [])

    def test_datamanager_gas_modes_and_datetime_parsing(self) -> None:
        gas_map = {a.name: a.gas_mode for a in self.run_27_028_p.analytes}
        self.assertEqual(gas_map["Al 27"], GasMode.STANDARD)
        self.assertEqual(gas_map["Fe 56 Helium KED"], GasMode.HELIUM_KED)
        self.assertEqual(gas_map["Zn 66"], GasMode.STANDARD)
        self.assertEqual(gas_map["Zn -1 66 Helium KED"], GasMode.HELIUM_KED)
        # All acquisition timestamps parsed cleanly across 24h and 12h sheets
        for s in self.run_26_154_p.samples:
            self.assertIsNotNone(s.acquisition_time)
        for s in self.run_27_028_p.samples:
            self.assertIsNotNone(s.acquisition_time)

    def test_datamanager_pulse_saturation_count_55(self) -> None:
        sat = self.run_27_028_p.saturation_counts
        self.assertEqual(sat["Raw Intensities"], 55)
        self.assertEqual(sat["Raw Intensities RSDs"], 55)
        self.assertEqual(sat["Net Intensities"], 55)
        self.assertEqual(sat["Net Intensities RSDs"], 55)
        self.assertEqual(sat["Concentrations"], 55)
        self.assertEqual(sat["Concentrations RSDs"], 55)
        self.assertEqual(sat["Unfactored Concentrations"], 55)
        # Ensure saturated cells have value=None and PULSE_SATURATED flag
        flagged_cells = [
            s.readings[a].raw_intensity
            for s in self.run_27_028_p.samples
            for a in self.run_27_028_p.analyte_names
            if s.readings[a].raw_intensity.flag == ReadingFlag.PULSE_SATURATED
        ]
        self.assertEqual(len(flagged_cells), 55)
        self.assertTrue(all(c.value is None for c in flagged_cells))

    def test_datamanager_calibration_curves_parsed(self) -> None:
        self.assertIn("Mo 98", self.run_26_154_p.calibration_curves)
        mo = self.run_26_154_p.calibration_curves["Mo 98"]
        self.assertEqual(len(mo.points), 10)  # Blank + 9 standards
        self.assertAlmostEqual(mo.corr_coeff or 0.0, 0.9999039691203813, places=10)
        self.assertAlmostEqual(mo.slope or 0.0, 0.0982329845706754, places=10)
        self.assertEqual(mo.conc_unit, "ng/mL")

        self.assertIn("Al 27", self.run_27_028_p.calibration_curves)
        al = self.run_27_028_p.calibration_curves["Al 27"]
        self.assertEqual(len(al.points), 9)  # Blank + 8 standards
        self.assertAlmostEqual(al.corr_coeff or 0.0, 0.9997998445300507, places=10)

    def test_balance_dat_50x3_and_line_101_warning(self) -> None:
        self.assertEqual(len(self.dat_26_154.entries), 150)
        self.assertEqual(sorted(self.dat_26_154.by_stage.keys()), ["Aliquot 1 mL", "Digest", "Dry Sample"])
        for stage in ("Dry Sample", "Digest", "Aliquot 1 mL"):
            self.assertEqual(len(self.dat_26_154.by_stage[stage]), 50)
            ids = [e.sample_id for e in self.dat_26_154.by_stage[stage]]
            self.assertEqual(ids, [f"{i:02d}" for i in range(1, 51)])

        self.assertEqual(len(self.dat_26_154.warnings), 1)
        w = self.dat_26_154.warnings[0]
        self.assertEqual(w.line_number, 101)
        self.assertIn("9.39301", w.raw_content)

    def test_comprehensive_csv_multi_pass_indexing(self) -> None:
        self.assertEqual(len(self.csv_27_028.blocks), 216)
        self.assertEqual(len(self.csv_27_028.index), 216)
        self.assertEqual(self.csv_27_028.pass_count, 3)
        self.assertEqual(self.csv_27_028.warnings, [])
        # Spot-check duplicate RSD parsing & replicate extraction
        first_block = self.csv_26_154.blocks[0]
        self.assertEqual(first_block.sample_id, "Warmup Blank")
        self.assertEqual(len(first_block.summary_rows), 2)
        self.assertAlmostEqual(first_block.summary_rows[0].intensity_rsd_pct or 0.0, 28.4, places=3)
        self.assertIsNone(first_block.summary_rows[0].conc_rsd_pct)
        self.assertEqual(len(first_block.replicates), 5)

    def test_unit_normalization_and_27_028_al_bug_catch(self) -> None:
        # Unicode U+1D707 mathematical italic mu -> standard micro sign U+00B5
        self.assertEqual(normalize_unit("\U0001d707g/mL"), "µg/mL")
        self.assertEqual(normalize_unit("\U0001d707g/g"), "µg/g")
        self.assertAlmostEqual(convert_unit(1000.0, "ng/g", "µg/g"), 1.0, places=12)
        self.assertAlmostEqual(convert_unit(1e7, "ng/g", "wt%"), 1.0, places=12)
        self.assertAlmostEqual(convert_unit(1e6, "ng/mL", "mg/mL"), 1.0, places=12)
        with self.assertRaises(ValueError):
            convert_unit(1.0, "ng/g", "ng/mL")

        # Verify unit-safe propagation catches the 10x Al uncertainty bug in 27-028 Summary (per mil)
        wb = openpyxl.load_workbook(DIR_27_028 / "27-028 Calculations Dual.xlsx", data_only=True)
        mf_ppb = wb["Mass Fractions  (ppb)"].cell(4, 3).value  # Sample 3, Al
        conc_rsd = wb["Conc. RSD"].cell(4, 3).value
        wb_val_permil = wb["Summary (per mil)"].cell(4, 3).value
        wb_unc_permil_buggy = wb["Summary (per mil)"].cell(4, 4).value

        safe_val, safe_unc = propagate_linear_uncertainty(mf_ppb, conc_rsd, "ng/mL", "mg/mL")
        self.assertTrue(math.isclose(safe_val, wb_val_permil, rel_tol=1e-9))
        # Workbook divided by 1e7 instead of 1e6 -> safe_unc is exactly 10x wb_unc_permil_buggy
        self.assertTrue(math.isclose(safe_unc / wb_unc_permil_buggy, 10.0, rel_tol=1e-9))

    def test_pql_rl_dilution_and_mass_fractions_match_workbooks(self) -> None:
        # 26-154 PQL check for Mo 98
        wb1 = openpyxl.load_workbook(DIR_26_154 / "26-154 Calculations Pulse.xlsx", data_only=True)
        wb1_pql = wb1["PQL"].cell(6, 9).value
        warmup_mo = [
            s.readings["Mo 98"].raw_intensity.value
            for s in self.run_26_154_p.samples[:5]
        ]
        low_std_mo = next(
            s.readings["Mo 98"].raw_intensity.value
            for s in self.run_26_154_p.samples
            if s.sample_id == "71B-0.1"
        )
        calc_pql_mo = calculate_pql(warmup_mo, c_low_std=0.1, i_raw_low_std=low_std_mo)
        self.assertTrue(math.isclose(calc_pql_mo, wb1_pql, rel_tol=1e-9))

        # 26-154 Prep factor check for Sample 1..50 (unit = mL/g)
        dry_list = self.dat_26_154.by_stage["Dry Sample"]
        dig_list = self.dat_26_154.by_stage["Digest"]
        aliq_list = self.dat_26_154.by_stage["Aliquot 1 mL"]
        ws_prep = wb1["Prep"]
        for i in range(5):
            pipe = PrepPipeline([
                GravimetricDigest(
                    dry_sample_mass_g=dry_list[i].net_g,
                    digest_mass_g=dig_list[i].net_g,
                    aliquot_mass_g=aliq_list[i].net_g,
                    aliquot_vol_ml=1.0,
                ),
                VolumetricDilution(aliquot_vol_ml=1.0, final_vol_ml=10.0),
            ])
            res = pipe.compute()
            self.assertEqual(res.unit, "mL/g")
            wb_factor = ws_prep.cell(2 + i, 11).value
            self.assertTrue(math.isclose(res.factor, wb_factor, rel_tol=1e-9))

        # Check RL and below-RL formatting
        rl = calculate_rl(calc_pql_mo, 1654.7349944704276)
        self.assertTrue(math.isclose(rl, wb1["Reporting Limits"].cell(2, 3).value, rel_tol=1e-3))
        self.assertEqual(below_rl_format(1.0, 2.341, decimals=2), "< 2.35")

        # 26-154 Mass fraction check (Sample 1..5)
        ws_mf = wb1["Mass Fractions  (ppb)"]
        ws_conc = wb1["Conc."]
        for i in range(5):
            pipe = PrepPipeline([
                GravimetricDigest(
                    dry_sample_mass_g=dry_list[i].net_g,
                    digest_mass_g=dig_list[i].net_g,
                    aliquot_mass_g=aliq_list[i].net_g,
                    aliquot_vol_ml=1.0,
                ),
                VolumetricDilution(aliquot_vol_ml=1.0, final_vol_ml=10.0),
            ])
            conc_val = ws_conc.cell(2 + i, 3).value
            mf_val, mf_unit = pipe.apply_to_concentration(conc_val)
            self.assertEqual(mf_unit, "ng/g")
            self.assertTrue(math.isclose(mf_val, ws_mf.cell(2 + i, 3).value, rel_tol=1e-9))

        # 27-028 PQL check for Al 27
        wb2 = openpyxl.load_workbook(DIR_27_028 / "27-028 Calculations Dual.xlsx", data_only=True)
        wb2_al_pql = wb2["PQL"].cell(6, 9).value
        warmup_al = [
            s.readings["Al 27"].raw_intensity.value
            for s in self.run_27_028_p.samples[:5]
        ]
        low_std_al = next(
            s.readings["Al 27"].raw_intensity.value
            for s in self.run_27_028_p.samples
            if s.sample_id == "71A-1"
        )
        calc_pql_al = calculate_pql(warmup_al, c_low_std=1.0, i_raw_low_std=low_std_al)
        self.assertTrue(math.isclose(calc_pql_al, wb2_al_pql, rel_tol=1e-9))

    def test_prep_steps_and_sha256_manifest(self) -> None:
        self.assertAlmostEqual(DirectLiquid().compute().factor, 1.0)
        self.assertAlmostEqual(SerialDilution([(1, 10), (2, 10)]).compute().factor, 50.0)
        self.assertAlmostEqual(MoistureCorrection(0.2).compute().factor, 1.25)

        manifest = build_sha256_manifest([
            DIR_26_154 / "26-154 DataP.xls",
            DIR_26_154 / "26-154.dat",
        ])
        self.assertEqual(len(manifest), 2)
        self.assertEqual(len(manifest[0].sha256), 64)
        self.assertEqual(manifest[0].sha256, self.run_26_154_p.metadata.sha256)
        self.assertEqual(manifest[1].sha256, self.dat_26_154.sha256)


if __name__ == "__main__":
    unittest.main()
