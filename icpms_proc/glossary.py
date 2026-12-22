"""Structured glossary dataset for icpms_proc UI and documentation.

Reusable across the local Flask review UI and the future TAMU EAL PostgreSQL dashboard.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True)
class GlossaryEntry:
    """Single glossary entry with unique code, human-readable term, category, and definition."""

    code: str
    term: str
    category: str
    definition: str
    see_also: tuple[str, ...] = ()


GLOSSARY_CATEGORIES: tuple[str, ...] = (
    "QC Sample Labels & Standards",
    "QC Rules & Absolute Checks",
    "High-RSD Diagnostics & Statistics",
    "Instrument & Acquisition Terms",
    "Quantitation, Uncertainty & Units",
    "Audit, Provenance & Equipment Registry",
)

GLOSSARY_ENTRIES: tuple[GlossaryEntry, ...] = (
    # ── 1. QC Sample Labels & Standards ──────────────────────────────────────
    GlossaryEntry(
        code="CAL-BLK",
        term="Calibration Blank",
        category="QC Sample Labels & Standards",
        definition=(
            "Matrix-matched acid blank analyzed before calibration standards to set the zero-"
            "concentration baseline (intercept / background subtraction) for each calibration curve."
        ),
        see_also=("BLANK_CPS_CHECK", "WARMUP"),
    ),
    GlossaryEntry(
        code="CAL-<stock>-<conc>",
        term="Calibration Standard (71A/71B/71C/71D aliases)",
        category="QC Sample Labels & Standards",
        definition=(
            "Known-concentration standard used to construct the linear calibration curve. Naming "
            "supports both CAL-<stock>-<conc> and stock aliases such as 71A-*, 71B-*, 71C-*, and "
            "71D-* (for example, IV-ICPMS-71A, IV-ICPMS-71B, IV-ICPMS-71C, IV-ICPMS-71D)."
        ),
        see_also=("LOW_CAL_SB_RATIO", "R²"),
    ),
    GlossaryEntry(
        code="ICV",
        term="Initial Calibration Verification",
        category="QC Sample Labels & Standards",
        definition=(
            "Mid-range verification standard (ideally from a second, independent source) run "
            "immediately after calibration to confirm curve accuracy before analyzing samples."
        ),
        see_also=("CCV", "% Recovery"),
    ),
    GlossaryEntry(
        code="ICB",
        term="Initial Calibration Blank",
        category="QC Sample Labels & Standards",
        definition=(
            "Blank analyzed immediately after the ICV to verify that the instrument baseline "
            "remains free of contamination or carryover before customer samples begin."
        ),
        see_also=("CCB", "BLANK_CPS_CHECK"),
    ),
    GlossaryEntry(
        code="CCV",
        term="Continuing Calibration Verification",
        category="QC Sample Labels & Standards",
        definition=(
            "Known-concentration check standard run periodically (typically every 10–20 samples) "
            "and at the end of a sequence to monitor instrument drift. Default recovery limit is 90–110%."
        ),
        see_also=("ICV", "% Recovery"),
    ),
    GlossaryEntry(
        code="CCB",
        term="Continuing Calibration Blank",
        category="QC Sample Labels & Standards",
        definition=(
            "Blank analyzed immediately after each CCV to check for memory effects, carryover, or "
            "baseline drift during the analytical sequence."
        ),
        see_also=("ICB", "BLANK_CPS_CHECK"),
    ),
    GlossaryEntry(
        code="RINSE / WARMUP",
        term="Rinse and Warmup Blanks",
        category="QC Sample Labels & Standards",
        definition=(
            "Clean acid blanks run during plasma stabilization (WARMUP) or between samples (RINSE). "
            "Warmup blanks establish the mean and SD background CPS baseline used for PQL and absolute "
            "blank contamination checks."
        ),
        see_also=("PQL", "BLANK_CPS_CHECK"),
    ),
    GlossaryEntry(
        code="MB",
        term="Method Blank",
        category="QC Sample Labels & Standards",
        definition=(
            "Reagent/acid blank carried through the entire sample preparation workflow (digestion, "
            "dilution, vessels) to detect contamination introduced during prep rather than analysis."
        ),
        see_also=("BLANK_CPS_CHECK", "RL"),
    ),
    GlossaryEntry(
        code="LCS",
        term="Laboratory Control Sample",
        category="QC Sample Labels & Standards",
        definition=(
            "Clean blank matrix spiked with a known concentration of target analytes and carried "
            "through sample prep to evaluate digestion/recovery accuracy independent of sample matrix."
        ),
        see_also=("% Recovery", "CRM / SRM"),
    ),
    GlossaryEntry(
        code="CRM / SRM",
        term="Certified / Standard Reference Material",
        category="QC Sample Labels & Standards",
        definition=(
            "Well-characterized matrix-matched material with certified concentrations and stated "
            "uncertainties used to validate accuracy and method bias."
        ),
        see_also=("LCS", "% Recovery"),
    ),
    GlossaryEntry(
        code="DUP / PDUP / LDUP",
        term="Analytical, Prep, and Lab Duplicates",
        category="QC Sample Labels & Standards",
        definition=(
            "Replicate analyses used to measure precision via Relative Percent Difference (RPD). "
            "DUP denotes a general duplicate, PDUP a preparation duplicate, and LDUP a laboratory "
            "re-injection duplicate."
        ),
        see_also=("RPD",),
    ),
    GlossaryEntry(
        code="MS",
        term="Matrix Spike",
        category="QC Sample Labels & Standards",
        definition=(
            "Customer sample aliquot fortified with a known analyte concentration prior to prep or "
            "analysis to check for matrix-induced suppression or enhancement. Default recovery: 80–120%."
        ),
        see_also=("MSD", "% Recovery"),
    ),
    GlossaryEntry(
        code="MSD",
        term="Matrix Spike Duplicate",
        category="QC Sample Labels & Standards",
        definition=(
            "Second fortified aliquot of the same customer sample as the MS, used together with MS "
            "to evaluate both spike recovery accuracy and precision (RPD) in the sample matrix."
        ),
        see_also=("MS", "RPD"),
    ),
    GlossaryEntry(
        code="IS",
        term="Internal Standard",
        category="QC Sample Labels & Standards",
        definition=(
            "Element not expected in the sample (e.g., Rh 103 or In 115) added at a constant "
            "concentration to every blank, standard, and sample to correct for signal drift, "
            "nebulization changes, and matrix suppression."
        ),
        see_also=("IS_RECOVERY",),
    ),
    GlossaryEntry(
        code="MISSING_QC",
        term="Missing Required QC Nonconformance",
        category="QC Sample Labels & Standards",
        definition=(
            "Audit warning raised when an analytical run omits one or more QC sample types required "
            "by the active QC profile (default: CCV, CCB, ICV, CRM, DUP)."
        ),
        see_also=("WARN",),
    ),
    # ── 2. QC Rules & Absolute Checks ────────────────────────────────────────
    GlossaryEntry(
        code="BLANK_CPS_CHECK",
        term="Absolute Blank CPS Check",
        category="QC Rules & Absolute Checks",
        definition=(
            "Evaluates a blank's raw mean intensity (CPS) against the warmup blank baseline "
            "(max(mean + m×SD, m×mean), default m = 3.0). Catches real contamination spikes even "
            "when the blank's RSD% is tiny, avoiding false alarms from noisy near-zero blanks."
        ),
        see_also=("CPS", "EXPECTED_LOW_LEVEL_RSD"),
    ),
    GlossaryEntry(
        code="LOW_CAL_SB_RATIO",
        term="Lowest Calibrator Signal-to-Background Ratio",
        category="QC Rules & Absolute Checks",
        definition=(
            "Checks that the lowest calibration standard's raw intensity divided by the mean warmup "
            "blank intensity (S/B = I_std / I_blank) meets the configured minimum (default ≥ 3.0)."
        ),
        see_also=("LOW_CAL_LOW_SB", "LOW_CAL_RESIDUAL"),
    ),
    GlossaryEntry(
        code="LOW_CAL_RESIDUAL",
        term="Lowest Calibrator Back-Calculated Residual",
        category="QC Rules & Absolute Checks",
        definition=(
            "Checks the absolute percent relative error (|%RE|) between the lowest calibrator's "
            "expected concentration and its back-calculated curve value (default ≤ 20.0%). Triggers "
            "a WARN in both QC findings and High-RSD diagnostics when exceeded."
        ),
        see_also=("LOW_CAL_SB_RATIO", "R²"),
    ),
    GlossaryEntry(
        code="IS_RECOVERY",
        term="Internal Standard Recovery",
        category="QC Rules & Absolute Checks",
        definition=(
            "Ratio of a sample's internal standard intensity to the calibration blank's internal "
            "standard intensity, expressed as a percentage. Default acceptable window is 70–130%."
        ),
        see_also=("IS", "% Recovery"),
    ),
    GlossaryEntry(
        code="RPD",
        term="Relative Percent Difference",
        category="QC Rules & Absolute Checks",
        definition=(
            "Precision metric comparing two duplicate measurements A and B: "
            "|A − B| / ((|A| + |B|) / 2) × 100%. Default maximum limit is ≤ 20%."
        ),
        see_also=("DUP / PDUP / LDUP", "RSD"),
    ),
    GlossaryEntry(
        code="% Recovery",
        term="Percent Recovery",
        category="QC Rules & Absolute Checks",
        definition=(
            "Accuracy metric comparing measured concentration to expected/certified/spiked "
            "concentration: (measured / expected) × 100%. Typical limits: 90–110% (CCV/ICV), "
            "80–120% (LCS/MS/MSD)."
        ),
        see_also=("CCV", "ICV", "LCS", "MS"),
    ),
    GlossaryEntry(
        code="R²",
        term="Coefficient of Determination (Calibration Linearity)",
        category="QC Rules & Absolute Checks",
        definition=(
            "Goodness-of-fit metric for the linear regression calibration curve (square of the "
            "correlation coefficient r). Default minimum threshold is R² ≥ 0.995."
        ),
        see_also=("CAL-<stock>-<conc>",),
    ),
    GlossaryEntry(
        code="PASS / WARN / FAIL / INFO",
        term="QC Severity Levels",
        category="QC Rules & Absolute Checks",
        definition=(
            "Standardized audit severity tags: PASS meets criteria; WARN indicates caution, low-level "
            "quantified variance, or missing optional/required QC context; FAIL indicates a rule "
            "exceedance requiring analyst review; INFO records expected behavior for audit traceability."
        ),
        see_also=("EXPECTED_LOW_LEVEL_RSD", "QUANTIFIED_HIGH_RSD"),
    ),
    # ── 3. High-RSD Diagnostics & Statistics ─────────────────────────────────
    GlossaryEntry(
        code="RSD",
        term="Relative Standard Deviation (%RSD)",
        category="High-RSD Diagnostics & Statistics",
        definition=(
            "Replicate precision expressed as a percentage of the mean: (SD / |mean|) × 100%. "
            "Becomes inflated and uninformative when the mean approaches zero (blanks or < RL)."
        ),
        see_also=("SD", "EXPECTED_LOW_LEVEL_RSD"),
    ),
    GlossaryEntry(
        code="SD",
        term="Standard Deviation",
        category="High-RSD Diagnostics & Statistics",
        definition=(
            "Sample standard deviation across replicate readings in absolute units (CPS or "
            "concentration). Used directly for noise-floor checks when RSD% breaks down near zero."
        ),
        see_also=("RSD", "NOISE_FLOOR_EXCEEDED"),
    ),
    GlossaryEntry(
        code="EXPECTED_LOW_LEVEL_RSD",
        term="Expected Low-Level RSD (INFO Tier)",
        category="High-RSD Diagnostics & Statistics",
        definition=(
            "Diagnostic tier assigned to blanks, rinse solutions, below-RL samples (< RL), and "
            "passing lowest calibrators whose elevated RSD% reflects normal counting or subtraction "
            "noise near zero. Preserved in a collapsible INFO section for full audit traceability."
        ),
        see_also=("BLANK_CPS_CHECK", "QUANTIFIED_HIGH_RSD"),
    ),
    GlossaryEntry(
        code="NOISE_FLOOR_EXCEEDED",
        term="Noise Floor Exceeded (WARN Tier)",
        category="High-RSD Diagnostics & Statistics",
        definition=(
            "Diagnostic tier flagging a blank or below-RL sample whose absolute intensity SD "
            "exceeds the warmup blank SD multiplied by the configured threshold (default 3.0×)."
        ),
        see_also=("SD", "EXPECTED_LOW_LEVEL_RSD"),
    ),
    GlossaryEntry(
        code="LOW_CAL_LOW_SB",
        term="Lowest Calibrator Low S/B (WARN Tier)",
        category="High-RSD Diagnostics & Statistics",
        definition=(
            "Diagnostic tier marking a high-RSD lowest calibration standard that also fails the "
            "minimum signal-to-background ratio check (LOW_CAL_SB_RATIO)."
        ),
        see_also=("LOW_CAL_SB_RATIO", "LOW_CAL_RESIDUAL"),
    ),
    GlossaryEntry(
        code="QUANTIFIED_HIGH_RSD",
        term="Quantified High RSD (WARN / FAIL Tier)",
        category="High-RSD Diagnostics & Statistics",
        definition=(
            "Diagnostic tier for samples at or above the Reporting Limit (RL) exceeding the RSD "
            "threshold. Concentrations between 1× and 5× RL are WARN; concentrations ≥ 5× RL are "
            "actionable FAIL findings requiring analyst review."
        ),
        see_also=("RL", "EXPECTED_LOW_LEVEL_RSD"),
    ),
    GlossaryEntry(
        code="LOW_PRECISION_CSV",
        term="Low-Precision CSV Rounding Warning",
        category="High-RSD Diagnostics & Statistics",
        definition=(
            "Warning raised when Comprehensive CSV replicate values appear heavily rounded or "
            "truncated (for example, ≤ 2 unique values despite high DataManager RSD%), which can "
            "mask the true replicate spread during outlier testing."
        ),
        see_also=("Comprehensive CSV", "Grubbs test"),
    ),
    GlossaryEntry(
        code="Grubbs test",
        term="Grubbs Outlier Test (α = 0.05, two-sided)",
        category="High-RSD Diagnostics & Statistics",
        definition=(
            "Statistical test checking whether the single replicate farthest from the mean is an "
            "outlier using G = max|x_i − mean| / SD compared to critical values for n = 3–20. Used "
            "only for what-if diagnostics—never auto-excludes replicates without analyst approval."
        ),
        see_also=("Dixon Q-test", "OUTLIER_EXCLUSION"),
    ),
    GlossaryEntry(
        code="Dixon Q-test",
        term="Dixon Q-Test for Outliers (α = 0.05, two-sided)",
        category="High-RSD Diagnostics & Statistics",
        definition=(
            "Non-parametric gap-to-range outlier test suited for small replicate sets (n = 3–7). "
            "Compares the gap between the suspect extreme value and its nearest neighbor divided "
            "by the total replicate range."
        ),
        see_also=("Grubbs test", "OUTLIER_EXCLUSION"),
    ),
    GlossaryEntry(
        code="PULSE_SATURATED",
        term="Pulse Detector Saturation ('S' Flag)",
        category="High-RSD Diagnostics & Statistics",
        definition=(
            "Syngistix marker indicating the electron multiplier pulse-counting channel exceeded "
            "its linear count-rate ceiling for a reading. Separated cleanly from numeric values "
            "and error states so saturated values are never silently averaged or reported."
        ),
        see_also=("Pulse / Analog / Dual",),
    ),
    # ── 4. Instrument & Acquisition Terms ────────────────────────────────────
    GlossaryEntry(
        code="ICP-MS",
        term="Inductively Coupled Plasma Mass Spectrometry",
        category="Instrument & Acquisition Terms",
        definition=(
            "Ultra-trace elemental analysis technique that ionizes samples in an argon plasma and "
            "separates ions by mass-to-charge ratio (m/z) using a quadrupole mass spectrometer."
        ),
        see_also=("NexION 300D", "STD", "KED"),
    ),
    GlossaryEntry(
        code="NexION 300D",
        term="PerkinElmer NexION 300D",
        category="Instrument & Acquisition Terms",
        definition=(
            "Quadrupole ICP-MS instrument with Universal Cell Technology (STD, KED, and DRC modes) "
            "used to generate the runs processed by icpms_proc."
        ),
        see_also=("Syngistix", "ICP-MS"),
    ),
    GlossaryEntry(
        code="Syngistix",
        term="PerkinElmer Syngistix v3.4",
        category="Instrument & Acquisition Terms",
        definition=(
            "Instrument control, acquisition, and data-processing software suite for the NexION "
            "300D that produces DataManager .xls exports, Comprehensive .csv reports, and PDFs."
        ),
        see_also=("DataManager", "Comprehensive CSV"),
    ),
    GlossaryEntry(
        code="DataManager",
        term="Syngistix DataManager Export (.xls)",
        category="Instrument & Acquisition Terms",
        definition=(
            "OLE2/BIFF Excel export (DataP.xls, DataA.xls, DataD.xls) containing raw/net "
            "intensities, RSDs, concentrations, internal standards, QC rows, and calibration curves."
        ),
        see_also=("Comprehensive CSV", "Pulse / Analog / Dual"),
    ),
    GlossaryEntry(
        code="Comprehensive CSV",
        term="Syngistix Comprehensive Replicate CSV",
        category="Instrument & Acquisition Terms",
        definition=(
            "Detailed per-replicate export listing individual replicate intensities and "
            "concentrations for each sample block. Joined to DataManager high-RSD flags for "
            "Grubbs/Dixon diagnostics."
        ),
        see_also=("DataManager", "LOW_PRECISION_CSV"),
    ),
    GlossaryEntry(
        code="prepFAST",
        term="prepFAST Automated Inline Dilution System",
        category="Instrument & Acquisition Terms",
        definition=(
            "Automated autosampler and syringe-dilution front end capable of building multi-point "
            "calibration curves and performing inline sample dilutions directly before nebulization."
        ),
        see_also=("DF",),
    ),
    GlossaryEntry(
        code="STD",
        term="Standard Mode (No Collision/Reaction Gas)",
        category="Instrument & Acquisition Terms",
        definition=(
            "Quadrupole ICP-MS operating mode with an empty Universal Cell, maximizing raw "
            "sensitivity for isotopes free of major polyatomic interferences."
        ),
        see_also=("KED", "DRC"),
    ),
    GlossaryEntry(
        code="KED",
        term="Kinetic Energy Discrimination (Helium Mode)",
        category="Instrument & Acquisition Terms",
        definition=(
            "Collision-cell mode using inert helium gas and an energy barrier to suppress larger "
            "polyatomic interferences (e.g., ArO⁺ on Fe 56 or ArCl⁺ on As 75) while transmitting "
            "smaller atomic analyte ions."
        ),
        see_also=("STD", "DRC"),
    ),
    GlossaryEntry(
        code="DRC",
        term="Dynamic Reaction Cell Mode",
        category="Instrument & Acquisition Terms",
        definition=(
            "Reactive-gas cell mode (e.g., NH₃, O₂, CH₄) that uses targeted chemical reactions "
            "and a bandpass quadrupole to remove severe spectral interferences."
        ),
        see_also=("STD", "KED"),
    ),
    GlossaryEntry(
        code="Pulse / Analog / Dual",
        term="Detector Counting Modes (DataP / DataA / DataD)",
        category="Instrument & Acquisition Terms",
        definition=(
            "Electron multiplier acquisition modes: Pulse (DataP, highest sensitivity at low "
            "signals), Analog (DataA, high concentrations), and Dual (DataD, cross-calibrated "
            "pulse + analog spanning ~9 orders of magnitude)."
        ),
        see_also=("PULSE_SATURATED", "Dead Time"),
    ),
    GlossaryEntry(
        code="CPS",
        term="Counts Per Second",
        category="Instrument & Acquisition Terms",
        definition=(
            "Primary ion-detection rate unit in ICP-MS, representing detector counts normalized "
            "per second of dwell time."
        ),
        see_also=("Dwell Time", "BLANK_CPS_CHECK"),
    ),
    GlossaryEntry(
        code="Dwell Time",
        term="Quadrupole Dwell Time",
        category="Instrument & Acquisition Terms",
        definition=(
            "Time (typically in milliseconds) the quadrupole holds on a single m/z isotope per "
            "sweep to accumulate ion counts."
        ),
        see_also=("CPS",),
    ),
    GlossaryEntry(
        code="Dead Time",
        term="Detector Dead Time",
        category="Instrument & Acquisition Terms",
        definition=(
            "Brief recovery interval (typically tens of nanoseconds) after an ion pulse during "
            "which the pulse detector cannot register another event. Corrected mathematically "
            "in Syngistix to maintain linearity at high count rates."
        ),
        see_also=("Pulse / Analog / Dual", "PULSE_SATURATED"),
    ),
    GlossaryEntry(
        code="RF Power",
        term="Radio-Frequency Plasma Power",
        category="Instrument & Acquisition Terms",
        definition=(
            "Power supplied to the load coil (typically ~1600 W on NexION 300D) to sustain the "
            "argon plasma and control ionization efficiency and oxide formation."
        ),
        see_also=("Torch Z", "ICP-MS"),
    ),
    GlossaryEntry(
        code="Torch Z",
        term="Torch Axial Position (Sampling Depth)",
        category="Instrument & Acquisition Terms",
        definition=(
            "Physical distance along the Z-axis between the plasma torch and sampler cone tip, "
            "optimized to balance analyte sensitivity against oxide and doubly charged ion levels."
        ),
        see_also=("RF Power", "Masscal"),
    ),
    GlossaryEntry(
        code="Masscal",
        term="Mass Calibration",
        category="Instrument & Acquisition Terms",
        definition=(
            "Tuning procedure verifying that quadrupole m/z peak centers align accurately with "
            "known isotope masses across the full mass range (typically Li, Mg, In, Ce, Pb, U)."
        ),
        see_also=("Torch Z", "NexION 300D"),
    ),
    # ── 5. Quantitation, Uncertainty & Units ─────────────────────────────────
    GlossaryEntry(
        code="PQL",
        term="Practical Quantitation Limit",
        category="Quantitation, Uncertainty & Units",
        definition=(
            "Instrument-level quantitation floor derived from warmup blank intensity SD and the "
            "lowest calibration standard sensitivity (10 × σ_blank / sensitivity, in base units)."
        ),
        see_also=("RL", "DF"),
    ),
    GlossaryEntry(
        code="RL",
        term="Reporting Limit",
        category="Quantitation, Uncertainty & Units",
        definition=(
            "Sample-specific reporting threshold obtained by multiplying the PQL by the sample's "
            "total dilution/prep factor (RL = PQL × DF)."
        ),
        see_also=("PQL", "< RL", "DF"),
    ),
    GlossaryEntry(
        code="< RL",
        term="Below Reporting Limit",
        category="Quantitation, Uncertainty & Units",
        definition=(
            "Censored result notation for concentrations falling below the sample's Reporting Limit "
            "(displayed as '< <value>' with uncertainty '-' in customer reports)."
        ),
        see_also=("RL", "35-Rule"),
    ),
    GlossaryEntry(
        code="DF",
        term="Dilution Factor",
        category="Quantitation, Uncertainty & Units",
        definition=(
            "Combined gravimetric digestion and/or volumetric dilution multiplier converting "
            "measured instrument concentration back to the original sample concentration."
        ),
        see_also=("RL", "prepFAST"),
    ),
    GlossaryEntry(
        code="u_c",
        term="Combined Standard Uncertainty",
        category="Quantitation, Uncertainty & Units",
        definition=(
            "Root-sum-of-squares (RSS) combination of all standard uncertainty components "
            "(Type A replicate repeatability and Type B calibration stock, balance, pipette, "
            "and volumetric flask contributions) at k = 1."
        ),
        see_also=("U", "k", "RSS"),
    ),
    GlossaryEntry(
        code="U",
        term="Expanded Uncertainty",
        category="Quantitation, Uncertainty & Units",
        definition=(
            "Reported uncertainty interval obtained by multiplying the combined standard "
            "uncertainty by the coverage factor: U = k × u_c (default k = 2, ≈ 95% confidence "
            "assuming normality)."
        ),
        see_also=("u_c", "k", "35-Rule"),
    ),
    GlossaryEntry(
        code="k",
        term="Coverage Factor",
        category="Quantitation, Uncertainty & Units",
        definition=(
            "Multiplier converting combined standard uncertainty u_c to expanded uncertainty U. "
            "Default in icpms_proc is k = 2 (approximately 95% level of confidence)."
        ),
        see_also=("u_c", "U"),
    ),
    GlossaryEntry(
        code="RSS",
        term="Root-Sum-of-Squares Propagation",
        category="Quantitation, Uncertainty & Units",
        definition=(
            "GUM method for combining independent relative or absolute standard uncertainty "
            "components: u_c = √(u₁² + u₂² + … + u_n²)."
        ),
        see_also=("u_c", "Type A / Type B"),
    ),
    GlossaryEntry(
        code="Type A / Type B",
        term="Type A and Type B Uncertainty Components",
        category="Quantitation, Uncertainty & Units",
        definition=(
            "Type A uncertainties are evaluated statistically from repeated measurements (e.g., "
            "replicate RSD). Type B uncertainties are evaluated from certificates, specifications, "
            "or prior knowledge (e.g., stock standard, balance, and pipette tolerances)."
        ),
        see_also=("RSS", "default_unverified"),
    ),
    GlossaryEntry(
        code="35-Rule",
        term="35-Rule Significant Figures Rounding",
        category="Quantitation, Uncertainty & Units",
        definition=(
            "Exact Decimal rounding rule for (value, uncertainty) pairs: if the first two "
            "significant digits of U are ≥ 35, round U to 1 significant digit; if 10–34, keep "
            "2 significant digits. Then round the measurand value to the exact same decimal place "
            "as U's least significant digit, preserving trailing zeros."
        ),
        see_also=("ROUND_HALF_UP / ROUND_UP", "U"),
    ),
    GlossaryEntry(
        code="ROUND_HALF_UP / ROUND_UP",
        term="Uncertainty Rounding Modes",
        category="Quantitation, Uncertainty & Units",
        definition=(
            "Configurable Decimal rounding modes for the 35-Rule. ROUND_HALF_UP uses standard "
            "arithmetic rounding; ROUND_UP conservatively rounds uncertainties upward (away from "
            "zero) when required for metrological or audit preference."
        ),
        see_also=("35-Rule",),
    ),
    GlossaryEntry(
        code="pg/mL",
        term="Picograms per Milliliter (Liquid Trace Unit)",
        category="Quantitation, Uncertainty & Units",
        definition=(
            "Liquid concentration unit equal to 10⁻³ ng/mL (roughly parts per trillion, ppt, "
            "in dilute aqueous solutions). Lowest rung of the adaptive liquid SI unit ladder."
        ),
        see_also=("ng/mL", "µg/mL", "mg/mL"),
    ),
    GlossaryEntry(
        code="ng/mL",
        term="Nanograms per Milliliter (Liquid Base Unit)",
        category="Quantitation, Uncertainty & Units",
        definition=(
            "Liquid concentration unit roughly equivalent to parts per billion (ppb) in water. "
            "Standard instrument base unit for Syngistix exports."
        ),
        see_also=("pg/mL", "µg/mL", "mg/mL"),
    ),
    GlossaryEntry(
        code="µg/mL",
        term="Micrograms per Milliliter (Liquid High Unit)",
        category="Quantitation, Uncertainty & Units",
        definition=(
            "Liquid concentration unit equal to 1,000 ng/mL (roughly parts per million, ppm, "
            "in dilute aqueous solutions)."
        ),
        see_also=("ng/mL", "mg/mL"),
    ),
    GlossaryEntry(
        code="mg/mL",
        term="Milligrams per Milliliter (Liquid Major Unit)",
        category="Quantitation, Uncertainty & Units",
        definition=(
            "Highest liquid concentration rung on the adaptive SI ladder, equal to 1,000 µg/mL "
            "(10⁶ ng/mL)."
        ),
        see_also=("µg/mL", "wt%"),
    ),
    GlossaryEntry(
        code="pg/g",
        term="Picograms per Gram (Solid Ultra-Trace Unit)",
        category="Quantitation, Uncertainty & Units",
        definition=(
            "Solid mass-fraction unit equal to 10⁻³ ng/g (1 part per trillion, ppt, by mass). "
            "Lowest rung of the adaptive solid SI unit ladder."
        ),
        see_also=("ng/g", "µg/g", "mg/g"),
    ),
    GlossaryEntry(
        code="ng/g",
        term="Nanograms per Gram (Solid Base Unit)",
        category="Quantitation, Uncertainty & Units",
        definition=(
            "Solid mass-fraction unit equal to 1 part per billion (ppb) by mass. Base unit for "
            "gravimetric digestion workflows."
        ),
        see_also=("pg/g", "µg/g", "mg/g"),
    ),
    GlossaryEntry(
        code="µg/g",
        term="Micrograms per Gram (Solid Trace/Minor Unit)",
        category="Quantitation, Uncertainty & Units",
        definition=(
            "Solid mass-fraction unit equal to 1,000 ng/g (1 part per million, ppm, by mass)."
        ),
        see_also=("ng/g", "mg/g"),
    ),
    GlossaryEntry(
        code="mg/g",
        term="Milligrams per Gram (Solid Major Unit)",
        category="Quantitation, Uncertainty & Units",
        definition=(
            "Solid mass-fraction unit equal to 1,000 µg/g or 0.1 wt% by mass."
        ),
        see_also=("µg/g", "wt%"),
    ),
    GlossaryEntry(
        code="wt%",
        term="Weight Percent",
        category="Quantitation, Uncertainty & Units",
        definition=(
            "Mass-fraction unit equal to 10 mg/g (1 g analyte per 100 g sample)."
        ),
        see_also=("mg/g", "per mil"),
    ),
    GlossaryEntry(
        code="per mil",
        term="Parts Per Thousand (‰)",
        category="Quantitation, Uncertainty & Units",
        definition=(
            "Mass-fraction unit equal to 1 mg/g (0.1 wt%, or 1,000 µg/g)."
        ),
        see_also=("mg/g", "wt%"),
    ),
    # ── 6. Audit, Provenance & Equipment Registry ────────────────────────────
    GlossaryEntry(
        code="SHA-256",
        term="SHA-256 Cryptographic Hash",
        category="Audit, Provenance & Equipment Registry",
        definition=(
            "256-bit cryptographic digest computed for every input file, output deliverable, and "
            "audit-log entry to guarantee tamper-evident file integrity and traceability."
        ),
        see_also=("manifest.json", "Hash-chained Audit Log"),
    ),
    GlossaryEntry(
        code="manifest.json",
        term="Bundle Provenance Manifest",
        category="Audit, Provenance & Equipment Registry",
        definition=(
            "Machine-readable JSON file inside every exported bundle listing software version, "
            "SHA-256 hashes of all inputs and outputs, calibration stocks, selected units, "
            "rounding mode, QC profile, and any unverified equipment IDs."
        ),
        see_also=("SHA-256", "audit_log.json"),
    ),
    GlossaryEntry(
        code="audit_log.json",
        term="Exported Project Audit Log",
        category="Audit, Provenance & Equipment Registry",
        definition=(
            "Immutable, hash-chained JSON log packaged with every bundle recording analyst "
            "decisions, overrides, certificate updates, and final project approval."
        ),
        see_also=("Hash-chained Audit Log", "manifest.json"),
    ),
    GlossaryEntry(
        code="Hash-chained Audit Log",
        term="Tamper-Evident Hash Chain",
        category="Audit, Provenance & Equipment Registry",
        definition=(
            "Log structure in which each entry includes the SHA-256 hash of the previous entry, "
            "making retroactive edits or deletions mathematically detectable."
        ),
        see_also=("SHA-256", "audit_log.json"),
    ),
    GlossaryEntry(
        code="default_unverified",
        term="Unverified Equipment Certificate Status",
        category="Audit, Provenance & Equipment Registry",
        definition=(
            "Status marker for seeded placeholder stock standards, balances, pipettes, or "
            "volumetric glassware whose certified uncertainties and expiry dates have not yet "
            "been verified by an analyst in the Equipment Registry."
        ),
        see_also=("CERT_UPDATE", "Type A / Type B"),
    ),
    GlossaryEntry(
        code="MODE_OVERRIDE",
        term="Gas-Mode Override Audit Action",
        category="Audit, Provenance & Equipment Registry",
        definition=(
            "Audit-log action recorded when an analyst manually overrides the automated STD vs. "
            "Helium KED mode selection for an analyte, requiring both analyst name and reason."
        ),
        see_also=("STD", "KED", "audit_log.json"),
    ),
    GlossaryEntry(
        code="UNIT_OVERRIDE",
        term="Reporting Unit Override Audit Action",
        category="Audit, Provenance & Equipment Registry",
        definition=(
            "Audit-log action recorded when an analyst overrides the adaptive SI reporting unit "
            "globally or for a specific analyte column, preserving uniform units per column."
        ),
        see_also=("pg/mL", "ng/mL", "audit_log.json"),
    ),
    GlossaryEntry(
        code="CERT_UPDATE",
        term="Certificate Update Audit Action",
        category="Audit, Provenance & Equipment Registry",
        definition=(
            "Audit-log action triggered whenever an analyst updates an equipment item's certified "
            "uncertainty, calibration date, expiry date, or verification status in the registry."
        ),
        see_also=("default_unverified", "audit_log.json"),
    ),
    GlossaryEntry(
        code="PROJECT_APPROVAL",
        term="Project Approval Audit Action",
        category="Audit, Provenance & Equipment Registry",
        definition=(
            "Final sign-off action recorded in the hash-chained audit log when an analyst "
            "reviews and approves a project for customer bundle delivery."
        ),
        see_also=("Hash-chained Audit Log", "manifest.json"),
    ),
    GlossaryEntry(
        code="OUTLIER_EXCLUSION",
        term="Replicate Outlier Exclusion Audit Action",
        category="Audit, Provenance & Equipment Registry",
        definition=(
            "Audit-log action capturing an analyst's documented decision to keep or exclude a "
            "flagged replicate following high-RSD Grubbs/Dixon diagnostics."
        ),
        see_also=("Grubbs test", "Dixon Q-test"),
    ),
)


def get_glossary_by_category(
    entries: Sequence[GlossaryEntry] = GLOSSARY_ENTRIES,
) -> dict[str, list[GlossaryEntry]]:
    """Group glossary entries by category preserving canonical category order."""
    grouped: dict[str, list[GlossaryEntry]] = {cat: [] for cat in GLOSSARY_CATEGORIES}
    for entry in entries:
        grouped.setdefault(entry.category, []).append(entry)
    return {cat: items for cat, items in grouped.items() if items}


def search_glossary(
    query: str = "",
    category: str | None = None,
    entries: Sequence[GlossaryEntry] = GLOSSARY_ENTRIES,
) -> list[GlossaryEntry]:
    """Filter glossary entries by optional category and case-insensitive substring query."""
    q = (query or "").strip().lower()
    cat = (category or "").strip()
    out: list[GlossaryEntry] = []
    for entry in entries:
        if cat and entry.category != cat:
            continue
        if q:
            hay = f"{entry.code} {entry.term} {entry.category} {entry.definition}".lower()
            if q not in hay:
                continue
        out.append(entry)
    return out
