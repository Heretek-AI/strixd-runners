#!/usr/bin/env python3
"""Fetch and stage the latest stable strixd core release for Pages.

discover  Poll GitHub releases for Heretek-AI/strixd, choose the newest
          stable (non-draft, non-prerelease) release, verify the
          downloaded SHA256SUMS.txt against the release API digest,
          and save release.json + SHA256SUMS.txt under RUNNER_TEMP.
stage     Re-read release.json, validate the asset/digest fields,
          download strixd_<ver>_amd64.deb and strixd_<ver>-1.x86_64.rpm,
          verify each file against BOTH SHA256SUMS.txt and the API
          sha256 digest, copy them to PKG_DIR/core-strixd/, and write
          verified.json for the Pages parity check.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

API_BASE = "https://api.github.com"
DOWNLOAD_BASE = "https://github.com"
SUMS_NAME = "SHA256SUMS.txt"
RELEASE_NAME = "release.json"
VERIFIED_NAME = "verified.json"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
TAG_RE = re.compile(r"^v\d+\.\d+\.\d+$")
FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+~-]*$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


def fail(message: str) -> "SystemExit":
    print(f"ERROR: {message}", file=sys.stderr)
    return SystemExit(1)


def _resolve_under(base: Path, raw: str, label: str) -> Path:
    root = base.resolve()
    candidate = Path(raw)
    resolved = (
        (root / candidate).resolve()
        if not candidate.is_absolute()
        else candidate.resolve()
    )
    if not resolved.is_relative_to(root):
        raise ValueError(f"{label} escapes {root}: {raw}")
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
    with urllib.request.urlopen(
        urllib.request.Request(url, headers=headers), timeout=60
    ) as response:  # noqa: S310
        return json.load(response)


def _download(url: str, destination: Path, token: str) -> None:
    headers = {"User-Agent": "strixd-core-release"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    part = destination.with_suffix(destination.suffix + ".part")
    with (
        urllib.request.urlopen(
            urllib.request.Request(url, headers=headers), timeout=300
        ) as response,
        part.open("wb") as handle,
    ):  # noqa: S310
        shutil.copyfileobj(response, handle, length=1 << 20)
    os.replace(part, destination)


def _api_digest(asset: dict) -> str:
    digest = asset.get("digest")
    if not isinstance(digest, str) or not digest.startswith("sha256:"):
        raise ValueError(f"asset {asset.get('name')!r} has no sha256 API digest")
    value = digest.removeprefix("sha256:")
    if not HEX64_RE.fullmatch(value):
        raise ValueError(f"asset {asset.get('name')!r} has malformed digest")
    return value


def _pick_release(payload: list, repo: str) -> dict:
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
        if not isinstance(assets, list):
            continue
        sums_asset = next(
            (a for a in assets if isinstance(a, dict) and a.get("name") == SUMS_NAME),
            None,
        )
        if sums_asset is None:
            continue
        return release
    raise ValueError(f"no stable release with {SUMS_NAME} found in {repo}")


def discover(out_dir_raw: str, repo: str, token: str) -> str:
    if not REPO_RE.fullmatch(repo):
        raise ValueError(f"invalid repo: {repo!r}")
    out_dir = _resolve_under(_temp_root(), out_dir_raw, "out-dir")
    out_dir.mkdir(parents=True, exist_ok=True)
    query = urllib.parse.urlencode({"per_page": 100})
    payload = _get_json(f"{API_BASE}/repos/{repo}/releases?{query}", token)
    if not isinstance(payload, list):
        raise ValueError("GitHub releases API did not return an array")
    release = _pick_release(payload, repo)
    tag, assets = _core_asset_map(release, repo)
    sums_asset = next(a for a in release["assets"] if a.get("name") == SUMS_NAME)
    sums_url = (
        f"{DOWNLOAD_BASE}/{urllib.parse.quote(repo, safe='/')}/releases/download/"
        f"{urllib.parse.quote(tag, safe='')}/{SUMS_NAME}"
    )
    downloads = [(SUMS_NAME, sums_url, _api_digest(sums_asset))]
    downloads.extend((name, info[0], info[1]) for name, info in assets.items())
    for name, url, expected in downloads:
        destination = _resolve_under(out_dir, name, "release asset")
        _download(url, destination, token)
        actual = hashlib.sha256(destination.read_bytes()).hexdigest()
        if actual != expected:
            destination.unlink(missing_ok=True)
            raise ValueError(f"{name}: sha256 {actual} != API digest {expected}")
    (out_dir / RELEASE_NAME).write_text(json.dumps(release), encoding="utf-8")
    print(f"discovered core release {tag} ({repo}); all asset digests match API")
    return tag


def _parse_sums(text: str) -> dict[str, str]:
    sums: dict[str, str] = {}
    for line in text.splitlines():
        match = re.fullmatch(r"([0-9a-f]{64}) [ *](.+)", line)
        if match is not None:
            sums[match.group(2)] = match.group(1)
    return sums


def _core_asset_map(release: dict, repo: str) -> tuple[str, dict[str, tuple[str, str]]]:
    tag = release.get("tag_name")
    if not isinstance(tag, str) or not TAG_RE.fullmatch(tag):
        raise ValueError(f"invalid release tag: {tag!r}")
    bare = tag[1:]
    names = [f"strixd_{bare}_amd64.deb", f"strixd_{bare}-1.x86_64.rpm"]
    assets = release.get("assets")
    if not isinstance(assets, list):
        raise ValueError("release has no assets array")
    by_name = {
        a.get("name"): a
        for a in assets
        if isinstance(a, dict) and isinstance(a.get("name"), str)
    }
    result: dict[str, tuple[str, str]] = {}
    for name in names:
        if not FILE_RE.fullmatch(name):
            raise ValueError(f"unsafe asset filename: {name!r}")
        asset = by_name.get(name)
        if asset is None:
            raise ValueError(f"release {tag} is missing asset {name}")
        safe_tag = urllib.parse.quote(tag, safe="")
        safe_name = urllib.parse.quote(name, safe="")
        safe_repo = urllib.parse.quote(repo, safe="/")
        url = f"{DOWNLOAD_BASE}/{safe_repo}/releases/download/{safe_tag}/{safe_name}"
        result[name] = (url, _api_digest(asset))
    return tag, result


def stage(source_dir_raw: str, pkg_dir_raw: str, repo: str, token: str) -> None:
    source_dir = _resolve_under(_temp_root(), source_dir_raw, "source-dir")
    pkg_root = _resolve_under(_temp_root(), pkg_dir_raw, "pkg-dir")
    release = json.loads((source_dir / RELEASE_NAME).read_text(encoding="utf-8"))
    tag, assets = _core_asset_map(release, repo)
    sums = _parse_sums((source_dir / SUMS_NAME).read_text(encoding="utf-8"))
    core_dir = _resolve_under(pkg_root, "core-strixd", "core package dir")
    core_dir.mkdir(parents=True, exist_ok=True)
    verified: dict[str, object] = {"version": tag}
    for field, name in (
        ("deb", f"strixd_{tag[1:]}_amd64.deb"),
        ("rpm", f"strixd_{tag[1:]}-1.x86_64.rpm"),
    ):
        url, api_digest = assets[name]
        expected = sums.get(name)
        if expected != api_digest:
            raise ValueError(
                f"{name}: SHA256SUMS ({expected}) != API digest ({api_digest})"
            )
        source = _resolve_under(source_dir, name, "staged source")
        if not source.is_file():
            raise ValueError(f"{name}: missing from discovered release assets")
        actual = hashlib.sha256(source.read_bytes()).hexdigest()
        if actual != api_digest:
            raise ValueError(f"{name}: sha256 {actual} != API digest {api_digest}")
        destination = _resolve_under(core_dir, name, "asset")
        shutil.copyfile(source, destination)
        verified[f"url_{field}"] = url
        verified[f"sha256_{field}"] = actual
    (source_dir / VERIFIED_NAME).write_text(
        json.dumps(verified, indent=2) + "\n", encoding="utf-8"
    )
    print(f"staged core release {tag} packages into {core_dir}")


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
