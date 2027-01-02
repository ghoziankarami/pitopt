# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""
Bringing your own data into the UI: inspect an uploaded file, guess the column
mapping, and write a project.yaml the engine can run.

Nothing here invents a value. Column guesses are only suggestions the user
confirms; block size comes from the coordinates or from size columns; every
parameter the user did not touch is recorded in `provenance` as an assumption.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

ALLOWED = {".csv", ".dxf"}

# Column names as the common packages export them (normalised: lower case, punctuation dropped, a leading
# underscore kept). Datamine XC/XINC, Surpac x_centre/dim_x, Vulcan centroid_x, Leapfrog X/size_x, Deswik
# XC/XSIZE, GEMS XCENTER, Micromine EAST/_EAST — where the leading underscore is what marks the block *size*
# field, so it must survive normalisation or "_EAST" would be taken for the easting.
_GUESS = {
    "x": ("x", "east", "easting", "xc", "xcentre", "xcentroid", "centroidx", "xm", "xcenter", "centrex", "centerx", "midx"),
    "y": ("y", "north", "northing", "yc", "ycentre", "ycentroid", "centroidy", "ym", "ycenter", "centrey", "centery", "midy"),
    "z": ("z", "rl", "elev", "elevation", "level", "zc", "zcentre", "zcentroid", "centroidz", "zm", "zcenter", "centrez",
          "centerz", "midz"),
    "dx": ("dx", "xinc", "xsize", "sizex", "sx", "dimx", "xdim", "_east", "_x", "xblocksize", "blocksizex", "xlength"),
    "dy": ("dy", "yinc", "ysize", "sizey", "sy", "dimy", "ydim", "_north", "_y", "yblocksize", "blocksizey", "ylength"),
    "dz": ("dz", "zinc", "zsize", "sizez", "sz", "dimz", "zdim", "_rl", "_z", "zblocksize", "blocksizez", "zlength"),
    "density": ("density", "dens", "sg", "bd", "bulkdensity", "specificgravity", "drydensity", "insitudensity"),
    "domain": ("domain", "zone", "geozone", "lith", "litho", "lithology", "rocktype", "rock", "geology", "geocode", "unit",
               "estdomain", "weathering"),
    "class": ("class", "category", "resclass", "resourceclass", "rescat", "resource", "classification", "jorc", "confidence",
              "rescategory"),
}


def safe_name(name: str) -> str:
    base = re.sub(r"[^0-9A-Za-z._-]+", "_", Path(name).name).strip("._")
    if not base or Path(base).suffix.lower() not in ALLOWED:
        raise ValueError(f"jenis berkas tidak diterima (pakai {', '.join(sorted(ALLOWED))}): {name}")
    return base


def assert_safe_data_path(path: Path, base_dir: Path | None = None) -> Path:
    """Reject symlinks or paths that escape the project/data directory."""
    anchor = (base_dir or path.parent).resolve()
    resolved = path.resolve()
    if path.is_symlink() and not resolved.is_relative_to(anchor):
        raise PermissionError(f"symlink keluar direktori proyek tidak diizinkan: {path.name}")
    if not resolved.is_relative_to(anchor):
        raise PermissionError(f"path di luar direktori yang diizinkan: {path.name}")
    return resolved


def slugify(text: str) -> str:
    slug = re.sub(r"[^0-9A-Za-z_-]+", "_", text.strip()).strip("_").lower()
    if not slug:
        raise ValueError("nama proyek kosong")
    return slug


def _normal(column: str) -> str:
    """Lower case, punctuation dropped — but a leading underscore kept (see _GUESS)."""
    name = column.strip()
    return ("_" if name.startswith("_") else "") + re.sub(r"[^a-z0-9]", "", name.lower())


def _match(columns: list[str], names: tuple) -> str | None:
    """The first column whose normalised name is in `names`, trying the names in order of preference. Only a
    suggestion: the wizard shows it and the user confirms or picks another, so any column name works."""
    norm: dict[str, str] = {}
    for column in columns:
        norm.setdefault(_normal(column), column)           # the first of two columns that normalise alike wins
    for name in names:
        if name in norm:
            return norm[name]
    return None


def _spacing(values: np.ndarray) -> tuple[float | None, bool]:
    """Smallest coordinate step and whether the centres sit on one regular lattice."""
    u = np.unique(np.round(values, 6))
    if len(u) < 2:
        return None, True
    step = float(np.min(np.diff(u)))
    if step <= 0:
        return None, True
    frac = np.abs(((u - u[0]) / step) - np.round((u - u[0]) / step))
    return step, bool((frac < 0.02).mean() > 0.98)


def inspect_csv(path: Path) -> dict:
    from ..io.blockmodel import parse_csv_comment_metadata

    head = pd.read_csv(path, nrows=8, comment="#")
    columns = list(head.columns)
    numeric = [c for c in columns if pd.api.types.is_numeric_dtype(head[c])]
    guess = {k: _match(columns, v) for k, v in _GUESS.items()}
    coords = [guess[k] for k in ("x", "y", "z")]
    def _json_cell(v):
        if v is None:
            return None
        if isinstance(v, (float, np.floating)):
            f = float(v)
            return f if math.isfinite(f) else None
        if isinstance(v, (int, np.integer)):
            return int(v)
        return None if pd.isna(v) else v

    preview = [[_json_cell(v) for v in row] for row in head.head(5).astype(object).values.tolist()]
    info: dict = {"kind": "block_model", "columns": columns, "numeric": numeric, "guess": guess,
                  "preview": preview, "warnings": []}
    info.update(parse_csv_comment_metadata(path))
    if not all(coords):
        info["warnings"].append("Kolom koordinat X/Y/Z tidak terdeteksi otomatis — pilih manual.")
        info["rows"] = int(sum(1 for line in open(path, "rb") if line.strip() and not line.lstrip().startswith(b"#")) - 1)
        return info

    xyz = pd.read_csv(path, usecols=coords, comment="#")
    info["rows"] = int(len(xyz))
    if len(xyz) == 0:
        raise ValueError("CSV contains no data rows.")
    extent = {}
    size, regular = {}, True
    for k, c in zip("xyz", coords):
        vals = pd.to_numeric(xyz[c], errors="coerce").to_numpy(dtype=float)
        if np.isinf(vals).any():
            raise ValueError(f"Coordinate column {c!r} contains non-finite values.")
        finite = vals[np.isfinite(vals)]
        if len(finite):
            extent[k] = [float(finite.min()), float(finite.max())]
            s, ok = _spacing(finite)
            size[k], regular = s, regular and ok
        else:
            raise ValueError(f"Coordinate column {c!r} contains no valid numeric values.")
    info["extent"] = extent
    info["spacing"] = size
    info["regular"] = regular
    if not regular:
        info["warnings"].append("Pusat blok tidak berada pada satu kisi reguler (sub-cell atau ukuran campuran). "
                                "Jalankan reblock lebih dulu supaya precedence lereng benar.")
    size_cols = [guess[k] for k in ("dx", "dy", "dz") if guess[k]]
    if size_cols:
        sizes = pd.read_csv(path, usecols=size_cols, comment="#")
        if any(sizes[c].nunique() > 1 for c in size_cols):
            info["regular"] = False
            info["variable_size"] = True
            info["warnings"].append("Ukuran blok tidak seragam (model sub-cell): jalankan reblock ke satu ukuran penambangan sebelum optimasi.")
    if xyz.duplicated().any():
        info["warnings"].append("Ada koordinat blok ganda.")
    others = [c for c in numeric if c not in coords and c not in [guess[k] for k in ("dx", "dy", "dz")]]
    if others:
        table = pd.read_csv(path, usecols=others, comment="#", low_memory=False)
        stats: dict[str, list[float]] = {}
        sentinel_cols, non_finite_cols, mixed_text_cols = [], [], []
        for c in others:
            raw_col = table[c]
            coerced = pd.to_numeric(raw_col, errors="coerce")
            if (raw_col.notna() & coerced.isna()).any():
                mixed_text_cols.append(c)
            arr = coerced.to_numpy(dtype=float)
            if np.isinf(arr).any():
                non_finite_cols.append(c)
            finite = arr[np.isfinite(arr)]
            if len(finite):
                stats[c] = [float(finite.min()), float(finite.max())]
                if (finite == -999).any():
                    sentinel_cols.append(c)
        info["stats"] = stats
        if sentinel_cols:
            info["warnings"].append(
                f"Terdeteksi nilai sentinel -999 (blok belum terestimasi) pada kolom {', '.join(sentinel_cols)} — "
                "saring baris unestimated atau jalankan reblock sebelum optimasi."
            )
        if non_finite_cols:
            info["warnings"].append(
                f"Terdeteksi nilai tidak berhingga (Inf/-Inf) pada kolom {', '.join(non_finite_cols)} — periksa sebelum optimasi."
            )
        if mixed_text_cols:
            info["warnings"].append(
                f"Terdeteksi nilai teks non-numerik pada kolom {', '.join(mixed_text_cols)} — periksa sebelum memilih kolom ini sebagai kadar/densitas."
            )
    if all(size.get(k) for k in ("x", "y", "z")):
        try:
            info["ram_default"] = estimate_ram(info["rows"], float(size["x"]), float(size["y"]), float(size["z"]), 45.0)
        except ValueError:
            pass
    return info


def estimate_ram(rows: int, dx: float, dy: float, dz: float, slope_angle: float = 45.0) -> dict:
    """Instant pre-run solver RAM estimate from block count, block size, and slope angle."""
    from ..core.limits import SAFETY, available_memory_bytes, estimate_solver_bytes
    from ..core.precedence import auto_bench_levels, cone_offsets
    from ..core.solver import DEFAULT_SOLVER_METHOD

    if rows <= 0:
        raise ValueError("Jumlah blok harus > 0")
    if dx <= 0 or dy <= 0 or dz <= 0:
        raise ValueError("Ukuran blok (dx, dy, dz) harus > 0")
    if not (0.0 < slope_angle < 90.0):
        raise ValueError("Sudut lereng overall harus di antara 0° dan 90°")

    levels = auto_bench_levels(float(slope_angle), min(float(dx), float(dy)), float(dz))
    template_arcs = len(cone_offsets(float(slope_angle), float(dx), float(dy), float(dz), levels))
    arcs_upper_bound = int(rows) * int(template_arcs)
    need_bytes = estimate_solver_bytes(int(rows), arcs_upper_bound, method=DEFAULT_SOLVER_METHOD)
    avail_bytes = available_memory_bytes()
    fits = True if avail_bytes is None else (need_bytes <= SAFETY * avail_bytes)
    ratio = (need_bytes / avail_bytes) if (avail_bytes and avail_bytes > 0) else None
    status = "block" if not fits else ("warn" if (ratio is not None and ratio > 0.6) else "ok")
    return {
        "blocks": int(rows),
        "arcs_upper_bound": arcs_upper_bound,
        "need_gb": round(need_bytes / 1e9, 3),
        "available_gb": round(avail_bytes / 1e9, 2) if avail_bytes is not None else None,
        "fits": fits,
        "status": status,
    }


def inspect_surface(path: Path) -> dict:
    if path.suffix.lower() == ".dxf":
        from ..io.dxf import read_surface_points

        pts = read_surface_points(str(path))
        if not len(pts):
            raise ValueError("DXF tidak berisi 3DFACE/MESH/POLYLINE/POINT dengan koordinat XYZ.")
        warnings = []
        if np.all(pts[:, 2] == 0.0):
            warnings.append("Semua elevasi di DXF bernilai 0 — kontur 2D yang kehilangan elevasinya? Periksa sebelum "
                            "dipakai; permukaan datar di RL 0 akan memotong model di elevasi itu.")
        return {"kind": "surface", "format": "dxf", "points": int(len(pts)), "warnings": warnings,
                "extent": {k: [float(pts[:, i].min()), float(pts[:, i].max())] for i, k in enumerate("xyz")}}
    df = pd.read_csv(path, nrows=5, comment="#")
    cols = list(df.columns)
    guess = {k: _match(cols, _GUESS[k]) for k in "xyz"}
    return {"kind": "surface", "format": "csv", "columns": cols, "guess": guess}


def inspect_file(path: Path) -> dict:
    assert_safe_data_path(path)
    suffix = path.suffix.lower()
    if suffix == ".dxf":
        return inspect_surface(path)
    info = inspect_csv(path)
    # a small three-column CSV is a topography, not a block model
    if len(info["columns"]) <= 4 and info.get("guess", {}).get("x") and info["guess"].get("z") and info["rows"] > 0 and not info["numeric"][3:]:
        return {**info, "kind": "surface_csv"}
    return info


def reblock_file(folder: Path, spec: dict) -> dict:
    """Regularise an uploaded sub-celled / non-uniform CSV onto mining blocks (see core.reblock for the rules).

    Writes `<name>_reblocked_blocks.csv` next to the source and returns the reconciliation the user must
    check (volume in vs out, blocks, weighting) plus the inspection of the new file."""
    from ..core.reblock import ReblockSpec, reblock, write_outputs

    source = folder / safe_name(spec["file"])
    assert_safe_data_path(source, folder)
    if source.suffix.lower() != ".csv":
        raise ValueError("reblock hanya untuk model blok CSV")
    header = list(pd.read_csv(source, nrows=0, comment="#").columns)

    def column(key: str, required: bool = True) -> str | None:
        name = spec.get(key) or None
        if name is None and required:
            raise ValueError(f"kolom {key} wajib dipilih")
        if name is not None and name not in header:
            raise ValueError(f"kolom tidak ada di berkas: {name}")
        return name

    size_cols = [column(k, required=False) for k in ("size_x", "size_y", "size_z")]
    parent = spec.get("parent")
    if not all(size_cols):
        size_cols = [None, None, None]
        if not parent or len(parent) != 3 or not all(float(v) > 0 for v in parent):
            raise ValueError("isi ukuran parent block (dx, dy, dz) atau pilih kolom ukuran blok")
    target = tuple(float(v) for v in spec.get("target") or ())
    if len(target) != 3 or not all(v > 0 for v in target):
        raise ValueError("ukuran blok target (dx, dy, dz) harus > 0")
    grades = [g for g in (spec.get("grades") or []) if g in header]
    raw_bases = spec.get("grade_bases")
    if raw_bases is None:
        raw_bases = {}
    if not isinstance(raw_bases, dict):
        raise ValueError("grade_bases harus berupa objek kolom -> basis kadar")
    grade_bases = {str(k): str(v) for k, v in raw_bases.items() if v}
    categories = [c for c in (spec.get("categories") or []) if c in header]
    density = column("density", required=False)
    x, y, z = column("x"), column("y"), column("z")
    normalise = {c: r"\d+$" for c in categories if c in (spec.get("strip_digits") or [])}
    rspec = ReblockSpec(
        source=str(source), x=x, y=y, z=z,
        size_x=size_cols[0], size_y=size_cols[1], size_z=size_cols[2],
        parent=tuple(float(v) for v in parent) if parent and not all(size_cols) else None,
        grades=grades, grade_bases=grade_bases, categories=categories, density=density, target=target, normalise=normalise,
        unestimated_action=str(spec.get("unestimated_action") or "reject"),
    )
    blocks, summary = reblock(rspec)
    name = f"{source.stem}_reblocked"
    written = write_outputs(blocks, rspec, str(folder), name, surface=False)
    table = summary["source_volume_by_category"]
    result_file = Path(written["blocks"])
    return {
        "file": result_file.name,
        "blocks": int(summary["blocks"]),
        "source_volume": float(summary["source_volume"]),
        "output_volume": float(summary["output_volume"]),
        "volume_difference": float(summary["output_volume"] - summary["source_volume"]),
        "parent_size": summary["parent_size"],
        "origin": summary["origin"],
        "grade_weighting": summary["grade_weighting"],
        "grade_weighting_by_column": summary.get("grade_weighting_by_column", {}),
        "grade_bases": summary.get("grade_bases", {}),
        "partial_fill_below_half": float((blocks["FILL"] < 0.5).mean()),
        "by_category": (table.reset_index().rename(columns={"volume": "volume_m3"}).to_dict("records") if table is not None else []),
        "columns": {"x": x, "y": y, "z": z, "density": density, "grades": grades, "categories": categories, "volume": "volume"},
        "inspect": inspect_file(result_file),
    }


DEFAULT_RFS = [round(0.4 + 0.05 * i, 2) for i in range(17)]          # 0.40 … 1.20


def build_project(spec: dict) -> tuple[str, dict]:
    """Project slug and the YAML dictionary for a wizard spec. Raises ValueError with a readable message."""
    title = (spec.get("title") or "").strip()
    slug = slugify(spec.get("slug") or title)
    bm, eco = spec.get("block_model") or {}, spec.get("economics") or {}
    touched = set(spec.get("touched") or [])
    for key in ("file", "x_col", "y_col", "z_col"):
        if not bm.get(key):
            raise ValueError(f"block_model.{key} wajib diisi")
    products = eco.get("products") or []
    if not products:
        raise ValueError("Minimal satu produk (kolom kadar + harga) wajib diisi")

    block: dict = {"path": f"data/{bm['file']}", "x_col": bm["x_col"], "y_col": bm["y_col"], "z_col": bm["z_col"]}
    for k in ("dx", "dy", "dz"):
        if bm.get(f"{k}_col"):
            block[f"{k}_col"] = bm[f"{k}_col"]
        else:
            if not bm.get(k):
                raise ValueError(f"Ukuran blok {k} wajib diisi (tidak ada kolom {k})")
            block[k] = float(bm[k])
    if bm.get("density_col"):
        block["density_col"] = bm["density_col"]
    else:
        block["density"] = float(bm.get("density") or 0) or _fail("Densitas (t/m³) wajib diisi bila tidak ada kolom densitas")
    for k in ("crs", "vertical_datum"):
        if bm.get(k):
            block[k] = str(bm[k]).strip()
    for k in ("domain_col", "class_col"):
        if bm.get(k):
            block[k] = bm[k]
    if bm.get("volume_col"):
        block["volume_col"] = bm["volume_col"]              # reblocked models carry partly filled edge cells
    for k in ("include_classes", "ore_domains"):
        if bm.get(k):
            block[k] = list(bm[k])
    if bm.get("unestimated_action"):
        block["unestimated_action"] = str(bm["unestimated_action"]).strip()

    prods = []
    for p in products:
        if not p.get("name") or not p.get("grade_col") or not float(p.get("price") or 0) > 0:
            raise ValueError("Tiap produk butuh nama, kolom kadar, dan harga > 0")
        prods.append({"name": str(p["name"]).strip(), "grade_col": p["grade_col"], "price": float(p["price"]),
                      "price_unit": p.get("price_unit", "t"), "plant_recovery": float(p.get("plant_recovery", 1.0)),
                      "processing_cost_per_tonne": float(p.get("processing_cost_per_tonne", 0.0)),
                      "selling_cost_per_tonne": float(p.get("selling_cost_per_tonne", 0.0))})
        if p.get("density"):
            prods[-1]["density"] = float(p["density"])

    economics = {"grade_basis": eco.get("grade_basis", "mass_percent")}
    for k in ("mining_recovery", "dilution", "royalty_rate", "mining_cost_per_tonne", "mining_cost_per_volume",
              "mining_cost_increment_per_m", "reference_elevation_m", "processing_cost_per_tonne",
              "processing_cost_per_volume", "rehabilitation_cost_per_tonne", "rehabilitation_cost_per_volume"):
        if eco.get(k) not in (None, ""):
            economics[k] = float(eco[k])
    economics["products"] = prods

    if not spec.get("capacity") and not spec.get("periods"):
        raise ValueError("Isi kapasitas umpan (t/periode) atau umur tambang (jumlah periode) — salah satu wajib untuk jadwal")
    schedule: dict = {"enabled": True, "discount_rate": float(spec.get("discount_rate", 0.10))}
    if spec.get("capacity"):
        schedule["ore_capacity"] = float(spec["capacity"])
    else:
        schedule["periods"] = int(spec["periods"])
    if spec.get("total_capacity"):
        schedule["total_capacity"] = float(spec["total_capacity"])

    cfg: dict = {
        "project": {"name": slug, "title": title or slug, "scenario": "Dasar", "order": 50},
        "block_model": block,
        "economics": economics,
        "slope": {"overall_angle_deg": float(spec.get("slope_angle", 45))},
        "shells": {"revenue_factors": DEFAULT_RFS},
        "final_pit": {"criterion": "average", "tolerance": 0.01},
        "pushbacks": {"method": spec.get("pushback_method", "shells")},
        "schedule": schedule,
        "sensitivity": {"enabled": True},
        "output": {"directory": f"../../outputs/{slug}"},
    }
    if (spec.get("surface") or {}).get("file"):
        s = spec["surface"]
        cfg["surface"] = {"path": f"data/{s['file']}", "format": s.get("format", "dxf")}
        if s.get("format") == "csv":
            cfg["surface"].update({"x_col": s["x_col"], "y_col": s["y_col"], "z_col": s["z_col"]})
    bench = float(spec.get("bench_height") or (block.get("dz") or 0) or 0)
    if bench > 0:
        cfg["design"] = {"bench_height": bench, "bench_face_angle_deg": float(spec.get("bench_face_angle", 65))}
        if spec.get("ramp_truck_width"):
            cfg["design"]["detail"] = {"ramp": {"truck_width_m": float(spec["ramp_truck_width"])}}

    labels = {"slope_angle": "slope.overall_angle_deg", "capacity": "schedule.ore_capacity", "periods": "schedule.periods", "discount_rate": "schedule.discount_rate",
              "bench_height": "design.bench_height", "bench_face_angle": "design.bench_face_angle_deg",
              "mining_recovery": "economics.mining_recovery", "dilution": "economics.dilution",
              "density": "block_model.density", "mining_cost_per_tonne": "economics.mining_cost_per_tonne",
              "processing_cost_per_tonne": "economics.processing_cost_per_tonne"}
    prov = {}
    for key, path in labels.items():
        if key in touched:
            prov[path] = {"source": "input", "ref": "Wizard proyek baru", "note": "Diisi pengguna saat membuat proyek."}
        elif key == "capacity" and not spec.get("capacity") or key == "periods" and not spec.get("periods"):
            continue
        elif not (key in ("bench_height",) and not bench):
            prov[path] = {"source": "asumsi", "ref": "Wizard proyek baru",
                          "note": "Nilai bawaan wizard, belum dikonfirmasi pengguna. Ganti dengan angka studi."}
    for p in prods:
        base = f"economics.products.{p['name']}"
        prov[f"{base}.price"] = {"source": "input", "ref": "Wizard proyek baru", "note": "Harga diisi pengguna."}
    cfg["provenance"] = prov
    return slug, cfg


def _fail(msg: str):
    raise ValueError(msg)


def write_project(projects_dir: Path, slug: str, cfg: dict) -> Path:
    folder = projects_dir / slug
    (folder / "data").mkdir(parents=True, exist_ok=True)
    target = folder / "project.yaml"
    if target.exists():
        raise ValueError(f"Proyek '{slug}' sudah ada — pakai nama lain.")
    target.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True))
    return target


# ── WP-44 (GS-03): local project profile comparison & allowlisted suggestions ──
_BASIS_TO_UNIT = {
    "mass_percent": "%",
    "volume_percent": "vol%",
    "ppm": "ppm",
    "gpt": "g/t",
    "kgm3": "kg/m3",
    "gm3": "g/m3",
}


def _norm_unit(value: str | None) -> str:
    return str(value or "").replace("³", "3").strip().lower()


def _prov_source(cfg, key: str, fallback: str = "asumsi") -> tuple[str, str]:
    entry = (cfg.provenance or {}).get(key) or {}
    src = str(entry.get("source") or fallback)
    ref = str(entry.get("ref") or "")
    return src, ref


def _profile_compat(cfg, preview: dict) -> dict:
    econ = cfg.economics
    product = econ.products[0] if econ.products else None
    gs_prov = (cfg.provenance or {}).get("geosuite.source") or {}

    old_product = str(product.name).strip() if product else ""
    new_product = str(preview.get("product_name") or "").strip()
    old_basis = (product.grade_basis or econ.grade_basis) if product else econ.grade_basis
    old_unit = _BASIS_TO_UNIT.get(old_basis, old_basis)
    new_unit = str(preview.get("grade_unit") or "").replace("³", "3").strip()

    old_domain = str(gs_prov.get("domain") or "").strip() or None
    new_domain = str(preview.get("domain") or "").strip() or None
    old_crs = str(cfg.block_model.crs or "").strip() or None
    new_crs = str(preview.get("crs") or "").strip() or None
    old_rev = str(gs_prov.get("revision") or "").strip() or None
    new_rev = str(preview.get("revision") or "").strip() or None
    old_src_rev = str(gs_prov.get("source_revision") or "").strip() or None
    new_src_rev = str(preview.get("source_revision") or "").strip() or None
    old_grade_col = str(gs_prov.get("grade_col") or (product.grade_col if product else "")).strip() or None
    new_grade_col = str(preview.get("grade_col") or "").strip() or None
    old_sha = str(gs_prov.get("sha256") or "").strip() or None
    new_sha = str(preview.get("source_sha256") or "").strip() or None

    same_product = bool(old_product and new_product and old_product.lower() == new_product.lower())
    same_unit = bool(old_unit and new_unit and _norm_unit(old_unit) == _norm_unit(new_unit))
    domain_changed = (old_domain or "").lower() != (new_domain or "").lower()
    crs_changed = (old_crs or "").lower() != (new_crs or "").lower()
    new_volumetric = bool(preview.get("volumetric"))
    new_density_known = bool(preview.get("density_known"))
    has_vol_cost = any(
        getattr(econ, f"{k}_cost_per_volume", 0) > 0 for k in ("mining", "processing", "rehabilitation")
    )
    has_ton_cost = any(
        getattr(econ, f"{k}_cost_per_tonne", 0) > 0 for k in ("mining", "processing", "rehabilitation")
    )
    mixed_cost_basis = has_vol_cost and has_ton_cost
    if has_vol_cost and not has_ton_cost:
        old_cost_basis = "m3"
    elif has_ton_cost and not has_vol_cost:
        old_cost_basis = "t"
    else:
        old_cost_basis = "m3" if (not cfg.block_model.density_known or cfg.schedule.basis == "volume") else "t"
    new_unit_known = bool(new_unit)
    new_sched_basis = "volume" if new_volumetric else "tonnes"
    schedule_basis_match = new_unit_known and (cfg.schedule.basis == new_sched_basis)

    return {
        "product": product,
        "multi_product": len(econ.products) > 1,
        "old_product": old_product,
        "new_product": new_product,
        "old_unit": old_unit,
        "new_unit": new_unit,
        "old_domain": old_domain,
        "new_domain": new_domain,
        "old_crs": old_crs,
        "new_crs": new_crs,
        "old_rev": old_rev,
        "new_rev": new_rev,
        "old_src_rev": old_src_rev,
        "new_src_rev": new_src_rev,
        "old_grade_col": old_grade_col,
        "new_grade_col": new_grade_col,
        "old_sha": old_sha,
        "new_sha": new_sha,
        "same_product": same_product,
        "same_unit": same_unit,
        "domain_changed": domain_changed,
        "crs_changed": crs_changed,
        "old_cost_basis": old_cost_basis,
        "mixed_cost_basis": mixed_cost_basis,
        "new_volumetric": new_volumetric,
        "new_density_known": new_density_known,
        "new_unit_known": new_unit_known,
        "schedule_basis_match": schedule_basis_match,
    }


def _build_profile_diff(cfg, preview: dict) -> tuple[dict, dict]:
    econ = cfg.economics
    c = _profile_compat(cfg, preview)
    product = c["product"]
    suggestions: dict[str, dict] = {}
    cleared: dict[str, str] = {}

    def _put(dotted: str, answer_key: str, value, unit: str, prov_key: str | None = None) -> None:
        if value is None or value == "":
            return
        src, ref = _prov_source(cfg, prov_key or dotted)
        suggestions[dotted] = {
            "answer_key": answer_key,
            "value": value,
            "unit": unit,
            "source": src,
            "ref": ref,
            "review": True,
        }

    # Currency and horizon settings are generally reusable across local projects.
    _put("economics.currency", "currency", econ.currency, "", "economics.currency")
    _put("schedule.discount_rate", "discount_rate", cfg.schedule.discount_rate, "0-1", "schedule.discount_rate")
    if cfg.schedule.periods:
        _put("schedule.periods", "periods", int(cfg.schedule.periods), "periode", "schedule.periods")
    if cfg.schedule.ore_capacity:
        if c["schedule_basis_match"]:
            cap_unit = "m3/th" if c["new_volumetric"] else "t/th"
            _put("schedule.ore_capacity", "ore_capacity", cfg.schedule.ore_capacity, cap_unit, "schedule.ore_capacity")
        elif not c["new_unit_known"]:
            cleared["schedule.ore_capacity"] = "satuan kadar belum diketahui"
        else:
            cleared["schedule.ore_capacity"] = "basis jadwal berbeda"

    cost_basis = c["old_cost_basis"]
    cost_suffix = "volume" if cost_basis == "m3" else "tonne"
    curr = econ.currency or ""
    cost_unit = f"{curr}/{cost_basis}".strip("/")

    if c["multi_product"]:
        reason = "produk ganda tidak didukung untuk salinan profil"
        for k in (
            "economics.cost_basis",
            "economics.mining_cost",
            "economics.processing_cost",
            "economics.rehabilitation_cost",
            "economics.selling_cost",
            "economics.royalty_rate",
            "economics.mining_recovery",
            "economics.dilution",
            "economics.price",
            "economics.price_unit",
            "economics.plant_recovery",
            "slope.overall_angle_deg",
        ):
            cleared[k] = reason
        return suggestions, cleared

    if not (c["same_product"] and c["same_unit"]):
        reason = "komoditas atau satuan kadar berbeda"
        for k in (
            "economics.cost_basis",
            "economics.mining_cost",
            "economics.processing_cost",
            "economics.rehabilitation_cost",
            "economics.selling_cost",
            "economics.royalty_rate",
            "economics.mining_recovery",
            "economics.dilution",
            "economics.price",
            "economics.price_unit",
            "economics.plant_recovery",
            "slope.overall_angle_deg",
        ):
            cleared[k] = reason
        return suggestions, cleared

    if c["mixed_cost_basis"]:
        for k in ("economics.cost_basis", "economics.mining_cost", "economics.processing_cost", "economics.rehabilitation_cost"):
            cleared[k] = "basis biaya campuran (m3 dan t)"
    elif c["new_volumetric"] and not c["new_density_known"] and cost_basis == "t":
        for k in ("economics.cost_basis", "economics.mining_cost", "economics.processing_cost", "economics.rehabilitation_cost"):
            cleared[k] = "basis biaya t tidak cocok tanpa densitas"
    else:
        _put("economics.cost_basis", "cost_basis", cost_basis, "", f"economics.mining_cost_per_{cost_suffix}")
        _put("economics.mining_cost", "mining_cost", getattr(econ, f"mining_cost_per_{cost_suffix}"), cost_unit, f"economics.mining_cost_per_{cost_suffix}")
        if c["domain_changed"]:
            cleared["economics.processing_cost"] = "domain berubah"
        else:
            _put("economics.processing_cost", "processing_cost", getattr(econ, f"processing_cost_per_{cost_suffix}"), cost_unit, f"economics.processing_cost_per_{cost_suffix}")
        _put("economics.rehabilitation_cost", "rehabilitation_cost", getattr(econ, f"rehabilitation_cost_per_{cost_suffix}"), cost_unit, f"economics.rehabilitation_cost_per_{cost_suffix}")

    _put("economics.royalty_rate", "royalty_rate", econ.royalty_rate, "0-1", "economics.royalty_rate")
    _put("economics.mining_recovery", "mining_recovery", econ.mining_recovery, "0-1", "economics.mining_recovery")
    _put("economics.dilution", "dilution", econ.dilution, "0-1", "economics.dilution")

    if product is not None:
        pbase = f"economics.products.{product.name}"
        _put("economics.price", "price", product.price, f"{curr}/{product.price_unit}".strip("/"), f"{pbase}.price")
        _put("economics.price_unit", "price_unit", product.price_unit, "", f"{pbase}.price_unit")
        _put("economics.selling_cost", "selling_cost", product.selling_cost_per_tonne, f"{curr}/{product.price_unit}".strip("/"), f"{pbase}.selling_cost_per_tonne")
        if c["domain_changed"]:
            cleared["economics.plant_recovery"] = "domain berubah"
        else:
            _put("economics.plant_recovery", "plant_recovery", product.plant_recovery, "0-1", f"{pbase}.plant_recovery")

    if c["crs_changed"]:
        cleared["slope.overall_angle_deg"] = "CRS berubah"
    elif c["domain_changed"]:
        cleared["slope.overall_angle_deg"] = "domain berubah"
    else:
        _put("slope.overall_angle_deg", "overall_slope_deg", cfg.slope.overall_angle_deg, "°", "slope.overall_angle_deg")

    return suggestions, cleared


def profile_suggestions(cfg, preview: dict) -> dict:
    """Return strictly allowlisted parameter proposals from a chosen local project configuration.

    Never carries identity, secrets, approvals, source data paths, surface paths, results, or density.
    """
    suggestions, _cleared = _build_profile_diff(cfg, preview)
    return suggestions


def compare_project_profile(
    cfg,
    preview: dict,
    *,
    project_id: str,
    scenario_id: str,
    scenario_label: str = "",
    project_title: str = "",
) -> dict:
    """Compare a local scenario against a previewed GeoSuite audit CSV without modifying any project."""
    c = _profile_compat(cfg, preview)
    suggestions, cleared = _build_profile_diff(cfg, preview)

    changes: list[dict] = []
    for field, old, new in (
        ("revision", c["old_rev"], c["new_rev"]),
        ("source_revision", c["old_src_rev"], c["new_src_rev"]),
        ("domain", c["old_domain"], c["new_domain"]),
        ("crs", c["old_crs"], c["new_crs"]),
        ("grade_col", c["old_grade_col"], c["new_grade_col"]),
        ("grade_unit", c["old_unit"], c["new_unit"]),
        ("product_name", c["old_product"], c["new_product"]),
        ("sha256", c["old_sha"][:12] if c["old_sha"] else None, c["new_sha"][:12] if c["new_sha"] else None),
    ):
        if old != new:
            changes.append({"field": field, "old": old, "new": new})

    old_unest = cfg.block_model.unestimated_action
    new_unest = preview.get("unestimated_action")
    unest_ok = (int(preview.get("unestimated_blocks") or 0) == 0 and new_unest is None) or (
        new_unest is not None and old_unest == new_unest
    )
    if not unest_ok and new_unest is not None:
        changes.append({"field": "unestimated_action", "old": old_unest, "new": new_unest})
    same_project = bool(
        c["old_sha"]
        and c["new_sha"]
        and c["old_sha"] == c["new_sha"]
        and c["old_grade_col"]
        and c["new_grade_col"]
        and c["old_grade_col"] == c["new_grade_col"]
        and c["same_product"]
        and c["same_unit"]
        and unest_ok
    )
    title = str(project_title or getattr(cfg, "name", "") or project_id).strip()
    if c["new_rev"] and c["new_rev"] != c["old_rev"]:
        suggested_name = f"{title} r{c['new_rev']}"
    else:
        suggested_name = f"{title} (revisi)"
    return {
        "project": project_id,
        "scenario": scenario_id,
        "label": scenario_label or scenario_id,
        "title": title,
        "same_project": same_project,
        "mode": "open_existing" if same_project else "new_revision",
        "suggested_name": suggested_name,
        "changes": changes,
        "suggestions": suggestions,
        "cleared": cleared,
    }


# ── WP-45 (GS-04): Desktop Protocol v1 local handoff (~/PitOpt/.handoff/v1/) ──
HANDOFF_VERSION = 1
HANDOFF_TTL_SECONDS = 1800
HANDOFF_DIR_REL = Path(".handoff") / "v1"


def handoff_dir(root: Path) -> Path:
    """Return private user handoff directory, rejecting symlinks."""
    import os

    handoff_parent = root / ".handoff"
    target = root / HANDOFF_DIR_REL
    if handoff_parent.is_symlink() or target.is_symlink():
        raise PermissionError("folder handoff tidak boleh berupa symlink")
    handoff_parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    target.mkdir(mode=0o700, parents=False, exist_ok=True)
    if os.name == "posix":
        for d in (handoff_parent, target):
            try:
                os.chmod(d, 0o700)
            except OSError:
                pass
    return target


def write_handoff_capability(root: Path, version: str) -> Path:
    """Atomically write capability marker advertising desktop handoff protocol v1."""
    import json
    import os
    import secrets
    import time

    hdir = handoff_dir(root)
    target = hdir / "capability.json"
    tmp = hdir / f".capability.{secrets.token_hex(6)}.tmp"
    payload = {"protocol": HANDOFF_VERSION, "version": str(version), "pid": os.getpid(), "updated_at": time.time()}
    try:
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return target


def purge_expired_handoffs(root: Path, *, now: float | None = None, ttl_s: float = HANDOFF_TTL_SECONDS) -> list[str]:
    """Remove expired managed handoff metadata, orphaned transfer CSVs, and stale .claiming markers."""
    import json
    import time

    hdir = handoff_dir(root)
    ts = time.time() if now is None else float(now)
    removed: list[str] = []
    live_csvs: set[str] = set()
    for meta_path in sorted(hdir.glob("*.json")):
        if meta_path.name == "capability.json" or meta_path.is_symlink():
            continue
        tok = meta_path.stem
        if not re.fullmatch(r"[0-9a-f]{32}", tok):
            continue
        expired = False
        csv_name = f"{tok}.csv"
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
            created = float(data.get("created_at", 0.0))
            if not math.isfinite(created) or (ts - created) > ttl_s:
                expired = True
            cand = data.get("file")
            if isinstance(cand, str) and re.fullmatch(r"[0-9a-f]{32}\.csv", cand):
                csv_name = cand
        except Exception:
            try:
                expired = (ts - meta_path.stat().st_mtime) > ttl_s
            except OSError:
                expired = True
        if expired:
            meta_path.unlink(missing_ok=True)
            csv_path = hdir / csv_name
            if not csv_path.is_symlink():
                csv_path.unlink(missing_ok=True)
            removed.append(tok)
        else:
            live_csvs.add(csv_name)

    # Also clean up expired orphaned managed CSVs and stale .claiming files.
    for p in sorted(hdir.iterdir()):
        if p.is_symlink() or p.name == "capability.json":
            continue
        if p.suffix == ".csv" and re.fullmatch(r"[0-9a-f]{32}", p.stem):
            if p.name in live_csvs:
                continue
        elif p.suffix == ".claiming" and re.fullmatch(r"[0-9a-f]{32}", p.stem):
            pass
        else:
            continue
        try:
            if (ts - p.stat().st_mtime) > ttl_s:
                p.unlink(missing_ok=True)
                removed.append(p.name)
        except OSError:
            pass
    return removed


def stage_geosuite_handoff(
    root: Path,
    source_path: Path,
    *,
    max_bytes: int,
    now: float | None = None,
) -> dict:
    """Validate and stage one GeoSuite audit CSV into ~/PitOpt/.handoff/v1/ without altering external files."""
    import json
    import os
    import secrets
    import stat
    import time

    ts = time.time() if now is None else float(now)
    hdir = handoff_dir(root)
    purge_expired_handoffs(root, now=ts)

    if source_path.is_symlink():
        raise ValueError("berkas handoff tidak boleh berupa symlink")
    handoff_parent = root / ".handoff"
    # Reject symlinks strictly along components inside .handoff (never walk OS roots like macOS /var or /tmp).
    abs_src = source_path.absolute()
    for base in (handoff_parent.absolute(), handoff_parent.resolve()):
        try:
            rel_inside = abs_src.relative_to(base)
        except ValueError:
            continue
        cur = handoff_parent
        for part in rel_inside.parts:
            cur = cur / part
            if cur.is_symlink():
                raise ValueError("berkas handoff di folder transfer tidak boleh berupa symlink")

    try:
        st = os.lstat(source_path)
    except OSError as exc:
        raise FileNotFoundError(f"berkas handoff tidak ditemukan: {source_path}") from exc
    if not stat.S_ISREG(st.st_mode):
        raise ValueError("berkas handoff harus berupa file biasa")
    if source_path.suffix.lower() != ".csv":
        raise ValueError("berkas handoff harus berformat .csv")
    if st.st_size <= 0 or st.st_size > max_bytes:
        raise ValueError(f"ukuran berkas handoff harus 1 B – {max_bytes} B")
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        raise PermissionError("berkas handoff bukan milik pengguna ini")

    token = secrets.token_hex(16)
    dest_csv = hdir / f"{token}.csv"
    dest_meta = hdir / f"{token}.json"
    original_name = safe_name(source_path.name)

    resolved_hdir = hdir.resolve()
    resolved_src = source_path.resolve()
    inside_handoff = resolved_src.parent == resolved_hdir
    if inside_handoff:
        if source_path.parent.is_symlink() or abs_src.parent.resolve() != resolved_hdir:
            raise ValueError("berkas handoff di folder transfer tidak boleh melalui symlink")
        if re.fullmatch(r"[0-9a-f]{32}", source_path.stem) and (
            (hdir / f"{source_path.stem}.json").exists() or (hdir / f"{source_path.stem}.claiming").exists()
        ):
            raise ValueError("berkas handoff sudah terdaftar dalam antrean")
        if (ts - st.st_mtime) > HANDOFF_TTL_SECONDS:
            raise ValueError("berkas handoff sudah kedaluwarsa (> 30 menit)")
        os.replace(source_path, dest_csv)
    else:
        tmp_csv = hdir / f".{token}.csv.tmp"
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = -1
        try:
            fd = os.open(source_path, flags)
            fst = os.fstat(fd)
            if not stat.S_ISREG(fst.st_mode):
                raise ValueError("berkas handoff harus berupa file biasa")
            if hasattr(os, "getuid") and fst.st_uid != os.getuid():
                raise PermissionError("berkas handoff bukan milik pengguna ini")
            if fst.st_size <= 0 or fst.st_size > max_bytes:
                raise ValueError(f"ukuran berkas handoff harus 1 B – {max_bytes} B")
            total = 0
            with os.fdopen(fd, "rb") as src, open(tmp_csv, "wb") as dst:
                fd = -1
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError(f"ukuran berkas handoff melebihi batas {max_bytes} B")
                    dst.write(chunk)
                if total <= 0:
                    raise ValueError(f"ukuran berkas handoff harus 1 B – {max_bytes} B")
                dst.flush()
                os.fsync(dst.fileno())
            os.replace(tmp_csv, dest_csv)
        finally:
            if fd >= 0:
                os.close(fd)
            tmp_csv.unlink(missing_ok=True)

    meta = {
        "protocol": HANDOFF_VERSION,
        "token": token,
        "file": dest_csv.name,
        "original_name": original_name,
        "created_at": ts,
    }
    tmp_meta = hdir / f".{token}.json.tmp"
    try:
        tmp_meta.write_text(json.dumps(meta), encoding="utf-8")
        os.replace(tmp_meta, dest_meta)
    except Exception:
        dest_csv.unlink(missing_ok=True)
        raise
    finally:
        tmp_meta.unlink(missing_ok=True)
    return meta
