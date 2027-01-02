# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""
Local web server for the PitOpt UI.

Standard library only. It serves the static front end, lists projects and
their scenarios, hands the front end each run's results.json, cuts sections
from the saved surfaces, packages outputs, and runs the optimiser in a
background thread while streaming its log.

One run at a time: an optimisation uses a core flat out and a second would
only slow both, so a second request is refused with 409 instead of queued.

The server binds to 127.0.0.1 and reads and writes only under the project
root it was given. Every path that arrives from the browser is resolved and
checked to sit inside that root before it is touched.
"""
from __future__ import annotations

import copy
import io
import json
import math
import mimetypes
import os
import re
import shutil
import tempfile
import threading
import time
import traceback
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np
import yaml
from scipy.ndimage import map_coordinates

from ..core.cancel import Cancelled, CancelToken
from ..provenance import StaleResults, freshness
from .design_service import DesignService
from .mcp_controller import MCPController
from .staging import discard, promote, staging_dir

STATIC = Path(__file__).resolve().parent / "static"

# Progress lines emitted by the pipeline, in order, and the stage each one
# belongs to — what the Jalankan stepper shows.
STAGES = [
    ("Baca data", ("Loaded",)),
    ("Clip topografi", ("Clipped",)),
    ("Precedence lereng", ("Precedence graph",)),
    ("Shell RAF", ("Shell ", "Solved")),
    ("Pit by pit", ("Pit by pit", "Final pit:")),
    ("Pushback", ("Pushback count", "Pushbacks:", "Plant rate")),
    ("Jadwal", ("Schedule",)),
    ("Sensitivitas", ("Price sensitivity",)),
    ("Desain bench", ("Pit design", "Pit face position", "Stage surfaces")),
    ("Laporan", ("Interactive 3D", "Excel workbook", "PDF report")),
    ("Verifikasi", ("Verification",)),
    ("Selesai", ("Results for the UI",)),
]


MAX_UPLOAD = 4 * 2**30
MAX_JSON_BODY = 256 * 1024


class PayloadTooLarge(Exception):
    """Raised when Content-Length exceeds the configured request limit."""


class _GeoSuiteNeedsInput(ValueError):
    """HTTP 400 carrying structured missing questions from GeoSuite handoff."""

    def __init__(self, message: str, questions: list[str]) -> None:
        super().__init__(message)
        self.questions = questions

DEMO_REPO_URL = "https://github.com/ghoziankarami/pitopt"

# In demo mode, every POST is refused except these — the bench-design screens stay interactive (they
# read an already-solved shell and rebuild in well under a second, all in memory, nothing written to
# disk) while anything that runs the solver, uploads data, or touches project files is blocked.
DEMO_ALLOWED_POSTS = {"/api/design/state", "/api/design/run", "/api/design/cancel"}


class Job:
    def __init__(self, project: str, scenario: str):
        self.cancel = CancelToken()
        self.id = uuid.uuid4().hex[:10]
        self.project, self.scenario = project, scenario
        self.status = "running"
        self.log: list[str] = []
        self.stage = 0
        self.fraction = 0.0
        self.error: str | None = None
        self.started = time.time()
        self.finished: float | None = None

    def add(self, line: str) -> None:
        self.log.append(line)
        for index, (_name, prefixes) in enumerate(STAGES):
            if line.startswith(prefixes):
                self.stage = max(self.stage, index)
        m = re.match(r"(Shell|Pit by pit) (\d+)/(\d+)", line)
        base = self.stage / len(STAGES)
        if m:
            base += (int(m.group(2)) / int(m.group(3))) / len(STAGES)
        self.fraction = min(0.99, base) if self.status == "running" else 1.0

    def snapshot(self, since: int = 0) -> dict:
        return {
            "id": self.id, "project": self.project, "scenario": self.scenario, "status": self.status, "stage": self.stage, "stages": [s for s, _ in STAGES],
            "fraction": self.fraction, "log": self.log[since:], "next": len(self.log),
            "error": self.error, "elapsed": round((self.finished or time.time()) - self.started, 1),
        }


class App:
    def __init__(self, root: Path, extra_hosts: frozenset[str] = frozenset(), demo_mode: bool = False):
        self.root = root.resolve()
        self.projects_dir = self.root / "projects"
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()
        self._promote_lock = threading.RLock()
        self.running: Job | None = None
        self._blocks: dict = {}
        self._geosuite_staging = self.root / ".geosuite-staging"
        self._geosuite_uploads: dict[str, dict] = {}
        self.design = DesignService(self)
        # hostnames a trusted reverse proxy may present in Host/Origin, in addition to loopback —
        # see Handler._guard. Never trust this for anything but that header check.
        self.extra_hosts = extra_hosts
        self.demo_mode = demo_mode
        self.demo_projects = frozenset({"example_tin", "porphyry_synthetic", "openpit_gold"})
        self.mcp = MCPController()

    # ── discovery ──
    def scenario_files(self, project: str) -> list[Path]:
        folder = self._inside(self.projects_dir / project)
        return sorted(p for p in folder.glob("*.yaml") if p.is_file() and not p.name.startswith("."))

    def list_projects(self) -> list[dict]:
        out = []
        for folder in sorted(p for p in self.projects_dir.iterdir() if p.is_dir()):
            if self.demo_mode and folder.name not in self.demo_projects:
                continue
            scenarios = []
            title = folder.name
            order = 100
            meta: dict[str, str | None] = {
                "commodity": None,
                "domain": None,
                "revision": None,
                "crs": None,
                "source_sha256": None,
            }
            for yml in sorted(p for p in folder.glob("*.yaml") if not p.name.startswith(".")):
                try:
                    raw = yaml.safe_load(yml.read_text(encoding="utf-8")) or {}
                except (yaml.YAMLError, UnicodeDecodeError):
                    continue
                if "block_model" not in raw:
                    continue
                info = raw.get("project") if isinstance(raw.get("project"), dict) else {}
                title = info.get("title", title)
                order = info.get("order", order)
                econ_raw = raw.get("economics") if isinstance(raw.get("economics"), dict) else {}
                prods = econ_raw.get("products") if isinstance(econ_raw.get("products"), list) else []
                if meta["commodity"] is None and prods and isinstance(prods[0], dict) and prods[0].get("name"):
                    meta["commodity"] = str(prods[0]["name"])
                prov_raw = raw.get("provenance") if isinstance(raw.get("provenance"), dict) else {}
                gs_src = prov_raw.get("geosuite.source") if isinstance(prov_raw.get("geosuite.source"), dict) else {}
                if meta["domain"] is None and gs_src.get("domain"):
                    meta["domain"] = str(gs_src["domain"])
                if meta["revision"] is None and gs_src.get("revision") is not None:
                    meta["revision"] = str(gs_src["revision"])
                if meta["source_sha256"] is None and gs_src.get("sha256"):
                    meta["source_sha256"] = str(gs_src["sha256"])
                bm_raw = raw.get("block_model") if isinstance(raw.get("block_model"), dict) else {}
                if meta["crs"] is None and bm_raw.get("crs"):
                    meta["crs"] = str(bm_raw["crs"])
                with self._promote_lock:
                    results = self.results_path(folder.name, yml.stem, raw, yml)
                    exists = bool(results and results.exists())
                    status = self.result_status(folder.name, yml.stem) if exists else {"status": "missing", "reason": None}
                    run_at = self._run_at(results) if exists else None
                scenarios.append({
                    "id": yml.stem, "name": info.get("name", yml.stem),
                    "label": info.get("scenario", yml.stem),
                    "has_results": bool(exists and status["status"] != "stale"),
                    "freshness": status,
                    "run_at": run_at,
                })
            if scenarios:
                kind = "sample" if folder.name in {"openpit_gold", "openpit_nickel", "porphyry_synthetic", "tutorial_marvin", "example_tin"} else "user"
                out.append({"id": folder.name, "title": title, "kind": kind, "scenarios": scenarios,
                            **meta, "_key": (bool((folder / "raw").exists()), order, folder.name)})
        # `project.order` (lower first) picks the default; projects holding raw client data (raw/) go last
        out.sort(key=lambda p: p["_key"])
        for p in out:
            del p["_key"]
        return out

    @staticmethod
    def _run_at(results: Path | None) -> float | None:
        return results.stat().st_mtime if results and results.exists() else None

    def load_raw(self, project: str, scenario: str) -> tuple[dict, Path]:
        yml = self._inside(self.projects_dir / project / f"{scenario}.yaml")
        if not yml.exists():
            raise FileNotFoundError(f"{project}/{scenario}")
        return yaml.safe_load(yml.read_text()) or {}, yml

    def results_path(self, project: str, scenario: str, raw: dict | None = None, yml: Path | None = None) -> Path | None:
        if raw is None:
            raw, yml = self.load_raw(project, scenario)
        out = self._inside(yml.parent / raw.get("output", {}).get("directory", "outputs"))
        name = (raw.get("project", {}) or {}).get("name", "pit")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", str(name)):
            raise ValueError("project.name must be a simple filename")
        return self._inside(out / f"{name}_results.json")

    def result_status(self, project: str, scenario: str) -> dict:
        with self._promote_lock:
            path = self.results_path(project, scenario)
            if not path or not path.exists():
                return {"status": "missing", "reason": None}
            try:
                doc = json.loads(path.read_text())
                if not doc.get("meta", {}).get("input_identity"):
                    return {"status": "unverified", "reason": "Run lama belum memiliki fingerprint. Jalankan ulang untuk memverifikasi hasil."}
                return freshness(doc, self.config_for(project, scenario))
            except (OSError, ValueError, TypeError) as exc:
                return {"status": "stale", "reason": f"Hasil/input tidak dapat diverifikasi: {exc}"}

    def read_results(self, project: str, scenario: str, require_current: bool = False) -> dict:
        with self._promote_lock:
            path = self.results_path(project, scenario)
            if not path or not path.exists():
                raise FileNotFoundError("belum ada hasil untuk skenario ini")
            status = self.result_status(project, scenario)
            if status["status"] == "stale" or (require_current and status["status"] != "current"):
                raise StaleResults(status["reason"])
            doc = json.loads(path.read_text())
            doc["freshness"] = status
            return doc

    def output_dir(self, project: str, scenario: str) -> tuple[Path, str]:
        raw, yml = self.load_raw(project, scenario)
        out = (yml.parent / raw.get("output", {}).get("directory", "outputs")).resolve()
        return self._inside(out), (raw.get("project", {}) or {}).get("name", "pit")

    def _inside(self, path: Path, base: Path | None = None) -> Path:
        anchor = (base or self.root).resolve()
        resolved = path.resolve()
        if not resolved.is_relative_to(anchor):
            raise PermissionError(f"path di luar folder proyek: {resolved}")
        return resolved

    # ── configuration ──
    def resolved(self, project: str, scenario: str, overrides: dict | None = None) -> dict:
        """The scenario as the engine will see it: every default filled in,
        plus provenance and the numbers derived from the parameters. With
        overrides, the same for the edited (unsaved) configuration."""
        from ..io.results import _derived, _params

        cfg = self.config_for(project, scenario, overrides)
        return {"resolved": _params(cfg), "provenance": cfg.provenance, "derived": _derived(cfg)}

    def config_for(self, project: str, scenario: str, overrides: dict | None = None):
        """The scenario's configuration, validated, with dotted-path overrides applied to a copy. Nothing is
        written to the scenario's own file."""
        from ..config import ProjectConfig

        raw, yml = self.load_raw(project, scenario)
        if overrides:
            raw = self._apply(raw, overrides)
        tmp_parent = yml.parent
        if self.demo_mode:
            # Keep the read-only showcase from creating temporary config files in its project root.
            for section, key in (("block_model", "path"), ("surface", "path"), ("output", "directory")):
                value = (raw.get(section) or {}).get(key)
                if value:
                    resolved = self._inside(yml.parent / value)
                    raw[section][key] = str(resolved)
            tmp_parent = Path(os.environ.get("TMPDIR", "/tmp"))
        tmp = tmp_parent / f".pitopt-resolve-{uuid.uuid4().hex}.yaml"
        try:
            tmp.write_text(yaml.safe_dump(raw, sort_keys=False, allow_unicode=True))
            cfg = ProjectConfig.from_yaml(str(tmp))
            for source in (cfg.block_model.path, cfg.surface.path):
                if source:
                    src_path = Path(source)
                    self._inside(src_path)
                    if src_path.is_symlink() and not src_path.resolve().is_relative_to(yml.parent.resolve()):
                        raise PermissionError(f"symlink keluar folder proyek tidak diizinkan: {src_path.name}")
            return cfg
        finally:
            tmp.unlink(missing_ok=True)

    def save_scenario(self, project: str, scenario: str, overrides: dict, save_as: str) -> str:
        self._guard_idle(project)
        raw, _yml = self.load_raw(project, scenario)
        slug = re.sub(r"[^0-9A-Za-z_-]+", "_", save_as).strip("_")
        if not slug:
            raise ValueError("nama skenario kosong")
        raw = self._apply(raw, overrides) if overrides else copy.deepcopy(raw)
        info = raw.setdefault("project", {})
        base = str(info.get("name", "pit")).split("__")[0]
        info["name"] = f"{base}__{slug}"
        info["scenario"] = save_as
        out = raw.setdefault("output", {})
        out["directory"] = str(Path(out.get("directory", "outputs")).parent / slug)
        target = self._inside(self.projects_dir / project / f"{slug}.yaml")
        if target.exists():
            raise ValueError("nama skenario sudah ada; pilih nama baru agar skenario lama tetap utuh")
        temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        try:
            temporary.write_text(yaml.safe_dump(raw, sort_keys=False, allow_unicode=True))
            from ..config import ProjectConfig

            ProjectConfig.from_yaml(str(temporary))
            os.link(temporary, target)  # exclusive atomic publication: never replace a concurrent save
        finally:
            temporary.unlink(missing_ok=True)
        return slug

    # ── running ──
    @staticmethod
    def _apply(raw: dict, overrides: dict) -> dict:
        """Dotted-path overrides onto the raw YAML dict. Products are
        addressed by name: economics.products.ZIRCON.price."""
        raw = copy.deepcopy(raw)
        for path, value in overrides.items():
            parts = path.split(".")
            node = raw
            for key in parts[:-1]:
                if isinstance(node, list):
                    node = next((p for p in node if p.get("name") == key), None)
                    if node is None:
                        raise ValueError(f"tidak ada produk bernama {key} di {path}")
                    continue
                nxt = node.setdefault(key, {}) if isinstance(node, dict) else None
                node = nxt
            leaf = parts[-1]
            if isinstance(node, list):
                raise ValueError(f"tidak bisa mengatur {path}")
            node[leaf] = value
        return raw

    def start_run(self, project: str, scenario: str, overrides: dict, save_as: str | None) -> Job:
        from ..config import ProjectConfig

        raw, yml = self.load_raw(project, scenario)
        target_id = scenario
        if save_as:
            target_id = self.save_scenario(project, scenario, overrides, save_as)
            yml = self._inside(self.projects_dir / project / f"{target_id}.yaml")
        elif overrides:
            raise ValueError("parameter yang diubah butuh nama skenario (save_as) agar hasil asli tetap ada")

        cfg = ProjectConfig.from_yaml(str(yml))       # validates; raises ValueError with a readable message
        for source in (cfg.block_model.path, cfg.surface.path):
            if source:
                self._inside(Path(source))
        with self.lock:
            if self.running and self.running.status == "running":
                raise RuntimeError("an optimisation is already running")
            job = Job(project, target_id)
            self.jobs[job.id] = job
            self.running = job

        out_dir, name = self.output_dir(project, target_id)
        staging = staging_dir(out_dir, job.id)
        real_directory = cfg.output.directory

        def work() -> None:
            from ..pipeline import run

            try:
                cfg.output.directory = str(staging)              # the run writes here; the previous result is untouched
                run(cfg, verbose=False, log_fn=job.add, context={"project": project, "scenario": target_id}, cancel=job.cancel)
                stored = json.loads((staging / f"{name}_results.json").read_text())
                if freshness(stored, self.config_for(project, target_id))["status"] != "current":
                    raise StaleResults("Input atau konfigurasi berubah selama run; hasil sebelumnya tetap dipertahankan.")
                with self._promote_lock:
                    promote(staging, out_dir, name, real_directory)
                    with self.lock:
                        self._blocks.clear()
                job.status = "done"
            except Cancelled:
                job.status = "cancelled"
                job.log.append("Run dibatalkan — hasil sebelumnya tidak diubah.")
            except Exception as exc:                  # noqa: BLE001 — surfaced to the UI verbatim
                job.status = "error"
                job.error = f"{type(exc).__name__}: {exc}"
                job.log.append(traceback.format_exc())
            finally:
                discard(staging)
                job.finished = time.time()
                job.fraction = 1.0 if job.status == "done" else job.fraction
                try:
                    out_dir.mkdir(parents=True, exist_ok=True)
                    suffix = "run" if job.status == "done" else f"run_{job.status}"
                    (out_dir / f"{name}_{suffix}.log").write_text("\n".join(job.log))
                except Exception:                     # noqa: BLE001
                    pass

        threading.Thread(target=work, daemon=True).start()
        return job

    # ── project management ──
    def _scenario_outputs(self, project: str) -> dict[str, Path]:
        """scenario id -> its output directory, for every scenario of a project."""
        out = {}
        for yml in self.scenario_files(project):
            raw = yaml.safe_load(yml.read_text()) or {}
            if "block_model" in raw:
                out[yml.stem] = self._inside((yml.parent / (raw.get("output", {}) or {}).get("directory", "outputs")).resolve())
        return out

    def cancel_job(self, job_id: str) -> Job:
        job = self.jobs.get(job_id)
        if job is None:
            raise FileNotFoundError(f"job tidak ditemukan: {job_id}")
        if job.status == "running":
            job.cancel.cancel()
        return job

    def _guard_idle(self, project: str, scenario: str | None = None) -> None:
        job = self.running
        if job and job.project == project and (scenario is None or job.scenario == scenario):
            raise ValueError("optimasi sedang berjalan untuk proyek ini — tunggu selesai dulu")

    def rename(self, project: str, scenario: str | None, name: str) -> dict:
        name = (name or "").strip()
        if not name:
            raise ValueError("nama tidak boleh kosong")
        if project in self.demo_projects and scenario is None:
            raise PermissionError(f"proyek contoh '{project}' dilindungi dan tidak dapat diubah namanya")
        self._guard_idle(project, scenario)
        targets = [self._inside(self.projects_dir / project / f"{scenario}.yaml")] if scenario else self.scenario_files(project)
        for yml in targets:
            raw = yaml.safe_load(yml.read_text()) or {}
            if "block_model" not in raw:
                continue
            info = raw.setdefault("project", {})
            info["scenario" if scenario else "title"] = name
            yml.write_text(yaml.safe_dump(raw, sort_keys=False, allow_unicode=True))
        return {"ok": True}

    def delete_preview(self, project: str, scenario: str | None = None) -> dict:
        """What a delete would remove, so the dialog can say so before anyone confirms."""
        folder = self._inside(self.projects_dir / project)
        outs = self._scenario_outputs(project)
        if scenario:
            outs = {scenario: outs[scenario]} if scenario in outs else {}
        files = [self._inside(folder / f"{scenario}.yaml")] if scenario else [folder]
        size = lambda path: sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.is_dir() else (path.stat().st_size if path.exists() else 0)  # noqa: E731
        # an output folder that any surviving scenario (in this or another project) still uses stays
        keep = set()
        for other in sorted(p.name for p in self.projects_dir.iterdir() if p.is_dir()):
            for sid, d in self._scenario_outputs(other).items():
                if other != project or (scenario and sid != scenario):
                    keep.add(d)
        shared = {d for d in outs.values() if d in keep}
        rows = [{"path": str(f.relative_to(self.root)), "bytes": size(f)} for f in files]
        rows += [{"path": str(d.relative_to(self.root)), "bytes": size(d)} for d in outs.values() if d.exists() and d not in shared]
        raw_dir = folder / "raw"
        return {"items": rows, "has_raw_data": raw_dir.exists(), "bytes": sum(r["bytes"] for r in rows)}

    def delete(self, project: str, scenario: str | None, confirm: str) -> dict:
        import shutil

        if project in self.demo_projects and scenario is None:
            raise PermissionError(f"proyek contoh '{project}' dilindungi dan tidak dapat dihapus")

        expected = scenario or project
        if confirm != expected:
            raise ValueError(f"ketik '{expected}' untuk mengonfirmasi")
        self._guard_idle(project, scenario)
        preview = self.delete_preview(project, scenario)
        for item in preview["items"]:
            path = self._inside(self.root / item["path"])
            if not any(base in path.parents for base in (self.projects_dir, self.root / "outputs")):
                raise PermissionError(f"menolak menghapus {path}")
            shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
        with self.lock:
            self._blocks.clear()
        return {"deleted": [i["path"] for i in preview["items"]]}

    # ── block model slices ──
    def block_table(self, project: str, scenario: str):
        import pandas as pd

        with self._promote_lock:
            self.read_results(project, scenario, require_current=True)
            out_dir, name = self.output_dir(project, scenario)
            csv = out_dir / f"{name}_blocks.csv"
            if not csv.exists():
                raise FileNotFoundError("belum ada hasil run untuk skenario ini")
            st = csv.stat()
            key = (str(csv), st.st_mtime_ns, st.st_size, st.st_ino)
            with self.lock:
                if self._blocks.get("k") == key:
                    return self._blocks["t"]
            df = pd.read_csv(csv)
            for c, cd in (("x", "dx"), ("y", "dy"), ("z", "dz")):
                step = float(df[cd].iloc[0])
                df[f"i{c}"] = np.round((df[c] - df[c].min()) / step).astype(int)
            df["iz"] = df["iz"].max() - df["iz"]                      # 0 = top bench
            with self.lock:
                self._blocks = {"k": key, "t": df}
            return df

    def block_meta(self, project: str, scenario: str) -> dict:
        with self._promote_lock:
            df = self.block_table(project, scenario)
            results = json.loads(self.results_path(project, scenario).read_text())
        grade_cols = [c for c in [p["grade_col"] for p in results["params"]["economics"]["products"]] if c in df.columns]
        attrs = []
        for c, label in [(g, f"Kadar {g}") for g in grade_cols] + [("value", "Nilai blok (USD)"), ("rock_tonnes", "Tonase batuan (t)"), ("ore_tonnes", "Tonase umpan (t)")]:
            if c in df.columns:
                attrs.append({"key": c, "label": label, "type": "numeric", "min": float(df[c].min()), "max": float(df[c].max())})
        for c, label in (("domain", "Domain"), ("resource_class", "Kelas sumberdaya")):
            if c in df.columns:
                vals = sorted(df[c].astype(str).unique())[:40]
                attrs.append({"key": c, "label": label, "type": "category", "values": vals})
        attrs.append({"key": "destination", "label": "Tujuan (umpan / waste)", "type": "category", "values": ["Waste", "Umpan"]})
        attrs.append({"key": "in_pit", "label": "Di dalam pit final", "type": "category", "values": ["Di luar", "Di dalam"]})
        for c, label in (("shell", "Shell RAF"), ("pushback", "Pushback"), ("period", "Periode")):
            if c in df.columns and df[c].max() > 0:
                attrs.append({"key": c, "label": label, "type": "ordinal", "max": int(df[c].max())})
        return {"blocks": int(len(df)), "nx": int(df["ix"].max() + 1), "ny": int(df["iy"].max() + 1), "nz": int(df["iz"].max() + 1),
                "x0": float(df["x"].min()), "y0": float(df["y"].min()), "ztop": float(df["z"].max()),
                "dx": float(df["dx"].iloc[0]), "dy": float(df["dy"].iloc[0]), "dz": float(df["dz"].iloc[0]), "attrs": attrs}

    def block_slice(self, project: str, scenario: str, axis: str, index: int, attr: str) -> dict:
        import pandas as pd

        df = self.block_table(project, scenario)
        if attr not in df.columns:
            raise ValueError(f"atribut tidak ada: {attr}")
        col = {"z": "iz", "x": "ix", "y": "iy"}[axis]
        part = df[df[col] == index]
        nx, ny, nz = int(df["ix"].max() + 1), int(df["iy"].max() + 1), int(df["iz"].max() + 1)
        cols_idx, rows_idx, w, h = {"z": ("ix", "iy", nx, ny), "y": ("ix", "iz", nx, nz), "x": ("iy", "iz", ny, nz)}[axis]
        values = part[attr]
        if values.dtype == bool:
            values = values.astype(int)
        elif not pd.api.types.is_numeric_dtype(values):
            codes = {v: n for n, v in enumerate(sorted(df[attr].astype(str).unique()))}
            values = part[attr].astype(str).map(codes)
        grid = np.full((h, w), np.nan)
        r = part[rows_idx].to_numpy()
        if axis == "z":
            r = h - 1 - r                                             # north at the top
        grid[r, part[cols_idx].to_numpy()] = values.to_numpy(dtype=float)
        z = float(df.loc[df["iz"] == index, "z"].iloc[0]) if axis == "z" and len(part) else None
        coord = z if axis == "z" else float(df[df[col] == index][{"x": "x", "y": "y"}[axis]].iloc[0]) if len(part) else None
        return {"axis": axis, "index": index, "coord": coord, "w": w, "h": h,
                "cells": [None if np.isnan(v) else round(float(v), 4) for v in grid.ravel()],
                "count": int(len(part))}

    def blocks3d(self, project: str, scenario: str, attr: str) -> dict:
        """Every block as grid indices plus one attribute, for the 3D Studio's block layer."""
        import pandas as pd

        with self._promote_lock:
            df = self.block_table(project, scenario)
            meta = self.block_meta(project, scenario)
        if attr not in {a["key"] for a in meta["attrs"]}:
            raise ValueError(f"atribut tidak ada: {attr}")
        values = df[attr]
        if values.dtype == bool:
            values = values.astype(int)
        elif not pd.api.types.is_numeric_dtype(values):
            codes = {v: n for n, v in enumerate(sorted(values.astype(str).unique()))}
            values = values.astype(str).map(codes)
        v = values.to_numpy(dtype=float)
        return {"attr": attr, "cell": (df["ix"] + meta["nx"] * (df["iy"] + meta["ny"] * df["iz"])).astype(int).tolist(),
                "in_pit": df["in_pit"].astype(int).tolist(),
                "values": [round(x, 4) if ok else None for x, ok in zip(v.tolist(), np.isfinite(v).tolist())]}

    # ── bring your own data ──
    # ── GeoSuite audit handoff (WP-43) ──
    _GEOSUITE_ALLOWED_ANSWERS = frozenset({
        "product_name", "grade_unit", "price", "price_unit", "currency", "cost_basis",
        "mining_cost", "processing_cost", "rehabilitation_cost", "selling_cost", "royalty_rate",
        "mining_recovery", "dilution", "plant_recovery", "density", "overall_slope_deg",
        "ore_capacity", "periods", "discount_rate", "unestimated_action",
    })
    _GEOSUITE_PROFILE_ALLOWED_KEYS = frozenset({
        "currency", "cost_basis", "mining_cost", "processing_cost", "rehabilitation_cost",
        "selling_cost", "royalty_rate", "mining_recovery", "dilution", "price", "price_unit",
        "plant_recovery", "overall_slope_deg", "discount_rate", "periods", "ore_capacity",
    })
    _GEOSUITE_INT_KEYS = frozenset({"periods"})
    _GEOSUITE_FLOAT_KEYS = frozenset({
        "price", "mining_cost", "processing_cost", "rehabilitation_cost", "selling_cost",
        "royalty_rate", "mining_recovery", "dilution", "plant_recovery", "density",
        "overall_slope_deg", "ore_capacity", "discount_rate",
    })

    def _resolve_geosuite_upload(self, upload_id: str) -> tuple[Path, dict]:
        if not isinstance(upload_id, str) or not re.fullmatch(r"[0-9a-f]{32}", upload_id):
            raise ValueError("upload_id tidak valid")
        with self.lock:
            entry = self._geosuite_uploads.get(upload_id)
        if not entry:
            raise FileNotFoundError("sesi unggahan GeoSuite tidak ditemukan atau sudah dibatalkan")
        raw_path = Path(entry["path"])
        raw_dir = Path(entry["dir"]) if entry.get("dir") else None
        if raw_path.is_symlink() or (raw_dir is not None and raw_dir.is_symlink()):
            raise FileNotFoundError("berkas unggahan sementara tidak valid")
        staged = self._inside(raw_path, base=self._geosuite_staging)
        if not staged.is_file():
            raise FileNotFoundError("berkas unggahan sementara tidak ditemukan")
        return staged, entry

    def geosuite_preview(self, upload_id: str, grade_col: str | None = None) -> dict:
        from ..geosuite_handoff import preview_geosuite

        staged, _entry = self._resolve_geosuite_upload(upload_id)
        if grade_col is not None and not isinstance(grade_col, str):
            raise ValueError("grade_col tidak valid")
        col = grade_col.strip() if grade_col else None
        return preview_geosuite(staged, grade_col=col or None)

    def _validate_profile_ref(self, profile_id: object) -> tuple[str, str]:
        if not isinstance(profile_id, dict):
            raise ValueError("profile_id tidak valid")
        proj = profile_id.get("project")
        scen = profile_id.get("scenario")
        if not isinstance(proj, str) or not isinstance(scen, str):
            raise ValueError("profile_id wajib berisi project dan scenario teks")
        proj, scen = proj.strip(), scen.strip()
        if (
            not proj
            or not scen
            or proj.startswith(".")
            or scen.startswith(".")
            or "/" in proj
            or "\\" in proj
            or "/" in scen
            or "\\" in scen
        ):
            raise ValueError("profile_id tidak boleh berisi path")
        self._inside(self.projects_dir / proj / f"{scen}.yaml", base=self.projects_dir)
        return proj, scen

    def geosuite_profile(self, body: dict) -> dict:
        from ..geosuite_handoff import preview_geosuite
        from . import onboard

        upload_id = body.get("upload_id")
        if not isinstance(upload_id, str):
            raise ValueError("upload_id tidak valid")
        proj, scen = self._validate_profile_ref({"project": body.get("project"), "scenario": body.get("scenario")})
        grade_col = body.get("grade_col")
        if grade_col is not None and not isinstance(grade_col, str):
            raise ValueError("grade_col tidak valid")
        unest = body.get("unestimated_action")
        if unest not in (None, ""):
            if not isinstance(unest, str) or unest.strip() not in {"drop", "zero_waste"}:
                raise ValueError("unestimated_action tidak valid")
            unest = unest.strip()
        else:
            unest = None
        staged, _entry = self._resolve_geosuite_upload(upload_id)
        preview = dict(preview_geosuite(staged, grade_col=(grade_col.strip() if grade_col else None) or None))
        if unest is not None:
            preview["unestimated_action"] = unest
        raw, _yml = self.load_raw(proj, scen)
        proj_info = raw.get("project") if isinstance(raw.get("project"), dict) else {}
        label = str(proj_info.get("scenario") or scen)
        title = str(proj_info.get("title") or proj)
        cfg = self.config_for(proj, scen)
        return onboard.compare_project_profile(
            cfg, preview, project_id=proj, scenario_id=scen, scenario_label=label, project_title=title
        )

    def geosuite_cancel(self, upload_id: str | None = None, surface_upload_id: str | None = None) -> dict:
        removed: list[str] = []
        for uid in (upload_id, surface_upload_id):
            if not uid:
                continue
            if not isinstance(uid, str) or not re.fullmatch(r"[0-9a-f]{32}", uid):
                raise ValueError("upload_id tidak valid")
            with self.lock:
                entry = self._geosuite_uploads.pop(uid, None)
            if entry:
                try:
                    if entry.get("dir"):
                        resolved_dir = self._inside(Path(entry["dir"]), base=self._geosuite_staging)
                        shutil.rmtree(resolved_dir, ignore_errors=True)
                    else:
                        resolved = self._inside(Path(entry["path"]), base=self._geosuite_staging)
                        resolved.unlink(missing_ok=True)
                except PermissionError:
                    pass
                removed.append(uid)
        return {"ok": True, "removed": removed}

    def geosuite_handoff_claim(self, token: str | None = None) -> dict:
        """Atomically claim one unexpired GeoSuite Desktop v1 handoff transfer into WP-43 staging."""
        import stat

        from ..geosuite_handoff import is_geosuite_audit_csv, preview_geosuite
        from . import onboard

        if token is not None:
            if not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{32}", token):
                raise ValueError("token handoff tidak valid")

        def _safe_mtime(p: Path) -> float:
            try:
                return p.stat().st_mtime
            except OSError:
                return float("inf")

        with self.lock:
            handoff_parent = self.root / ".handoff"
            hdir = self.root / onboard.HANDOFF_DIR_REL
            if handoff_parent.is_symlink() or hdir.is_symlink():
                raise PermissionError("folder handoff tidak boleh berupa symlink")
            if not hdir.is_dir():
                return {"claimed": False}
            onboard.purge_expired_handoffs(self.root)
            meta_path: Path | None = None
            if token is not None:
                cand = hdir / f"{token}.json"
                if cand.is_file() and not cand.is_symlink():
                    meta_path = cand
            else:
                cands = [
                    p for p in hdir.glob("*.json")
                    if p.name != "capability.json" and not p.is_symlink() and re.fullmatch(r"[0-9a-f]{32}", p.stem)
                ]
                cands.sort(key=_safe_mtime)
                meta_path = cands[0] if cands else None
            if meta_path is None:
                return {"claimed": False}
            tok = meta_path.stem
            claiming = hdir / f"{tok}.claiming"
            try:
                os.replace(meta_path, claiming)
            except FileNotFoundError:
                return {"claimed": False}

        staged_dir: Path | None = None
        paired_csv: Path | None = hdir / f"{tok}.csv"
        moved_csv = False
        try:
            meta = json.loads(claiming.read_text(encoding="utf-8"))
            if (
                not isinstance(meta, dict)
                or type(meta.get("protocol")) is not int
                or meta.get("protocol") != onboard.HANDOFF_VERSION
            ):
                raise ValueError("protokol handoff tidak didukung")
            csv_name = meta.get("file")
            if not isinstance(csv_name, str) or csv_name != f"{tok}.csv":
                raise ValueError("metadata handoff tidak valid")
            src_csv = hdir / csv_name
            paired_csv = src_csv
            try:
                st = os.lstat(src_csv)
            except OSError:
                return {"claimed": False}
            if not stat.S_ISREG(st.st_mode):
                raise ValueError("berkas handoff harus berupa file biasa")
            if hasattr(os, "getuid") and st.st_uid != os.getuid():
                raise PermissionError("berkas handoff bukan milik pengguna ini")
            if st.st_size <= 0 or st.st_size > MAX_UPLOAD:
                raise ValueError(f"ukuran berkas handoff harus 1 B – {MAX_UPLOAD} B")
            original = onboard.safe_name(str(meta.get("original_name") or "model.csv"))
            if not original.lower().endswith(".csv"):
                original = "model.csv"
            self._geosuite_staging.mkdir(parents=True, exist_ok=True)
            uid = uuid.uuid4().hex
            staged_dir = self._inside(self._geosuite_staging / uid, base=self._geosuite_staging)
            staged_dir.mkdir(parents=True, exist_ok=True)
            staged = self._inside(staged_dir / original, base=staged_dir)
            shutil.move(str(src_csv), str(staged))
            moved_csv = True
            is_audit = is_geosuite_audit_csv(staged)
            if not is_audit:
                shutil.rmtree(staged_dir, ignore_errors=True)
                staged_dir = None
                raise ValueError("berkas handoff bukan CSV audit GeoSuite")
            preview = preview_geosuite(staged)
            json.dumps(preview, allow_nan=False)
            size_bytes = staged.stat().st_size
            with self.lock:
                self._geosuite_uploads[uid] = {
                    "path": str(staged),
                    "dir": str(staged_dir),
                    "original_name": original,
                    "created_at": time.time(),
                }
            return {
                "claimed": True,
                "token": tok,
                "upload_id": uid,
                "file_name": original,
                "bytes": size_bytes,
                "is_geosuite_audit": True,
                "preview": preview,
            }
        except Exception:
            if not moved_csv and paired_csv is not None and not paired_csv.is_symlink():
                paired_csv.unlink(missing_ok=True)
            if staged_dir is not None:
                shutil.rmtree(staged_dir, ignore_errors=True)
            raise
        finally:
            claiming.unlink(missing_ok=True)

    def geosuite_create(self, body: dict) -> dict:
        from ..geosuite_handoff import NeedsInput, SourceChangedError, create_project
        from . import onboard

        upload_id = body.get("upload_id")
        if not isinstance(upload_id, str):
            raise ValueError("upload_id tidak valid")
        raw_sha = body.get("source_sha256")
        if not isinstance(raw_sha, str) or not raw_sha.strip():
            raise ValueError("source_sha256 wajib disertakan dari hasil pratinjau")
        source_sha256 = raw_sha.strip()
        raw_name = body.get("project_name")
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise ValueError("nama proyek wajib diisi")
        if "\r" in raw_name or "\n" in raw_name:
            raise ValueError("nama proyek tidak boleh mengandung baris baru")
        project_name = raw_name.strip()
        slug = onboard.slugify(project_name)

        raw_answers = body.get("answers")
        if not isinstance(raw_answers, dict):
            raise ValueError("answers harus berupa objek JSON")
        unknown = sorted(set(raw_answers) - self._GEOSUITE_ALLOWED_ANSWERS)
        if unknown:
            raise ValueError(f"Kunci answers tidak diizinkan: {', '.join(unknown)}")

        kwargs: dict = {}
        for k, v in raw_answers.items():
            if v is None or (isinstance(v, str) and not v.strip()):
                continue
            if k in self._GEOSUITE_INT_KEYS:
                if isinstance(v, bool):
                    raise ValueError(f"{k} tidak valid")
                fv = float(v)
                if not math.isfinite(fv):
                    raise ValueError(f"{k} harus berupa angka finit")
                if not fv.is_integer():
                    raise ValueError(f"{k} harus berupa bilangan bulat")
                kwargs[k] = int(fv)
            elif k in self._GEOSUITE_FLOAT_KEYS:
                if isinstance(v, bool):
                    raise ValueError(f"{k} tidak valid")
                fv = float(v)
                if not math.isfinite(fv):
                    raise ValueError(f"{k} harus berupa angka finit")
                kwargs[k] = fv
            else:
                if not isinstance(v, str):
                    raise ValueError(f"{k} harus berupa teks")
                kwargs[k] = v.strip()

        grade_col = body.get("grade_col")
        if grade_col is not None:
            if not isinstance(grade_col, str):
                raise ValueError("grade_col tidak valid")
            if grade_col.strip():
                kwargs["grade_col"] = grade_col.strip()

        surface_uid = body.get("surface_upload_id")
        if surface_uid not in (None, "") and not isinstance(surface_uid, str):
            raise ValueError("surface_upload_id tidak valid")

        profile_ref: tuple[str, str] | None = None
        approved_keys: list[str] = []
        raw_profile_id = body.get("profile_id")
        if raw_profile_id is not None:
            profile_ref = self._validate_profile_ref(raw_profile_id)
            self.load_raw(*profile_ref)
            raw_keys = body.get("approved_profile_keys")
            if raw_keys is not None:
                if not isinstance(raw_keys, list) or not all(isinstance(k, str) for k in raw_keys):
                    raise ValueError("approved_profile_keys harus berupa daftar teks")
                unknown_prof = sorted(set(raw_keys) - self._GEOSUITE_PROFILE_ALLOWED_KEYS)
                if unknown_prof:
                    raise ValueError(f"Kunci profil tidak diizinkan: {', '.join(unknown_prof)}")
                approved_keys = sorted(set(raw_keys))

        # Serialize duplicate check, publish, and staging cleanup so concurrent requests cannot nest folders.
        with self._promote_lock:
            staged, entry = self._resolve_geosuite_upload(upload_id)
            target_dir = self._inside(self.projects_dir / slug)
            if target_dir.exists():
                raise FileExistsError(f"Proyek '{project_name}' sudah ada ({slug}). Pilih nama baru agar versi lama tetap utuh.")
            surface_path: str | None = None
            if surface_uid not in (None, ""):
                s_path, _ = self._resolve_geosuite_upload(surface_uid)
                surface_path = str(s_path)

            self.projects_dir.mkdir(parents=True, exist_ok=True)
            try:
                yaml_path, summary = create_project(
                    str(staged),
                    project_name,
                    projects_dir=str(self.projects_dir),
                    surface_path=surface_path,
                    source_sha256=source_sha256,
                    **kwargs,
                )
            except SourceChangedError as exc:
                raise StaleResults(str(exc)) from exc
            except NeedsInput as exc:
                raise _GeoSuiteNeedsInput(str(exc), exc.questions) from exc

            if profile_ref is not None:
                tmp_yaml = yaml_path.with_name(f".{yaml_path.name}.{uuid.uuid4().hex[:8]}.tmp")
                try:
                    new_raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
                    prov = dict(new_raw.get("provenance") or {})
                    prov["geosuite.profile"] = {
                        "source": "input",
                        "ref": f"Approved from local scenario {profile_ref[0]}/{profile_ref[1]}",
                        "keys": approved_keys,
                    }
                    new_raw["provenance"] = prov
                    tmp_yaml.write_text(yaml.safe_dump(new_raw, sort_keys=False, allow_unicode=True), encoding="utf-8")
                    os.replace(tmp_yaml, yaml_path)
                except Exception:
                    tmp_yaml.unlink(missing_ok=True)
                    shutil.rmtree(yaml_path.parent, ignore_errors=True)
                    raise
                finally:
                    tmp_yaml.unlink(missing_ok=True)

            self.geosuite_cancel(upload_id, surface_uid if surface_uid else None)
        return {
            "project": yaml_path.parent.name,
            "scenario": yaml_path.stem,
            "title": project_name,
            "file_name": entry.get("original_name"),
            "summary": summary,
        }

    def create_project(self, spec: dict) -> dict:
        from ..config import ProjectConfig
        from . import onboard

        slug, cfg = onboard.build_project(spec)
        target = onboard.write_project(self.projects_dir, slug, cfg)
        try:
            ProjectConfig.from_yaml(str(target))
            for label, rel in (("block model", cfg["block_model"]["path"]), ("surface", (cfg.get("surface") or {}).get("path"))):
                if rel and not (target.parent / rel).exists():
                    raise ValueError(f"{label} belum diunggah: {rel}")
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return {"project": slug, "scenario": "project"}

    def prepare_quick_sample(self, source_project: str, target_project: str) -> dict:
        """Copy a bundled/existing project's block model (& surface) into a quick project folder and return inspect + defaults."""
        from . import onboard

        files = self.scenario_files(source_project)
        if not files:
            raise FileNotFoundError(f"proyek sumber tidak memiliki skenario: {source_project}")
        scen = "project" if any(f.stem == "project" for f in files) else files[0].stem
        raw, yml = self.load_raw(source_project, scen)
        bm_cfg = raw.get("block_model") or {}
        bm_src = self._inside(yml.parent / bm_cfg["path"])
        slug = onboard.slugify(target_project)
        dest_data = self._inside(self.projects_dir / slug / "data")
        dest_data.mkdir(parents=True, exist_ok=True)
        bm_dest = dest_data / onboard.safe_name(bm_src.name)
        shutil.copy2(bm_src, bm_dest)
        bm_info = onboard.inspect_file(bm_dest)

        surf_payload = None
        surf_cfg = raw.get("surface") or {}
        if surf_cfg.get("path"):
            surf_src = self._inside(yml.parent / surf_cfg["path"])
            if surf_src.exists():
                surf_dest = dest_data / onboard.safe_name(surf_src.name)
                shutil.copy2(surf_src, surf_dest)
                surf_info = onboard.inspect_file(surf_dest)
                surf_payload = {"file": surf_dest.name, "info": surf_info, "format": surf_info.get("format", surf_cfg.get("format", "dxf"))}
                if surf_payload["format"] == "csv":
                    surf_payload["map"] = {k: surf_cfg.get(k, "") for k in ("x_col", "y_col", "z_col")}

        eco = raw.get("economics") or {}
        sched = raw.get("schedule") or {}
        slope = raw.get("slope") or {}
        design = raw.get("design") or {}
        defaults = {
            "block_model": {k: bm_cfg.get(k) for k in ("x_col", "y_col", "z_col", "dx", "dy", "dz", "density", "density_col", "domain_col", "class_col", "include_classes", "ore_domains") if bm_cfg.get(k) is not None},
            "economics": {
                "grade_basis": eco.get("grade_basis", "mass_percent"),
                "mining_recovery": eco.get("mining_recovery", 1),
                "dilution": eco.get("dilution", 0),
                "royalty_rate": eco.get("royalty_rate", 0),
                "mining_cost_per_tonne": eco.get("mining_cost_per_tonne", ""),
                "processing_cost_per_tonne": eco.get("processing_cost_per_tonne", 0),
                "products": eco.get("products") or [],
            },
            "slope_angle": slope.get("overall_angle_deg", 45),
            "capacity": sched.get("ore_capacity") or "",
            "periods": sched.get("periods") or "",
            "discount_rate": sched.get("discount_rate", 0.1),
            "bench_height": design.get("bench_height") or bm_cfg.get("dz") or "",
            "bench_face_angle": design.get("bench_face_angle_deg", 65),
        }
        return {"project": slug, "file": bm_dest.name, "inspect": bm_info, "surface": surf_payload, "defaults": defaults}

    # ── sections ──
    def section(self, project: str, scenario: str, p1: tuple[float, float], p2: tuple[float, float], layers: list[str]) -> dict:
        with self._promote_lock:
            self.read_results(project, scenario, require_current=True)
            out_dir, name = self.output_dir(project, scenario)
            data = np.load(out_dir / f"{name}_surfaces.npz")
            xs, ys = data["xs"].astype(float), data["ys"].astype(float)
            cell = float(xs[1] - xs[0])
            coords = (*p1, *p2)
            if not np.isfinite(coords).all():
                raise ValueError("section coordinates must be finite")
            length = float(np.hypot(p2[0] - p1[0], p2[1] - p1[1]))
            if not np.isfinite(length) or length / cell > 4095:
                raise ValueError("section is too long; use endpoints within 4,095 cells")
            n = max(2, int(length / cell) + 1)
            px = np.linspace(p1[0], p2[0], n)
            py = np.linspace(p1[1], p2[1], n)
            ix = (px - xs[0]) / cell
            iy = (py - ys[0]) / cell

            def sample(a: np.ndarray) -> list:
                a = a.astype(float)
                valid = np.isfinite(a)
                filled = np.where(valid, a, 0.0)
                v = map_coordinates(filled, [ix, iy], order=1, mode="nearest")
                w = map_coordinates(valid.astype(float), [ix, iy], order=1, mode="nearest")
                out = np.where(w > 0.99, v, np.nan)
                return [None if not np.isfinite(t) else round(float(t), 2) for t in out]

            series = {"topo": sample(data["topo"]), "optimiser": sample(data["optimiser"])}
            for layer in layers:
                if layer in data.files:
                    series[layer] = sample(data[layer])
            return {"distance": [round(float(d), 2) for d in np.linspace(0, length, n)], "length": length,
                    "cell": cell, "series": series, "available": [f for f in data.files if f not in ("xs", "ys")]}

    # ── package ──
    def package(self, project: str, scenario: str, only: list[str] | None = None) -> bytes:
        with self._promote_lock:
            out_dir, name = self.output_dir(project, scenario)
            self.read_results(project, scenario, require_current=True)
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
                for f in sorted(out_dir.glob(f"{name}_*")):
                    if f.suffix in (".npz",) or (only and f.name not in only):
                        continue
                    zf.write(f, f.name)
            return buffer.getvalue()


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "PitOptUI/0.4"

        def log_message(self, fmt, *args):            # quiet
            pass

        # ── helpers ──
        def _guard(self) -> bool:
            """Refuse requests a browser page on another site could send to this local server.

            The server has no login, so anything that can reach it can rename or delete projects. Two checks stop
            other websites from doing that: the Host header must be this machine (blocks DNS rebinding), and a
            state-changing request must carry a header only our own pages add (a cross-site page cannot send it
            without a CORS preflight, and the server never answers one), with a matching Origin when the browser
            sends one. Behind a reverse proxy, app.extra_hosts adds the public hostname(s) the proxy forwards as
            Host — the process still only binds to 127.0.0.1, so it's reachable solely through that proxy."""
            port = self.server.server_address[1]
            allowed = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"} | app.extra_hosts
            if (self.headers.get("Host") or "") not in allowed:
                self._json({"error": "dilarang: host tidak dikenal"}, 403)
                return False
            if self.command == "POST":
                origin = self.headers.get("Origin")
                if origin and origin.split("://", 1)[-1] not in allowed:
                    self._json({"error": "dilarang: asal permintaan tidak dikenal"}, 403)
                    return False
                if self.headers.get("X-PitOpt") != "1" or self.headers.get("Sec-Fetch-Site") == "cross-site":
                    self._json({"error": "dilarang: permintaan tidak berasal dari aplikasi"}, 403)
                    return False
            return True

        def _json(self, payload, status: int = 200) -> None:
            body = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _file(self, path: Path, download: str | None = None) -> None:
            if not path.is_file():
                self._json({"error": "tidak ditemukan"}, 404)
                return
            ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            if path.suffix == ".woff2":
                ctype = "font/woff2"
            size = path.stat().st_size
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(size))
            if download:
                self.send_header("Content-Disposition", f'attachment; filename="{download}"')
            elif path.name in ("plotly.min.js", "three.min.js") or path.suffix in (".woff2", ".webp"):
                self.send_header("Cache-Control", "public, max-age=604800")  # large, versioned-by-release assets
            elif path.suffix in (".css", ".js", ".html"):
                self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            if self.command == "HEAD":
                return
            with open(path, "rb") as f:
                while chunk := f.read(1 << 16):
                    self.wfile.write(chunk)

        def _body(self, limit: int = MAX_JSON_BODY) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length < 0:
                raise ValueError("Content-Length tidak valid")
            if length > limit:
                raise ValueError(f"JSON body must be at most {limit // 1024} KiB")
            def invalid_constant(value):
                raise ValueError(f"non-finite JSON value: {value}")
            body = json.loads(self.rfile.read(length) or b"{}", parse_constant=invalid_constant)
            if not isinstance(body, dict):
                raise ValueError("JSON body must be an object")
            return body

        def _upload(self, q: dict) -> dict:
            """Stream the request body to projects/<slug>/data/<file> (CSV block model or DXF/CSV topography)."""
            from . import onboard

            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                raise ValueError(f"ukuran berkas harus 1 B – {MAX_UPLOAD // 2**30} GB")
            if length > MAX_UPLOAD:
                raise PayloadTooLarge(f"ukuran berkas harus 1 B – {MAX_UPLOAD // 2**30} GB")
            slug = onboard.slugify(q["project"])
            if slug in app.demo_projects:
                raise PermissionError(f"proyek contoh '{slug}' dilindungi dari unggahan timpa")
            name = onboard.safe_name(q["name"])
            proj_dir = app._inside(app.projects_dir / slug)
            folder = app._inside(proj_dir / "data", base=proj_dir)
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / name
            if target.is_symlink():
                raise PermissionError(f"symlink tidak diizinkan: {target.name}")
            left = length
            # Validate a complete staged upload before replacing a valid source.
            # Close the temporary file before inspecting/renaming so Windows never hits WinError 32.
            staged_file = tempfile.NamedTemporaryFile(dir=folder, suffix=target.suffix, delete=False)
            staged = Path(staged_file.name)
            try:
                with staged_file as f:
                    while left:
                        chunk = self.rfile.read(min(1 << 20, left))
                        if not chunk:
                            raise ValueError("unggahan terputus")
                        f.write(chunk)
                        left -= len(chunk)
                    f.flush()
                    os.fsync(f.fileno())
                info = onboard.inspect_file(staged)
                json.dumps(info, allow_nan=False)  # reject unusable inspection metadata before replacement
                staged.replace(target)
            finally:
                staged.unlink(missing_ok=True)
            return {"file": target.name, "bytes": target.stat().st_size, "inspect": info}

        def _geosuite_upload(self, q: dict) -> dict:
            from ..geosuite_handoff import is_geosuite_audit_csv, preview_geosuite
            from . import onboard

            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                raise ValueError(f"ukuran berkas harus 1 B – {MAX_UPLOAD // 2**30} GB")
            if length > MAX_UPLOAD:
                raise PayloadTooLarge(f"ukuran berkas harus 1 B – {MAX_UPLOAD // 2**30} GB")
            original = onboard.safe_name(q.get("name", "model.csv"))
            suffix = Path(original).suffix.lower()
            if suffix not in {".csv", ".dxf"}:
                raise ValueError("hanya berkas .csv atau .dxf yang didukung")
            app._geosuite_staging.mkdir(parents=True, exist_ok=True)
            uid = uuid.uuid4().hex
            staged_dir = app._inside(app._geosuite_staging / uid, base=app._geosuite_staging)
            staged_dir.mkdir(parents=True, exist_ok=True)
            staged = app._inside(staged_dir / original, base=staged_dir)
            left = length
            try:
                with staged.open("wb") as f:
                    while left:
                        chunk = self.rfile.read(min(1 << 20, left))
                        if not chunk:
                            raise ValueError("unggahan terputus")
                        f.write(chunk)
                        left -= len(chunk)
                    f.flush()
                    os.fsync(f.fileno())
                is_audit = suffix == ".csv" and is_geosuite_audit_csv(staged)
                preview = preview_geosuite(staged) if is_audit else None
                if preview is not None:
                    json.dumps(preview, allow_nan=False)
                size_bytes = staged.stat().st_size
            except Exception:
                shutil.rmtree(staged_dir, ignore_errors=True)
                raise
            if not is_audit and q.get("kind") != "surface":
                shutil.rmtree(staged_dir, ignore_errors=True)
                return {
                    "upload_id": None,
                    "file_name": original,
                    "bytes": size_bytes,
                    "is_geosuite_audit": False,
                    "preview": None,
                }
            with app.lock:
                app._geosuite_uploads[uid] = {
                    "path": str(staged),
                    "dir": str(staged_dir),
                    "original_name": original,
                    "created_at": time.time(),
                }
            return {
                "upload_id": uid,
                "file_name": original,
                "bytes": size_bytes,
                "is_geosuite_audit": is_audit,
                "preview": preview,
            }

        def _design_get(self, route: str, q: dict):
            d, project, scenario = app.design, q.get("project", ""), q.get("scenario", "")
            if route == "job":
                return d.job(q.get("id", ""), int(q.get("since", 0)))
            with app._promote_lock:
                if route == "blocks":
                    return d.block_card(project, scenario)
                if route == "result":
                    return d.result(project, scenario)
                if route == "plan":
                    return d.plan(project, scenario, float(q["rl"]) if "rl" in q else None)
                if route == "section":
                    return d.section(project, scenario, (float(q["x1"]), float(q["y1"])), (float(q["x2"]), float(q["y2"])))
            raise KeyError(f"rute desain tidak dikenal: {route}")

        @staticmethod
        def _validate_loopback_ai_url(raw_url: str) -> str:
            parsed = urlparse(str(raw_url or "").strip())
            if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost"):
                raise ValueError("proxy AI lokal hanya mengizinkan endpoint loopback http://127.0.0.1 atau http://localhost")
            if parsed.username or parsed.password:
                raise ValueError("URL endpoint tidak boleh memuat kredensial")
            return parsed.geturl()

        def _ai_local_models(self, base_url: str) -> dict:
            import urllib.error
            import urllib.request

            base = self._validate_loopback_ai_url(base_url).rstrip("/")
            models: list[str] = []
            for suffix in ("/api/tags", "/v1/models"):
                try:
                    req = urllib.request.Request(base + suffix, method="GET")
                    with urllib.request.urlopen(req, timeout=3) as resp:
                        data = json.loads(resp.read().decode("utf-8", errors="replace"))
                    if isinstance(data, dict) and isinstance(data.get("models"), list):
                        models.extend(str(m.get("name")) for m in data["models"] if isinstance(m, dict) and m.get("name"))
                    elif isinstance(data, dict) and isinstance(data.get("data"), list):
                        models.extend(str(m.get("id")) for m in data["data"] if isinstance(m, dict) and m.get("id"))
                    if models:
                        break
                except (urllib.error.URLError, OSError, ValueError):
                    continue
            return {"ok": True, "base": base, "models": list(dict.fromkeys(models))}

        def _ai_local_chat(self, body: dict) -> dict:
            import urllib.error
            import urllib.request

            endpoint = self._validate_loopback_ai_url(body.get("endpoint", ""))
            payload = body.get("payload")
            if not isinstance(payload, dict):
                raise ValueError("payload chat harus berupa objek JSON")
            headers = {"Content-Type": "application/json"}
            api_key = str(body.get("api_key") or "").strip()
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"

            class _NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, req, fp, code, msg, headers, newurl):
                    raise urllib.error.HTTPError(req.full_url, code, "Redirect blocked by local AI bridge", headers, fp)

            opener = urllib.request.build_opener(_NoRedirect())
            req = urllib.request.Request(
                endpoint,
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            try:
                with opener.open(req, timeout=60) as resp:
                    return json.loads(resp.read().decode("utf-8", errors="replace"))
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")[:200]
                raise ValueError(f"HTTP {exc.code}: {detail}") from None

        def _design_post(self, route: str, body: dict):
            d, project, scenario = app.design, body.get("project", ""), body.get("scenario", "")
            if app.demo_mode and route in ("state", "run"):
                params = body.get("params") or {}
                if not isinstance(params, dict) or len(params) > 64:
                    raise ValueError("demo parameters must be an object with at most 64 fields")
                def bounded(value, key=""):
                    if isinstance(value, dict):
                        for k, v in value.items():
                            bounded(v, str(k))
                    elif isinstance(value, list):
                        if len(value) > 16:
                            raise ValueError("demo lists are limited to 16 items")
                        for item in value:
                            bounded(item, key)
                    elif isinstance(value, (int, float)) and not isinstance(value, bool):
                        if not math.isfinite(value) or abs(value) > 100000:
                            raise ValueError("demo numeric parameters are out of range")
                        if "angle" in key or key.endswith(("ira_max_deg", "osa_max_deg")):
                            if not 5 <= value <= 85:
                                raise ValueError("demo angles must be between 5 and 85 degrees")
                    elif isinstance(value, str) and len(value) > 256:
                        raise ValueError("demo text parameters are too long")
                for k, v in params.items():
                    bounded(v, k)
            if route == "cancel":
                job = d.cancel(body["id"])
                return {"id": job.id, "status": job.status}
            with app._promote_lock:
                if route == "state":
                    return d.state(project, scenario, body.get("params"))
                if route == "run":
                    job = d.start(project, scenario, body.get("params"))
                    return {"job": job.id}
                if route == "export":
                    return {"files": d.export(project, scenario, body.get("kinds"))}
            raise KeyError(f"rute desain tidak dikenal: {route}")

        # ── routes ──
        def do_HEAD(self):                           # noqa: N802
            return self.do_GET()

        def do_GET(self):                            # noqa: N802
            if not self._guard():
                return
            url = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            try:
                if url.path == "/api/meta":
                    return self._json({"demo": app.demo_mode, "repo_url": DEMO_REPO_URL, "version": __import__("pitopt").__version__,
                                       "default_project": os.environ.get("PITOPT_DEFAULT_PROJECT") or (next((n for n in ("openpit_gold", "porphyry_synthetic") if (app.projects_dir / n).is_dir()), None) if app.demo_mode else None)})
                if app.demo_mode and q.get("project") and q["project"] not in app.demo_projects:
                    return self._json({"error": "proyek tidak tersedia di demo publik"}, 404)
                if app.demo_mode and url.path in {"/api/package", "/api/delete-preview", "/api/inspect", "/api/uniques", "/api/ai/local/models", "/api/mcp/status", "/api/mcp/poll"}:
                    return self._json({"error": "endpoint dinonaktifkan di demo publik"}, 403)
                if url.path == "/api/mcp/status":
                    return self._json(app.mcp.status(include_token=False))
                if url.path == "/api/mcp/poll":
                    cid = str(q.get("client_id") or "ui-default")[:64]
                    wait_t = min(15.0, max(0.05, float(q.get("timeout", "2.0"))))
                    return self._json(app.mcp.poll_bridge(cid, timeout=wait_t))
                if url.path == "/api/ai/local/models":
                    return self._json(self._ai_local_models(q.get("base", "http://127.0.0.1:11434")))
                if url.path == "/api/datasets":
                    from ..io.datasets import list_orebit_datasets

                    return self._json({"datasets": list_orebit_datasets(app.projects_dir)})
                if url.path == "/api/projects":
                    return self._json(app.list_projects())
                if url.path == "/api/results":
                    doc = app.read_results(q["project"], q["scenario"])
                    # 3D grids are ~97% of the payload; the 3D view fetches them lazily from /api/grids3d.
                    doc["has_grids3d"] = bool(doc.pop("grids3d", None))
                    return self._json(doc)
                if url.path == "/api/grids3d":
                    g = app.read_results(q["project"], q["scenario"]).get("grids3d")
                    if g:  # whole-metre elevations are plenty for the 3D view and cut the payload by ~30%
                        rnd = lambda m: [[None if v is None else round(v) for v in row] for row in m]  # noqa: E731
                        g = {**g, "topo": rnd(g["topo"]), "layers": {k: rnd(v) for k, v in g["layers"].items()}}
                    return self._json(g)
                if url.path == "/api/config":
                    raw, _ = app.load_raw(q["project"], q["scenario"])
                    return self._json({"raw": raw, **app.resolved(q["project"], q["scenario"])})
                if url.path == "/api/job":
                    job = app.jobs.get(q.get("id", ""))
                    if not job:
                        return self._json({"error": "job tidak ditemukan"}, 404)
                    return self._json(job.snapshot(int(q.get("since", 0))))
                if url.path == "/api/current-job":
                    job = app.running
                    return self._json(job.snapshot(int(q.get("since", 0))) if job else None)
                if url.path == "/api/inspect":
                    from . import onboard

                    path = app._inside(app.projects_dir / onboard.slugify(q["project"]) / "data" / onboard.safe_name(q["file"]))
                    return self._json(onboard.inspect_file(path))
                if url.path.startswith("/api/design/"):
                    return self._json(self._design_get(url.path[len("/api/design/"):], q))
                if url.path == "/api/blockmeta":
                    return self._json(app.block_meta(q["project"], q["scenario"]))
                if url.path == "/api/blockslice":
                    return self._json(app.block_slice(q["project"], q["scenario"], q["axis"], int(q["index"]), q["attr"]))
                if url.path == "/api/blocks3d":
                    return self._json(app.blocks3d(q["project"], q["scenario"], q["attr"]))
                if url.path == "/api/delete-preview":
                    return self._json(app.delete_preview(q["project"], q.get("scenario") or None))
                if url.path == "/api/uniques":
                    import pandas as pd

                    from . import onboard

                    path = app._inside(app.projects_dir / onboard.slugify(q["project"]) / "data" / onboard.safe_name(q["file"]))
                    col = pd.read_csv(path, usecols=[q["col"]])[q["col"]].astype(str)
                    counts = col.value_counts()
                    return self._json({"values": [{"value": k, "count": int(v)} for k, v in counts.head(60).items()], "total": int(len(counts))})
                if url.path == "/api/section":
                    layers = [s for s in q.get("layers", "").split(",") if s]
                    return self._json(app.section(
                        q["project"], q["scenario"], (float(q["x1"]), float(q["y1"])), (float(q["x2"]), float(q["y2"])), layers))
                if url.path == "/api/runlog":
                    with app._promote_lock:
                        out_dir, name = app.output_dir(q["project"], q["scenario"])
                        log = out_dir / f"{name}_run.log"
                        return self._json({"log": log.read_text().splitlines() if log.exists() else []})
                if url.path == "/api/download":
                    with app._promote_lock:
                        app.read_results(q["project"], q["scenario"], require_current=True)
                        out_dir, name = app.output_dir(q["project"], q["scenario"])
                        target = app._inside(out_dir / Path(q["file"]).name)
                        return self._file(target, download=target.name)
                if url.path == "/api/package":
                    only = [f for f in q.get("files", "").split(",") if f] or None
                    data = app.package(q["project"], q["scenario"], only)
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Content-Disposition", f'attachment; filename="{q["scenario"]}_paket.zip"')
                    self.end_headers()
                    if self.command != "HEAD":
                        return self.wfile.write(data)
                    return None
                if url.path == "/static/vendor/plotly.min.js":
                    import plotly

                    return self._file(Path(plotly.__file__).parent / "package_data" / "plotly.min.js")
                if url.path == "/":
                    # Public web deployment: product landing page. Local desktop keeps the workspace at "/".
                    return self._file(STATIC / ("landing.html" if app.demo_mode else "index.html"))
                if url.path in ("/index.html", "/demo", "/demo/"):
                    return self._file(STATIC / "index.html")
                if url.path in ("/docs", "/docs/", "/docs/index.html"):
                    return self._file(STATIC / "docs.html")
                if url.path.startswith("/static/"):
                    target = (STATIC / url.path[len("/static/"):]).resolve()
                    if STATIC.resolve() not in target.parents:
                        return self._json({"error": "dilarang"}, 403)
                    return self._file(target)
                return self._json({"error": "tidak ditemukan"}, 404)
            except PayloadTooLarge as exc:
                return self._json({"error": str(exc)}, 413)
            except StaleResults as exc:
                return self._json({"error": str(exc), "status": "stale"}, 409)
            except (KeyError, ValueError) as exc:
                return self._json({"error": f"permintaan tidak valid: {exc}"}, 400)
            except FileNotFoundError as exc:
                return self._json({"error": f"tidak ditemukan: {exc}"}, 404)
            except PermissionError as exc:
                return self._json({"error": str(exc)}, 403)
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as exc:                  # noqa: BLE001 — never leave the browser with an empty reply
                traceback.print_exc()
                return self._json({"error": f"kesalahan server: {type(exc).__name__}: {exc}"}, 500)

        def do_POST(self):                           # noqa: N802
            if not self._guard():
                return
            url = urlparse(self.path)
            if app.demo_mode and url.path not in DEMO_ALLOWED_POSTS:
                return self._json({"error": f"demo publik ini hanya baca untuk fitur ini — clone dan jalankan sendiri: {DEMO_REPO_URL}"}, 403)
            try:
                if url.path == "/api/upload":               # raw body, must not be parsed as JSON
                    return self._json(self._upload({k: v[0] for k, v in parse_qs(url.query).items()}))
                if url.path == "/api/geosuite/upload":
                    return self._json(self._geosuite_upload({k: v[0] for k, v in parse_qs(url.query).items()}))
                body = self._body(8 * 1024 * 1024) if url.path == "/api/mcp/reply" else self._body()
                if url.path == "/api/geosuite/preview":
                    return self._json(app.geosuite_preview(body.get("upload_id", ""), body.get("grade_col")))
                if url.path == "/api/geosuite/profile":
                    return self._json(app.geosuite_profile(body))
                if url.path == "/api/geosuite/handoff/claim":
                    return self._json(app.geosuite_handoff_claim(body.get("token")))
                if url.path == "/api/geosuite/create":
                    return self._json(app.geosuite_create(body))
                if url.path == "/api/geosuite/cancel":
                    return self._json(app.geosuite_cancel(body.get("upload_id"), body.get("surface_upload_id")))
                if app.demo_mode and url.path in {"/api/design/state", "/api/design/run", "/api/design/cancel"}:
                    if url.path != "/api/design/cancel" and body.get("project") not in app.demo_projects:
                        return self._json({"error": "proyek tidak tersedia di demo publik"}, 404)
                    if url.path == "/api/design/cancel":
                        job = app.design.jobs.get(body.get("id", ""))
                        if job is None or job.project not in app.demo_projects:
                            return self._json({"error": "job tidak ditemukan"}, 404)
                if url.path == "/api/run":
                    job = app.start_run(body["project"], body["scenario"], body.get("overrides") or {}, body.get("save_as") or None)
                    return self._json({"job": job.id, "scenario": job.scenario})
                if url.path.startswith("/api/design/"):
                    return self._json(self._design_post(url.path[len("/api/design/"):], body))
                if url.path == "/api/cancel":
                    job = app.cancel_job(body["id"])
                    return self._json({"id": job.id, "status": job.status})
                if url.path == "/api/rename":
                    return self._json(app.rename(body["project"], body.get("scenario") or None, body["name"]))
                if url.path == "/api/delete":
                    return self._json(app.delete(body["project"], body.get("scenario") or None, body.get("confirm", "")))
                if url.path == "/api/reblock":
                    from . import onboard

                    folder = app._inside(app.projects_dir / onboard.slugify(body["project"]) / "data")
                    return self._json(onboard.reblock_file(folder, body))
                if url.path == "/api/create-project":
                    return self._json(app.create_project(body))
                if url.path == "/api/ai/local/chat":
                    return self._json(self._ai_local_chat(body))
                if url.path == "/api/mcp/enable":
                    return self._json(app.mcp.enable())
                if url.path == "/api/mcp/disable":
                    return self._json(app.mcp.disable())
                if url.path == "/api/mcp/rotate":
                    return self._json(app.mcp.rotate_token())
                if url.path == "/api/mcp/reply":
                    ok_replied = app.mcp.reply_bridge(
                        str(body.get("id") or ""),
                        bool(body.get("ok")),
                        result=body.get("result"),
                        error=body.get("error"),
                    )
                    return self._json({"ok": ok_replied})
                if url.path == "/api/datasets/import":
                    from ..io.datasets import install_orebit_dataset

                    return self._json(install_orebit_dataset(str(body.get("id", "")), app.projects_dir))
                if url.path == "/api/quick/ram":
                    from . import onboard

                    return self._json(onboard.estimate_ram(
                        int(body["rows"]), float(body["dx"]), float(body["dy"]), float(body["dz"]),
                        float(body.get("slope_angle", 45)),
                    ))
                if url.path == "/api/quick/sample":
                    return self._json(app.prepare_quick_sample(body["source_project"], body["target_project"]))
                if url.path == "/api/derive":
                    return self._json(app.resolved(body["project"], body["scenario"], body.get("overrides") or {}))
                if url.path == "/api/save":
                    slug = app.save_scenario(body["project"], body["scenario"], body.get("overrides") or {}, body["save_as"])
                    return self._json({"scenario": slug})
                if url.path == "/api/validate":
                    from ..config import ProjectConfig

                    raw, yml = app.load_raw(body["project"], body["scenario"])
                    raw = app._apply(raw, body.get("overrides") or {})
                    tmp = yml.parent / f".validate_{uuid.uuid4().hex[:6]}.yaml"
                    try:
                        tmp.write_text(yaml.safe_dump(raw, sort_keys=False))
                        ProjectConfig.from_yaml(str(tmp))
                    finally:
                        tmp.unlink(missing_ok=True)
                    return self._json({"ok": True})
                return self._json({"error": "tidak ditemukan"}, 404)
            except PayloadTooLarge as exc:
                return self._json({"error": str(exc)}, 413)
            except _GeoSuiteNeedsInput as exc:
                return self._json({"error": str(exc), "questions": exc.questions}, 400)
            except FileExistsError as exc:
                return self._json({"error": str(exc)}, 409)
            except StaleResults as exc:
                return self._json({"error": str(exc)}, 409)
            except RuntimeError as exc:
                return self._json({"error": str(exc)}, 409)
            except (KeyError, ValueError, TypeError) as exc:
                return self._json({"error": str(exc)}, 400)
            except FileNotFoundError as exc:
                return self._json({"error": f"tidak ditemukan: {exc}"}, 404)
            except PermissionError as exc:
                return self._json({"error": str(exc)}, 403)
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as exc:                  # noqa: BLE001 — never leave the browser with an empty reply
                traceback.print_exc()
                return self._json({"error": f"kesalahan server: {type(exc).__name__}: {exc}"}, 500)

    return Handler


class UIServer(ThreadingHTTPServer):
    # The page loads ~45 ES modules at once; the socketserver default backlog of 5 drops some of
    # them on macOS (ERR_SOCKET_NOT_CONNECTED) and the app then hangs on its loading screen.
    request_queue_size = 128


def _advertise_capability(app: App) -> None:
    if app.demo_mode:
        return
    from .. import __version__
    from . import onboard

    try:
        onboard.write_handoff_capability(app.root, __version__)
    except (OSError, PermissionError):
        pass


def make_server(root: Path, host: str = "127.0.0.1", port: int = 8765) -> UIServer:
    app = App(Path(root))
    server = UIServer((host, port), make_handler(app))
    _advertise_capability(app)
    return server


def serve(root: str = ".", port: int = 8765, open_browser: bool = True, public_host: str | None = None,
          demo: bool | None = None) -> None:
    """public_host: comma-separated hostname(s) (no scheme/port) a reverse proxy in front of this
    process forwards as Host — e.g. "pitopt.orebit.id". Falls back to the PITOPT_PUBLIC_HOST env
    var. The process still binds only to 127.0.0.1; this just tells _guard which Host/Origin headers
    the proxy is expected to present.

    demo: read-only public showcase — every POST is refused except the bench-design screens (see
    DEMO_ALLOWED_POSTS), and the front end shows a synthetic-demo disclosure banner. Falls back to
    the PITOPT_DEMO env var (any non-empty value means true)."""
    public_host = public_host or os.environ.get("PITOPT_PUBLIC_HOST", "")
    extra_hosts = frozenset(h.strip() for h in public_host.split(",") if h.strip())
    demo_mode = bool(os.environ.get("PITOPT_DEMO")) if demo is None else demo
    app = App(Path(root), extra_hosts=extra_hosts, demo_mode=demo_mode)
    if not app.projects_dir.is_dir():
        raise SystemExit(f"no projects/ folder under {app.root}")
    server = UIServer(("127.0.0.1", port), make_handler(app))
    _advertise_capability(app)
    url = f"http://127.0.0.1:{port}/"
    print(f"PitOpt UI  {url}   (root {app.root})   Ctrl+C to stop" + ("   [DEMO — read-only]" if demo_mode else ""))
    if open_browser:
        import webbrowser

        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()
