# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""
Pit-by-pit reporting — the table the shell family exists to produce.

Every row is valued at the planning price, so the rows are comparable and
the value column peaks at the ultimate pit (RF 1.0) by construction: that
shell is, by definition, the block set that maximises value at that price.

What the table is actually for is the trade-off either side of that peak.
The inner shells (low RF) are the high-value core — small tonnage, low
strip, best grade — and are the natural first pushbacks. Moving outward,
each shell adds value more slowly while strip ratio climbs; where the
value curve flattens is where extra waste stops paying for itself. Shells
beyond RF 1.0 lose value at the planning price but show what the pit
would become if price ran higher, which is the price-sensitivity case.
"""
from __future__ import annotations

import pandas as pd

from ..config import EconomicsConfig, reports_in_volume


def material_columns(row, econ: EconomicsConfig) -> tuple[str, float, float, float, float]:
    """Unit, then total, ore and waste (in that unit) and the strip ratio. Grades per m3 give in-situ m3."""
    if reports_in_volume(econ):
        waste = row.volume - row.ore_volume
        return "m3", row.volume, row.ore_volume, waste, waste / row.ore_volume if row.ore_volume > 0 else float("nan")
    return "t", row.rock_tonnes, row.ore_tonnes, row.waste_tonnes, row.strip_ratio


def format_report(report: pd.DataFrame, econ: EconomicsConfig) -> str:
    product_names = [p.name for p in econ.products]
    cur = econ.currency or "USD"

    m = "Mm3" if reports_in_volume(econ) else "Mt"
    header = f"{'RF':>5} {'Blocks':>9} {'Rock ' + m:>9} {'Ore ' + m:>8} {'Waste ' + m:>9} {'SR':>6}"
    for name in product_names:
        header += f" {name[:9] + ' t':>13}"
    header += f" {'Value ' + cur:>16}"

    lines = [header, "-" * len(header)]
    for _, r in report.iterrows():
        _, rock, ore, waste, strip = material_columns(r, econ)
        line = (
            f"{r.revenue_factor:>5.2f} {int(r.blocks):>9,} {rock / 1e6:>9.2f} "
            f"{ore / 1e6:>8.2f} {waste / 1e6:>9.2f} {strip:>6.2f}"
        )
        for name in product_names:
            line += f" {r[f'{name}_tonnes']:>13,.0f}"
        line += f" {r.value:>16,.0f}"
        lines.append(line)

    lines.append("")
    if reports_in_volume(econ):
        lines.append(f"Material is in-situ million m3, not rock tonnes. Product is tonnes of the priced mineral. Value is in {cur}.")
    else:
        lines.append(f"Tonnes, product and value ({cur}) are quoted at the planning price for every shell.")
    return "\n".join(lines)


def summarise_pit(report: pd.DataFrame, depth: dict, econ: EconomicsConfig) -> str:
    """Summary of the selected final pit (or RF 1.0 when no selection ran)."""
    if "final_pit" in report and report["final_pit"].any():
        row = report[report["final_pit"]].iloc[0]
        basis = "chosen on discounted NPV" if "npv_best" in report else "RF 1.00, no schedule to discount"
        label = f"Final pit (RF {row.revenue_factor:.2f}, {basis})"
    else:
        at_one = report[report["revenue_factor"] == 1.0]
        row = at_one.iloc[0] if len(at_one) else report.loc[report["value"].idxmax()]
        label = f"Ultimate pit (RF {row.revenue_factor:.2f})"

    lines = [label, f"  Undiscounted value : {row.value:,.0f} {econ.currency or 'USD'}"]
    if reports_in_volume(econ):
        _, rock, ore, waste, strip = material_columns(row, econ)
        feed_v = float(getattr(row, "feed_volume", ore))
        lines += [
            f"  Total volume       : {rock:,.0f} m3",
            f"  Ore, in situ       : {ore:,.0f} m3",
        ]
        if abs(feed_v - ore) > 1e-6:
            lines.append(f"  Plant feed         : {feed_v:,.0f} m3")
        lines.append(f"  Waste              : {waste:,.0f} m3 (strip ratio {strip:.2f} m3/m3)")
    else:
        lines += [
            f"  Total volume       : {row.volume / 1e6:,.2f} Mm3",
            f"  Rock mined         : {row.rock_tonnes / 1e6:,.2f} Mt",
            f"  Plant feed         : {row.ore_tonnes / 1e6:,.2f} Mt ({row.ore_volume / 1e6:,.2f} Mm3)",
            f"  Waste              : {row.waste_tonnes / 1e6:,.2f} Mt (strip ratio {row.strip_ratio:.2f})",
        ]
    for product in econ.products:
        lines.append(f"  {product.name:<18} : {row[f'{product.name}_tonnes']:,.0f} t")
    lines += [
        f"  Crest RL           : {depth['crest_rl']:,.1f}",
        f"  Toe RL             : {depth['toe_rl']:,.1f}",
        f"  Maximum depth      : {depth['max_depth']:,.1f}",
    ]
    return "\n".join(lines)
