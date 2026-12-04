# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""Release gate for the desktop app: start the frozen binary and prove a user can work with several datasets.

    python scripts/smoke_app.py --bin .tmp-build/dist/PitOpt.app/Contents/MacOS/PitOpt

Checks, in order: default dataset and seeded results open fresh; every bundled dataset runs with 0 verification
violations; reports/DXF download; a user-uploaded dataset (CSV + DXF, not bundled) goes upload -> project -> run.
Uses a throw-away HOME and a free port, so it never touches ~/PitOpt or a running app.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TIN = ROOT / "projects" / "example_tin"
EXPECTED_PROJECTS = {"openpit_gold", "openpit_nickel", "porphyry_synthetic"}
SEEDED = {("openpit_gold", "project"), ("openpit_gold", "uniform_detail")}
RUNS = [("porphyry_synthetic", "project"), ("openpit_gold", "project"), ("openpit_gold", "uniform_detail")]
failures: list[str] = []


def check(ok: bool, what: str) -> None:
    print(("PASS " if ok else "FAIL ") + what, flush=True)
    if not ok:
        failures.append(what)


def call(base: str, path: str, data=None, ctype: str = "application/json"):
    headers = {"Origin": base, "X-PitOpt": "1"}
    body = None
    if data is not None:
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        headers["Content-Type"] = ctype
    req = urllib.request.Request(base + path, data=body, headers=headers, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return r.read()
    except urllib.error.HTTPError as exc:
        raise AssertionError(f"{exc.code} {path}: {exc.read().decode(errors='replace')[:300]}") from None


def get_json(base: str, path: str, data=None):
    return json.loads(call(base, path, data))


def run_job(base: str, project: str, scenario: str, timeout: int = 900) -> dict:
    job = get_json(base, "/api/run", {"project": project, "scenario": scenario, "overrides": {}})
    end = time.time() + timeout
    while time.time() < end:
        snap = get_json(base, f"/api/job?id={job['job']}")
        if snap["status"] not in ("running", "queued"):
            return snap
        time.sleep(2)
    return {"status": "timeout"}


def design_job(base: str, project: str, scenario: str, params: dict | None = None, timeout: int = 600) -> dict:
    job = get_json(base, "/api/design/run", {"project": project, "scenario": scenario, "params": params or {}})
    end = time.time() + timeout
    while time.time() < end:
        snap = get_json(base, f"/api/design/job?id={job['job']}")
        if snap["status"] not in ("running", "queued"):
            return snap
        time.sleep(1)
    return {"status": "timeout"}


def violations(base: str, project: str, scenario: str) -> list:
    v = get_json(base, f"/api/results?project={project}&scenario={scenario}")["verification"]
    return [v["walls"], v["cone"], v["schedule"]]


def upload_dataset(base: str) -> tuple[str, str]:
    proj = "smoke_upload_tin"
    bm = json.loads(call(base, f"/api/upload?project={proj}&name=example_block_model.csv", (TIN / "example_block_model.csv").read_bytes(), "text/csv"))
    dxf = json.loads(call(base, f"/api/upload?project={proj}&name=example_surface.dxf", (TIN / "example_surface.dxf").read_bytes(), "application/octet-stream"))
    created = get_json(base, "/api/create-project", {
        "title": "Smoke Upload Tin", "slug": proj,
        "block_model": {"file": bm["file"], "x_col": "XC", "y_col": "YC", "z_col": "ZC", "dx": 10.0, "dy": 10.0, "dz": 5.0, "density": 1.8},
        "surface": {"file": dxf["file"], "format": "dxf"},
        "economics": {"grade_basis": "mass_percent", "mining_recovery": 0.95, "dilution": 0.05, "royalty_rate": 0.03,
                      "mining_cost_per_tonne": 2.5, "processing_cost_per_tonne": 9.5,
                      "products": [{"name": "SN", "grade_col": "SN_PCT", "price": 30000.0, "price_unit": "t",
                                    "plant_recovery": 0.85, "selling_cost_per_tonne": 1500.0}]},
        "slope_angle": 38.0, "capacity": 250000.0, "discount_rate": 0.10, "bench_height": 5.0, "bench_face_angle": 65.0,
        "touched": ["slope_angle", "capacity", "mining_cost_per_tonne"]})
    return created["project"], created["scenario"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bin", required=True, type=Path)
    ap.add_argument("--skip-runs", action="store_true", help="only check startup, seeded results and upload (fast)")
    args = ap.parse_args()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    home = tempfile.mkdtemp(prefix="pitopt-smoke-")
    env = {**os.environ, "HOME": home, "USERPROFILE": home, "PITOPT_PORT": str(port), "PITOPT_NO_BROWSER": "1"}
    env.pop("PITOPT_SKIP_MEMORY_CHECK", None)  # the memory guard must pass on its own
    log = open(Path(home) / "app.log", "w")
    proc = subprocess.Popen([str(args.bin)], env=env, stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(90):
            try:
                meta = get_json(base, "/api/meta")
                break
            except Exception:
                time.sleep(2)
        else:
            print("app did not start:\n" + Path(home, "app.log").read_text()[-2000:])
            return 1
        check(meta["default_project"] == "openpit_gold", "default dataset is openpit_gold")
        projects = {p["id"]: p for p in get_json(base, "/api/projects")}
        check(set(projects) == EXPECTED_PROJECTS, f"bundled datasets {sorted(projects)} (no example_tin)")
        for project, scenario in SEEDED:
            sc = {x["id"]: x for x in projects[project]["scenarios"]}.get(scenario, {})
            check(bool(sc.get("has_results")) and sc.get("freshness", {}).get("status") == "current",
                  f"{project}/{scenario} opens with current results")
        check(call(base, "/").startswith(b"<!doctype html>") or b"<html" in call(base, "/")[:200].lower(), "UI page served")
        if not args.skip_runs:
            for project, scenario in RUNS:
                snap = run_job(base, project, scenario)
                check(snap["status"] == "done", f"run {project}/{scenario} -> {snap['status']} {(snap.get('error') or '')[:160]}")
                if snap["status"] == "done":
                    check(violations(base, project, scenario) == [0, 0, 0], f"{project}/{scenario} verification 0/0/0")
            for name, magic in (("openpit_gold_report.xlsx", b"PK"), ("openpit_gold_report.pdf", b"%PDF"), ("openpit_gold_pit_shell.dxf", b"")):
                data = call(base, f"/api/download?project=openpit_gold&scenario=project&file={name}")
                check(len(data) > 1000 and data.startswith(magic), f"download {name} ({len(data)} B)")
            for project, scenario in RUNS:
                snap = design_job(base, project, scenario)
                check(snap["status"] == "done", f"detailed design {project}/{scenario} -> {snap['status']} {(snap.get('error') or '')[:160]}")
        proj, scen = upload_dataset(base)
        snap = run_job(base, proj, scen)
        check(snap["status"] == "done", f"uploaded dataset {proj}/{scen} runs -> {snap['status']} {(snap.get('error') or '')[:160]}")
        if snap["status"] == "done":
            check(violations(base, proj, scen) == [0, 0, 0], "uploaded dataset verification 0/0/0")
            snap = design_job(base, proj, scen, {"ramp.truck_width_m": 6.5})  # the wizard leaves the ramp truck width to the user
            check(snap["status"] == "done", f"detailed design uploaded dataset -> {snap['status']} {(snap.get('error') or '')[:160]}")
    except Exception as exc:  # noqa: BLE001 — a smoke test reports, never hides
        check(False, f"unexpected {type(exc).__name__}: {exc}")
    finally:
        proc.terminate()
        try:
            proc.wait(15)
        except subprocess.TimeoutExpired:
            proc.kill()
    print(f"\n{'ALL PASS' if not failures else str(len(failures)) + ' FAILED'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
