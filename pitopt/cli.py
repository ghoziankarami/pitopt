# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""Command-line entry point: pit optimisation driven by a YAML project file."""
from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path

from .config import ProjectConfig
from .core.economics import product_margin
from .core.precedence import auto_bench_levels, effective_slope
from .io.console import format_report, summarise_pit
from .pipeline import _read_density_column_for_cutoff, cutoff_summary, run
from .ui.staging import discard, promote, staging_dir


def _cmd_run(args: argparse.Namespace) -> int:
    cfg = ProjectConfig.from_yaml(args.config)
    if args.outdir:
        cfg.output.directory = str(Path(args.outdir).resolve())

    final = Path(cfg.output.directory).resolve()
    stage = staging_dir(final, uuid.uuid4().hex[:10])
    directory = str(final)
    try:
        cfg.output.directory = str(stage)
        result = run(cfg, verbose=not args.quiet)
        promote(stage, final, cfg.name, directory)
        result.outputs = {label: str(final / Path(path).name) for label, path in result.outputs.items()}
    finally:
        discard(stage)
        cfg.output.directory = directory

    print()
    print(format_report(result.report, cfg.economics))
    print()
    print(summarise_pit(result.report, result.depth, cfg.economics))
    print()
    print("Outputs:")
    for label, path in result.outputs.items():
        print(f"  {label:<20} {path}")
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    cfg = ProjectConfig.from_yaml(args.config)

    problems = []
    if not Path(cfg.block_model.path).exists():
        problems.append(f"block model not found: {cfg.block_model.path}")
    if cfg.surface.path and not Path(cfg.surface.path).exists():
        problems.append(f"surface not found: {cfg.surface.path}")

    econ = cfg.economics
    print(f"Project        : {cfg.name}")
    print(f"Block model    : {cfg.block_model.path}")
    print(f"Surface        : {cfg.surface.path or '(none — full model treated as rock)'}")
    print(f"Block size     : {cfg.block_model.dx} x {cfg.block_model.dy} x {cfg.block_model.dz}")
    bm = cfg.block_model
    levels = cfg.slope.max_bench_levels or auto_bench_levels(cfg.slope.overall_angle_deg, min(bm.dx, bm.dy), bm.dz)
    achieved = effective_slope(cfg.slope.overall_angle_deg, min(bm.dx, bm.dy), bm.dz, levels)
    print(
        f"Slope          : {cfg.slope.overall_angle_deg} deg design, template {levels} bench levels "
        f"({'auto' if cfg.slope.max_bench_levels is None else 'fixed'})"
    )
    print(f"  achieved     : {achieved['axis_deg']:.1f} deg along grid axes, {achieved['diagonal_deg']:.1f} deg on diagonals")
    if achieved["diagonal_deg"] > cfg.slope.overall_angle_deg + 5:
        problems.append(
            f"diagonal walls reach {achieved['diagonal_deg']:.1f} deg against a {cfg.slope.overall_angle_deg} deg design — "
            "raise slope.max_bench_levels or leave it unset"
        )
    print(f"Revenue factors: {cfg.shells.revenue_factors}")
    print(f"Grade basis    : {econ.grade_basis}")
    print("Products       :")
    density_df = _read_density_column_for_cutoff(cfg)
    info = cutoff_summary(cfg, density_df)
    cutoffs = info["marginal_plant"]
    reasons = info["reasons"]
    rho = info["density"]
    rho_label = f"{rho:g} t/m3 ({info['density_source']})" if rho is not None else f"unavailable ({info['density_source']})"
    print(f"  cutoff basis : density {rho_label}")
    for product in econ.products:
        margin = product_margin(econ, product, 1.0)
        cutoff_val = cutoffs[product.name]
        cutoff_text = (
            f"unavailable ({reasons.get(product.name, info['density_source'])})"
            if cutoff_val is None
            else f"{cutoff_val:.4f}"
        )
        print(
            f"  {product.name:<12} price {product.price:>9,.2f}  recovery {product.plant_recovery:.3f}"
            f"  net margin/t {margin:>9,.2f}  cutoff {cutoff_text}"
        )
    if not econ.domain_processing_cost_per_tonne and (
        (econ.processing_cost_per_volume <= 0 and econ.processing_cost_per_tonne <= 0)
        or (rho is not None and econ.processing_cost_per_volume + rho * econ.processing_cost_per_tonne <= 0)
    ):
        print("  (no ore-level processing cost, so cutoff is zero — the pit limit is set")
        print("   by whether revenue covers mining and rehabilitation, not by grade)")

    if problems:
        print("\nProblems:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("\nConfig OK.")
    return 0


def _cmd_reblock(args: argparse.Namespace) -> int:
    from .core.reblock import ReblockSpec, reblock, write_outputs

    grade_bases: dict[str, str] = {}
    for item in args.grade_basis or []:
        if "=" not in item:
            raise ValueError(f"Invalid --grade-basis {item!r}; expected COL=BASIS")
        col, basis = item.split("=", 1)
        grade_bases[col.strip()] = basis.strip()

    spec = ReblockSpec(
        source=args.source,
        x=args.x, y=args.y, z=args.z,
        size_x=args.size_cols[0] if args.size_cols else None,
        size_y=args.size_cols[1] if args.size_cols else None,
        size_z=args.size_cols[2] if args.size_cols else None,
        parent=tuple(args.parent) if args.parent else None,
        grades=args.grades or [],
        grade_bases=grade_bases,
        categories=args.categories or [],
        density=args.density,
        target=tuple(args.size),
        normalise=dict(args.normalise or []),
        unestimated_action=args.unestimated_action,
    )
    blocks, summary = reblock(spec)
    written = write_outputs(blocks, spec, args.out, args.name, surface=not args.no_topo)

    print(f"Source            : {args.source}")
    print(f"Parent block      : {' x '.join(f'{v:g}' for v in summary['parent_size'].values())} m")
    print("Grid origin       : " + "  ".join(f"{k.upper()} {v:,.3f}" for k, v in summary["origin"].items()))
    print(f"Reblocked to      : {summary['blocks']:,} blocks of {' x '.join(f'{v:g}' for v in spec.target)} m")
    print(f"Volume source     : {summary['source_volume']:,.1f} m3")
    print(f"Volume reblocked  : {summary['output_volume']:,.1f} m3  "
          f"(difference {summary['output_volume'] - summary['source_volume']:+,.3f})")
    print(f"Grades weighted by: {summary['grade_weighting']}")
    if summary.get("grade_weighting_by_column"):
        parts = ", ".join(f"{col}: {w}" for col, w in summary["grade_weighting_by_column"].items())
        print(f"Weighting / column: {parts}")
    table = summary["source_volume_by_category"]
    if table is not None:
        print("\nSource volume by " + " x ".join(spec.categories) + " (reconcile against the published resource):")
        print(table.to_frame("volume_m3").to_string(float_format=lambda v: f"{v:,.1f}"))
    for label, path in written.items():
        print(f"{label:<18}: {path}")

    import json

    record = {
        "source": Path(args.source).name,
        "parent_size": summary["parent_size"],
        "target": list(spec.target),
        "origin": summary["origin"],
        "blocks": summary["blocks"],
        "source_volume": summary["source_volume"],
        "output_volume": summary["output_volume"],
        "grade_weighting": summary["grade_weighting"],
        "grade_weighting_by_column": summary.get("grade_weighting_by_column", {}),
        "grade_bases": summary.get("grade_bases", {}),
        "categories": list(spec.categories),
        "source_volume_by_category": (
            table.reset_index().rename(columns={"volume": "volume_m3"}).to_dict("records") if table is not None else []
        ),
        "partial_fill_below_half": float((blocks["FILL"] < 0.5).mean()),
    }
    reblock_json = Path(args.out) / f"{args.name}_reblock.json"
    reblock_json.write_text(json.dumps(record, indent=2))
    print(f"{'reblock summary':<18}: {reblock_json}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pitopt", description="Open-pit ultimate pit limit optimisation (SciPy Dinic max-flow)")
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run", help="solve the pit and write DXF/CSV outputs")
    run_parser.add_argument("--config", required=True, help="project YAML file")
    run_parser.add_argument("--outdir", help="override the output directory from the config")
    run_parser.add_argument("--quiet", action="store_true", help="suppress progress output")
    run_parser.set_defaults(func=_cmd_run)

    validate_parser = sub.add_parser("validate", help="check the config and report derived parameters")
    validate_parser.add_argument("--config", required=True, help="project YAML file")
    validate_parser.set_defaults(func=_cmd_validate)

    ui_parser = sub.add_parser("ui", help="start the local web UI")
    ui_parser.add_argument("--root", default=".", help="project root containing projects/")
    ui_parser.add_argument("--port", type=int, default=8765)
    ui_parser.add_argument("--no-browser", action="store_true")
    ui_parser.add_argument("--public-host", default=None, help="hostname(s) a reverse proxy forwards as Host, e.g. pitopt.orebit.id")
    ui_parser.add_argument("--demo", action="store_true", help="read-only public showcase: block every mutating request except the bench-design screens")
    ui_parser.set_defaults(func=lambda a: (__import__("pitopt.ui.server", fromlist=["serve"]).serve(a.root, a.port, not a.no_browser, a.public_host, a.demo), 0)[1])

    reblock_parser = sub.add_parser(
        "reblock", help="regularise a sub-celled / finely estimated block model (CSV or .DAT) to mining blocks"
    )
    reblock_parser.add_argument("source", help="block model: CSV, or self-describing fixed-width .DAT")
    reblock_parser.add_argument("--out", required=True, help="output directory")
    reblock_parser.add_argument("--name", default="model", help="output file prefix")
    reblock_parser.add_argument("--size", nargs=3, type=float, required=True, metavar=("DX", "DY", "DZ"), help="target block size")
    reblock_parser.add_argument("--x", default="X")
    reblock_parser.add_argument("--y", default="Y")
    reblock_parser.add_argument("--z", default="Z")
    reblock_parser.add_argument("--size-cols", nargs=3, metavar=("SX", "SY", "SZ"), help="per-block size columns")
    reblock_parser.add_argument("--parent", nargs=3, type=float, metavar=("PX", "PY", "PZ"), help="fixed source block size")
    reblock_parser.add_argument("--grades", nargs="*", help="grade columns to average")
    reblock_parser.add_argument(
        "--grade-basis", action="append", metavar="COL=BASIS",
        help="grade basis per column (repeatable), e.g. --grade-basis Sn=kgm3 --grade-basis Cu=mass_percent",
    )
    reblock_parser.add_argument("--categories", nargs="*", help="categorical columns (domain, class)")
    reblock_parser.add_argument("--density", help="density column; mass-basis grades are then mass-weighted")
    reblock_parser.add_argument(
        "--unestimated-action", choices=["reject", "drop", "zero_waste"], default="reject",
        help="policy for <= -999 unestimated sentinel sub-blocks",
    )
    reblock_parser.add_argument(
        "--normalise", nargs=2, action="append", metavar=("COLUMN", "REGEX"),
        help="strip a pattern from a categorical column first, e.g. --normalise CLASS '\\d+$'",
    )
    reblock_parser.add_argument("--no-topo", action="store_true", help="skip the top-of-model surface DXF")
    reblock_parser.set_defaults(func=_cmd_reblock)

    mcp_parser = sub.add_parser("mcp", help="start the Model Context Protocol (MCP) stdio server")
    mcp_parser.set_defaults(func=lambda _a: __import__("pitopt.mcp_server", fromlist=["main"]).main())

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
