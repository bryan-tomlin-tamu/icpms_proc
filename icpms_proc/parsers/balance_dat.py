"""Parser for fixed-width .dat balance weighing logs."""

from __future__ import annotations

import re
from pathlib import Path

from ..calc import sha256_file
from ..models import BalanceEntry, BalanceLog, ParseWarning

# Standard fixed-width layout observed in Syngistix/Mettler balance logs:
# cols  0..14 : stage label (e.g. 'Dry Sample', 'Digest', 'Aliquot 1 mL') or blank
# cols 15..24 : sample ID (e.g. '01', '02', ..., '50')
# cols 25..end: gross_g, tare_g, net_g floats separated by whitespace
_NUMERIC_TOKEN_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")


def parse_balance_dat(path: str | Path) -> BalanceLog:
    """Parse a fixed-width balance .dat file resiliently.

    Stray or corrupted lines (such as line 101 in 26-154.dat where a balance
    reading leaked into the stage column with no sample ID and zero weights)
    are recorded as ParseWarning entries instead of crashing or shifting rows.
    """
    file_path = Path(path)
    digest = sha256_file(file_path)
    entries: list[BalanceEntry] = []
    by_stage: dict[str, list[BalanceEntry]] = {}
    warnings: list[ParseWarning] = []
    current_stage = ""

    with open(file_path, "r", encoding="utf-8", errors="replace") as f:
        for line_no, raw_line in enumerate(f, start=1):
            line = raw_line.rstrip("\r\n")
            if not line.strip():
                continue

            if len(line) < 25:
                warnings.append(
                    ParseWarning(
                        source=file_path.name,
                        line_number=line_no,
                        message="Line shorter than expected fixed-width balance layout.",
                        raw_content=line,
                    )
                )
                continue

            stage_field = line[:15].strip()
            sample_id_field = line[15:25].strip()
            weights_field = line[25:].strip()
            weight_tokens = weights_field.split()

            # Detect stray numeric value leaked into stage column or missing sample ID
            if not sample_id_field or _NUMERIC_TOKEN_RE.match(stage_field):
                warnings.append(
                    ParseWarning(
                        source=file_path.name,
                        line_number=line_no,
                        message=(
                            f"Stray or malformed balance row skipped "
                            f"(stage={stage_field!r}, sample_id={sample_id_field!r})."
                        ),
                        raw_content=line,
                    )
                )
                continue

            if len(weight_tokens) != 3:
                warnings.append(
                    ParseWarning(
                        source=file_path.name,
                        line_number=line_no,
                        message=f"Expected 3 weight values (gross, tare, net), found {len(weight_tokens)}.",
                        raw_content=line,
                    )
                )
                continue

            try:
                gross_g, tare_g, net_g = (float(t) for t in weight_tokens)
            except ValueError:
                warnings.append(
                    ParseWarning(
                        source=file_path.name,
                        line_number=line_no,
                        message=f"Non-numeric weight values: {weight_tokens!r}.",
                        raw_content=line,
                    )
                )
                continue

            if stage_field:
                current_stage = stage_field

            if not current_stage:
                warnings.append(
                    ParseWarning(
                        source=file_path.name,
                        line_number=line_no,
                        message="Weighing entry encountered before any stage label.",
                        raw_content=line,
                    )
                )
                continue

            entry = BalanceEntry(
                stage=current_stage,
                sample_id=sample_id_field,
                gross_g=gross_g,
                tare_g=tare_g,
                net_g=net_g,
                line_number=line_no,
            )
            entries.append(entry)
            by_stage.setdefault(current_stage, []).append(entry)

    return BalanceLog(
        source_file=str(file_path),
        sha256=digest,
        entries=entries,
        by_stage=by_stage,
        warnings=warnings,
    )
