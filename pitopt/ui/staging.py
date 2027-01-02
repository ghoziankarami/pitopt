# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 Orebit (Ghozian Islam Karami)
"""
A run writes into a staging directory and is promoted only when it finishes.

A run that is cancelled or fails part way must leave the previous result
exactly as it was. Writing straight into the results folder cannot promise
that: the results file and the block table are written at different times, so
a run stopped between them leaves a folder that disagrees with itself (the
block table of the new run beside the results document of the old one).

Promotion moves the new files over the old one by one, each an atomic
rename, and the results document last, because that is the file the UI keys
off. Files of the old run that the new run did not write are removed after.
"""
from __future__ import annotations

import json
import os
import shutil
import uuid
from pathlib import Path


def staging_dir(final: Path, token: str) -> Path:
    return final.parent / f".{final.name}.staging-{token}"


def promote(staging: Path, final: Path, name: str, directory: str) -> None:
    """Move a finished run from `staging` into `final`, rolling back replaced/removed files on caught errors.

    `directory` is the value the results document should record for its output folder (it recorded the staging
    path while the run was in progress). OS crashes are outside this guarantee; if rollback itself fails, the
    backup folder is preserved on disk.
    """
    final.mkdir(parents=True, exist_ok=True)
    results = staging / f"{name}_results.json"
    if results.exists():
        doc = json.loads(results.read_text())
        doc.get("params", {}).get("output", {})["directory"] = directory
        results.write_text(json.dumps(doc, separators=(",", ":"), allow_nan=False))

    new = sorted(staging.iterdir(), key=lambda f: f.name == results.name)      # the results document goes last
    written = {entry.name for entry in new}
    stale_files = [
        stale for stale in final.glob(f"{name}_*")
        if stale.name not in written and stale.is_file()
    ]

    backup = final.parent / f".{final.name}.backup-{uuid.uuid4().hex[:10]}"
    backup.mkdir(parents=True, exist_ok=True)
    backed_up: list[tuple[Path, Path]] = []
    created_new: list[Path] = []
    try:
        for entry in new:
            target = final / entry.name
            if target.exists():
                bak = backup / entry.name
                shutil.copy2(target, bak)
                backed_up.append((bak, target))
            else:
                created_new.append(target)
        for stale in stale_files:
            bak = backup / stale.name
            shutil.copy2(stale, bak)
            backed_up.append((bak, stale))
    except Exception:
        shutil.rmtree(backup, ignore_errors=True)
        raise

    try:
        for entry in new:
            os.replace(entry, final / entry.name)
        for stale in stale_files:
            stale.unlink()
    except Exception:
        rollback_ok = True
        for created in created_new:
            try:
                if created.exists():
                    created.unlink()
            except OSError:
                rollback_ok = False
        # Restore results.json last during rollback too, matching the forward ordering.
        for bak, target in sorted(backed_up, key=lambda pair: pair[1].name == results.name):
            try:
                if bak.exists():
                    os.replace(bak, target)
            except OSError:
                rollback_ok = False
        if rollback_ok:
            shutil.rmtree(backup, ignore_errors=True)
        raise

    shutil.rmtree(backup, ignore_errors=True)
    shutil.rmtree(staging, ignore_errors=True)


def discard(staging: Path) -> None:
    shutil.rmtree(staging, ignore_errors=True)
