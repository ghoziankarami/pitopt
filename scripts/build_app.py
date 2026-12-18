# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""Build the standalone desktop app (PyInstaller, onedir) and package it for release.

    python scripts/build_app.py --label macos-arm64

Produces:
- macOS: `dist/PitOpt-<label>.dmg` (app + Applications symlink) and `dist/PitOpt-<label>.zip`
- Windows: `dist/PitOpt-Setup-<label>.exe` (when Inno Setup `ISCC.exe` is available) and `dist/PitOpt-<label>.zip`

The scientific engine sources are bundled as data because the run fingerprint hashes them.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENGINE_DATA = [("pitopt/core", "pitopt/core"), ("pitopt/config.py", "pitopt"),
               ("pitopt/pipeline.py", "pitopt"), ("pitopt/io/blockmodel.py", "pitopt/io")]
PROJECTS = ["openpit_gold", "openpit_nickel", "porphyry_synthetic"]
MAX_SEED_BYTES = 3_000_000  # precomputed results ship, bulky exports (DXF per period, blocks CSV, 3D HTML) are regenerated on demand


def _app_version() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'^version\s*=\s*"([^"]+)"', text, flags=re.M)
    return m.group(1) if m else "1.0.0"


def _ensure_datasets() -> None:
    if not (ROOT / "projects/porphyry_synthetic/data/porphyry_blocks.csv").exists():
        subprocess.run([sys.executable, "scripts/make_synthetic_deposit.py", "--nx", "60", "--ny", "60", "--nz", "28"], cwd=ROOT, check=True)
    from pitopt.io.datasets import install_orebit_dataset

    for ds_id in ("openpit_gold", "openpit_nickel"):
        if not (ROOT / "projects" / ds_id / "data" / "block_model.csv").exists():
            install_orebit_dataset(ds_id, ROOT / "projects", allow_remote=True)


def stage(name: str, stage_root: Path, with_results: bool) -> Path:
    """Copy a project to `stage_root` with a project-local output folder (so a seeded copy and its upgrade backup
    never share outputs), optionally run every scenario and keep the small result files so the app opens with results."""
    dest = stage_root / name
    shutil.copytree(ROOT / "projects" / name, dest, ignore=shutil.ignore_patterns("outputs", "out", "__pycache__"))
    for yml in sorted(dest.glob("*.yaml")):
        text = yml.read_text(encoding="utf-8")
        local = re.sub(r"^(\s+directory:\s*)\S+\s*$", r"\1outputs", text, flags=re.M)
        assert local.count("directory: outputs") == text.count("directory:"), yml
        yml.write_text(local, encoding="utf-8")
        if with_results:
            subprocess.run([sys.executable, "-m", "pitopt", "run", "--config", str(yml)], cwd=dest,
                           env={**os.environ, "PITOPT_SKIP_MEMORY_CHECK": "1", "PYTHONPATH": str(ROOT)},  # same engine bytes as bundled
                           check=True, stdout=subprocess.DEVNULL)
    if (dest / "outputs").is_dir():
        for big in (f for f in (dest / "outputs").glob("*") if f.is_file() and f.stat().st_size > MAX_SEED_BYTES):
            big.unlink()
    return dest


def build_dmg(app_path: Path, dmg_path: Path) -> None:
    """Pack the signed app in a drag-to-Applications disk image."""
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app_path)], check=True)
    with tempfile.TemporaryDirectory(prefix="pitopt-dmg-") as tmp:
        stage_dir = Path(tmp)
        shutil.copytree(app_path, stage_dir / app_path.name, symlinks=True)
        (stage_dir / "Applications").symlink_to("/Applications")
        if dmg_path.exists():
            dmg_path.unlink()
        subprocess.run(
            ["hdiutil", "create", "-volname", "PitOpt", "-srcfolder", str(stage_dir), "-ov", "-format", "UDZO", str(dmg_path)],
            check=True,
        )


def find_iscc() -> str | None:
    found = shutil.which("ISCC") or shutil.which("iscc")
    if found:
        return found
    for candidate in (
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--label", required=True, help="platform label used in the artifact name, e.g. windows-x64")
    ap.add_argument("--out", type=Path, default=ROOT / ".tmp-build")
    args = ap.parse_args()
    _ensure_datasets()
    sep = os.pathsep  # ';' on Windows, ':' elsewhere
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--windowed", "--name", "PitOpt",
           "--osx-bundle-identifier", "id.orebit.pitopt", "--paths", str(ROOT),
           "--distpath", str(args.out / "dist"), "--workpath", str(args.out / "work"), "--specpath", str(args.out),
           "--collect-submodules", "pitopt", "--exclude-module", "tkinter", "--exclude-module", "pytest",
           "--exclude-module", "IPython"]
    icon_file = ROOT / "assets" / "icons" / ("PitOpt.icns" if sys.platform == "darwin" else "PitOpt.ico")
    if icon_file.is_file():
        cmd += ["--icon", str(icon_file)]
    identity = os.environ.get("MACOS_SIGN_IDENTITY") if sys.platform == "darwin" else None
    if identity:
        cmd += ["--codesign-identity", identity]
    if importlib.util.find_spec("webview") is not None:
        cmd += ["--collect-submodules", "webview", "--collect-data", "webview"]
        if sys.platform == "darwin":
            for mod in ("objc", "Cocoa", "AppKit", "Foundation", "WebKit", "Quartz", "Security", "UniformTypeIdentifiers"):
                if importlib.util.find_spec(mod) is not None:
                    cmd += ["--hidden-import", mod]
    for pkg in ("pitopt", "plotly", "matplotlib", "ezdxf"):
        cmd += ["--collect-data", pkg]
    for src, dst in ENGINE_DATA:
        cmd += ["--add-data", f"{ROOT / src}{sep}{dst}"]
    stage_root = Path(tempfile.mkdtemp(prefix="pitopt-stage-"))
    # seed id = project sources + engine (not run outputs, which carry timestamps): same inputs, same id, no re-seed
    seed = hashlib.sha256()
    for src, _ in ENGINE_DATA:
        for f in sorted((ROOT / src).rglob("*.py")) if (ROOT / src).is_dir() else [ROOT / src]:
            seed.update(f.read_bytes().replace(b"\r\n", b"\n"))
    for name in PROJECTS:
        src = stage(name, stage_root, with_results=name == "openpit_gold")
        cmd += ["--add-data", f"{src}{sep}projects/{name}"]
        seed.update(name.encode())
        source = ROOT / "projects" / name
        for f in sorted(x for x in source.rglob("*") if x.is_file() and "outputs" not in x.relative_to(source).parts):
            seed.update(f.relative_to(source).as_posix().encode())
            seed.update(f.read_bytes().replace(b"\r\n", b"\n"))
    (stage_root / "seed_id.txt").write_text(seed.hexdigest()[:12] + "\n", encoding="utf-8")
    cmd += ["--add-data", f"{stage_root / 'seed_id.txt'}{sep}."]
    cmd.append(str(ROOT / "scripts/pitopt_app.py"))
    subprocess.run(cmd, cwd=ROOT, check=True)
    dist = args.out / "dist"
    target = dist / ("PitOpt.app" if sys.platform == "darwin" else "PitOpt")
    assert target.exists(), target
    base = ROOT / "dist" / f"PitOpt-{args.label}"
    (ROOT / "dist").mkdir(exist_ok=True)
    if sys.platform == "darwin":  # ditto keeps symlinks/permissions inside the .app
        dmg_path = Path(f"{base}.dmg")
        build_dmg(target, dmg_path)
        print(f"built {dmg_path}")
        subprocess.run(["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(target), f"{base}.zip"], check=True)
    else:
        shutil.make_archive(str(base), "zip", root_dir=dist, base_dir="PitOpt")
        iscc = find_iscc()
        iss = ROOT / "scripts" / "pitopt_installer.iss"
        if iscc and iss.is_file():
            setup_base = f"PitOpt-Setup-{args.label}"
            subprocess.run(
                [
                    iscc,
                    f"/DAppVersion={_app_version()}",
                    f"/DSourceDir={target}",
                    f"/DOutputDir={ROOT / 'dist'}",
                    f"/DOutputBase={setup_base}",
                    str(iss),
                ],
                check=True,
            )
            print(f"built {ROOT / 'dist' / (setup_base + '.exe')}")
    print(f"built {base}.zip")
    return 0


if __name__ == "__main__":
    sys.exit(main())
