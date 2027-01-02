# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""Frozen-app entry point: seed ~/PitOpt with the bundled example projects, then start the local UI.

- Seeded projects carry a `.pitopt-seed` marker. When a newer app bundles a different seed, the old copy is moved
  to `~/PitOpt/backups/<name>-<old id>` (never deleted, outside projects/ so it is not listed or run) and the new
  one is copied in, so bundled results stay current.
- A windowed build has no console: stdout/stderr go to ~/PitOpt/app.log.
- When `pywebview` is installed (and neither `--browser`, `PITOPT_USE_BROWSER`, nor `PITOPT_NO_BROWSER` is set),
  PitOpt opens in a native desktop window (WKWebView on macOS, WebView2 on Windows) and shuts down the local
  HTTP server cleanly when the window closes.
- If PitOpt already answers on the port, the existing instance is opened instead of starting a second server;
  if something else holds the port, a free one is used.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

SEED_MARKER = ".pitopt-seed"


def bundle_dir() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


def seed_projects(bundle: Path, root: Path) -> list[str]:
    """Copy bundled projects into root/projects; refresh a copy whose seed id differs. Returns messages."""
    seed_id = (bundle / "seed_id.txt").read_text().strip() if (bundle / "seed_id.txt").is_file() else "dev"
    projects = root / "projects"
    projects.mkdir(parents=True, exist_ok=True)
    notes = []
    for src in sorted(p for p in (bundle / "projects").glob("*") if p.is_dir()):
        dst = projects / src.name
        marker = dst / SEED_MARKER
        if dst.exists():
            old = marker.read_text().strip() if marker.is_file() else "unknown"
            if old == seed_id:
                continue
            backups = root / "backups"
            backups.mkdir(exist_ok=True)
            backup = backups / f"{src.name}-{old}"
            n = 1
            while backup.exists():
                backup = backups / f"{src.name}-{old}-{n}"
                n += 1
            shutil.move(str(dst), str(backup))
            notes.append(f"{src.name}: previous copy kept in {backup}")
        shutil.copytree(src, dst)
        (dst / SEED_MARKER).write_text(seed_id + "\n")
    return notes


def pitopt_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/meta", timeout=2) as r:
            return "version" in json.loads(r.read())
    except Exception:
        return False


def port_free(port: int) -> bool:
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_ready(port: int, timeout_s: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if pitopt_running(port):
            return True
        time.sleep(0.15)
    return False


def _open_native_url(url: str) -> int | None:
    """Open an already-running local PitOpt URL inside a native pywebview window."""
    try:
        import webview  # type: ignore[import-not-found]
    except Exception as exc:  # noqa: BLE001
        print(f"native window unavailable (import): {exc!r}")
        return None
    try:
        webview.create_window(
            "PitOpt — Open-Pit Reserve & Mine Planning",
            url,
            width=1360,
            height=860,
            min_size=(960, 640),
            background_color="#18222D",
        )
        webview.start()
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"native window unavailable (start): {exc!r}")
        return None


def _run_native_window(root: Path, port: int) -> int | None:
    """Launch PitOpt inside a native pywebview desktop window. Returns None if pywebview is unavailable."""
    try:
        import webview  # type: ignore[import-not-found]
    except Exception as exc:  # noqa: BLE001
        print(f"native window unavailable (import): {exc!r}")
        return None

    from pitopt.ui.server import make_server

    httpd = make_server(root, "127.0.0.1", port)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        _wait_ready(port, timeout_s=15.0)
        url = f"http://127.0.0.1:{port}/"
        webview.create_window(
            "PitOpt — Open-Pit Reserve & Mine Planning",
            url,
            width=1360,
            height=860,
            min_size=(960, 640),
            background_color="#18222D",
        )
        webview.start()
    except Exception as exc:  # noqa: BLE001
        print(f"native window failed: {exc!r}")
        return None
    finally:
        httpd.shutdown()
        httpd.server_close()
    return 0


def _parse_args(args: list[str]) -> tuple[bool, bool, str | None]:
    """Parse desktop launcher arguments without accepting malformed flag usage."""
    no_browser = bool(os.environ.get("PITOPT_NO_BROWSER"))
    use_browser = bool(os.environ.get("PITOPT_USE_BROWSER"))
    geosuite_import: str | None = None
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--no-browser":
            no_browser = True
        elif arg == "--browser":
            use_browser = True
        elif arg.startswith("-psn_"):
            pass  # macOS LaunchServices process serial number
        elif arg == "--geosuite-import":
            if geosuite_import is not None:
                raise ValueError("duplicate --geosuite-import argument")
            if i + 1 >= len(args) or not args[i + 1] or args[i + 1].startswith("--"):
                raise ValueError("--geosuite-import requires a CSV file path")
            geosuite_import = args[i + 1]
            i += 1
        elif arg.startswith("--geosuite-import="):
            if geosuite_import is not None:
                raise ValueError("duplicate --geosuite-import argument")
            val = arg.split("=", 1)[1]
            if not val:
                raise ValueError("--geosuite-import requires a CSV file path")
            geosuite_import = val
        else:
            raise ValueError(f"Unknown argument: {arg}")
        i += 1
    return no_browser, use_browser, geosuite_import


def run(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    root = Path.home() / "PitOpt"
    root.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None or sys.stderr is None or not sys.stdout.isatty():  # windowed / Finder launch: keep a log
        log = open(root / "app.log", "a", buffering=1, encoding="utf-8")  # noqa: SIM115 — lives for the process
        sys.stdout = sys.stderr = log
    try:
        no_browser, use_browser, geosuite_import = _parse_args(args)
    except ValueError as exc:
        print(f"invalid launcher arguments: {exc}")
        return 2

    from pitopt import __version__
    from pitopt.ui import onboard
    from pitopt.ui.server import MAX_UPLOAD

    try:
        onboard.write_handoff_capability(root, __version__)
    except OSError as exc:
        print(f"capability marker skipped: {exc!r}")

    # Handle --geosuite-import BEFORE already-running branch so active PitOpt receives the staged transfer.
    if geosuite_import is not None:
        try:
            meta = onboard.stage_geosuite_handoff(root, Path(geosuite_import), max_bytes=MAX_UPLOAD)
            print(f"GeoSuite handoff staged: token={meta['token']} file={meta['original_name']}")
        except (OSError, ValueError, PermissionError) as exc:
            print(f"GeoSuite handoff rejected: {exc}")
            return 1

    port = int(os.environ.get("PITOPT_PORT", "8765"))
    if pitopt_running(port):  # before seeding: never move folders a running server has open
        print(f"PitOpt already running on port {port}; opening it")
        if not no_browser:
            url = f"http://127.0.0.1:{port}/"
            if use_browser or _open_native_url(url) is None:
                webbrowser.open(url)
        return 0
    try:
        for note in seed_projects(bundle_dir(), root):
            print(note)
    except OSError as exc:  # a locked folder must not stop the app; the existing copy keeps working
        print(f"seeding skipped: {exc!r}")
    os.environ.setdefault("PITOPT_DEFAULT_PROJECT", "openpit_gold")
    if not port_free(port):
        port = free_port()
    print(f"PitOpt workspace: {root}  port: {port}")

    if not no_browser and not use_browser:
        rc = _run_native_window(root, port)
        if rc is not None:
            return rc

    from pitopt.cli import main

    extra = ["--no-browser"] if no_browser else []
    return main(["ui", "--root", str(root), "--port", str(port), *extra])


if __name__ == "__main__":
    sys.exit(run())
