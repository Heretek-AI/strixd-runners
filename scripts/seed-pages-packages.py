#!/usr/bin/env python3
"""Seed the Pages package directory with one prior release pair per target.

The nightly release of an incremental run contains only the targets it
built. Seeding unchanged packages from the single latest release is
wrong when that release was itself incremental: targets absent from it
would silently disappear from the APT/RPM repository. This helper walks
published releases newest-first and, for each registry target not in
the current build matrix, downloads the newest release that contains
both its ``.deb`` and ``.rpm`` assets into ``PKG_DIR/seed-<id>``.

Inputs (environment or flags):
  PKG_DIR          destination package directory (required)
  RUNNERS_JSON     registry manifest (default: runners.json)
  MATRIX_JSON      current build matrix JSON array (ids skipped)
  RELEASE_LIMIT    max releases scanned (default: 100)
  GH_TOKEN         used by ``gh`` CLI

Target ids are the manifest runner ids plus ``rocm-nightly-gfx1151``
(the ROCm base target). A target with no prior complete pair (new
onboarding target) is reported and skipped; this run's build supplies
it. Diagnostics go to stderr, progress to stdout.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROCM_BASE_TARGET = "rocm-nightly-gfx1151"


def fail(message: str) -> "SystemExit":
    print(f"ERROR: {message}", file=sys.stderr)
    return SystemExit(1)


def run_gh(args: list[str], capture: bool = True) -> str:
    result = subprocess.run(
        ["gh", *args],
        text=True,
        capture_output=capture,
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or "").strip()
        raise RuntimeError(f"gh {' '.join(args[:3])} failed: {detail}")
    return result.stdout if capture else ""


def target_ids(manifest: object) -> list[str]:
    if not isinstance(manifest, dict):
        raise ValueError("runners.json top level must be an object")
    runners = manifest.get("runners")
    if not isinstance(runners, list):
        raise ValueError("runners.json .runners must be an array")
    ids = [ROCM_BASE_TARGET]
    for entry in runners:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            if entry["id"] not in ids:
                ids.append(entry["id"])
    return ids


def parse_matrix(raw: str) -> set[str]:
    if not raw.strip():
        return set()
    data = json.loads(raw)
    if not isinstance(data, list):
        raise ValueError("MATRIX_JSON must be a JSON array")
    return {
        item["id"]
        for item in data
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }


def matching_assets(names: list[str], target_id: str) -> tuple[bool, bool]:
    prefix = f"{target_id}-"
    deb = any(name.startswith(prefix) and name.endswith(".deb") for name in names)
    rpm = any(name.startswith(prefix) and name.endswith(".rpm") for name in names)
    return deb, rpm


def seed(
    pkg_dir: Path,
    manifest_path: Path,
    matrix_raw: str,
    release_limit: int,
) -> list[str]:
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read {manifest_path}: {exc}") from exc
    try:
        targets = target_ids(manifest)
        skip = parse_matrix(matrix_raw)
    except ValueError as exc:
        raise ValueError(str(exc)) from exc

    pkg_dir.mkdir(parents=True, exist_ok=True)
    pending = [target for target in targets if target not in skip]
    if not pending:
        print("all targets are in the current build matrix; nothing to seed")
        return []

    releases_raw = run_gh(
        [
            "release",
            "list",
            "--limit",
            str(release_limit),
            "--exclude-drafts",
            "--exclude-pre-releases=false",
            "--json",
            "tagName,createdAt,isDraft",
        ]
    )
    releases = json.loads(releases_raw)
    if not isinstance(releases, list):
        raise ValueError("gh release list did not return an array")
    releases = [
        release
        for release in releases
        if isinstance(release, dict) and not release.get("isDraft")
    ]
    releases.sort(key=lambda release: release.get("createdAt") or "", reverse=True)

    seeded: list[str] = []
    for release in releases:
        if not pending:
            break
        tag = release.get("tagName")
        if not isinstance(tag, str) or not tag:
            continue
        assets_raw = run_gh(["release", "view", tag, "--json", "assets"])
        assets = json.loads(assets_raw).get("assets", [])
        names = [asset.get("name") for asset in assets if isinstance(asset, dict)]
        names = [name for name in names if isinstance(name, str)]
        for target in list(pending):
            has_deb, has_rpm = matching_assets(names, target)
            if not (has_deb and has_rpm):
                continue
            destination = pkg_dir / f"seed-{target}"
            destination.mkdir(parents=True, exist_ok=True)
            for pattern in (f"{target}-*.deb", f"{target}-*.rpm"):
                run_gh(
                    [
                        "release",
                        "download",
                        tag,
                        "--pattern",
                        pattern,
                        "--dir",
                        str(destination),
                        "--clobber",
                    ],
                    capture=False,
                )
            print(f"seeded {target} package pair from {tag}")
            seeded.append(target)
            pending.remove(target)

    for target in pending:
        print(
            f"notice: no prior complete package pair found for {target}; "
            "current build (if any) supplies it",
            file=sys.stderr,
        )
    return seeded


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pkg-dir", default=os.environ.get("PKG_DIR", ""))
    parser.add_argument(
        "--runners-json", default=os.environ.get("RUNNERS_JSON", "runners.json")
    )
    parser.add_argument("--matrix-json", default=os.environ.get("MATRIX_JSON", "[]"))
    parser.add_argument(
        "--release-limit",
        type=int,
        default=int(os.environ.get("RELEASE_LIMIT", "100")),
    )
    args = parser.parse_args(argv)

    if not args.pkg_dir:
        raise fail("--pkg-dir (or PKG_DIR) is required")
    try:
        seed(
            Path(args.pkg_dir),
            Path(args.runners_json),
            args.matrix_json,
            args.release_limit,
        )
    except (ValueError, RuntimeError) as exc:
        raise fail(str(exc)) from exc
    return 0


if __name__ == "__main__":
    sys.exit(main())
