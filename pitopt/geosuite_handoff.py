# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""
Turn a GeoSuite Resource block-model CSV into a ready PitOpt project.

What the CSV states (element, grade unit, CRS, block size, volume inside the
solid) is read from it. Everything economic or geotechnical has to come from
the user: a missing value becomes a question, never a default.
"""
from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from .config import GRADE_DIVISOR, VOLUMETRIC_MASS_BASES, ProjectConfig
from .io.blockmodel import load_block_model, parse_csv_comment_metadata

GRADE_BASIS = {"%": "mass_percent", "g/t": "gpt", "ppm": "ppm", "kg/m3": "kgm3", "g/m3": "gm3"}
GRADE_COLUMNS = ("OK", "GRADE_OK", "value")
SIZE_COLUMNS = (("X_INC", "XINC"), ("Y_INC", "YINC"), ("Z_INC", "ZINC"))
TIN = re.compile(r"^(sn|sno2|tin|timah|cassiterite|kasiterit)(?![a-z])", re.IGNORECASE)
UNESTIMATED = -999
REVENUE_FACTORS = [round(0.40 + 0.05 * i, 2) for i in range(17)]


class NeedsInput(ValueError):
    """The project cannot be made yet; `questions` lists what the user has to answer."""

    def __init__(self, questions: list[str]) -> None:
        self.questions = questions
        super().__init__("Nothing was created. Ask the user for these values; do not guess them:\n"
                         + "\n".join(f"  - {q}" for q in questions))


def read_header(path: Path) -> dict[str, str]:
    """`# Key: value` lines above the table, keys in lower case."""
    header: dict[str, str] = {}
    with open(path, encoding="utf-8-sig", errors="replace") as handle:
        for line in handle:
            if not line.startswith("#"):
                break
            key, sep, value = line.lstrip("# ").partition(":")
            if sep:
                header.setdefault(key.strip().lower(), value.strip())
    return header


def _block_size(raw: pd.DataFrame, header: dict[str, str]) -> list[float]:
    columns = [next((c for c in names if c in raw.columns), None) for names in SIZE_COLUMNS]
    if all(columns):
        if any(raw[c].nunique() != 1 for c in columns):
            raise ValueError("The blocks have more than one size. Use reblock_model first, then make the project from its result.")
        return [float(raw[c].iloc[0]) for c in columns]
    size = re.match(r"([\d.]+)x([\d.]+)x([\d.]+)", header.get("block size", ""))
    if not size:
        raise ValueError("The CSV states no block size. Export it again from GeoSuite in the audit format.")
    return [float(v) for v in size.groups()]


def create_project(
    csv_path: str, project_name: str, projects_dir: str | None = None, surface_path: str | None = None, *,
    product_name: str | None = None, grade_col: str | None = None, grade_unit: str | None = None,
    price: float | None = None, price_unit: str | None = None, currency: str | None = None,
    cost_basis: str | None = None, mining_cost: float | None = None, processing_cost: float | None = None,
    rehabilitation_cost: float | None = None, selling_cost: float | None = None, royalty_rate: float | None = None,
    mining_recovery: float | None = None, dilution: float | None = None, plant_recovery: float | None = None,
    density: float | None = None, overall_slope_deg: float | None = None, ore_capacity: float | None = None,
    periods: int | None = None, discount_rate: float | None = None, unestimated_action: str | None = None,
) -> tuple[Path, str]:
    """Write the project folder and return (project.yaml, summary). Raises NeedsInput while answers are missing."""
    from .ui import onboard

    source = Path(csv_path).expanduser().resolve()
    if source.suffix.lower() != ".csv" or not source.is_file():
        raise ValueError(f"No CSV file at {source}")
    header = read_header(source)
    raw = pd.read_csv(source, comment="#")
    if raw.empty:
        raise ValueError("The CSV has no blocks.")
    questions: list[str] = []

    # --- what the CSV says -------------------------------------------------------------------------
    unit = (grade_unit or header.get("grade unit") or "").replace("³", "3").strip()
    basis = GRADE_BASIS.get(unit.lower())
    if unit and basis is None:
        raise ValueError(f"Grade unit {unit!r} cannot be priced in PitOpt. Supported: {', '.join(GRADE_BASIS)}.")
    if not unit:
        questions.append(f"grade_unit: the CSV does not state it. One of {', '.join(GRADE_BASIS)}")
    volumetric = basis in VOLUMETRIC_MASS_BASES

    column = grade_col or next((c for c in GRADE_COLUMNS if c in raw.columns), None)
    if column not in raw.columns:
        raise ValueError(f"Grade column {column!r} is not in the CSV. Columns: {', '.join(raw.columns)}")
    xyz = [next((c for c in (axis, axis.lower()) if c in raw.columns), None) for axis in "XYZ"]
    if not all(xyz):
        raise ValueError(f"The CSV has no X, Y, Z columns. Columns: {', '.join(raw.columns)}")
    size = _block_size(raw, header)
    nominal = float(np.prod(size))

    element = header.get("element", "").strip()
    if product_name is None and volumetric and TIN.match(element):
        product_name = "Cassiterite"
    elif product_name is None and element:
        product_name = re.split(r"[_\W]", element)[0].capitalize()
    if not product_name:
        questions.append("product_name: the CSV does not name the element")
    product = (product_name or "product").strip()
    sold = "cassiterite or tin concentrate, not tin metal" if product == "Cassiterite" else product

    # --- what only the user can say ----------------------------------------------------------------
    cost_unit = (cost_basis or ("m3" if volumetric else "t")).replace("³", "3").lower()
    if cost_unit not in ("m3", "t"):
        raise ValueError("cost_basis must be 'm3' or 't'")
    money = currency or "currency"
    rate = "m3 of ore" if volumetric else "t of ore"
    for key, value, text in (
        ("price", price, f"price of {sold}"),
        ("price_unit", price_unit, "unit the price is quoted in: t, kg, g, oz or lb"),
        ("currency", currency, "currency of the price and the costs, for example USD or IDR"),
        ("mining_cost", mining_cost, f"mining cost, {money} per {cost_unit} of material, ore and waste"),
        ("processing_cost", processing_cost, f"processing cost, {money} per {cost_unit} of ore"),
        ("rehabilitation_cost", rehabilitation_cost, f"rehabilitation cost, {money} per {cost_unit} of material (0 if none)"),
        ("selling_cost", selling_cost, f"selling cost per price unit of {product} (0 if none)"),
        ("royalty_rate", royalty_rate, "royalty as a fraction of revenue (0 if none)"),
        ("mining_recovery", mining_recovery, "mining recovery as a fraction (1 = no ore loss)"),
        ("dilution", dilution, "dilution as a fraction (0 = none)"),
        ("plant_recovery", plant_recovery, f"plant recovery of {product} as a fraction"),
        ("overall_slope_deg", overall_slope_deg, "overall slope angle in degrees"),
        ("discount_rate", discount_rate, "discount rate per year as a fraction"),
    ):
        if value is None or value == "":
            questions.append(f"{key}: {text}")
    if not ore_capacity and not periods:
        questions.append(f"ore_capacity ({rate} per year) or periods (mine life in years)")

    # GeoSuite writes its assumed default into DENSITY like a measured value; only the header tells them apart.
    density_note = header.get("block size", "")
    assumed_density = re.search(r"uniform ([\d.]+) t/m³ \(assumed", density_note)
    has_density_col = "DENSITY" in raw.columns and raw["DENSITY"].notna().all() and not assumed_density
    if density is None and not has_density_col and (not volumetric or cost_unit == "t"):
        why = f"grades in {unit}" if not volumetric else "costs per tonne of rock"
        have = f"holds only GeoSuite's assumed default of {assumed_density[1]} t/m3, which was not measured," if assumed_density else "has no complete density"
        questions.append(f"density: dry bulk density in t/m3. The CSV {have} and {why} need it")

    # --- volume inside the solid -------------------------------------------------------------------
    grade = raw[column].astype(float)
    support = raw["SUPPORT_VOLUME_M3"].astype(float) if "SUPPORT_VOLUME_M3" in raw.columns else pd.Series(np.nan, raw.index)
    has_solid = bool(support.notna().any())
    if has_solid:
        if support.isna().any() or (support < 0).any() or (support > nominal * 1.001).any():
            raise ValueError("SUPPORT_VOLUME_M3 is blank, negative or larger than the block in some rows. Export the block model again.")
        fill = (support / nominal).clip(upper=1.0)
        grade = grade.where(fill > 0, 0.0)
        grade = grade.where(grade <= UNESTIMATED, grade * fill)
    unestimated = int((grade <= UNESTIMATED).sum())
    if unestimated and unestimated_action not in ("drop", "zero_waste"):
        questions.append(f"unestimated_action: {unestimated:,} blocks have no estimate. 'zero_waste' keeps them as rock "
                         "that is mined without revenue; 'drop' removes them, as if they were air")
    if questions:
        raise NeedsInput(questions)

    # --- project -----------------------------------------------------------------------------------
    grade_name = column if not has_solid else f"{column}_WHOLE_BLOCK"
    block: dict = {"path": f"data/{onboard.safe_name(source.name)}", "x_col": xyz[0], "y_col": xyz[1], "z_col": xyz[2],
                   "dx": size[0], "dy": size[1], "dz": size[2]}
    if density is not None:
        block["density"] = float(density)
    elif has_density_col:
        block["density_col"] = "DENSITY"
    else:
        block["density_known"] = False
    crs = parse_csv_comment_metadata(source).get("crs")
    if crs:
        block["crs"] = crs
    if unestimated:
        block["unestimated_action"] = unestimated_action
    suffix = "volume" if cost_unit == "m3" else "tonne"
    economics = {
        "currency": str(currency), "grade_basis": basis, "mining_recovery": mining_recovery, "dilution": dilution,
        "royalty_rate": royalty_rate, f"mining_cost_per_{suffix}": mining_cost, f"processing_cost_per_{suffix}": processing_cost,
        f"rehabilitation_cost_per_{suffix}": rehabilitation_cost,
        "products": [{"name": product, "grade_col": grade_name, "price": price, "price_unit": price_unit,
                      "plant_recovery": plant_recovery, "selling_cost_per_tonne": selling_cost}],
    }
    schedule = {"enabled": True, "discount_rate": discount_rate, "basis": "volume" if volumetric else "tonnes"}
    schedule.update({"periods": int(periods)} if periods else {"ore_capacity": ore_capacity})

    slug = onboard.slugify(project_name)
    given = {"source": "input", "ref": "User, through the MCP client"}
    stated = {"source": "input", "ref": f"GeoSuite CSV {source.name}"}
    assumed = {"source": "asumsi", "ref": "PitOpt", "note": "Not given by the user; named in the project summary."}
    provenance = {f"economics.{k}": given for k in economics if k not in ("products", "grade_basis")}
    provenance |= {f"economics.products.{product}.{k}": given for k in ("price", "price_unit", "plant_recovery", "selling_cost_per_tonne")}
    provenance |= {"economics.grade_basis": given if grade_unit else stated, "slope.overall_angle_deg": given,
                   "schedule.discount_rate": given, f"schedule.{'periods' if periods else 'ore_capacity'}": given,
                   "schedule.basis": stated, "economics.capex": assumed, "shells.revenue_factors": assumed,
                   "final_pit.criterion": assumed, "design.bench_height": assumed, "design.bench_face_angle_deg": assumed}
    provenance |= {f"block_model.{k}": given if k in ("density", "unestimated_action") else stated
                   for k in block if k in ("dx", "dy", "dz", "density", "density_col", "density_known", "crs", "unestimated_action")}

    cfg: dict = {
        "project": {"name": slug, "title": project_name.strip(), "scenario": "Dasar"},
        "block_model": block, "economics": economics, "slope": {"overall_angle_deg": overall_slope_deg},
        "design": {"bench_height": size[2], "bench_face_angle_deg": max(65.0, float(overall_slope_deg))},
        "shells": {"revenue_factors": REVENUE_FACTORS}, "final_pit": {"criterion": "average"},
        "schedule": schedule, "sensitivity": {"enabled": True}, "output": {"directory": "outputs"},
    }
    if surface_path:
        surface = Path(surface_path).expanduser().resolve()
        info = onboard.inspect_file(surface)
        cfg["surface"] = {"path": f"data/{onboard.safe_name(surface.name)}", "format": surface.suffix.lower().lstrip(".")}
        if surface.suffix.lower() == ".csv":
            cfg["surface"] |= {f"{axis}_col": info["guess"][axis] for axis in "xyz"}
        provenance["surface.path"] = given
    cfg["provenance"] = {k: dict(v) for k, v in provenance.items()}

    parent = Path(projects_dir).expanduser().resolve() if projects_dir else source.parent
    if not parent.is_dir():
        raise ValueError(f"Folder does not exist: {parent}")
    folder = parent / slug
    if folder.exists():
        raise ValueError(f"{folder} already exists. Choose another project name; nothing was overwritten.")

    # Build beside the target and move it into place only after the engine has accepted it.
    with tempfile.TemporaryDirectory(prefix=f".{slug}-", dir=parent) as tmp:
        draft = onboard.write_project(Path(tmp), slug, cfg)
        blocks_csv = draft.parent / block["path"]
        if has_solid:
            raw[grade_name] = grade
            with open(blocks_csv, "w", encoding="utf-8", newline="") as handle:
                for key, value in header.items():
                    handle.write(f"# {key}: {value}\n")
                handle.write(f"# {grade_name}: {column} x volume inside the solid / block volume\n")
                raw.to_csv(handle, index=False)
        else:
            shutil.copyfile(source, blocks_csv)
        if surface_path:
            shutil.copyfile(surface, draft.parent / cfg["surface"]["path"])
        loaded = ProjectConfig.from_yaml(str(draft))
        blocks = load_block_model(loaded.block_model, loaded.economics)
        shutil.move(draft.parent, folder)

    # --- summary -----------------------------------------------------------------------------------
    mass = blocks["volume"] * (1.0 if volumetric else blocks["density"]) if "volume" in blocks else nominal * (
        1.0 if volumetric else blocks["density"])
    metal = float((blocks[grade_name] * mass).sum()) / GRADE_DIVISOR[basis]
    lines = [
        f"Project '{project_name.strip()}' created: {folder / 'project.yaml'}",
        f"  Blocks: {len(blocks):,} of {size[0]:g} x {size[1]:g} x {size[2]:g} m, grade column {column} in {unit}",
        f"  {product} in the model: {metal:,.2f} t",
        f"  Price: {price:,g} {currency}/{price_unit} of {sold}",
        f"  Mining {mining_cost:,g}, processing {processing_cost:,g}, rehabilitation {rehabilitation_cost:,g} {currency}/{cost_unit}; "
        f"selling {selling_cost:,g} {currency}/{price_unit}; royalty {royalty_rate:.2%}",
        f"  Mining recovery {mining_recovery:.1%}, dilution {dilution:.1%}, plant recovery {plant_recovery:.1%}",
        f"  Overall slope {overall_slope_deg:g} deg, discount rate {discount_rate:.1%} per year, "
        + (f"mine life {int(periods)} years" if periods else f"capacity {ore_capacity:,g} {rate} per year"),
    ]
    reported = re.search(r"selected metal=([\d.eE+-]+)\s*t", header.get("quantity totals", ""))
    if reported:
        lines.append(f"  GeoSuite reported {float(reported.group(1)):,.2f} t for its own cutoff, classes and method")
    if density is not None:
        lines.append(f"  Rock density: {density:g} t/m3, given by the user")
    elif has_density_col:
        low, high = raw["DENSITY"].min(), raw["DENSITY"].max()
        lines.append(f"  Rock density: {low:g} t/m3 in every block, from the CSV" if low == high
                     else f"  Rock density: {low:g} to {high:g} t/m3 per block, from the CSV")
    lines.append("Assumptions to confirm with the user:")
    if not block.get("density_known", True):
        lines.append("  - Rock density is not known. Material is reported in m3; no rock tonnage is given.")
    fallback = re.search(r"(\d+) blocks without a nearby value use ([\d.]+) t/m³ \(assumed", density_note)
    if fallback and "density_col" in block:
        lines.append(f"  - {int(fallback[1]):,} blocks have no density sample nearby and use GeoSuite's assumed default of {fallback[2]} t/m3.")
    if has_solid:
        lines.append("  - Each block is mined whole. The part outside the solid is waste and carries no grade, so the "
                     "contained product still equals grade x volume inside the solid.")
    if unestimated:
        lines.append(f"  - {unestimated:,} blocks without an estimate: {unestimated_action}.")
    if not surface_path:
        lines.append("  - No topography was given. The top of the block model is taken as the ground surface.")
    lines += [
        "  - Capital cost is not included in the value.",
        f"  - The drawn walls use benches of one block height ({size[2]:g} m) at {cfg['design']['bench_face_angle_deg']:g} deg. "
        "The overall slope still controls the pit.",
        f"  - Price factors for the shells run from {REVENUE_FACTORS[0]:.2f} to {REVENUE_FACTORS[-1]:.2f}; the final pit has the best "
        "average of best-case and worst-case NPV.",
        "  - GeoSuite confidence classes are geometric screening classes. They are not used as Measured, Indicated or Inferred.",
    ]
    supported = re.search(r"supported=([\d.eE+-]+)\s*Mm3", header.get("quantity totals", ""))
    estimated_m3 = float((raw[column] > UNESTIMATED).sum()) * nominal
    if not has_solid and supported and float(supported.group(1)) * 1e6 < estimated_m3 * 0.99:
        lines.append(f"WARNING: GeoSuite counted {float(supported.group(1)) * 1e6:,.0f} m3 inside the solid, but the estimated blocks hold "
                     f"{estimated_m3:,.0f} m3. The product is overstated. Export the audit format and make the project from it.")
    if not crs:
        lines.append("WARNING: the CSV has no coordinate system. Pit outlines cannot be placed on a map until it is known.")
    return folder / "project.yaml", "\n".join(lines)
