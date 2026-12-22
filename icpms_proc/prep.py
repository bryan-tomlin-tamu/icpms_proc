"""Composable sample preparation and dilution pipeline steps with explicit units."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Sequence

from .models import PrepStepResult


class PrepStep(ABC):
    """Base class for a composable sample preparation step."""

    @abstractmethod
    def compute(self) -> PrepStepResult:
        """Return the multiplicative factor and explicit output unit for this step."""


@dataclass(frozen=True)
class DirectLiquid(PrepStep):
    """Undiluted liquid sample analyzed directly (1.0 mL/mL)."""

    factor: float = 1.0

    def compute(self) -> PrepStepResult:
        if self.factor <= 0:
            raise ValueError(f"DirectLiquid factor must be > 0, got {self.factor}")
        return PrepStepResult(
            step_name="DirectLiquid",
            factor=float(self.factor),
            unit="mL/mL",
            details={"direct_factor": float(self.factor)},
        )


@dataclass(frozen=True)
class GravimetricDigest(PrepStep):
    """3-stage gravimetric acid digestion conversion from solid mass to volume.

    Matches TAMU EAL Prep sheet formula:
        (digest_mass_g / dry_sample_mass_g) * (aliquot_vol_ml / aliquot_mass_g)

    Output unit is strictly ``mL/g`` (digest volume per gram of dry solid), so
    multiplying an instrument concentration in ``ng/mL`` yields ``ng/g`` (ppb).
    """

    dry_sample_mass_g: float
    digest_mass_g: float
    aliquot_mass_g: float
    aliquot_vol_ml: float = 1.0

    def compute(self) -> PrepStepResult:
        for name, val in (
            ("dry_sample_mass_g", self.dry_sample_mass_g),
            ("digest_mass_g", self.digest_mass_g),
            ("aliquot_mass_g", self.aliquot_mass_g),
            ("aliquot_vol_ml", self.aliquot_vol_ml),
        ):
            if val <= 0:
                raise ValueError(f"{name} must be > 0, got {val}")

        factor = (self.digest_mass_g / self.dry_sample_mass_g) * (
            self.aliquot_vol_ml / self.aliquot_mass_g
        )
        return PrepStepResult(
            step_name="GravimetricDigest",
            factor=float(factor),
            unit="mL/g",
            details={
                "dry_sample_mass_g": float(self.dry_sample_mass_g),
                "digest_mass_g": float(self.digest_mass_g),
                "aliquot_mass_g": float(self.aliquot_mass_g),
                "aliquot_vol_ml": float(self.aliquot_vol_ml),
                "digest_density_g_per_ml": float(self.aliquot_mass_g / self.aliquot_vol_ml),
            },
        )


@dataclass(frozen=True)
class VolumetricDilution(PrepStep):
    """Single volumetric dilution step (final_vol_ml / aliquot_vol_ml)."""

    aliquot_vol_ml: float
    final_vol_ml: float

    def compute(self) -> PrepStepResult:
        if self.aliquot_vol_ml <= 0:
            raise ValueError(f"aliquot_vol_ml must be > 0, got {self.aliquot_vol_ml}")
        if self.final_vol_ml <= 0:
            raise ValueError(f"final_vol_ml must be > 0, got {self.final_vol_ml}")
        factor = self.final_vol_ml / self.aliquot_vol_ml
        return PrepStepResult(
            step_name="VolumetricDilution",
            factor=float(factor),
            unit="mL/mL",
            details={
                "aliquot_vol_ml": float(self.aliquot_vol_ml),
                "final_vol_ml": float(self.final_vol_ml),
            },
        )


@dataclass(frozen=True)
class SerialDilution(PrepStep):
    """Sequential volumetric dilution stages: [(aliquot_ml, final_ml), ...]."""

    stages: tuple[tuple[float, float], ...]

    def __init__(self, stages: Sequence[tuple[float, float]]) -> None:
        if not stages:
            raise ValueError("SerialDilution requires at least one (aliquot_ml, final_ml) stage.")
        object.__setattr__(self, "stages", tuple((float(a), float(f)) for a, f in stages))

    def compute(self) -> PrepStepResult:
        total = 1.0
        stage_factors: list[float] = []
        for idx, (aliquot_ml, final_ml) in enumerate(self.stages, start=1):
            if aliquot_ml <= 0 or final_ml <= 0:
                raise ValueError(
                    f"Stage {idx} volumes must be > 0, got ({aliquot_ml}, {final_ml})"
                )
            f = final_ml / aliquot_ml
            stage_factors.append(f)
            total *= f
        return PrepStepResult(
            step_name="SerialDilution",
            factor=float(total),
            unit="mL/mL",
            details={"stages": list(self.stages), "stage_factors": stage_factors},
        )


@dataclass(frozen=True)
class MoistureCorrection(PrepStep):
    """Convert wet/as-received solid basis to dry-mass basis.

    Factor = 1 / (1 - moisture_fraction) = g_wet / g_dry.
    """

    moisture_fraction: float

    def compute(self) -> PrepStepResult:
        if not (0.0 <= self.moisture_fraction < 1.0):
            raise ValueError(
                f"moisture_fraction must be in [0.0, 1.0), got {self.moisture_fraction}"
            )
        factor = 1.0 / (1.0 - self.moisture_fraction)
        return PrepStepResult(
            step_name="MoistureCorrection",
            factor=float(factor),
            unit="g/g",
            details={"moisture_fraction": float(self.moisture_fraction)},
        )


@dataclass
class PrepPipeline:
    """Ordered composition of prep steps yielding an exact total factor and unit."""

    steps: list[PrepStep] = field(default_factory=list)

    def compute(self) -> PrepStepResult:
        if not self.steps:
            return DirectLiquid().compute()

        total_factor = 1.0
        has_mass_basis = False
        results: list[PrepStepResult] = []
        for step in self.steps:
            res = step.compute()
            results.append(res)
            total_factor *= res.factor
            if res.unit == "mL/g":
                has_mass_basis = True

        out_unit = "mL/g" if has_mass_basis else "mL/mL"
        return PrepStepResult(
            step_name="PrepPipeline",
            factor=float(total_factor),
            unit=out_unit,
            details={"steps": [r.__dict__ for r in results]},
        )

    def apply_to_concentration(self, conc_ng_per_ml: float) -> tuple[float, str]:
        """Multiply instrument concentration (ng/mL) by total prep factor."""
        res = self.compute()
        out_unit = "ng/g" if res.unit == "mL/g" else "ng/mL"
        return float(conc_ng_per_ml) * res.factor, out_unit
