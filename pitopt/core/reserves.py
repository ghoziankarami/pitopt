# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""
Mineral Reserve Statement & Resource-to-Reserve Reconciliation (JORC / KCMI / SNI 4726).

Maps estimated resource confidence labels cleanly into Mineral Reserve categories:
  - Measured / Terukur / 1   -> Proved (Terbukti), or Probable when `downgrade_measured_to_probable` is set
  - Indicated / Tertunjuk / 2 -> Probable (Terkira)
  - Inferred / Tereka / 3    -> NEVER converted to Reserve; reported as In-Pit Inferred Waste

Tracks every stage of the Competent Person conversion waterfall:
  1. Total Resource Model (Measured + Indicated, with Inferred reported separately)
  2. Less material outside the economic pit shell (`~in_pit`)
  3. Less in-pit material below cut-off or outside ore domains (`destination == 0`)
  4. Less unscheduled in-pit ore beyond the Life-of-Mine / IUP period limit (`period == 0` when `max_periods` binds)
  5. Mining recovery & waste dilution adjustment -> Diluted ROM Plant Feed (`Proved` + `Probable`)
  6. Parallel Practical Pit Design reconciliation (`in_design` vs `in_pit`), including footprint area (ha).
"""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

from ..config import GRADE_DIVISOR, VOLUME_BASES, VOLUMETRIC_MASS_BASES, EconomicsConfig, ProductConfig, ProjectConfig

_TRAILING_DIGITS_RE = re.compile(r"[\s_-]*\d+$")

_MEASURED_TOKENS = {"measured", "terukur", "meas", "1", "01", "001", "code1", "cat1", "class1"}
_INDICATED_TOKENS = {"indicated", "tertunjuk", "ind", "2", "02", "002", "code2", "cat2", "class2"}
_INFERRED_TOKENS = {"inferred", "tereka", "inf", "3", "03", "003", "code3", "cat3", "class3"}


def _product_grade_basis(product: ProductConfig, econ: EconomicsConfig) -> str:
    return getattr(product, "grade_basis", None) or econ.grade_basis


def classify_resource_kind(label: object) -> str:
    """Return canonical resource class: 'measured' | 'indicated' | 'inferred' | 'unclassified'."""
    if label is None or (isinstance(label, float) and np.isnan(label)):
        return "unclassified"
    raw = str(label).strip().lower()
    if not raw:
        return "unclassified"
    if raw in _MEASURED_TOKENS:
        return "measured"
    if raw in _INDICATED_TOKENS:
        return "indicated"
    if raw in _INFERRED_TOKENS:
        return "inferred"
    # Strip subdivision suffixes like TERTUNJUK1, MEASURED_2, TERUKUR-1 (never strip standalone '1'/'2'/'3' above)
    stripped = _TRAILING_DIGITS_RE.sub("", raw).strip()
    if stripped in ("measured", "terukur", "meas"):
        return "measured"
    if stripped in ("indicated", "tertunjuk", "ind"):
        return "indicated"
    if stripped in ("inferred", "tereka", "inf"):
        return "inferred"
    return "unclassified"


def footprint_area_ha(blocks: pd.DataFrame, mask: np.ndarray | pd.Series | None = None) -> float:
    """Horizontal footprint area (hectares) of unique (x, y) columns covered by `mask`."""
    sub = blocks if mask is None else blocks.loc[np.asarray(mask, dtype=bool)]
    if sub.empty:
        return 0.0
    cols = sub.drop_duplicates(subset=["x", "y"])
    return float((cols["dx"].to_numpy(float) * cols["dy"].to_numpy(float)).sum() / 10_000.0)


def _weighted_insitu_grade(sub: pd.DataFrame, product: ProductConfig, econ: EconomicsConfig) -> float:
    if sub.empty:
        return 0.0
    basis = _product_grade_basis(product, econ)
    weights = (
        sub["volume"].to_numpy(float)
        if basis in VOLUME_BASES or basis in VOLUMETRIC_MASS_BASES
        else sub["rock_tonnes"].to_numpy(float)
    )
    w_sum = float(weights.sum())
    if w_sum <= 0.0:
        return 0.0
    return float(np.dot(sub[product.grade_col].to_numpy(float), weights) / w_sum)


def _insitu_contained_tonnes(sub: pd.DataFrame, product: ProductConfig, econ: EconomicsConfig) -> float:
    if sub.empty:
        return 0.0
    basis = _product_grade_basis(product, econ)
    grade_frac = sub[product.grade_col].to_numpy(float) / GRADE_DIVISOR[basis]
    vol = sub["volume"].to_numpy(float)
    mass = sub["rock_tonnes"].to_numpy(float)
    if basis in VOLUMETRIC_MASS_BASES:
        return float((vol * grade_frac).sum())
    if basis in VOLUME_BASES:
        return float((vol * grade_frac * product.density).sum())
    return float((mass * grade_frac).sum())


def _summarise_subset(
    sub: pd.DataFrame,
    econ: EconomicsConfig,
    category: str,
    is_reserve_feed: bool = True,
) -> dict:
    blocks_n = int(len(sub))
    vol = float(sub["volume"].sum()) if blocks_n else 0.0
    insitu_t = float(sub["rock_tonnes"].sum()) if blocks_n else 0.0
    rom_t = float(sub["ore_tonnes"].sum()) if (blocks_n and is_reserve_feed) else 0.0
    dilution_factor = 1.0 + econ.dilution

    insitu_grades: dict[str, float] = {}
    rom_grades: dict[str, float] = {}
    contained_t: dict[str, float] = {}
    rom_contained_t: dict[str, float] = {}
    payable_t: dict[str, float] = {}

    for p in econ.products:
        ig = _weighted_insitu_grade(sub, p, econ)
        ct = _insitu_contained_tonnes(sub, p, econ)
        insitu_grades[p.name] = ig
        rom_grades[p.name] = (ig / dilution_factor) if (is_reserve_feed and blocks_n) else 0.0
        contained_t[p.name] = ct
        rom_contained_t[p.name] = ct * econ.mining_recovery if is_reserve_feed else 0.0
        col = f"{p.name}_tonnes"
        payable_t[p.name] = float(sub[col].sum()) if (blocks_n and is_reserve_feed and col in sub.columns) else 0.0

    return {
        "category": category,
        "blocks": blocks_n,
        "area_ha": footprint_area_ha(sub) if blocks_n else 0.0,
        "volume_m3": vol,
        "insitu_tonnes": insitu_t,
        "rom_tonnes": rom_t,
        "insitu_grades": insitu_grades,
        "rom_grades": rom_grades,
        "contained_tonnes": contained_t,
        "rom_contained_tonnes": rom_contained_t,
        "payable_tonnes": payable_t,
    }


def _evaluate_pit_mask(
    blocks: pd.DataFrame,
    kinds: np.ndarray,
    pit_mask: np.ndarray,
    econ: EconomicsConfig,
    has_class_col: bool,
    downgrade_measured: bool,
) -> dict:
    is_ore = blocks["destination"].to_numpy(int) == 1
    in_feed = pit_mask & is_ore
    in_waste = pit_mask & (~is_ore)

    if has_class_col:
        proved_mask = in_feed & (kinds == "measured") & (not downgrade_measured)
        probable_mask = in_feed & ((kinds == "indicated") | ((kinds == "measured") & downgrade_measured))
        unclassified_feed_mask = in_feed & (kinds == "unclassified")
        inferred_feed_mask = in_feed & (kinds == "inferred")
    else:
        proved_mask = np.zeros(len(blocks), dtype=bool)
        probable_mask = np.zeros(len(blocks), dtype=bool)
        unclassified_feed_mask = in_feed
        inferred_feed_mask = np.zeros(len(blocks), dtype=bool)

    eligible_reserve_mask = proved_mask | probable_mask
    proved = _summarise_subset(blocks.loc[proved_mask], econ, "Proved", is_reserve_feed=True)
    probable = _summarise_subset(blocks.loc[probable_mask], econ, "Probable", is_reserve_feed=True)
    total_reserve = _summarise_subset(blocks.loc[eligible_reserve_mask], econ, "Total", is_reserve_feed=True)
    unclassified_feed = _summarise_subset(blocks.loc[unclassified_feed_mask], econ, "Unclassified", is_reserve_feed=True)
    non_reserve_inferred_feed = _summarise_subset(
        blocks.loc[inferred_feed_mask], econ, "Inferred in Feed (Non-Reserve)", is_reserve_feed=True
    )

    inferred_waste_mask = pit_mask & (kinds == "inferred") & (~inferred_feed_mask)
    other_waste_mask = in_waste & (~inferred_waste_mask)
    in_pit_inferred_waste = _summarise_subset(
        blocks.loc[inferred_waste_mask], econ, "In-Pit Inferred Waste", is_reserve_feed=False
    )
    in_pit_other_waste = _summarise_subset(
        blocks.loc[other_waste_mask], econ, "In-Pit Waste Rock", is_reserve_feed=False
    )

    total_rock_t = float(blocks.loc[pit_mask, "rock_tonnes"].sum()) if pit_mask.any() else 0.0
    plant_feed_rom_t = float(blocks.loc[in_feed, "ore_tonnes"].sum()) if in_feed.any() else 0.0
    waste_t = float(blocks.loc[in_waste, "rock_tonnes"].sum()) if in_waste.any() else 0.0

    categories = [proved, probable, total_reserve]
    if unclassified_feed["blocks"] > 0:
        categories.append(unclassified_feed)

    return {
        "area_ha": footprint_area_ha(blocks, pit_mask),
        "total_rock_tonnes": total_rock_t,
        "total_waste_tonnes": waste_t,
        "plant_feed_rom_tonnes": plant_feed_rom_t,
        "strip_ratio": (waste_t / plant_feed_rom_t) if plant_feed_rom_t > 0 else None,
        "categories": categories,
        "in_pit_inferred_waste": in_pit_inferred_waste,
        "in_pit_other_waste": in_pit_other_waste,
        "non_reserve_inferred_feed": non_reserve_inferred_feed,
    }


def compute_reserve_statement(cfg: ProjectConfig, blocks: pd.DataFrame) -> dict:
    """Compute full JORC/KCMI reserve tables (`shell`, `scheduled_lom`, `design`) and conversion waterfall."""
    econ = cfg.economics
    has_class_col = "resource_class" in blocks.columns
    if has_class_col:
        kinds = np.array([classify_resource_kind(v) for v in blocks["resource_class"]], dtype=object)
    else:
        kinds = np.full(len(blocks), "unclassified", dtype=object)

    downgrade = bool(cfg.block_model.downgrade_measured_to_probable)
    in_pit = blocks["in_pit"].to_numpy(bool) if "in_pit" in blocks.columns else np.zeros(len(blocks), dtype=bool)
    is_ore = blocks["destination"].to_numpy(int) == 1 if "destination" in blocks.columns else np.zeros(len(blocks), dtype=bool)

    has_schedule = bool(cfg.schedule.enabled and "period" in blocks.columns)
    in_lom = (in_pit & (blocks["period"].to_numpy(int) > 0)) if has_schedule else in_pit

    has_design = "in_design" in blocks.columns
    in_design = blocks["in_design"].to_numpy(bool) if has_design else None

    shell_eval = _evaluate_pit_mask(blocks, kinds, in_pit, econ, has_class_col, downgrade)
    lom_eval = _evaluate_pit_mask(blocks, kinds, in_lom, econ, has_class_col, downgrade)
    design_eval = _evaluate_pit_mask(blocks, kinds, in_design, econ, has_class_col, downgrade) if in_design is not None else None

    mi_mask = (kinds == "measured") | (kinds == "indicated") if has_class_col else np.ones(len(blocks), dtype=bool)
    inf_mask = kinds == "inferred"

    total_mi = _summarise_subset(blocks.loc[mi_mask], econ, "Measured + Indicated Resource", is_reserve_feed=False)
    total_inf = _summarise_subset(blocks.loc[inf_mask], econ, "Inferred Resource (Separate)", is_reserve_feed=False)
    outside_pit_mi = _summarise_subset(blocks.loc[mi_mask & (~in_pit)], econ, "Outside Economic Pit", is_reserve_feed=False)
    in_pit_waste_mi = _summarise_subset(
        blocks.loc[mi_mask & in_pit & (~is_ore)], econ, "In-Pit Below Cut-Off / Non-Ore Domain", is_reserve_feed=False
    )
    in_pit_ore_mi = _summarise_subset(blocks.loc[mi_mask & in_pit & is_ore], econ, "In-Pit Economic Feed (In-Situ)", is_reserve_feed=False)
    beyond_lom_mi = _summarise_subset(
        blocks.loc[mi_mask & in_pit & is_ore & (~in_lom)], econ, "Beyond LoM / IUP Period Limit", is_reserve_feed=False
    )
    scheduled_ore_mi = _summarise_subset(
        blocks.loc[mi_mask & in_lom & is_ore], econ, "Scheduled Reserve Feed", is_reserve_feed=True
    )

    exclusive_rows = []
    if has_class_col:
        for kind_key, label in (("measured", "Measured (Exclusive of Reserve)"), ("indicated", "Indicated (Exclusive of Reserve)")):
            excl_mask = (kinds == kind_key) & (~(in_lom & is_ore))
            exclusive_rows.append(_summarise_subset(blocks.loc[excl_mask], econ, label, is_reserve_feed=False))
        if inf_mask.any():
            exclusive_rows.append(_summarise_subset(blocks.loc[inf_mask], econ, "Inferred (All Non-Reserve)", is_reserve_feed=False))

    waterfall = {
        "model_area_ha": footprint_area_ha(blocks),
        "resource_mi_area_ha": total_mi["area_ha"],
        "pit_shell_area_ha": shell_eval["area_ha"],
        "scheduled_lom_area_ha": lom_eval["area_ha"],
        "pit_design_area_ha": design_eval["area_ha"] if design_eval is not None else None,
        "total_resource_measured_indicated": total_mi,
        "total_resource_inferred": total_inf,
        "less_outside_economic_pit": outside_pit_mi,
        "less_in_pit_below_cutoff": in_pit_waste_mi,
        "in_pit_economic_insitu": in_pit_ore_mi,
        "less_beyond_lom_iup_limit": beyond_lom_mi,
        "mining_recovery": econ.mining_recovery,
        "dilution": econ.dilution,
        "mining_loss_tonnes": scheduled_ore_mi["insitu_tonnes"] * (1.0 - econ.mining_recovery),
        "dilution_added_tonnes": scheduled_ore_mi["insitu_tonnes"] * econ.mining_recovery * econ.dilution,
        "scheduled_reserve_rom": scheduled_ore_mi,
    }

    return {
        "has_resource_classes": has_class_col,
        "downgraded_measured_to_probable": downgrade,
        "lom_truncated_by_max_periods": bool(beyond_lom_mi["blocks"] > 0),
        "shell": shell_eval,
        "scheduled_lom": lom_eval,
        "design": design_eval,
        "waterfall": waterfall,
        "resources_exclusive_of_reserves": exclusive_rows,
    }


def reserve_statement_frame(
    stmt: dict,
    econ: EconomicsConfig,
    *,
    density_known: bool = True,
    in_volume: bool = False,
) -> pd.DataFrame:
    """Tabular Mineral Reserve Statement (`Shell`, `Scheduled LoM`, and `Practical Design` bases) for Excel/PDF."""
    rows = []
    bases = [("Optimisation Shell", stmt["shell"]), ("Scheduled LoM (IUP)", stmt["scheduled_lom"])]
    if stmt.get("design") is not None:
        bases.append(("Practical Pit Design", stmt["design"]))

    for basis_label, section in bases:
        for entry in list(section["categories"]) + [section["in_pit_inferred_waste"], section["in_pit_other_waste"]]:
            if entry["blocks"] == 0 and entry["category"] not in ("Proved", "Probable", "Total"):
                continue
            rec: dict[str, object] = {
                "Basis": basis_label,
                "Category": entry["category"],
                "Area (ha)": entry["area_ha"],
                ("Volume (m3)" if density_known else "In-Situ m3"): entry["volume_m3"],
            }
            if in_volume:
                is_feed = float(entry.get("rom_tonnes", 0.0) or 0.0) > 0.0
                rec["Feed Volume (m3)"] = (
                    entry["volume_m3"] * econ.mining_recovery * (1.0 + econ.dilution) if is_feed else 0.0
                )
            if density_known:
                rec["In-Situ Tonnes"] = entry["insitu_tonnes"]
                rec["ROM Tonnes (Diluted)"] = entry["rom_tonnes"]
            for p in econ.products:
                rec[f"{p.name} In-Situ Grade"] = entry["insitu_grades"][p.name]
                rec[f"{p.name} ROM Grade"] = entry["rom_grades"][p.name]
                rec[f"{p.name} Contained (t)"] = entry["contained_tonnes"][p.name]
                rec[f"{p.name} Payable (t)"] = entry["payable_tonnes"][p.name]
            rows.append(rec)
    return pd.DataFrame(rows)


def reconciliation_frame(
    stmt: dict,
    econ: EconomicsConfig,
    *,
    density_known: bool = True,
    in_volume: bool = False,
) -> pd.DataFrame:
    """Resource-to-Reserve conversion waterfall + Resources Exclusive of Reserves for Excel/PDF."""
    wf = stmt["waterfall"]
    stages = [
        wf["total_resource_measured_indicated"],
        wf["total_resource_inferred"],
        wf["less_outside_economic_pit"],
        wf["less_in_pit_below_cutoff"],
        wf["in_pit_economic_insitu"],
        wf["less_beyond_lom_iup_limit"],
        wf["scheduled_reserve_rom"],
    ] + list(stmt.get("resources_exclusive_of_reserves") or [])
    rows = []
    for entry in stages:
        rec: dict[str, object] = {
            "Stage": entry["category"],
            "Blocks": entry["blocks"],
            "Area (ha)": entry["area_ha"],
            ("Volume (m3)" if density_known else "In-Situ m3"): entry["volume_m3"],
        }
        if in_volume:
            is_feed = float(entry.get("rom_tonnes", 0.0) or 0.0) > 0.0
            rec["Feed Volume (m3)"] = (
                entry["volume_m3"] * econ.mining_recovery * (1.0 + econ.dilution) if is_feed else 0.0
            )
        if density_known:
            rec["In-Situ Tonnes"] = entry["insitu_tonnes"]
            rec["ROM Tonnes"] = entry["rom_tonnes"]
        for p in econ.products:
            rec[f"{p.name} In-Situ Grade"] = entry["insitu_grades"][p.name]
            rec[f"{p.name} Contained (t)"] = entry["contained_tonnes"][p.name]
        rows.append(rec)
    return pd.DataFrame(rows)
