#!/usr/bin/env python3
"""Fetch and stage the signed strixd core release into the Pages repo.

Two phases (the Pages workflow runs cosign verification between them):

  discover  Find the latest stable (non-prerelease, non-draft) release of
            Heretek-AI/strixd carrying stable.json + stable.json.bundle
            and download those two files under RUNNER_TEMP.

  stage     Parse the *already authenticated* stable.json, validate its
            pinned fields and URLs, download the .deb/.rpm assets,
            verify their SHA-256 against sha256_deb/sha256_rpm, and copy
            them into PKG_DIR/core-strixd/ for publication.

Paths are confined to RUNNER_TEMP; target/asset names and URLs are
strictly validated before any filesystem write or network fetch.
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

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
TAG_RE = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+$")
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


def _get_json(url: str, token: str) -> object:
    headers = {
        "User-Agent": "strixd-core-release",
        "Accept": "application/vnd.github+json",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310 - fixed API base
        return json.loads(response.read().decode("utf-8"))


def _download(url: str, destination: Path, token: str) -> None:
    headers = {"User-Agent": "strixd-core-release"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    part = destination.with_name(destination.name + ".part")
    with (
        urllib.request.urlopen(request, timeout=300) as response,
        part.open(  # noqa: S310 - validated fixed URL
            "wb"
        ) as handle,
    ):
        while True:
            chunk = response.read(1 << 20)
            if not chunk:
                break
            handle.write(chunk)
    os.replace(part, destination)


def _temp_root() -> Path:
    return Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir())


def discover(
    out_dir_raw: str, repo: str, api_base: str, download_base: str, token: str
) -> str:
    if not REPO_RE.fullmatch(repo):
        raise ValueError(f"invalid repo: {repo!r}")
    out_dir = _resolve_under(_temp_root(), out_dir_raw, "out-dir")
    out_dir.mkdir(parents=True, exist_ok=True)
    query = urllib.parse.urlencode({"per_page": 100})
    url = f"{api_base.rstrip('/')}/repos/{repo}/releases?{query}"
    payload = _get_json(url, token)
    if not isinstance(payload, list):
        raise ValueError("GitHub releases API did not return an array")
    candidates = []
    for release in payload:
        if (
            not isinstance(release, dict)
            or release.get("draft")
            or release.get("prerelease")
        ):
            continue
        tag = release.get("tag_name")
        if not isinstance(tag, str) or not TAG_RE.fullmatch(tag):
            continue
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
        if {"stable.json", "stable.json.bundle"} <= names:
            candidates.append((release.get("created_at") or "", tag))
    if not candidates:
        raise ValueError(f"no stable release with stable.json + bundle found in {repo}")
    candidates.sort(reverse=True)
    tag = candidates[0][1]
    base = (
        f"{download_base.rstrip('/')}/{repo}/releases/download/"
        f"{urllib.parse.quote(tag, safe='')}"
    )
    for name in ("stable.json", "stable.json.bundle"):
        destination = _resolve_under(out_dir, name, "channel file")
        _download(f"{base}/{name}", destination, token)
    print(f"discovered core release {tag} ({repo}); downloaded stable.json + bundle")
    return tag


def _expected_asset_names(version: str) -> tuple[str, str]:
    bare = version[1:]
    return f"strixd_{bare}_amd64.deb", f"strixd_{bare}-1.x86_64.rpm"


def _validate_manifest(manifest: object, repo: str) -> tuple[str, str, str, str]:
    if not isinstance(manifest, dict):
        raise ValueError("stable.json must be a JSON object")
    errors = []
    if manifest.get("schema_version") != 1:
        errors.append("schema_version != 1")
    version = manifest.get("version")
    if not isinstance(version, str) or not TAG_RE.fullmatch(version):
        errors.append(f"invalid version: {version!r}")
        version = ""
    if manifest.get("channel") != "stable":
        errors.append(f"channel {manifest.get('channel')!r} != 'stable'")
    if manifest.get("signer_identity") != EXPECTED_IDENTITY:
        errors.append("signer_identity does not match pinned identity")
    if manifest.get("signer_issuer") != EXPECTED_ISSUER:
        errors.append("signer_issuer does not match GitHub Actions issuer")
    floor = manifest.get("min_schema_version")
    if not isinstance(floor, int) or isinstance(floor, bool) or floor < 1:
        errors.append(f"invalid min_schema_version: {floor!r}")
    if version:
        deb_name, rpm_name = _expected_asset_names(version)
        expected_base = f"https://github.com/{repo}/releases/download/{version}"
        if manifest.get("url_deb") != f"{expected_base}/{deb_name}":
            errors.append("url_deb does not match expected release URL")
        if manifest.get("url_rpm") != f"{expected_base}/{rpm_name}":
            errors.append("url_rpm does not match expected release URL")
        for field, name in (("sha256_deb", deb_name), ("sha256_rpm", rpm_name)):
            digest = manifest.get(field)
            if not isinstance(digest, str) or not HEX64_RE.fullmatch(digest):
                errors.append(f"invalid {field}")
            if not ASSET_RE.fullmatch(name):
                errors.append(f"unsafe asset name: {name!r}")
    else:
        deb_name = rpm_name = ""
    if errors:
        raise ValueError("; ".join(errors))
    return version, deb_name, rpm_name, str(manifest["url_deb"])


def stage(
    source_dir_raw: str,
    pkg_dir_raw: str,
    repo: str,
    download_base: str,
    token: str,
) -> None:
    source_dir = _resolve_under(_temp_root(), source_dir_raw, "source-dir")
    pkg_root = _resolve_under(_temp_root(), pkg_dir_raw, "pkg-dir")
    manifest_path = _resolve_under(source_dir, "stable.json", "manifest")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    version, deb_name, rpm_name, url_deb = _validate_manifest(manifest, repo)
    core_dir = _resolve_under(pkg_root, "core-strixd", "core package dir")
    core_dir.mkdir(parents=True, exist_ok=True)
    for url, name, field in (
        (url_deb, deb_name, "sha256_deb"),
        (str(manifest["url_rpm"]), rpm_name, "sha256_rpm"),
    ):
        parsed = urllib.parse.urlparse(url)
        expected_path = f"/{repo}/releases/download/{version}/{name}"
        if parsed.scheme != "https" or parsed.path != expected_path:
            raise ValueError(f"unexpected asset URL path: {url}")
        download_url = f"{download_base.rstrip('/')}{expected_path}"
        destination = _resolve_under(core_dir, name, "asset")
        _download(download_url, destination, token)
        actual = hashlib.sha256(destination.read_bytes()).hexdigest()
        if actual != manifest[field]:
            destination.unlink(missing_ok=True)
            raise ValueError(f"{name}: sha256 {actual} != manifest {manifest[field]}")
    print(f"staged core release {version} packages into {core_dir}")


def _validated_common(args: argparse.Namespace) -> tuple[str, str]:
    repo = args.repo
    if not REPO_RE.fullmatch(repo):
        raise ValueError(f"invalid repo: {repo!r}")
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    return repo, token


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    discover_p = sub.add_parser("discover")
    discover_p.add_argument("--out-dir", required=True)
    discover_p.add_argument("--repo", default="Heretek-AI/strixd")
    discover_p.add_argument("--api-base", default="https://api.github.com")
    discover_p.add_argument("--download-base", default="https://github.com")
    stage_p = sub.add_parser("stage")
    stage_p.add_argument("--source-dir", required=True)
    stage_p.add_argument("--pkg-dir", required=True)
    stage_p.add_argument("--repo", default="Heretek-AI/strixd")
    stage_p.add_argument("--download-base", default="https://github.com")
    args = parser.parse_args(argv)

    try:
        repo, token = _validated_common(args)
        if args.command == "discover":
            discover(
                args.out_dir, repo, args.api_base, args.download_base, token
            )
        else:
            stage(
                args.source_dir,
                args.pkg_dir,
                repo,
                args.download_base,
                token,
            )
    except (ValueError, OSError, RuntimeError) as exc:
        raise fail(str(exc)) from exc
    return 0


if __name__ == "__main__":
    sys.exit(main())
