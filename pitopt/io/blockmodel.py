# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""
Block model CSV I/O.

Column names are supplied by config rather than assumed, so exports from
Surpac, Datamine, Vulcan, GEMS, Leapfrog or a hand-built CSV all load
without renaming anything first. Coordinates must be block centroids —
the usual export convention; shift by half a block if yours are corners.

Two filters live here because they are resource-model decisions, not
optimisation ones:

- `include_classes` lists the confidence categories that may be
  *processed*. Reporting codes (JORC, KCMI, NI 43-101) do not let
  Inferred material carry a reserve, so it earns no revenue. It is not
  deleted, though: the ground is still there, and where it lies inside the
  pit or its slope it has to be dug and paid for like any other waste.
  Deleting it would let the pit strip it for free and cut walls straight
  through it.
- `ore_domains` marks which geological domains may be routed to the plant.
  Overburden and bedrock are not feed whatever they assay.
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

from ..config import BlockModelConfig, EconomicsConfig

_VALID_UNESTIMATED_ACTIONS = ("reject", "drop", "zero_waste")
_META_SEGMENT_RE = re.compile(r"^\s*(crs|vertical[\s_]+datum)\s*[:=]\s*(.+?)\s*$", re.IGNORECASE)


def parse_csv_comment_metadata(path: str | Path) -> dict[str, str]:
    """Extract CRS and vertical datum hints from leading `#` comment lines in a CSV."""
    meta: dict[str, str] = {}
    with open(path, encoding="utf-8-sig", errors="replace") as handle:
        for line in handle:
            stripped = line.strip()
            if not stripped:
                continue
            if not stripped.startswith("#"):
                break
            body = stripped.lstrip("#").strip()
            for segment in re.split(r"[|;]", body):
                match = _META_SEGMENT_RE.match(segment)
                if not match:
                    continue
                key = "crs" if match.group(1).lower() == "crs" else "vertical_datum"
                value = match.group(2).strip()
                if value and key not in meta:
                    meta[key] = value
    return meta


def load_block_model(cfg: BlockModelConfig, econ: EconomicsConfig | None = None) -> pd.DataFrame:
    if cfg.unestimated_action not in _VALID_UNESTIMATED_ACTIONS:
        raise ValueError(
            f"Unsupported unestimated_action {cfg.unestimated_action!r}; "
            f"expected one of {_VALID_UNESTIMATED_ACTIONS}."
        )
    # Category labels are literal identifiers, including numeric-looking codes.
    # Support `#` provenance comment headers (such as GeoSuite Resource CSV exports).
    raw = pd.read_csv(cfg.path, comment="#")
    # Category codes are identifiers, never missing values: "NA", "NULL" and "001" stay literal.
    # (Reading them with default NA handling turns "NA" into NaN on current pandas.)
    label_cols = [c for c in (cfg.domain_col, cfg.class_col) if c and c in raw.columns]
    if label_cols:
        labels = pd.read_csv(cfg.path, comment="#", usecols=label_cols, dtype=str, keep_default_na=False, na_values=[])
        for column in label_cols:
            raw[column] = labels[column].to_numpy()
    if raw.empty:
        raise ValueError("Block model contains no data rows.")

    grade_columns = [p.grade_col for p in econ.products] if econ else []
    if cfg.grade_col and cfg.grade_col not in grade_columns:
        grade_columns.append(cfg.grade_col)

    required = {"x": cfg.x_col, "y": cfg.y_col, "z": cfg.z_col}
    mapped = [cfg.dx_col, cfg.dy_col, cfg.dz_col, cfg.density_col, cfg.volume_col, cfg.domain_col, cfg.class_col]
    missing = [src for src in list(required.values()) + grade_columns + [c for c in mapped if c] if src not in raw.columns]
    if missing:
        raise ValueError(
            f"Column(s) {missing} not found in {cfg.path}. Available columns: {list(raw.columns)}"
        )

    df = pd.DataFrame({name: raw[src].astype(float) for name, src in required.items()})
    for column in grade_columns:
        df[column] = raw[column].astype(float)

    for name, col, default in (
        ("dx", cfg.dx_col, cfg.dx),
        ("dy", cfg.dy_col, cfg.dy),
        ("dz", cfg.dz_col, cfg.dz),
        ("density", cfg.density_col, cfg.density),
    ):
        df[name] = raw[col].astype(float) if col and col in raw.columns else default

    if cfg.volume_col and cfg.volume_col in raw.columns:
        df["volume"] = raw[cfg.volume_col].astype(float)
        nominal = (df["dx"] * df["dy"] * df["dz"]).to_numpy()
        if (df["volume"].to_numpy() > nominal * 1.001).any():
            raise ValueError(
                f"{cfg.volume_col} exceeds the nominal block volume for some blocks — "
                "a block cannot hold more material than its own cell."
            )

    if cfg.domain_col and cfg.domain_col in raw.columns:
        df["domain"] = raw[cfg.domain_col].astype(str)
    if cfg.class_col and cfg.class_col in raw.columns:
        df["resource_class"] = raw[cfg.class_col].astype(str)

    row_field = "source_row"
    while row_field in df.columns:
        row_field = "_" + row_field
    df[row_field] = np.arange(1, len(raw) + 1)

    numeric = list(dict.fromkeys(["x", "y", "z", "dx", "dy", "dz", "density"] + grade_columns
                                + (["volume"] if "volume" in df else [])))
    for column in numeric:
        bad = ~np.isfinite(df[column].to_numpy(dtype=float))
        if bad.any():
            rows = (np.flatnonzero(bad)[:10] + 1).tolist()
            raise ValueError(f"{column}: missing or nonfinite values in data rows {rows}; correct the source, "
                             "missing grades are not zero.")

    sentinel_mask = (
        df[grade_columns].le(-999).any(axis=1)
        if grade_columns
        else pd.Series(False, index=df.index)
    )
    unestimated_count = int(sentinel_mask.sum())
    subsurface_dropped = 0
    if cfg.unestimated_action == "drop" and unestimated_count:
        kept_df = df.loc[~sentinel_mask]
        if kept_df.empty:
            raise ValueError("Block model contains no data rows after filtering unestimated (-999) blocks.")
        max_z_by_xy = kept_df.groupby(["x", "y"])["z"].max()
        dropped_df = df.loc[sentinel_mask, ["x", "y", "z"]].merge(
            max_z_by_xy.rename("_max_z"), on=["x", "y"], how="inner"
        )
        subsurface_dropped = int((dropped_df["z"] <= dropped_df["_max_z"]).sum())
        df = kept_df.copy()
    elif cfg.unestimated_action == "zero_waste" and unestimated_count:
        for column in grade_columns:
            df.loc[df[column] <= -999, column] = 0.0

    processable = pd.Series(True, index=df.index)
    classes_as_waste: int | None = None
    if cfg.include_classes:
        if "resource_class" not in df.columns:
            raise ValueError("block_model.include_classes is set but no class_col was supplied or found.")
        in_class = df["resource_class"].isin(cfg.include_classes)
        if not in_class.any():
            raise ValueError(
                f"No blocks in classes {cfg.include_classes}. "
                f"Available: {sorted(df['resource_class'].unique())}"
            )
        processable &= in_class
        classes_as_waste = int((~in_class).sum())

    if cfg.ore_domains and "domain" in df.columns:
        processable &= df["domain"].isin(cfg.ore_domains)
    if cfg.unestimated_action == "zero_waste" and unestimated_count:
        processable &= ~sentinel_mask.loc[df.index]
    df["is_ore_domain"] = processable.to_numpy()

    for column in grade_columns:
        if df[column].lt(0).any():
            if (df[column] == -999).any():
                raise ValueError(
                    f"{column}: negative grades (including -999 unestimated/missing-value sentinels) "
                    "are not supported; filter unestimated rows or reblock before import."
                )
            raise ValueError(f"{column}: negative grades (including missing-value sentinels) are not supported.")
    if "volume" in df and df["volume"].le(0).any():
        raise ValueError("Material volume must be positive; remove air cells explicitly before import.")
    if df[["x", "y", "z"]].duplicated().any():
        raise ValueError("Duplicate block centroids; reblock or correct the source before optimisation.")
    if cfg.ore_domains and "domain" not in df:
        raise ValueError("block_model.ore_domains requires a mapped domain_col.")
    invalid = df[["dx", "dy", "dz", "density"]].le(0).any(axis=1)
    if invalid.any():
        raise ValueError(f"{int(invalid.sum())} blocks have non-positive block size or density.")

    out = df.reset_index(drop=True)
    out.attrs["source_row_field"] = row_field
    if classes_as_waste is not None:
        out.attrs["classes_as_waste"] = classes_as_waste
    if cfg.unestimated_action == "drop":
        out.attrs["unestimated_dropped"] = unestimated_count
        out.attrs["unestimated_dropped_subsurface"] = subsurface_dropped
    elif cfg.unestimated_action == "zero_waste":
        out.attrs["unestimated_zeroed"] = unestimated_count
    return out


def with_volumetric_columns(df: pd.DataFrame, *, density_known: bool = True) -> pd.DataFrame:
    """Return a copy of `df` enriched with additive volumetric reporting columns."""
    out = df.copy()
    vol = out["volume"].to_numpy(dtype=float)
    is_ore = out["destination"].to_numpy() == 1 if "destination" in out.columns else np.zeros(len(out), dtype=bool)
    feed_vol = out["feed_volume"].to_numpy(dtype=float) if "feed_volume" in out.columns else vol
    out["material_unit"] = "m3"
    out["density_known"] = bool(density_known)
    out["rock_m3"] = vol
    out["ore_m3"] = np.where(is_ore, vol, 0.0)
    out["waste_m3"] = np.where(~is_ore, vol, 0.0)
    out["feed_m3"] = np.where(is_ore, feed_vol, 0.0)
    return out


def write_block_model(
    df: pd.DataFrame,
    path: str,
    *,
    material_unit: str | None = None,
    density_known: bool | None = None,
) -> None:
    """Write the solved model back out as CSV, keeping the reporting
    columns a planner needs downstream (shell index, destination, value).

    In volumetric mode (`material_unit == "m3"`), additive `material_unit`,
    `density_known`, `rock_m3`, `ore_m3`, `waste_m3`, and `feed_m3` columns are
    included alongside legacy `rock_tonnes`/`ore_tonnes` for WP-127 consumers.
    When `density_known` is False, the internal `density == 1.0` placeholder is
    NOT a measurement."""
    out = (
        with_volumetric_columns(df, density_known=bool(density_known) if density_known is not None else True)
        if material_unit == "m3" and "material_unit" not in df.columns
        else df
    )
    leading = [
        "x", "y", "z", "dx", "dy", "dz", "density", "domain", "resource_class",
        "bench", "volume", "rock_tonnes", "ore_tonnes", "destination",
        "revenue", "value_ore", "value_waste", "value", "shell", "pushback", "period", "in_pit",
    ]
    present = [c for c in leading if c in out.columns]
    extra = [c for c in out.columns if c not in present and c not in ("gi", "gj", "is_ore_domain")]
    out[present + extra].to_csv(path, index=False)
