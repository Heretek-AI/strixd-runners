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
  PKG_DIR          destination package directory, under RUNNER_TEMP
                   (or the platform temp dir when RUNNER_TEMP is unset)
  RUNNERS_JSON     registry manifest inside the working directory
                   (default: runners.json)
  MATRIX_JSON      current build matrix JSON array (ids skipped)
  RELEASE_LIMIT    max releases scanned, 1..100 (default: 100)
  GH_TOKEN         GitHub API bearer token (GITHUB_TOKEN fallback)

Target ids are the manifest runner ids plus ``rocm-nightly-gfx1151``
(the ROCm base target). A target with no prior complete pair (new
onboarding target) is reported and skipped; this run's build supplies
it. Diagnostics go to stderr, progress to stdout.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

ROCM_BASE_TARGET = "rocm-nightly-gfx1151"
DEFAULT_API_BASE = "https://api.github.com"
DEFAULT_DOWNLOAD_BASE = "https://github.com"
TARGET_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
ASSET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+~-]*$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def fail(message: str) -> "SystemExit":
    print(f"ERROR: {message}", file=sys.stderr)
    return SystemExit(1)


def _resolve_under(base: Path, raw: str, label: str) -> Path:
    root = base.resolve()
    candidate = Path(raw)
    resolved = (candidate if candidate.is_absolute() else root / candidate).resolve()
    if resolved != root and root not in resolved.parents:
        raise ValueError(f"{label} escapes allowed root {root}: {raw}")
    return resolved


def _get_json(url: str, token: str) -> object:
    headers = {
        "User-Agent": "strixd-runners-seed",
        "Accept": "application/vnd.github+json",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310 - fixed https API base
        return json.loads(response.read().decode("utf-8"))


def _download(url: str, destination: Path, token: str) -> None:
    headers = {"User-Agent": "strixd-runners-seed"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    part = destination.with_name(destination.name + ".part")
    with (
        urllib.request.urlopen(request, timeout=300) as response,
        part.open(  # noqa: S310 - constructed fixed URL
            "wb"
        ) as handle,
    ):
        while True:
            chunk = response.read(1 << 20)
            if not chunk:
                break
            handle.write(chunk)
    os.replace(part, destination)


def target_ids(manifest: object) -> list[str]:
    if not isinstance(manifest, dict):
        raise ValueError("runners.json top level must be an object")
    runners = manifest.get("runners")
    if not isinstance(runners, list):
        raise ValueError("runners.json .runners must be an array")
    ids = [ROCM_BASE_TARGET]
    for entry in runners:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            continue
        target = entry["id"]
        if not TARGET_RE.fullmatch(target):
            raise ValueError(f"invalid target id in runners.json: {target!r}")
        if target not in ids:
            ids.append(target)
    return ids


def parse_matrix(raw: str) -> set[str]:
    if not raw.strip():
        return set()
    data = json.loads(raw)
    if not isinstance(data, list):
        raise ValueError("MATRIX_JSON must be a JSON array")
    result: set[str] = set()
    for item in data:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        if not TARGET_RE.fullmatch(item["id"]):
            raise ValueError(f"invalid target id in MATRIX_JSON: {item['id']!r}")
        result.add(item["id"])
    return result


def _matching_assets(names: list[str], target_id: str) -> tuple[str | None, str | None]:
    prefix = f"{target_id}-"
    deb = next(
        (
            name
            for name in names
            if name.startswith(prefix)
            and name.endswith(".deb")
            and ASSET_RE.fullmatch(name)
        ),
        None,
    )
    rpm = next(
        (
            name
            for name in names
            if name.startswith(prefix)
            and name.endswith(".rpm")
            and ASSET_RE.fullmatch(name)
        ),
        None,
    )
    return deb, rpm


def _published_releases(api_base: str, repo: str, token: str, limit: int) -> list[dict]:
    query = urllib.parse.urlencode({"per_page": limit})
    url = f"{api_base.rstrip('/')}/repos/{repo}/releases?{query}"
    payload = _get_json(url, token)
    if not isinstance(payload, list):
        raise ValueError("GitHub releases API did not return an array")
    releases = [
        release
        for release in payload
        if isinstance(release, dict) and not release.get("draft")
    ]
    releases.sort(key=lambda release: release.get("created_at") or "", reverse=True)
    return releases


def _download_target(
    pkg_dir: Path,
    repo: str,
    download_base: str,
    tag: str,
    target: str,
    deb_name: str,
    rpm_name: str,
    token: str,
) -> None:
    destination = _resolve_under(pkg_dir, f"seed-{target}", "seed destination")
    destination.mkdir(parents=True, exist_ok=True)
    base = download_base.rstrip("/")
    quoted_repo = urllib.parse.quote(repo, safe="/")
    quoted_tag = urllib.parse.quote(tag, safe="")
    for name in (deb_name, rpm_name):
        quoted_name = urllib.parse.quote(name, safe="")
        url = f"{base}/{quoted_repo}/releases/download/{quoted_tag}/{quoted_name}"
        _download(url, destination / name, token)


def _seed_pending_targets(
    pending: list[str],
    releases: list[dict],
    pkg_dir: Path,
    repo: str,
    download_base: str,
    token: str,
) -> list[str]:
    seeded: list[str] = []
    for release in releases:
        if not pending:
            break
        tag = release.get("tag_name")
        if not isinstance(tag, str) or not TAG_RE.fullmatch(tag):
            continue
        assets = release.get("assets")
        names = (
            [
                asset["name"]
                for asset in assets
                if isinstance(asset, dict) and isinstance(asset.get("name"), str)
            ]
            if isinstance(assets, list)
            else []
        )
        for target in list(pending):
            deb_name, rpm_name = _matching_assets(names, target)
            if deb_name is None or rpm_name is None:
                continue
            _download_target(
                pkg_dir,
                repo,
                download_base,
                tag,
                target,
                deb_name,
                rpm_name,
                token,
            )
            print(f"seeded {target} package pair from {tag}")
            seeded.append(target)
            pending.remove(target)
    return seeded


def load_manifest(raw_path: str) -> object:
    manifest_path = _resolve_under(Path.cwd(), raw_path, "RUNNERS_JSON")
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def seed(
    manifest: object,
    pkg_dir_raw: Path | str,
    matrix_raw: str,
    release_limit: int,
    repo: str,
    token: str,
    api_base: str = DEFAULT_API_BASE,
    download_base: str = DEFAULT_DOWNLOAD_BASE,
) -> list[str]:
    targets = target_ids(manifest)
    skip = parse_matrix(matrix_raw)
    temp_root = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir())
    pkg_dir = _resolve_under(temp_root, str(pkg_dir_raw), "PKG_DIR")
    pkg_dir.mkdir(parents=True, exist_ok=True)
    pending = [target for target in targets if target not in skip]
    if not pending:
        print("all targets are in the current build matrix; nothing to seed")
        return []
    releases = _published_releases(api_base, repo, token, release_limit)
    seeded = _seed_pending_targets(
        pending, releases, pkg_dir, repo, download_base, token
    )
    for target in pending:
        print(
            f"notice: no prior complete package pair found for {target}; "
            "current build (if any) supplies it",
            file=sys.stderr,
        )
    return seeded


def _validated_inputs(args: argparse.Namespace) -> tuple[Path, object, str, str]:
    if not args.pkg_dir:
        raise ValueError("--pkg-dir (or PKG_DIR) is required")
    temp_root = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir())
    pkg_dir = _resolve_under(temp_root, args.pkg_dir, "PKG_DIR")
    manifest = load_manifest(args.runners_json)
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not REPO_RE.fullmatch(repo):
        raise ValueError(f"invalid or missing GITHUB_REPOSITORY: {repo!r}")
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    return pkg_dir, manifest, repo, token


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

    if not 1 <= args.release_limit <= 100:
        raise fail("--release-limit must be within 1..100")
    try:
        pkg_dir, manifest, repo, token = _validated_inputs(args)
        seed(
            manifest,
            pkg_dir,
            args.matrix_json,
            args.release_limit,
            repo,
            token,
        )
    except (ValueError, OSError, RuntimeError) as exc:
        raise fail(str(exc)) from exc
    return 0


if __name__ == "__main__":
    sys.exit(main())
