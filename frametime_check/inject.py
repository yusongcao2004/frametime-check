"""Write a modified copy of a capture, for demonstrations only. The copy is always marked SYNTHETIC."""
from __future__ import annotations

import csv
from pathlib import Path

from .reader import number, open_capture


def inject(source: str, process: str, scale: float = 1.0, spike_every: int = 0, spike_ms: float = 0.0) -> Path:
    """Slow down one process in a copy of the capture and return the path of the copy.

    scale multiplies every frame interval of the process; spike_every/spike_ms add spike_ms to every n-th frame.
    Only the interval columns change. The time column is left as it is, so the run windows of the original
    manifest select exactly the same frames in the copy.
    """
    src = Path(source)
    if not scale > 0:
        raise ValueError("scale has to be greater than 0")
    if "SYNTHETIC" in src.name:
        raise ValueError("refusing to modify a file that is already a synthetic copy")
    plain = src.name[:-3] if src.name.endswith(".gz") else src.name
    out = src.with_name(f"{plain[:-4] if plain.endswith('.csv') else plain}.SYNTHETIC.csv")
    handle, reader, cols = open_capture(source)
    interval_columns = [c for c in (cols["presented_ms"], cols["displayed_ms"]) if c]
    seen = changed = 0
    part = out.with_name(out.name + ".part")  # renamed at the end, so a failed call leaves nothing half-written
    try:
        with handle, open(part, "w", newline="", encoding="utf-8") as target:
            writer = csv.DictWriter(target, fieldnames=reader.fieldnames)
            writer.writeheader()
            for row in reader:
                if row[cols["process"]].lower() == process.lower():
                    seen += 1
                    spike = spike_ms if spike_every and seen % spike_every == 0 else 0.0
                    for column in interval_columns:
                        old = number(row[column])
                        if old:
                            row[column] = f"{old * scale + spike:.4f}"
                            changed += 1
                writer.writerow(row)
        if not changed:
            raise ValueError(f"{src.name}: no interval of process {process} to change")
        part.replace(out)
    finally:
        part.unlink(missing_ok=True)
    return out
