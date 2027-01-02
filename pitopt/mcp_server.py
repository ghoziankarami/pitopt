# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""
MCP server wrapping pitopt, so a pit run can be driven from an MCP client
(Claude Desktop, Claude Code, anything else that speaks MCP).

It is a thin layer over the same pipeline the CLI uses — a project YAML
in, DXF/CSV out — with the run result kept in memory so the report can be
queried afterwards without re-solving.

Setup:
    pip install -e ".[mcp]"
    pitopt run --config projects/example_tin/project.yaml   # confirm it works first
    python -m pitopt.mcp_server                             # stdio transport

Claude Desktop config (claude_desktop_config.json):
    "mcpServers": {
      "pit-optimizer": {
        "command": "/absolute/path/to/pit-optimization-mcp/.venv/bin/python",
        "args": ["-m", "pitopt.mcp_server"]
      }
    }

Written against `mcp` v2.x (MCPServer). On `mcp<2` the same class is
FastMCP at mcp.server.fastmcp.FastMCP — swap the import, nothing else
changes. When the optional `mcp` extra is not installed, importing this
module still succeeds so `PitOptCommands` and the tool functions can be
used and tested directly in Python.

Single-user by design: state lives in one module-level object, which is
fine for one client talking to one server process and not intended for
concurrent use.
"""
from __future__ import annotations

import copy
import functools
import math
import uuid
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    try:
        from mcp.server.fastmcp import FastMCP as MCPServer
    except ImportError:
        class MCPServer:  # pragma: no cover - fallback when optional [mcp] extra is absent
            def __init__(self, name: str, version: str = "") -> None:
                self.name = name
                self.version = version

            def tool(self):
                def decorator(fn):
                    return fn

                return decorator

            def run(self) -> None:
                raise ImportError(
                    "The 'mcp' package is required to run the MCP server. "
                    "Install with: pip install -e '.[mcp]'"
                )

try:
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:
    try:
        from mcp.server.fastmcp.exceptions import ToolError
    except ImportError:
        class ToolError(RuntimeError):  # pragma: no cover - fallback when optional [mcp] extra is absent
            """Fallback ToolError when optional [mcp] extra is absent."""

from . import __version__
from .config import ProjectConfig, material_basis
from .core.limits import check_solver_memory
from .core.precedence import auto_bench_levels, cone_offsets
from .core.reblock import ReblockSpec, reblock, write_outputs
from .core.reserves import reconciliation_frame, reserve_statement_frame
from .geosuite_handoff import create_project, is_geosuite_audit_csv, preview_geosuite
from .io.blockmodel import load_block_model, parse_csv_comment_metadata
from .io.console import format_report, summarise_pit
from .pipeline import (
    PitResult,
    _read_density_column_for_cutoff,
    clip_to_surface,
    collect_warnings,
    cutoff_summary,
    load_elevation,
    run,
)
from .provenance import fingerprint
from .ui.design_service import build_design
from .ui.staging import discard, promote, staging_dir


def _build_mcp_server() -> MCPServer:
    try:
        return MCPServer("pit-optimizer", version=__version__)
    except TypeError:
        return MCPServer("pit-optimizer")


mcp = _build_mcp_server()


def _mcp_tool(fn):
    """Register an MCP tool and surface input/IO failures as ToolError (never opaque SDK errors)."""
    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ToolError:
            raise
        except (ValueError, KeyError, OSError, pd.errors.EmptyDataError) as exc:
            raise ToolError(str(exc)) from exc

    return mcp.tool()(wrapped)


@dataclass
class Session:
    config: ProjectConfig | None = None
    result: PitResult | None = None


class PitOptCommands:
    """Stateful command handler backing the PitOpt MCP tools."""

    def __init__(self, session: Session | None = None) -> None:
        self.session = session if session is not None else Session()

    def load_project(self, config_path: str) -> str:
        """Load a pitopt project YAML and report resolved parameters."""
        cfg = ProjectConfig.from_yaml(config_path)
        bm_path = Path(cfg.block_model.path)
        if bm_path.is_file():
            try:
                header = pd.read_csv(bm_path, nrows=0, comment="#")
            except pd.errors.EmptyDataError as exc:
                raise ValueError(
                    f"Block model CSV '{bm_path.name}' is empty. "
                    "Provide a CSV with header and block rows."
                ) from exc
            columns = list(header.columns)
            required_grade_cols: list[str] = []
            if cfg.block_model.grade_col:
                required_grade_cols.append(cfg.block_model.grade_col)
            for p in cfg.economics.products:
                if p.grade_col and p.grade_col not in required_grade_cols:
                    required_grade_cols.append(p.grade_col)
            missing_grade_cols = [c for c in required_grade_cols if c not in columns]
            if missing_grade_cols:
                raise ValueError(
                    f"Grade column(s) {missing_grade_cols!r} not found in block model '{bm_path.name}'. "
                    f"Available columns: {', '.join(columns)}. "
                    "Update block_model.grade_col / economics.products[].grade_col in project.yaml."
                )
        self.session.config = cfg
        self.session.result = None
        econ = cfg.economics
        density_df = _read_density_column_for_cutoff(cfg)
        info = cutoff_summary(cfg, density_df)
        reasons = info["reasons"]

        def _fmt_cutoffs(values: dict) -> dict:
            return {
                name: (f"unavailable ({reasons.get(name, 'density unavailable')})" if val is None else val)
                for name, val in values.items()
            }

        rho_label = f"{info['density']} ({info['density_source']})" if info["density"] is not None else f"unavailable ({info['density_source']})"
        return (
            f"Project '{cfg.name}' loaded.\n"
            f"Block model: {cfg.block_model.path}\n"
            f"Surface: {cfg.surface.path or '(none)'}\n"
            f"Slope: {cfg.slope.overall_angle_deg} deg, template levels {cfg.slope.max_bench_levels or 'auto'}\n"
            f"Revenue factors: {cfg.shells.revenue_factors}\n"
            f"Products: {', '.join(p.name for p in econ.products)}\n"
            f"Cutoff density basis: {rho_label}\n"
            f"Single-product cutoffs at RF 1.0: {_fmt_cutoffs(info['marginal_plant'])}\n"
            f"Full break-even cutoffs at RF 1.0: {_fmt_cutoffs(info['breakeven_with_rehab'])}"
        )

    def set_product_price(self, product_name: str, price: float) -> str:
        """Override one product's price with atomic staging validation."""
        if self.session.config is None:
            return "No project loaded — call load_project first."
        if not isinstance(price, (int, float)) or isinstance(price, bool) or not math.isfinite(price) or price <= 0:
            raise ValueError(
                f"Invalid price={price!r} for product {product_name!r}: "
                "price must be a finite number strictly greater than 0."
            )
        staged = copy.deepcopy(self.session.config)
        for product in staged.economics.products:
            if product.name.upper() == product_name.upper():
                previous = product.price
                product.price = price
                staged.validate()
                self.session.config = staged
                self.session.result = None
                return f"{product.name} price {previous:,.2f} -> {price:,.2f}."
        available = ", ".join(p.name for p in self.session.config.economics.products)
        return f"No product named {product_name!r}. Available: {available}"

    def set_costs(
        self,
        mining_cost_per_volume: float | None = None,
        mining_cost_per_tonne: float | None = None,
        rehabilitation_cost_per_volume: float | None = None,
        processing_cost_per_tonne: float | None = None,
    ) -> str:
        """Override block-level costs with atomic staging validation."""
        if self.session.config is None:
            return "No project loaded — call load_project first."
        staged = copy.deepcopy(self.session.config)
        econ = staged.economics
        for name, value in (
            ("mining_cost_per_volume", mining_cost_per_volume),
            ("mining_cost_per_tonne", mining_cost_per_tonne),
            ("rehabilitation_cost_per_volume", rehabilitation_cost_per_volume),
            ("processing_cost_per_tonne", processing_cost_per_tonne),
        ):
            if value is not None:
                setattr(econ, name, value)
        staged.validate()
        self.session.config = staged
        self.session.result = None
        return "Costs updated."

    def set_slope(self, overall_angle_deg: float, max_bench_levels: int | None = None) -> str:
        """Override the overall slope angle with atomic staging validation."""
        if self.session.config is None:
            return "No project loaded — call load_project first."
        if (
            not isinstance(overall_angle_deg, (int, float))
            or isinstance(overall_angle_deg, bool)
            or not math.isfinite(overall_angle_deg)
            or not (0 < overall_angle_deg < 90)
        ):
            raise ValueError(
                f"Invalid overall_angle_deg={overall_angle_deg!r}: "
                "slope.overall_angle_deg must be strictly in (0, 90) degrees (e.g. 45.0)."
            )
        staged = copy.deepcopy(self.session.config)
        staged.slope.overall_angle_deg = overall_angle_deg
        staged.slope.max_bench_levels = max_bench_levels
        staged.validate()
        self.session.config = staged
        self.session.result = None
        return f"Slope set to {overall_angle_deg} deg, template levels {max_bench_levels or 'auto'}."

    def set_revenue_factors(self, revenue_factors: list[float]) -> str:
        """Set the revenue factors for nested shells with atomic staging validation."""
        if self.session.config is None:
            return "No project loaded — call load_project first."
        if (
            not revenue_factors
            or any(
                not isinstance(rf, (int, float)) or isinstance(rf, bool) or not math.isfinite(rf) or rf <= 0
                for rf in revenue_factors
            )
        ):
            raise ValueError(
                f"Invalid revenue_factors={revenue_factors!r}: "
                "shells.revenue_factors must be a non-empty list of finite numbers > 0 (e.g. [0.8, 1.0])."
            )
        staged = copy.deepcopy(self.session.config)
        staged.shells.revenue_factors = revenue_factors
        staged.validate()
        self.session.config = staged
        self.session.result = None
        return f"Revenue factors set to {revenue_factors}."

    def _missing_input_message(self, cfg) -> str | None:
        from pathlib import Path

        bm_path = Path(cfg.block_model.path)
        if not bm_path.exists():
            return (
                f"Block model file not found: {bm_path}. "
                "Update block_model.path in project.yaml or load a project with an existing CSV."
            )
        surf_path = getattr(cfg.surface, "path", None) if cfg.surface is not None else None
        if surf_path is not None and not Path(surf_path).exists():
            return (
                f"Surface topography file not found: {surf_path}. "
                "Update surface.path in project.yaml or use a flat elevation."
            )
        return None

    def validate_loaded_project(self) -> str:
        """Run pre-flight validation on the currently loaded project."""
        if self.session.config is None:
            return "No project loaded — call load_project first."
        cfg = self.session.config
        cfg.validate()
        missing = self._missing_input_message(cfg)
        if missing is not None:
            return missing
        blocks = clip_to_surface(load_block_model(cfg.block_model, cfg.economics), load_elevation(cfg))
        bm = cfg.block_model
        levels = cfg.slope.max_bench_levels or auto_bench_levels(
            cfg.slope.overall_angle_deg, min(bm.dx, bm.dy), bm.dz
        )
        offsets = cone_offsets(cfg.slope.overall_angle_deg, bm.dx, bm.dy, bm.dz, levels)
        from .core.solver import DEFAULT_SOLVER_METHOD

        mem = check_solver_memory(len(blocks), len(blocks) * len(offsets), method=DEFAULT_SOLVER_METHOD)
        return (
            f"Validated '{cfg.name}': "
            f"{mem['blocks']} blocks, memory estimate {mem['need_gb']:.2f} GB."
        )

    def _format_pit_header(self, cfg: ProjectConfig, result: PitResult) -> list[str]:
        """Lead pit outputs with warnings (incl. Inferred feed), selected shell, and NPV."""
        lines: list[str] = []
        warnings = collect_warnings(cfg, result)
        if warnings:
            lines.append("WARNINGS:")
            for w in warnings:
                lines.append(f"  - WARNING: {w}")
            if result.reserve_statement:
                non_res = result.reserve_statement.get("shell", {}).get("non_reserve_inferred_feed", {})
                if non_res.get("blocks", 0) > 0:
                    mb = material_basis(cfg)
                    tot_row = (
                        result.report[result.report["final_pit"]].iloc[0]
                        if "final_pit" in result.report and result.report["final_pit"].any()
                        else result.report.iloc[-1]
                    )
                    if mb["in_volume"]:
                        inf_v = float(non_res.get("volume_m3") or 0.0) * cfg.economics.mining_recovery * (1.0 + cfg.economics.dilution)
                        tot_feed = float(getattr(tot_row, "feed_volume", None) or getattr(tot_row, "ore_volume", 0.0) or 0.0)
                        if inf_v > 0 and tot_feed > 0:
                            pct = 100.0 * inf_v / tot_feed
                            lines.append(
                                f"  - Inferred plant feed share: {inf_v / 1e6:.2f} Mm3 of {tot_feed / 1e6:.2f} Mm3 ({pct:.1f}%)."
                            )
                    else:
                        inf_t = float(non_res.get("rom_tonnes") or non_res.get("insitu_tonnes") or 0.0)
                        tot_feed = float(getattr(tot_row, "ore_tonnes", 0.0) or 0.0)
                        if inf_t > 0 and tot_feed > 0:
                            pct = 100.0 * inf_t / tot_feed
                            lines.append(
                                f"  - Inferred plant feed share: {inf_t / 1e6:.2f} Mt of {tot_feed / 1e6:.2f} Mt ({pct:.1f}%)."
                            )
            lines.append("")

        reason = f" — {result.final_reason}" if result.final_reason else ""
        lines.append(f"Selected shell: #{result.final_shell} (RF {result.final_rf:.2f}){reason}")

        currency = cfg.economics.currency
        npv_parts: list[str] = []
        rep = result.report
        if "final_pit" in rep and rep["final_pit"].any():
            sel = rep[rep["final_pit"]].iloc[0]
            if "npv_best" in rep and pd.notna(sel.get("npv_best")):
                npv_parts.append(f"best {currency} {float(sel['npv_best']):,.0f}")
            if "npv_worst" in rep and pd.notna(sel.get("npv_worst")):
                npv_parts.append(f"worst {currency} {float(sel['npv_worst']):,.0f}")
            avg_val = sel.get("npv_average")
            if pd.isna(avg_val):
                avg_val = sel.get("npv_avg")
            if avg_val is not None and pd.notna(avg_val):
                npv_parts.append(f"avg {currency} {float(avg_val):,.0f}")
        fin = (result.reserve_statement or {}).get("financial_metrics") or {}
        if not npv_parts and "npv" in fin and fin["npv"] is not None:
            npv_parts.append(f"{currency} {float(fin['npv']):,.0f}")
        if npv_parts:
            lines.append(f"NPV (selected shell): {', '.join(npv_parts)}")
        else:
            undisc = (
                float(rep[rep["final_pit"]].iloc[0].value)
                if "final_pit" in rep and rep["final_pit"].any()
                else float(rep["value"].max()) if len(rep) else 0.0
            )
            lines.append(f"NPV: not scheduled (undiscounted shell value {currency} {undisc:,.0f})")
        if result.schedule is not None and len(result.schedule):
            sched_npv = float(result.schedule["discounted_cash_flow"].sum())
            actual_p = int(len(result.schedule))
            p_detail = f"{actual_p} period(s)"
            if cfg.schedule.periods is not None and int(cfg.schedule.periods) != actual_p:
                p_detail += f" (target {int(cfg.schedule.periods)}; whole-block scheduling)"
            eff_cap = getattr(result, "effective_capacity", None)
            if eff_cap is not None and eff_cap > 0:
                unit = "m3" if cfg.schedule.basis == "volume" else "t"
                p_detail += f", capacity {eff_cap:,.0f} {unit}/period"
            lines.append(f"NPV (plan schedule): {currency} {sched_npv:,.0f} over {p_detail}")
        sr = (result.design or {}).get("schedule_reconciliation") if isinstance(result.design, dict) else None
        if isinstance(sr, dict) and sr.get("npv") is not None:
            lines.append(
                f"Raster design schedule (in_design >= 0.5): NPV {currency} {float(sr['npv']):,.0f} "
                f"(diff {float(sr['npv_diff']):+,.0f} vs shell NPV)"
            )
        if not cfg.block_model.density_known:
            lines.append("Material unit: m3 (rock density unknown; internal 1.0 is not a measurement; products in t)")
        lines.append("")
        return lines

    def run_pit_optimization(self) -> str:
        """Solve every revenue-factor shell for the loaded project and write outputs."""
        if self.session.config is None:
            return "No project loaded — call load_project first."
        missing = self._missing_input_message(self.session.config)
        if missing is not None:
            return missing

        cfg = self.session.config
        final = Path(cfg.output.directory).resolve()
        stage = staging_dir(final, uuid.uuid4().hex[:10])
        original_directory = cfg.output.directory
        try:
            cfg.output.directory = str(stage)
            result = run(cfg, verbose=False)
            promote(stage, final, cfg.name, original_directory)
            result.outputs = {label: str(final / Path(path).name) for label, path in result.outputs.items()}
            self.session.result = result
        finally:
            discard(stage)
            cfg.output.directory = original_directory

        econ = self.session.config.economics
        lines = self._format_pit_header(self.session.config, result)
        lines += [
            format_report(result.report, econ),
            "",
            summarise_pit(result.report, result.depth, econ),
            "",
            "Outputs:",
        ]
        lines += [f"  {label}: {path}" for label, path in result.outputs.items()]
        return "\n".join(lines)

    def get_pit_images(self) -> list:
        """Section and plan of the solved pit: PNG paths, or one sentence that says why there are none."""
        if self.session.result is None:
            return ["No pit solved yet — call run_pit_optimization first."]
        figures = {label: path for label, path in self.session.result.outputs.items() if label.startswith("figure:")}
        images = [Path(path) for kind in ("_pushback_section", "_pushback_plan")
                  for label, path in figures.items() if label.endswith(kind)]
        return images or ["This run wrote no section or plan. The pit may be empty, or figure output is off in the project."]

    def get_pit_report(self) -> str:
        """Return the pit-by-pit table from the most recent run."""
        if self.session.result is None or self.session.config is None:
            return "No pit solved yet — call run_pit_optimization first."
        header = self._format_pit_header(self.session.config, self.session.result)
        return "\n".join(header + [format_report(self.session.result.report, self.session.config.economics)])

    def get_bench_summary(self) -> str:
        """Per-bench breakdown of the ultimate pit."""
        if self.session.result is None:
            return "No pit solved yet — call run_pit_optimization first."

        blocks = self.session.result.blocks
        pit = blocks[blocks["in_pit"]]
        is_ore = pit["destination"] == 1
        in_volume = self.session.config is not None and material_basis(self.session.config)["in_volume"]
        ore, waste, unit = ("volume", "volume", "m3") if in_volume else ("ore_tonnes", "rock_tonnes", "tonnes")
        summary = (
            pit.assign(ore=pit[ore].where(is_ore, 0.0), waste=pit[waste].where(~is_ore, 0.0))
            .groupby("bench")
            .agg(**{
                "blocks": ("value", "size"),
                f"ore_{unit}": ("ore", "sum"),
                f"waste_{unit}": ("waste", "sum"),
                "value": ("value", "sum"),
            })
            .sort_index(ascending=False)
        )
        return summary.to_string()

    def build_detail_design(
        self,
        bench_height: float | None = None,
        berm_width_m: float | None = None,
        bench_face_angle_deg: float | None = None,
        ramp_width_m: float | None = None,
        ramp_grade_pct: float | None = None,
    ) -> str:
        """Build a detailed bench-and-ramp design from the solved pit shell."""
        if self.session.config is None:
            return "No project loaded — call load_project first."
        if self.session.result is None:
            return "No pit solved yet — call run_pit_optimization first."

        staged = copy.deepcopy(self.session.config)
        staged.design.detail.enabled = True
        if bench_height is not None:
            staged.design.bench_height = bench_height
        if bench_face_angle_deg is not None:
            staged.design.bench_face_angle_deg = bench_face_angle_deg
        if berm_width_m is not None:
            staged.design.detail.berm.method = "manual"
            staged.design.detail.berm.width = berm_width_m
        if ramp_width_m is not None:
            staged.design.detail.ramp.enabled = True
            staged.design.detail.ramp.width_m = ramp_width_m
        if ramp_grade_pct is not None:
            staged.design.detail.ramp.grade_pct = ramp_grade_pct
        staged.validate()

        in_pit = self.session.result.blocks["in_pit"].to_numpy()
        detail = build_design(self.session.result.blocks, in_pit, staged)
        self.session.config = staged
        self.session.result.design_detail = detail

        lines = [
            f"Detailed design built for '{staged.name}':",
            f"  Benches: {len(detail.stack.benches)} ({detail.floor_rl:.1f} to {detail.crest_rl:.1f} mRL)",
            f"  Floor width: {detail.floor_width_m:.1f} m" + (" (widened)" if detail.floor_widened else ""),
            f"  Ramp: {'enabled' if detail.ramp is not None else 'disabled'}",
        ]
        if detail.validation is not None:
            lines.append(f"  Validation: {detail.validation.status}")
        if detail.reconciliation is not None:
            lines.append(
                f"  Reconciliation: rock {detail.reconciliation.change_pct('rock_tonnes'):+.2f}%, "
                f"ore {detail.reconciliation.change_pct('ore_tonnes'):+.2f}%"
            )
        if detail.warnings:
            lines.append("  Warnings: " + "; ".join(detail.warnings))
        return "\n".join(lines)

    def reblock_model(
        self,
        source: str,
        target_dx: float,
        target_dy: float,
        target_dz: float,
        x: str = "X",
        y: str = "Y",
        z: str = "Z",
        size_cols: list[str] | None = None,
        parent: list[float] | None = None,
        grades: list[str] | None = None,
        grade_bases: dict[str, str] | None = None,
        categories: list[str] | None = None,
        density: str | None = None,
        unestimated_action: str = "reject",
        out_dir: str | None = None,
        name: str = "model",
        write_surface: bool = False,
    ) -> str:
        """Regularise a sub-celled or finely estimated block model into mining blocks."""
        spec = ReblockSpec(
            source=source,
            x=x,
            y=y,
            z=z,
            size_x=size_cols[0] if size_cols and len(size_cols) == 3 else None,
            size_y=size_cols[1] if size_cols and len(size_cols) == 3 else None,
            size_z=size_cols[2] if size_cols and len(size_cols) == 3 else None,
            parent=(float(parent[0]), float(parent[1]), float(parent[2])) if parent and len(parent) == 3 else None,
            grades=list(grades or []),
            grade_bases=dict(grade_bases or {}),
            categories=list(categories or []),
            density=density,
            target=(float(target_dx), float(target_dy), float(target_dz)),
            unestimated_action=unestimated_action,
        )
        blocks, summary = reblock(spec)
        lines = [
            f"Reblocked {source} -> {summary['blocks']:,} blocks of {target_dx:g} x {target_dy:g} x {target_dz:g} m",
            f"  Source volume: {summary['source_volume']:,.1f} m3",
            f"  Output volume: {summary['output_volume']:,.1f} m3",
            f"  Grade weighting: {summary['grade_weighting']}",
        ]
        if summary.get("grade_weighting_by_column"):
            cols_txt = ", ".join(f"{col}: {w}" for col, w in summary["grade_weighting_by_column"].items())
            lines.append(f"  Weighting by column: {cols_txt}")
        if out_dir:
            written = write_outputs(blocks, spec, out_dir, name, surface=write_surface)
            for label, path in written.items():
                lines.append(f"  {label}: {path}")
        return "\n".join(lines)

    def audit_provenance(self) -> str:
        """Audit parameter provenance (input/terukur/asumsi) and run fingerprint."""
        if self.session.config is None:
            return "No project loaded — call load_project first."

        cfg = self.session.config
        prov = cfg.provenance or {}
        by_source: dict[str, list[tuple[str, str]]] = {}
        for path, info in sorted(prov.items()):
            if isinstance(info, dict):
                src = str(info.get("source", "unknown"))
                note = str(info.get("note") or info.get("ref") or "")
            else:
                src = str(info)
                note = ""
            by_source.setdefault(src, []).append((path, note))

        lines = [f"Provenance audit for '{cfg.name}':"]
        if not by_source:
            lines.append("  No explicit provenance entries recorded.")
        else:
            for src, entries in sorted(by_source.items()):
                lines.append(f"  [{src}] ({len(entries)}):")
                for path, note in entries:
                    suffix = f" — {note}" if note else ""
                    lines.append(f"    - {path}{suffix}")

        try:
            fp = fingerprint(cfg)
            lines.append(f"  Fingerprint sha256: {fp['sha256'][:16]}...")
            lines.append(f"  Parameters sha256: {fp['parameters_sha256'][:16]}...")
            lines.append(f"  Engine sha256: {fp['engine_sha256'][:16]}...")
        except OSError as exc:
            lines.append(f"  Fingerprint unavailable: {exc}")

        return "\n".join(lines)

    def set_reserve_filter(
        self,
        include_classes: list[str] | None = None,
        ore_domains: list[str] | None = None,
        unestimated_action: str | None = None,
        downgrade_measured_to_probable: bool | None = None,
    ) -> str:
        """Configure JORC/KCMI resource-class and domain filters with atomic staging rollback."""
        if self.session.config is None:
            return "No project loaded — call load_project first."
        staged = copy.deepcopy(self.session.config)
        bm = staged.block_model
        if include_classes is not None:
            bm.include_classes = list(include_classes)
        if ore_domains is not None:
            bm.ore_domains = list(ore_domains)
        if unestimated_action is not None:
            if unestimated_action not in ("reject", "drop", "zero_waste"):
                raise ValueError(f"Unsupported unestimated_action {unestimated_action!r}; expected reject, drop, or zero_waste.")
            bm.unestimated_action = unestimated_action
        if downgrade_measured_to_probable is not None:
            bm.downgrade_measured_to_probable = bool(downgrade_measured_to_probable)
        staged.validate()
        # Verify block model accepts the staged filter before committing
        load_block_model(staged.block_model, staged.economics)
        self.session.config = staged
        self.session.result = None
        return (
            f"Reserve filters updated: include_classes={bm.include_classes}, "
            f"ore_domains={bm.ore_domains}, unestimated_action={bm.unestimated_action!r}, "
            f"downgrade_measured_to_probable={bm.downgrade_measured_to_probable}."
        )

    def get_reserve_statement(self) -> str:
        """Return the JORC/KCMI Mineral Reserve Statement and Resource-to-Reserve Reconciliation."""
        if self.session.result is None or self.session.config is None:
            return "No pit solved yet — call run_pit_optimization first."
        stmt = self.session.result.reserve_statement
        if not stmt:
            return "No reserve statement available on current result."
        econ = self.session.config.economics
        mb = material_basis(self.session.config)
        rsv_df = reserve_statement_frame(
            stmt, econ, density_known=mb["density_known"], in_volume=mb["in_volume"],
        )
        rec_df = reconciliation_frame(
            stmt, econ, density_known=mb["density_known"], in_volume=mb["in_volume"],
        )
        lines = [
            f"Mineral Reserve Statement for '{self.session.config.name}':",
            rsv_df.to_string(index=False),
            "",
            "Resource-to-Reserve Conversion Waterfall:",
            rec_df.to_string(index=False),
        ]
        if stmt.get("financial_metrics"):
            lines.append(f"\nFinancial metrics: {stmt['financial_metrics']}")
        return "\n".join(lines)

    def import_geosuite_resource_csv(
        self, csv_path: str, project_name: str, surface_path: str | None = None, grade_col: str | None = None
    ) -> str:
        """Inspect a GeoSuite Resource CSV export (including `# CRS:` metadata) for PitOpt handoff."""
        from .ui import onboard

        p = Path(csv_path).resolve()
        if not p.is_file():
            raise ValueError(f"CSV file not found: {p}. Provide an existing block-model CSV path.")
        if is_geosuite_audit_csv(p):
            preview = preview_geosuite(p, grade_col=grade_col)
            contained = (
                f"{preview['contained_t']:,.2f} t"
                if preview["contained_t"] is not None
                else "pending (missing density, grade_unit, or grade_col)"
            )
            sel = preview["selection"]
            sup = preview["support"]
            lines = [
                f"GeoSuite -> PitOpt handoff preview for '{project_name}':",
                f"  Source CSV: {p}",
                f"  Source SHA-256: {preview['source_sha256']}",
                f"  Blocks: {preview['blocks']:,} ({' x '.join(f'{v:g}' for v in preview['block_size'])} m)",
                f"  Revision: {preview['revision'] or 'unspecified'} (source revision: {preview['source_revision'] or 'unspecified'})",
                f"  Domain: {preview['domain'] or (', '.join(preview['domains']) if preview['domains'] else 'unspecified')}",
                f"  Element / grade unit: {preview['element'] or 'unspecified'} / {preview['grade_unit'] or 'unspecified'}",
                f"  Grade column: {preview['grade_col'] or 'unspecified (choose from ' + ', '.join(preview['available_grade_cols']) + ')'}",
                f"  Contained product: {contained}",
                f"  Selected metal (GeoSuite): {sel['selected_metal_t']:,.2f} t"
                if sel.get("selected_metal_t") is not None
                else "  Selected metal (GeoSuite): unspecified",
                f"  Density: source={preview['density_source']}, density_known={preview['density_known']}",
                f"  Solid support: status={sup['status']}, total={sup['total_support_m3']:,.1f} m3 "
                f"(zero={sup['zero_blocks']}, partial={sup['partial_blocks']}, full={sup['full_blocks']})",
                f"  CRS: {preview['crs'] or 'unspecified'}",
                f"  Vertical datum: {preview['vertical_datum'] or 'unspecified'}",
            ]
            if preview["classes"]:
                cls_summary = ", ".join(f"{k}={v}" for k, v in sorted(preview["classes"].items()))
                lines.append(f"  Screening classes (not Measured/Indicated/Inferred): {cls_summary}")
            if surface_path:
                s_info = onboard.inspect_file(Path(surface_path).resolve())
                lines.append(f"  Surface: {surface_path} ({s_info.get('format')}, extent={s_info.get('extent')})")
            if preview["warnings"]:
                lines.append("  Warnings: " + "; ".join(preview["warnings"]))
            if preview["questions"]:
                lines.append("  Questions: " + "; ".join(preview["questions"]))
            return "\n".join(lines)

        try:
            info = onboard.inspect_file(p)
        except pd.errors.EmptyDataError as exc:
            raise ValueError(
                f"CSV file '{p.name}' is empty (0 rows / no columns). "
                "Export a non-empty block-model CSV with X, Y, Z and grade columns."
            ) from exc
        except ValueError as exc:
            if "no data rows" in str(exc).lower():
                raise ValueError(
                    f"CSV file '{p.name}' contains no data rows. "
                    "Export a block-model CSV with at least one block row."
                ) from exc
            raise
        meta = parse_csv_comment_metadata(p)
        crs_val = info.get("crs") or meta.get("crs") or ""
        crs_missing = not str(crs_val).strip() or str(crs_val).strip().lower() in ("unspecified", "not recorded", "none")
        warnings = list(info.get("warnings") or [])
        if crs_missing:
            warnings.append(
                "CRS is not recorded in the CSV header — pit outlines cannot be placed on a map until CRS (e.g. EPSG code) is specified."
            )
        lines = [
            f"GeoSuite -> PitOpt handoff inspection for '{project_name}':",
            f"  Source CSV: {p}",
            f"  Rows: {info.get('rows')}",
            f"  CRS: {crs_val if not crs_missing else 'unspecified'}",
            f"  Vertical datum: {info.get('vertical_datum') or meta.get('vertical_datum') or 'unspecified'}",
            f"  Guessed columns: {info.get('guess')}",
            f"  Spacing: {info.get('spacing')}",
        ]
        if surface_path:
            s_info = onboard.inspect_file(Path(surface_path).resolve())
            lines.append(f"  Surface: {surface_path} ({s_info.get('format')}, extent={s_info.get('extent')})")
        if warnings:
            lines.append("  Warnings: " + "; ".join(warnings))
        return "\n".join(lines)

    def create_project_from_geosuite_csv(self, csv_path: str, project_name: str, **answers) -> str:
        """Make a project from a GeoSuite Resource CSV and load it, or say what is still missing."""
        try:
            path, summary = create_project(csv_path, project_name, **answers)
        except (ValueError, OSError) as exc:
            return f"Project not created. {exc}"
        self.load_project(str(path))
        return summary


commands = PitOptCommands()
session = commands.session


@_mcp_tool
def load_project(config_path: str) -> str:
    """Load a pitopt project YAML (see projects/example_tin/project.yaml) and report the
    resolved parameters, including the derived marginal cutoff grade."""
    return commands.load_project(config_path)


@_mcp_tool
def set_product_price(product_name: str, price: float) -> str:
    """Override one product's price, keeping every other parameter as
    loaded. The usual way to run a price-sensitivity case without editing
    the project file."""
    return commands.set_product_price(product_name, price)


@_mcp_tool
def set_costs(
    mining_cost_per_volume: float | None = None,
    mining_cost_per_tonne: float | None = None,
    rehabilitation_cost_per_volume: float | None = None,
    processing_cost_per_tonne: float | None = None,
) -> str:
    """Override the block-level costs. Mining and rehabilitation are
    charged on every block mined, ore or waste; processing only on plant
    feed. Leave an argument out to keep the loaded value."""
    return commands.set_costs(
        mining_cost_per_volume=mining_cost_per_volume,
        mining_cost_per_tonne=mining_cost_per_tonne,
        rehabilitation_cost_per_volume=rehabilitation_cost_per_volume,
        processing_cost_per_tonne=processing_cost_per_tonne,
    )


@_mcp_tool
def set_slope(overall_angle_deg: float, max_bench_levels: int | None = None) -> str:
    """Override the overall slope angle. Leave max_bench_levels unset so
    the precedence template is sized from the block shape."""
    return commands.set_slope(overall_angle_deg, max_bench_levels=max_bench_levels)


@_mcp_tool
def set_revenue_factors(revenue_factors: list[float]) -> str:
    """Set the revenue factors for the nested shells. RF 1.0 is the
    ultimate pit at the planning price; include it to get one."""
    return commands.set_revenue_factors(revenue_factors)


@_mcp_tool
def validate_loaded_project() -> str:
    """Run pre-flight validation on the currently loaded project without running the solver."""
    return commands.validate_loaded_project()


@_mcp_tool
def run_pit_optimization() -> str:
    """Solve every revenue-factor shell for the loaded project and write
    the DXF pit surface, CSV block model and pit-by-pit report."""
    return commands.run_pit_optimization()


@_mcp_tool
def get_pit_report() -> str:
    """Return the pit-by-pit table from the most recent run."""
    return commands.get_pit_report()


@_mcp_tool
def get_bench_summary() -> str:
    """Per-bench breakdown of the ultimate pit: blocks, ore and waste
    tonnes, and mill grade by elevation."""
    return commands.get_bench_summary()


@_mcp_tool
def build_detail_design(
    bench_height: float | None = None,
    berm_width_m: float | None = None,
    bench_face_angle_deg: float | None = None,
    ramp_width_m: float | None = None,
    ramp_grade_pct: float | None = None,
) -> str:
    """Build a detailed bench-and-ramp design from the currently solved pit shell."""
    return commands.build_detail_design(
        bench_height=bench_height,
        berm_width_m=berm_width_m,
        bench_face_angle_deg=bench_face_angle_deg,
        ramp_width_m=ramp_width_m,
        ramp_grade_pct=ramp_grade_pct,
    )


@_mcp_tool
def reblock_model(
    source: str,
    target_dx: float,
    target_dy: float,
    target_dz: float,
    x: str = "X",
    y: str = "Y",
    z: str = "Z",
    size_cols: list[str] | None = None,
    parent: list[float] | None = None,
    grades: list[str] | None = None,
    grade_bases: dict[str, str] | None = None,
    categories: list[str] | None = None,
    density: str | None = None,
    unestimated_action: str = "reject",
    out_dir: str | None = None,
    name: str = "model",
    write_surface: bool = False,
) -> str:
    """Regularise a sub-celled or finely estimated block model into mining blocks."""
    return commands.reblock_model(
        source=source,
        target_dx=target_dx,
        target_dy=target_dy,
        target_dz=target_dz,
        x=x,
        y=y,
        z=z,
        size_cols=size_cols,
        parent=parent,
        grades=grades,
        grade_bases=grade_bases,
        categories=categories,
        density=density,
        unestimated_action=unestimated_action,
        out_dir=out_dir,
        name=name,
        write_surface=write_surface,
    )


@_mcp_tool
def audit_provenance() -> str:
    """Audit parameter provenance (input/terukur/asumsi) and run fingerprint for the loaded project."""
    return commands.audit_provenance()


@_mcp_tool
def set_reserve_filter(
    include_classes: list[str] | None = None,
    ore_domains: list[str] | None = None,
    unestimated_action: str | None = None,
    downgrade_measured_to_probable: bool | None = None,
) -> str:
    """Configure JORC/KCMI resource-class and domain filters before optimisation."""
    return commands.set_reserve_filter(
        include_classes=include_classes,
        ore_domains=ore_domains,
        unestimated_action=unestimated_action,
        downgrade_measured_to_probable=downgrade_measured_to_probable,
    )


@_mcp_tool
def get_reserve_statement() -> str:
    """Return the JORC/KCMI Mineral Reserve Statement (Proved/Probable) and Resource Reconciliation."""
    return commands.get_reserve_statement()


@_mcp_tool
def import_geosuite_resource_csv(
    csv_path: str, project_name: str, surface_path: str | None = None, grade_col: str | None = None
) -> str:
    """Inspect a GeoSuite Resource CSV export (including # CRS: metadata) for PitOpt handoff."""
    return commands.import_geosuite_resource_csv(
        csv_path, project_name, surface_path=surface_path, grade_col=grade_col
    )


@_mcp_tool
def create_project_from_geosuite_csv(
    csv_path: str,
    project_name: str,
    projects_dir: str | None = None,
    surface_path: str | None = None,
    source_sha256: str | None = None,
    product_name: str | None = None,
    grade_col: str | None = None,
    grade_unit: str | None = None,
    price: float | None = None,
    price_unit: str | None = None,
    currency: str | None = None,
    cost_basis: str | None = None,
    mining_cost: float | None = None,
    processing_cost: float | None = None,
    rehabilitation_cost: float | None = None,
    selling_cost: float | None = None,
    royalty_rate: float | None = None,
    mining_recovery: float | None = None,
    dilution: float | None = None,
    plant_recovery: float | None = None,
    density: float | None = None,
    overall_slope_deg: float | None = None,
    ore_capacity: float | None = None,
    periods: int | None = None,
    discount_rate: float | None = None,
    unestimated_action: str | None = None,
) -> str:
    """Make a PitOpt project from a GeoSuite Resource CSV and load it, ready for run_pit_optimization.

    Call it first with only csv_path and project_name: it writes nothing and returns the list of values the
    user must supply. Ask the user for them. Never fill in a price, cost, recovery, slope, capacity, discount
    rate or density yourself. The audit export format is best, because it carries the volume inside the solid.
    Grades in kg/m3 or g/m3 use costs per m3 and need no density. Fractions are 0-1. Afterwards read every
    assumption in the summary to the user."""
    return commands.create_project_from_geosuite_csv(
        csv_path,
        project_name,
        projects_dir=projects_dir,
        surface_path=surface_path,
        source_sha256=source_sha256,
        product_name=product_name,
        grade_col=grade_col,
        grade_unit=grade_unit,
        price=price,
        price_unit=price_unit,
        currency=currency,
        cost_basis=cost_basis,
        mining_cost=mining_cost,
        processing_cost=processing_cost,
        rehabilitation_cost=rehabilitation_cost,
        selling_cost=selling_cost,
        royalty_rate=royalty_rate,
        mining_recovery=mining_recovery,
        dilution=dilution,
        plant_recovery=plant_recovery,
        density=density,
        overall_slope_deg=overall_slope_deg,
        ore_capacity=ore_capacity,
        periods=periods,
        discount_rate=discount_rate,
        unestimated_action=unestimated_action,
    )


@_mcp_tool
def get_pit_images():
    """Show the solved pit as PNG images in the chat: pushbacks in section and in plan view."""
    try:
        from mcp.server.mcpserver import Image
    except ImportError:
        from mcp.server.fastmcp import Image
    return [Image(path=item) if isinstance(item, Path) else item for item in commands.get_pit_images()]


def main() -> int:
    mcp.run()
    return 0


if __name__ == "__main__":
    mcp.run()
