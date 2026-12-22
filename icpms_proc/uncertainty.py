"""GUM-style combined and expanded uncertainty engine wired to EquipmentRegistry."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .equipment import EquipmentRegistry
from .prep import GravimetricDigest, MoistureCorrection, PrepPipeline, SerialDilution, VolumetricDilution


@dataclass(frozen=True)
class UncertaintyComponent:
    """Single relative standard uncertainty contributor in an RSS budget."""

    name: str
    category: str  # "type_a", "calibration", "prep", "blank", "recovery"
    rel_std_unc: float  # dimensionless fraction (e.g. 0.02 = 2%)
    source: str
    is_unverified_default: bool = False
    variance_pct: float = 0.0


@dataclass
class UncertaintyBudget:
    """Complete GUM combined (u_c) and expanded (U = k * u_c) uncertainty budget."""

    value: float
    unit: str
    k_factor: float
    rel_u_c: float
    abs_u_c: float
    rel_expanded_u: float
    abs_expanded_u: float
    components: list[UncertaintyComponent] = field(default_factory=list)
    status: str = "verified"  # "verified" | "default_unverified"

    @property
    def dominant_contributor(self) -> str:
        if not self.components:
            return "none"
        return max(self.components, key=lambda c: c.variance_pct).name


def _rect_std_unc(half_width: float) -> float:
    """Type B rectangular distribution standard uncertainty: a / sqrt(3)."""
    return abs(half_width) / math.sqrt(3.0)


def _balance_rel_unc(mass_g: float, bal_specs: dict) -> float:
    """Conservative combined balance mass uncertainty (repeatability + linearity + readability)."""
    if mass_g <= 0:
        return 0.0
    readability = float(bal_specs.get("readability_g", 0.00001))
    repeatability = float(bal_specs.get("repeatability_g", 0.00002))
    linearity = float(bal_specs.get("linearity_g", 0.00003))
    u_read = _rect_std_unc(readability / 2.0)
    u_lin = _rect_std_unc(linearity)
    # Weighing by difference involves tare + gross (factor sqrt(2) on repeatability/readability)
    u_abs = math.sqrt(2.0 * (u_read ** 2 + repeatability ** 2) + u_lin ** 2)
    return u_abs / mass_g


def _pipette_rel_unc(vol_ml: float, pip_specs: dict) -> float:
    sys_pct = float(pip_specs.get("systematic_error_pct", 0.8))
    rnd_pct = float(pip_specs.get("random_error_pct", 0.3))
    u_sys = _rect_std_unc(sys_pct / 100.0)
    u_rnd = rnd_pct / 100.0
    return math.sqrt(u_sys ** 2 + u_rnd ** 2)


def _volumetric_rel_unc(final_vol_ml: float, vol_specs: dict) -> float:
    nom = float(vol_specs.get("nominal_vol_ml", final_vol_ml))
    tol = float(vol_specs.get("tolerance_ml", 0.02))
    if final_vol_ml <= 0:
        return 0.0
    # Scale tolerance proportionally if a different nominal volume is used
    scaled_tol = tol * (final_vol_ml / nom) if nom > 0 else tol
    return _rect_std_unc(scaled_tol) / final_vol_ml


def compute_uncertainty_budget(
    value: float,
    unit: str,
    *,
    replicate_rsd_fraction: float = 0.0,
    n_replicates: int = 5,
    use_sem_for_type_a: bool = False,
    registry: EquipmentRegistry | None = None,
    stock_id: str = "IV-ICPMS-71A",
    stock_ids: list[str] | tuple[str, ...] | None = None,
    balance_id: str = "BAL-ANALYTICAL-DEFAULT",
    pipette_id: str = "PIP-1ML-DEFAULT",
    volumetric_id: str = "VOL-10ML-DEFAULT",
    prep_pipeline: PrepPipeline | None = None,
    cal_fit_rel_unc: float = 0.01,
    blank_abs_sd: float | None = None,
    recovery_rel_unc: float | None = None,
    k_factor: float = 2.0,
) -> UncertaintyBudget:
    """Compute a GUM-style RSS combined and expanded uncertainty budget."""
    reg = registry or EquipmentRegistry.with_defaults()
    raw_comps: list[UncertaintyComponent] = []

    # 1. Type A: replicate/instrument RSD (or standard error of mean rsd/sqrt(n))
    type_a_rel = abs(float(replicate_rsd_fraction))
    if use_sem_for_type_a and n_replicates > 1:
        type_a_rel /= math.sqrt(n_replicates)
    raw_comps.append(
        UncertaintyComponent(
            name="replicate_type_a",
            category="type_a",
            rel_std_unc=type_a_rel,
            source=f"Syngistix RSD ({'SEM, n=' + str(n_replicates) if use_sem_for_type_a else 'RSD'})",
            is_unverified_default=False,
        )
    )

    # 2. Calibration stock standard certified uncertainty
    effective_stock_id = stock_id
    all_stocks = list(stock_ids) if stock_ids else [stock_id]
    stock_item = reg.get(effective_stock_id)
    if stock_item is not None:
        stock_pct = float(stock_item.specs.get("certified_rel_unc_pct", 0.5))
        # CoA uncertainties are typically k=2 expanded -> convert to standard u (divide by 2)
        stock_rel = (stock_pct / 100.0) / 2.0
        stock_unv = any((reg.get(sid).status == "default_unverified") if reg.get(sid) else True for sid in all_stocks)
        stock_src = f"{stock_id} ({stock_item.status})"
    else:
        stock_rel = 0.005
        stock_unv = True
        stock_src = f"{stock_id} (fallback default)"
    raw_comps.append(
        UncertaintyComponent(
            name="cal_stock_standard",
            category="calibration",
            rel_std_unc=stock_rel,
            source=stock_src,
            is_unverified_default=stock_unv,
        )
    )

    # 3. Calibration curve fit contribution
    raw_comps.append(
        UncertaintyComponent(
            name="cal_curve_fit",
            category="calibration",
            rel_std_unc=abs(float(cal_fit_rel_unc)),
            source="Linear regression fit residual estimate",
            is_unverified_default=False,
        )
    )

    # 4. Prep step propagation (balances, pipettes, volumetric glassware, moisture)
    if prep_pipeline is not None and prep_pipeline.steps:
        bal_item = reg.get(balance_id)
        pip_item = reg.get(pipette_id)
        vol_item = reg.get(volumetric_id)
        bal_specs = bal_item.specs if bal_item else {}
        pip_specs = pip_item.specs if pip_item else {}
        vol_specs = vol_item.specs if vol_item else {}
        bal_unv = (bal_item.status == "default_unverified") if bal_item else True
        pip_unv = (pip_item.status == "default_unverified") if pip_item else True
        vol_unv = (vol_item.status == "default_unverified") if vol_item else True

        for step in prep_pipeline.steps:
            if isinstance(step, GravimetricDigest):
                u_dry = _balance_rel_unc(step.dry_sample_mass_g, bal_specs)
                u_dig = _balance_rel_unc(step.digest_mass_g, bal_specs)
                u_aliq_m = _balance_rel_unc(step.aliquot_mass_g, bal_specs)
                u_aliq_v = _pipette_rel_unc(step.aliquot_vol_ml, pip_specs)
                u_grav = math.sqrt(u_dry ** 2 + u_dig ** 2 + u_aliq_m ** 2 + u_aliq_v ** 2)
                raw_comps.append(
                    UncertaintyComponent(
                        name="prep_gravimetric_digest",
                        category="prep",
                        rel_std_unc=u_grav,
                        source=f"{balance_id} + {pipette_id}",
                        is_unverified_default=(bal_unv or pip_unv),
                    )
                )
            elif isinstance(step, VolumetricDilution):
                u_p = _pipette_rel_unc(step.aliquot_vol_ml, pip_specs)
                u_v = _volumetric_rel_unc(step.final_vol_ml, vol_specs)
                raw_comps.append(
                    UncertaintyComponent(
                        name="prep_volumetric_dilution",
                        category="prep",
                        rel_std_unc=math.sqrt(u_p ** 2 + u_v ** 2),
                        source=f"{pipette_id} + {volumetric_id}",
                        is_unverified_default=(pip_unv or vol_unv),
                    )
                )
            elif isinstance(step, SerialDilution):
                u_sq = 0.0
                for a_ml, f_ml in step.stages:
                    u_sq += _pipette_rel_unc(a_ml, pip_specs) ** 2 + _volumetric_rel_unc(f_ml, vol_specs) ** 2
                raw_comps.append(
                    UncertaintyComponent(
                        name="prep_serial_dilution",
                        category="prep",
                        rel_std_unc=math.sqrt(u_sq),
                        source=f"{pipette_id} + {volumetric_id} ({len(step.stages)} stages)",
                        is_unverified_default=(pip_unv or vol_unv),
                    )
                )
            elif isinstance(step, MoistureCorrection):
                # Conservative 0.5% relative placeholder on gravimetric moisture factor
                raw_comps.append(
                    UncertaintyComponent(
                        name="prep_moisture_correction",
                        category="prep",
                        rel_std_unc=0.005,
                        source="Moisture determination estimate",
                        is_unverified_default=True,
                    )
                )

    # 5. Blank subtraction variance
    if blank_abs_sd is not None and blank_abs_sd > 0 and abs(value) > 0:
        u_blk = abs(blank_abs_sd) / abs(value)
        raw_comps.append(
            UncertaintyComponent(
                name="blank_variance",
                category="blank",
                rel_std_unc=u_blk,
                source="Warmup/method blank SD",
                is_unverified_default=False,
            )
        )

    # 6. Optional recovery / bias component
    if recovery_rel_unc is not None and recovery_rel_unc > 0:
        raw_comps.append(
            UncertaintyComponent(
                name="method_recovery_bias",
                category="recovery",
                rel_std_unc=abs(float(recovery_rel_unc)),
                source="LCS/CRM/MS recovery bias",
                is_unverified_default=False,
            )
        )

    total_var = sum(c.rel_std_unc ** 2 for c in raw_comps)
    rel_u_c = math.sqrt(total_var)
    final_comps: list[UncertaintyComponent] = []
    for c in raw_comps:
        pct = ((c.rel_std_unc ** 2) / total_var * 100.0) if total_var > 0 else 0.0
        final_comps.append(
            UncertaintyComponent(
                name=c.name,
                category=c.category,
                rel_std_unc=c.rel_std_unc,
                source=c.source,
                is_unverified_default=c.is_unverified_default,
                variance_pct=pct,
            )
        )

    any_unverified = any(c.is_unverified_default for c in final_comps)
    abs_u_c = abs(value) * rel_u_c
    rel_U = rel_u_c * float(k_factor)
    abs_U = abs_u_c * float(k_factor)

    return UncertaintyBudget(
        value=float(value),
        unit=unit,
        k_factor=float(k_factor),
        rel_u_c=rel_u_c,
        abs_u_c=abs_u_c,
        rel_expanded_u=rel_U,
        abs_expanded_u=abs_U,
        components=final_comps,
        status="default_unverified" if any_unverified else "verified",
    )
