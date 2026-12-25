#!/usr/bin/env python3
"""Fetch and stage the signed strixd core release into the Pages repo.

The Pages workflow runs cosign verification between the two phases:

  discover  Download stable.json + stable.json.bundle from the latest
            stable release of Heretek-AI/strixd carrying both files.
  stage     Parse the authenticated stable.json, validate pinned fields,
            download the .deb/.rpm assets, verify SHA-256 against
            sha256_deb/sha256_rpm, and copy them into
            PKG_DIR/core-strixd/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

API_BASE = "https://api.github.com"
DOWNLOAD_BASE = "https://github.com"
MANIFEST_NAME = "stable.json"
BUNDLE_NAME = "stable.json.bundle"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
TAG_RE = re.compile(r"^v\d+\.\d+\.\d+$")
ASSET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+~-]*$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
EXPECTED_IDENTITY = (
    "https://github.com/Heretek-AI/strixd/.github/workflows/release.yml@refs/heads/main"
)
EXPECTED_ISSUER = "https://token.actions.githubusercontent.com"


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


def _temp_root() -> Path:
    return Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir())


def _get_json(url: str, token: str) -> object:
    headers = {
        "User-Agent": "strixd-core-release",
        "Accept": "application/vnd.github+json",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
        return json.loads(response.read().decode("utf-8"))


def _download(url: str, destination: Path, token: str) -> None:
    headers = {"User-Agent": "strixd-core-release"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    part = destination.with_name(destination.name + ".part")
    with (
        urllib.request.urlopen(request, timeout=300) as response,
        part.open(  # noqa: S310
            "wb"
        ) as handle,
    ):
        while True:
            chunk = response.read(1 << 20)
            if not chunk:
                break
            handle.write(chunk)
    os.replace(part, destination)


def _stable_candidate(release: object) -> tuple[str, str] | None:
    if (
        not isinstance(release, dict)
        or release.get("draft")
        or release.get("prerelease")
    ):
        return None
    tag = release.get("tag_name")
    if not isinstance(tag, str) or not TAG_RE.fullmatch(tag):
        return None
    assets = release.get("assets")
    names = (
        {
            asset.get("name")
            for asset in assets
            if isinstance(asset, dict) and isinstance(asset.get("name"), str)
        }
        if isinstance(assets, list)
        else set()
    )
    if not {MANIFEST_NAME, BUNDLE_NAME} <= names:
        return None
    return str(release.get("created_at") or ""), tag


def discover(out_dir_raw: str, repo: str, token: str) -> str:
    if not REPO_RE.fullmatch(repo):
        raise ValueError(f"invalid repo: {repo!r}")
    out_dir = _resolve_under(_temp_root(), out_dir_raw, "out-dir")
    out_dir.mkdir(parents=True, exist_ok=True)
    query = urllib.parse.urlencode({"per_page": 100})
    payload = _get_json(f"{API_BASE}/repos/{repo}/releases?{query}", token)
    if not isinstance(payload, list):
        raise ValueError("GitHub releases API did not return an array")
    candidates = sorted(
        (item for item in map(_stable_candidate, payload) if item is not None),
        reverse=True,
    )
    if not candidates:
        raise ValueError(f"no stable release with {MANIFEST_NAME} + bundle in {repo}")
    tag = candidates[0][1]
    base = f"{DOWNLOAD_BASE}/{repo}/releases/download/{tag}"
    for name in (MANIFEST_NAME, BUNDLE_NAME):
        _download(
            f"{base}/{name}", _resolve_under(out_dir, name, "channel file"), token
        )
    print(f"discovered core release {tag} ({repo}); downloaded manifest + bundle")
    return tag


def _header_errors(manifest: dict) -> tuple[str, list[str]]:
    errors: list[str] = []
    if manifest.get("schema_version") != 1:
        errors.append("schema_version != 1")
    version = manifest.get("version")
    if not isinstance(version, str) or not TAG_RE.fullmatch(version):
        errors.append(f"invalid version: {version!r}")
        version = ""
    if manifest.get("channel") != "stable":
        errors.append("channel must be stable")
    if manifest.get("signer_identity") != EXPECTED_IDENTITY:
        errors.append("signer_identity mismatch")
    if manifest.get("signer_issuer") != EXPECTED_ISSUER:
        errors.append("signer_issuer mismatch")
    floor = manifest.get("min_schema_version")
    if not isinstance(floor, int) or isinstance(floor, bool) or floor < 1:
        errors.append("invalid min_schema_version")
    return version, errors


def _expected_assets(version: str) -> tuple[str, str]:
    bare = version[1:]
    return f"strixd_{bare}_amd64.deb", f"strixd_{bare}-1.x86_64.rpm"


def _asset_errors(
    manifest: dict, repo: str, version: str, deb_name: str, rpm_name: str
) -> list[str]:
    errors: list[str] = []
    base = f"https://github.com/{repo}/releases/download/{version}"
    if manifest.get("url_deb") != f"{base}/{deb_name}":
        errors.append("url_deb mismatch")
    if manifest.get("url_rpm") != f"{base}/{rpm_name}":
        errors.append("url_rpm mismatch")
    for field, name in (("sha256_deb", deb_name), ("sha256_rpm", rpm_name)):
        digest = manifest.get(field)
        if not isinstance(digest, str) or not HEX64_RE.fullmatch(digest):
            errors.append(f"invalid {field}")
        if not ASSET_RE.fullmatch(name):
            errors.append(f"unsafe asset name: {name!r}")
    return errors


def _validate_manifest(manifest: object, repo: str) -> tuple[str, str, str]:
    if not isinstance(manifest, dict):
        raise ValueError("stable.json must be a JSON object")
    version, errors = _header_errors(manifest)
    if not version:
        errors.append("version is required for asset checks")
        raise ValueError("; ".join(errors))
    deb_name, rpm_name = _expected_assets(version)
    errors.extend(_asset_errors(manifest, repo, version, deb_name, rpm_name))
    if errors:
        raise ValueError("; ".join(errors))
    return version, deb_name, rpm_name


def _stage_asset(
    core_dir: Path,
    repo: str,
    version: str,
    name: str,
    url: str,
    expected_sha: str,
    token: str,
) -> None:
    expected_path = f"/{repo}/releases/download/{version}/{name}"
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.path != expected_path:
        raise ValueError(f"unexpected asset URL path: {url}")
    destination = _resolve_under(core_dir, name, "asset")
    _download(f"{DOWNLOAD_BASE}{expected_path}", destination, token)
    actual = hashlib.sha256(destination.read_bytes()).hexdigest()
    if actual != expected_sha:
        destination.unlink(missing_ok=True)
        raise ValueError(f"{name}: sha256 {actual} != {expected_sha}")


def stage(source_dir_raw: str, pkg_dir_raw: str, repo: str, token: str) -> None:
    source_dir = _resolve_under(_temp_root(), source_dir_raw, "source-dir")
    pkg_root = _resolve_under(_temp_root(), pkg_dir_raw, "pkg-dir")
    manifest_path = _resolve_under(source_dir, MANIFEST_NAME, "manifest")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    version, deb_name, rpm_name = _validate_manifest(manifest, repo)
    core_dir = _resolve_under(pkg_root, "core-strixd", "core package dir")
    core_dir.mkdir(parents=True, exist_ok=True)
    _stage_asset(
        core_dir,
        repo,
        version,
        deb_name,
        str(manifest["url_deb"]),
        str(manifest["sha256_deb"]),
        token,
    )
    _stage_asset(
        core_dir,
        repo,
        version,
        rpm_name,
        str(manifest["url_rpm"]),
        str(manifest["sha256_rpm"]),
        token,
    )
    print(f"staged core release {version} packages into {core_dir}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    discover_p = sub.add_parser("discover")
    discover_p.add_argument("--out-dir", required=True)
    discover_p.add_argument("--repo", default="Heretek-AI/strixd")
    stage_p = sub.add_parser("stage")
    stage_p.add_argument("--source-dir", required=True)
    stage_p.add_argument("--pkg-dir", required=True)
    stage_p.add_argument("--repo", default="Heretek-AI/strixd")
    args = parser.parse_args(argv)
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    try:
        if args.command == "discover":
            discover(args.out_dir, args.repo, token)
        else:
            stage(args.source_dir, args.pkg_dir, args.repo, token)
    except (ValueError, OSError, RuntimeError) as exc:
        raise fail(str(exc)) from exc
    return 0


if __name__ == "__main__":
    sys.exit(main())
