#!/usr/bin/env python3
"""Verify generated Pages repository bytes against the source catalogs.

Before the Pages artifact is uploaded, cross-check:

* every runner / rocm_base nightly entry in ``runners.json`` has a pool
  package whose SHA-256 equals the entry's ``sha256``;
* the authenticated core ``stable.json`` channel manifest has matching
  ``.deb`` and ``.rpm`` files with its ``sha256_deb`` / ``sha256_rpm``;
* the APT ``Packages`` stanzas match the pool files (size + SHA-256),
  ``Packages.gz`` decompresses to ``Packages``, and the ``Release``
  SHA256 section matches the files on disk.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import sys
import tempfile
import urllib.parse
from pathlib import Path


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


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _index_by_basename(root: Path) -> dict[str, list[Path]]:
    index: dict[str, list[Path]] = {}
    if not root.is_dir():
        return index
    for path in sorted(root.rglob("*")):
        if path.is_file():
            index.setdefault(path.name, []).append(path)
    return index


def _parse_release_sha256(text: str) -> dict[str, tuple[str, int]]:
    entries: dict[str, tuple[str, int]] = {}
    in_section = False
    for raw in text.splitlines():
        line = raw.strip()
        if line == "SHA256:":
            in_section = True
            continue
        if in_section:
            if not line:
                break
            parts = line.split()
            if len(parts) == 3:
                entries[parts[2]] = (parts[0], int(parts[1]))
    return entries


def _parse_packages(text: str) -> list[dict[str, str]]:
    stanzas: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for raw in text.splitlines():
        if not raw.strip():
            if current:
                stanzas.append(current)
                current = {}
            continue
        if raw[0] in " \t" or ":" not in raw:
            continue
        key, _, value = raw.partition(":")
        current[key.strip().lower()] = value.strip()
    if current:
        stanzas.append(current)
    return stanzas


def _check_runners(
    manifest: dict, apt_files: dict[str, list[Path]]
) -> list[str]:
    errors: list[str] = []
    targets = []
    rocm_base = manifest.get("rocm_base")
    if isinstance(rocm_base, dict):
        targets.append(("rocm_base", rocm_base))
    for entry in manifest.get("runners", []):
        if isinstance(entry, dict):
            targets.append((str(entry.get("id", "runner")), entry))
    for name, entry in targets:
        channels = entry.get("channels")
        nightly = channels.get("nightly") if isinstance(channels, dict) else None
        if not isinstance(nightly, dict):
            errors.append(f"runner {name}: nightly channel is not populated")
            continue
        url = nightly.get("url")
        expected_sha = nightly.get("sha256")
        if not isinstance(url, str) or not isinstance(expected_sha, str):
            errors.append(f"runner {name}: malformed nightly triple")
            continue
        filename = urllib.parse.unquote(Path(urllib.parse.urlparse(url).path).name)
        candidates = apt_files.get(filename, [])
        if not candidates:
            errors.append(f"runner {name}: package missing from Pages pool: {filename}")
        elif not any(_sha256(path) == expected_sha for path in candidates):
            errors.append(f"runner {name}: pool sha256 mismatch for {filename}")
    return errors


def _check_core(
    core: dict, apt_files: dict[str, list[Path]], rpm_files: dict[str, list[Path]]
) -> list[str]:
    errors: list[str] = []
    for field, root_index, base in (
        ("sha256_deb", apt_files, "deb"),
        ("sha256_rpm", rpm_files, "rpm"),
    ):
        url_key = "url_deb" if base == "deb" else "url_rpm"
        url = core.get(url_key)
        expected = core.get(field)
        if not isinstance(url, str) or not isinstance(expected, str):
            errors.append(f"core manifest missing {url_key}/{field}")
            continue
        filename = urllib.parse.unquote(Path(urllib.parse.urlparse(url).path).name)
        candidates = root_index.get(filename, [])
        if not candidates:
            errors.append(f"core {base} missing from Pages pool: {filename}")
        elif not any(_sha256(path) == expected for path in candidates):
            errors.append(f"core {base} sha256 mismatch for {filename}")
    return errors


def _check_release(dist_dir: Path, apt_root: Path) -> list[str]:
    errors: list[str] = []
    release_path = dist_dir / "Release"
    if not release_path.is_file():
        return ["APT Release file missing"]
    entries = _parse_release_sha256(release_path.read_text(encoding="utf-8"))
    for rel, (digest, size) in sorted(entries.items()):
        target = _resolve_under(dist_dir, rel, "Release entry")
        if not target.is_file():
            errors.append(f"Release references missing file: {rel}")
        elif target.stat().st_size != size or _sha256(target) != digest:
            errors.append(f"Release digest/size mismatch for {rel}")
    for arch_dir in sorted(dist_dir.glob("*/binary-*")):
        errors.extend(_check_packages_dir(arch_dir, apt_root))
    return errors


def _check_packages_dir(arch_dir: Path, apt_root: Path) -> list[str]:
    errors: list[str] = []
    packages_path = arch_dir / "Packages"
    gz_path = arch_dir / "Packages.gz"
    if not packages_path.is_file() or not gz_path.is_file():
        return [f"missing Packages/Packages.gz under {arch_dir}"]
    packages_text = packages_path.read_text(encoding="utf-8")
    try:
        gz_text = gzip.decompress(gz_path.read_bytes()).decode("utf-8")
    except OSError as exc:
        return [f"{gz_path}: invalid gzip: {exc}"]
    if gz_text != packages_text:
        errors.append(f"{gz_path}: decompressed bytes differ from Packages")
    stanzas = _parse_packages(packages_text)
    if not stanzas:
        errors.append(f"{packages_path}: no package stanzas")
    for stanza in stanzas:
        errors.extend(_check_package_stanza(stanza, apt_root))
    return errors


def _check_package_stanza(stanza: dict[str, str], apt_root: Path) -> list[str]:
    pkg = stanza.get("package", "<unknown>")
    filename = stanza.get("filename")
    if not filename:
        return [f"Packages entry {pkg}: missing Filename"]
    pool_file = _resolve_under(apt_root, filename, "Packages Filename")
    if not pool_file.is_file():
        return [f"Packages entry {pkg}: pool file missing: {filename}"]
    errors: list[str] = []
    if stanza.get("sha256") != _sha256(pool_file):
        errors.append(f"Packages entry {pkg}: SHA256 mismatch for {filename}")
    if stanza.get("size") != str(pool_file.stat().st_size):
        errors.append(f"Packages entry {pkg}: Size mismatch for {filename}")
    return errors


def check(pages_dir: Path, runners_json: Path, core_manifest: Path) -> list[str]:
    manifest = json.loads(runners_json.read_text(encoding="utf-8"))
    core = json.loads(core_manifest.read_text(encoding="utf-8"))
    apt_root = pages_dir / "apt"
    apt_files = _index_by_basename(apt_root)
    rpm_files = _index_by_basename(pages_dir / "rpm")
    dist_dir = apt_root / "dists" / "nightly"
    return (
        _check_runners(manifest, apt_files)
        + _check_core(core, apt_files, rpm_files)
        + _check_release(dist_dir, apt_root)
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages-dir", default=os.environ.get("PAGES_DIR", ""))
    parser.add_argument(
        "--runners-json", default=os.environ.get("RUNNERS_JSON", "runners.json")
    )
    parser.add_argument("--core-manifest", default=os.environ.get("CORE_MANIFEST", ""))
    args = parser.parse_args(argv)
    if not args.pages_dir:
        raise fail("--pages-dir (or PAGES_DIR) is required")
    if not args.core_manifest:
        raise fail("--core-manifest (or CORE_MANIFEST) is required")
    temp_root = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir())
    try:
        pages_dir = _resolve_under(temp_root, args.pages_dir, "PAGES_DIR")
        core_manifest = _resolve_under(temp_root, args.core_manifest, "CORE_MANIFEST")
        runners_json = _resolve_under(Path.cwd(), args.runners_json, "RUNNERS_JSON")
        errors = check(pages_dir, runners_json, core_manifest)
    except (ValueError, OSError) as exc:
        raise fail(str(exc)) from exc
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(
        "Pages repository parity OK: runners + core packages match catalogs/manifest, "
        "Packages/Packages.gz and Release digests match pool files."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
