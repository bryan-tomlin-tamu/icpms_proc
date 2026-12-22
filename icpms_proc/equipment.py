"""Reusable equipment and calibration-certificate registry."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any


@dataclass
class EquipmentItem:
    """Registered lab instrument, glassware, pipette, or certified stock standard."""

    item_id: str
    category: str  # "balance", "pipette", "volumetric", "stock_standard"
    name: str
    status: str = "default_unverified"  # "default_unverified" | "verified" | "expired"
    cal_date: str | None = None
    expiry_date: str | None = None
    specs: dict[str, Any] = field(default_factory=dict)
    notes: str = ""

    def is_expired(self, as_of: date | None = None) -> bool:
        if not self.expiry_date:
            return False
        ref = as_of or date.today()
        return date.fromisoformat(self.expiry_date) < ref


@dataclass
class EquipmentRegistry:
    """JSON/YAML-backed registry for equipment tolerances and stock certificates."""

    items: dict[str, EquipmentItem] = field(default_factory=dict)

    @classmethod
    def with_defaults(cls) -> "EquipmentRegistry":
        """Create a registry populated with conservative unverified default profiles."""
        defaults = [
            EquipmentItem(
                item_id="BAL-ANALYTICAL-DEFAULT",
                category="balance",
                name="Analytical Balance (0.01 mg readability, default)",
                status="default_unverified",
                specs={
                    "readability_g": 0.00001,
                    "repeatability_g": 0.00002,
                    "linearity_g": 0.00003,
                },
                notes="Conservative placeholder until actual calibration certificate is uploaded.",
            ),
            EquipmentItem(
                item_id="PIP-1ML-DEFAULT",
                category="pipette",
                name="1 mL Micropipette (default)",
                status="default_unverified",
                specs={
                    "nominal_vol_ml": 1.0,
                    "systematic_error_pct": 0.8,
                    "random_error_pct": 0.3,
                },
                notes="Conservative ISO 8655 placeholder.",
            ),
            EquipmentItem(
                item_id="VOL-10ML-DEFAULT",
                category="volumetric",
                name="10 mL Class A Volumetric Flask/Tube (default)",
                status="default_unverified",
                specs={
                    "nominal_vol_ml": 10.0,
                    "tolerance_ml": 0.02,
                },
                notes="Conservative Class A glassware placeholder.",
            ),
            EquipmentItem(
                item_id="IV-ICPMS-71A",
                category="stock_standard",
                name="Inorganic Ventures IV-ICPMS-71A Multi-Element Stock",
                status="default_unverified",
                specs={
                    "nominal_conc_ug_ml": 10.0,
                    "certified_rel_unc_pct": 0.5,
                    "matrix": "5% HNO3",
                },
                notes="Placeholder uncertainty (0.5% rel); replace with lot CoA values.",
            ),
            EquipmentItem(
                item_id="IV-ICPMS-71B",
                category="stock_standard",
                name="Inorganic Ventures IV-ICPMS-71B Multi-Element Stock",
                status="default_unverified",
                specs={
                    "nominal_conc_ug_ml": 10.0,
                    "certified_rel_unc_pct": 0.5,
                    "matrix": "5% HNO3 / trace HF",
                },
                notes="Placeholder uncertainty (0.5% rel); replace with lot CoA values.",
            ),
            EquipmentItem(
                item_id="IV-ICPMS-71C",
                category="stock_standard",
                name="Inorganic Ventures IV-ICPMS-71C Multi-Element Stock",
                status="default_unverified",
                specs={
                    "nominal_conc_ug_ml": 10.0,
                    "certified_rel_unc_pct": 0.5,
                    "matrix": "5% HNO3",
                },
                notes="Placeholder uncertainty (0.5% rel); replace with lot CoA values.",
            ),
            EquipmentItem(
                item_id="IV-ICPMS-71D",
                category="stock_standard",
                name="Inorganic Ventures IV-ICPMS-71D Multi-Element Stock",
                status="default_unverified",
                specs={
                    "nominal_conc_ug_ml": 10.0,
                    "certified_rel_unc_pct": 0.5,
                    "matrix": "5% HNO3",
                },
                notes="Placeholder uncertainty (0.5% rel); replace with lot CoA values (discovered in 27-039).",
            ),
            EquipmentItem(
                item_id="MSLI-10PPM",
                category="stock_standard",
                name="MSLI-10PPM Lithium / Single-Element Stock",
                status="default_unverified",
                specs={
                    "nominal_conc_ug_ml": 10.0,
                    "certified_rel_unc_pct": 0.5,
                    "matrix": "2% HNO3",
                },
                notes="Placeholder uncertainty (0.5% rel); replace with lot CoA values.",
            ),
            EquipmentItem(
                item_id="CMS-1",
                category="stock_standard",
                name="Inorganic Ventures CMS-1 Rare Earth / Multi-Element Stock",
                status="default_unverified",
                specs={
                    "nominal_conc_ug_ml": 10.0,
                    "certified_rel_unc_pct": 0.5,
                    "matrix": "2% HNO3",
                },
                notes="Placeholder uncertainty (0.5% rel); replace with lot CoA values.",
            ),
            EquipmentItem(
                item_id="MSHG10PPM",
                category="stock_standard",
                name="MSHG10PPM Mercury Stock Standard",
                status="default_unverified",
                specs={
                    "nominal_conc_ug_ml": 10.0,
                    "certified_rel_unc_pct": 0.5,
                    "matrix": "5% HNO3",
                },
                notes="Placeholder uncertainty (0.5% rel); replace with lot CoA values.",
            ),
        ]
        return cls(items={item.item_id: item for item in defaults})

    def add_or_update_item(self, item: EquipmentItem) -> None:
        self.items[item.item_id] = item

    def get(self, item_id: str) -> EquipmentItem | None:
        return self.items.get(item_id)

    def is_expired(self, item_id: str, as_of: date | None = None) -> bool:
        item = self.items.get(item_id)
        if item is None:
            raise KeyError(f"Unknown equipment item_id: {item_id!r}")
        return item.is_expired(as_of=as_of)

    def list_unverified(self) -> list[EquipmentItem]:
        return [item for item in self.items.values() if item.status == "default_unverified"]

    def to_dict(self) -> dict[str, Any]:
        return {"items": {k: asdict(v) for k, v in self.items.items()}}

    def save(self, path: str | Path) -> None:
        out = Path(path)
        if out.suffix.lower() in (".yaml", ".yml"):
            try:
                import yaml  # type: ignore
                out.write_text(yaml.safe_dump(self.to_dict(), sort_keys=False), encoding="utf-8")
                return
            except ImportError:
                pass
        out.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")

    @classmethod
    def import_from_file(cls, path: str | Path) -> "EquipmentRegistry":
        inp = Path(path)
        raw = inp.read_text(encoding="utf-8")
        if inp.suffix.lower() in (".yaml", ".yml"):
            try:
                import yaml  # type: ignore
                data = yaml.safe_load(raw) or {}
            except ImportError:
                data = json.loads(raw)
        else:
            data = json.loads(raw)
        items_raw = data.get("items", {})
        items = {k: EquipmentItem(**v) for k, v in items_raw.items()}
        return cls(items=items)
