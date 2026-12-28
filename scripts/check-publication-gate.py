#!/usr/bin/env python3
"""Publication gate for ``runners.json`` (S-35, runners side).

Two duties:

* ``supports{}`` validation (additive, optional per entry):
  ``{"draft_kinds": [str, ...], "min_build": int | null,
  "accel": str | null}`` — the only keys allowed. ``draft_kinds``
  entries are non-empty unique strings; ``min_build`` is ``null``
  or a positive integer (bools rejected); ``accel`` is ``null``
  or a non-empty token naming the accelerator device class the
  runner requires (advisory floor — selection identity stays
  engine+configuration). A populated channel whose ``version``
  carries a llama.cpp-style ``b<N>`` build below ``min_build``
  fails, naming the entry.
* Publication completeness: in default mode an all-``null``
  manifest passes (back-compat before the first publish), but once
  any ``nightly`` channel is populated every entry (and
  ``rocm_base``) must be populated. ``--require-populated`` (used
  by the nightly publish job) requires every ``nightly`` channel
  populated unconditionally. A populated ``verified`` channel must
  equal ``nightly`` exactly (promotion copies it).

The matching ``strixd`` core change (``RunnerEntry.supports``) is
owned by the core repo; see the S-35 PR for the proposed schema.
This script reads only paths inside the current directory.

Usage:
  check-publication-gate.py [--runners-json runners.json]
      [--require-populated]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from verified_provenance import (  # noqa: E402
    ProvenanceError,
    has_populated_verified,
    verify_catalog_bundle,
)

EXPECTED_SCHEMA = "strixd.runners.v1"
SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
BUILD_RE = re.compile(r"(?<![A-Za-z0-9])b(\d+)(?![A-Za-z0-9])")
SUPPORTS_KEYS = {"draft_kinds", "min_build", "accel"}


def fail(message: str) -> "SystemExit":
    print(f"ERROR: {message}", file=sys.stderr)
    return SystemExit(1)


def _resolve_inside(raw: str) -> Path | None:
    base = Path.cwd().resolve()
    candidate = Path(raw)
    resolved = (candidate if candidate.is_absolute() else base / candidate).resolve()
    return resolved if resolved.is_relative_to(base) else None


def _load_manifest(path: Path) -> dict:
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise fail(f"runners.json not found: {path}")
    except json.JSONDecodeError as exc:
        raise fail(f"runners.json is not valid JSON: {path}: {exc}")
    except UnicodeDecodeError as exc:
        raise fail(f"runners.json is not valid UTF-8: {path}: {exc}")
    except OSError as exc:
        raise fail(f"runners.json cannot be read: {path}: {exc}")
    if not isinstance(manifest, dict):
        raise fail("runners.json top level must be a JSON object")
    return manifest


def _check_supports(entry: dict, where: str) -> list[str]:
    supports = entry.get("supports")
    if supports is None:
        return []
    if not isinstance(supports, dict):
        return [f"{where}: supports must be an object when present"]
    errors: list[str] = []
    unknown = sorted(set(supports) - SUPPORTS_KEYS)
    if unknown:
        errors.append(f"{where}: supports has unknown keys: {unknown}")
    errors.extend(_check_draft_kinds(supports.get("draft_kinds"), where))
    errors.extend(_check_min_build(supports.get("min_build"), where))
    errors.extend(_check_accel(supports.get("accel"), where))
    return errors


def _check_draft_kinds(value: object, where: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(
        isinstance(kind, str) and kind for kind in value
    ):
        return [f"{where}: supports.draft_kinds must be a list of non-empty strings"]
    if len(set(value)) != len(value):
        return [f"{where}: supports.draft_kinds entries must be unique"]
    return []


def _check_min_build(value: object, where: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return [f"{where}: supports.min_build must be null or a positive integer"]
    return []


def _check_accel(value: object, where: str) -> list[str]:
    if value is None:
        return []
    if (
        not isinstance(value, str)
        or not value
        or value.strip() != value
        or any(c.isspace() for c in value)
    ):
        return [
            f"{where}: supports.accel must be null or a non-empty token without whitespace"
        ]
    return []


def _populated(entry: dict, channel: str) -> dict | None:
    """Return the populated channel triple, or ``None`` when null."""
    channels = entry.get("channels")
    if not isinstance(channels, dict):
        return None
    value = channels.get(channel)
    return value if isinstance(value, dict) else None


def _malformed(where: str, entry: dict) -> list[str]:
    errors: list[str] = []
    channels = entry.get("channels")
    if not isinstance(channels, dict):
        return [f"{where}: channels must be an object"]
    for channel in ("nightly", "verified"):
        value = channels.get(channel)
        if value is None:
            continue
        errors.extend(_check_triple(where, channel, value))
    return errors


def _valid_https_url(url: str) -> bool:
    if any(ch.isspace() for ch in url) or not url.startswith("https://"):
        return False
    authority = re.split(r"[/?#]", url[len("https://") :], maxsplit=1)[0]
    if authority.startswith("["):
        host = authority.split("]", 1)[0].lstrip("[")
    else:
        host = authority.split(":", 1)[0]
    return bool(host)


def _check_triple(where: str, channel: str, value: object) -> list[str]:
    if not isinstance(value, dict):
        return [
            f"{where}: channels.{channel} must be null or a {{version,url,sha256}} object"
        ]
    errors = []
    version = value.get("version")
    if not isinstance(version, str) or not version or any(c.isspace() for c in version):
        errors.append(
            f"{where}: channels.{channel}.version must be non-blank without whitespace"
        )
    url = value.get("url")
    if not isinstance(url, str) or not _valid_https_url(url):
        errors.append(f"{where}: channels.{channel}.url must be an https:// URL")
    sha256 = value.get("sha256")
    if not isinstance(sha256, str) or not SHA256_RE.match(sha256):
        errors.append(
            f"{where}: channels.{channel}.sha256 must be 64 lowercase hex characters"
        )
    return errors


def _floor_errors(where: str, entry: dict) -> list[str]:
    supports = entry.get("supports")
    if not isinstance(supports, dict):
        return []
    min_build = supports.get("min_build")
    if not isinstance(min_build, int) or isinstance(min_build, bool):
        return []
    errors: list[str] = []
    for channel in ("nightly", "verified"):
        release = _populated(entry, channel)
        if release is None:
            continue
        version = release.get("version")
        match = BUILD_RE.search(version) if isinstance(version, str) else None
        if match and int(match.group(1)) < min_build:
            errors.append(
                f"{where}: channels.{channel} build b{match.group(1)} is below "
                f"supports.min_build b{min_build}; refusing to publish"
            )
    return errors


def _targets(manifest: dict) -> list[tuple[str, dict]]:
    targets: list[tuple[str, dict]] = []
    rocm_base = manifest.get("rocm_base")
    if isinstance(rocm_base, dict):
        targets.append(("rocm_base", rocm_base))
    runners = manifest.get("runners")
    if isinstance(runners, list):
        for entry in runners:
            if isinstance(entry, dict):
                entry_id = entry.get("id")
                name = (
                    entry_id if isinstance(entry_id, str) and entry_id else "<unknown>"
                )
                targets.append((name, entry))
    return targets


def _sequence_errors(manifest: dict) -> list[str]:
    runners = manifest.get("runners")
    if not isinstance(runners, list) or not runners:
        return ["runners must be a non-empty array"]
    return []


def _target_errors(targets: list[tuple[str, dict]]) -> list[str]:
    errors: list[str] = []
    for name, entry in targets:
        where = f"runner {name!r}" if name != "rocm_base" else "rocm_base"
        errors.extend(_check_supports(entry, where))
        errors.extend(_malformed(where, entry))
        errors.extend(_floor_errors(where, entry))
        errors.extend(_verified_equality(where, entry))
    return errors


def _provenance_errors(
    manifest: dict, manifest_path: Path | None, root: Path | None
) -> list[str]:
    if not has_populated_verified(manifest):
        return []
    if manifest_path is None:
        return [
            "verified channel is populated but manifest path is unavailable "
            "for signed catalog provenance verification"
        ]
    try:
        verify_catalog_bundle(
            manifest_path, root=(root if root is not None else Path.cwd())
        )
    except ProvenanceError as exc:
        return [str(exc)]
    return []


def check(
    manifest: dict,
    *,
    require_populated: bool,
    manifest_path: Path | None = None,
    root: Path | None = None,
) -> list[str]:
    errors: list[str] = []
    if manifest.get("schema") != EXPECTED_SCHEMA:
        errors.append(f"schema must be {EXPECTED_SCHEMA!r}")
    targets = _targets(manifest)
    errors.extend(_sequence_errors(manifest))
    errors.extend(_target_errors(targets))
    errors.extend(_completeness(targets, require_populated))
    errors.extend(_provenance_errors(manifest, manifest_path, root))
    return errors


def _verified_equality(where: str, entry: dict) -> list[str]:
    nightly = _populated(entry, "nightly")
    verified = _populated(entry, "verified")
    if verified is None:
        return []
    if nightly is None:
        return [f"{where}: verified is populated but nightly is null; cannot publish"]
    for key in ("version", "url", "sha256"):
        if verified.get(key) != nightly.get(key):
            return [
                f"{where}: verified.{key} does not equal nightly.{key}; refusing to publish"
            ]
    return []


def _completeness(
    targets: list[tuple[str, dict]], require_populated: bool
) -> list[str]:
    any_populated = any(
        _populated(entry, "nightly") is not None for _, entry in targets
    )
    if not require_populated and not any_populated:
        return []
    return [
        f"{name!r}: nightly channel is null; publication gate refuses an "
        "incomplete default channel set"
        if name != "rocm_base"
        else "rocm_base: nightly channel is null; publication gate refuses an "
        "incomplete default channel set"
        for name, entry in targets
        if _populated(entry, "nightly") is None
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Publication gate for runners.json (supports + completeness)."
    )
    parser.add_argument("--runners-json", default="runners.json")
    parser.add_argument("--require-populated", action="store_true")
    args = parser.parse_args(argv)
    path = _resolve_inside(args.runners_json)
    if path is None:
        raise fail(
            f"refusing to access a path outside the working directory: {args.runners_json}"
        )
    manifest = _load_manifest(path)
    errors = check(
        manifest,
        require_populated=args.require_populated,
        manifest_path=path,
        root=Path.cwd(),
    )
    if errors:
        for message in errors:
            print(f"ERROR: {message}", file=sys.stderr)
        return 1
    mode = "strict" if args.require_populated else "default"
    print(f"publication gate OK ({mode}): {len(_targets(manifest))} targets checked")
    return 0


if __name__ == "__main__":
    sys.exit(main())
