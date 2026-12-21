#!/usr/bin/env python3
"""Check that every ``runners.json`` entry corresponds to a building path.

S-14: the manifest must stop advertising configurations no
``build.sh`` can build (project-maya/gufo have no upstream Vulkan
build; their ``build.sh`` files reject ``vulkan``). For each entry
this script verifies, without executing any build script:

* ``id``/``engine``/``upstream_repo``/``configuration``/``recipe_dir``
  are non-empty strings, ``upstream_repo`` is ``owner/repo``, ids are
  unique, and ``channels`` carries ``nightly``/``verified`` keys;
* ``recipe_dir`` is a relative path inside the repo root containing
  ``Dockerfile``, ``nfpm.yaml`` and ``build.sh`` (the ROCm base has
  no per-engine ``build.sh`` and is checked separately); and
* ``configuration`` is accepted by that ``build.sh``: the accepted
  values are parsed from its ``case "$CONFIGURATION" in ... esac``
  block — a pattern counts as accepted only when its branch is the
  no-op ``;;`` branch, so an explicit ``vulkan) die ...`` rejection
  branch never counts.

Exit 1 with ``ERROR:`` lines on stderr naming every offending entry.
No network calls are made.

Usage:
  check-runners-consistency.py [--runners-json runners.json]
      [--root <repo-root>]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

EXPECTED_SCHEMA = "strixd.runners.v1"
REPO_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
CASE_RE = re.compile(r'case\s+"?\$CONFIGURATION"?\s+in\s*$')


def fail(message: str) -> "SystemExit":
    print(f"ERROR: {message}", file=sys.stderr)
    return SystemExit(1)


def accepted_configurations(build_sh_text: str) -> set[str] | None:
    """Parse accepting ``;;`` branches of the CONFIGURATION case.

    Returns ``None`` when no ``case "$CONFIGURATION"`` block exists.
    """
    lines = build_sh_text.splitlines()
    accepted: set[str] = set()
    in_case = False
    seen_case = False
    for raw in lines:
        line = raw.strip()
        if not in_case:
            if CASE_RE.match(line):
                in_case = True
                seen_case = True
            continue
        if line == "esac":
            break
        if line.startswith("*)"):
            continue
        if ") ;;" in line or line.endswith(") ;;"):
            pattern = line.split(")", 1)[0]
            for alt in pattern.split("|"):
                alt = alt.strip().strip("'\"")
                if alt and "*" not in alt and "?" not in alt:
                    accepted.add(alt)
    return accepted if seen_case else None


def _is_relative_inside(root: Path, rel: str) -> Path | None:
    candidate = (root / rel).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError:
        return None
    return candidate


def check_manifest(manifest: object, root: Path) -> list[str]:
    errors: list[str] = []
    if not isinstance(manifest, dict):
        return ["runners.json top level must be a JSON object"]
    if manifest.get("schema") != EXPECTED_SCHEMA:
        errors.append(f"schema must be {EXPECTED_SCHEMA!r}")
    rocm_base = manifest.get("rocm_base")
    if not isinstance(rocm_base, dict):
        errors.append("rocm_base must be an object")
    else:
        base_dir = rocm_base.get("recipe_dir", "runners/rocm-nightly-gfx1151")
        if not isinstance(base_dir, str) or not base_dir:
            errors.append("rocm_base.recipe_dir must be a non-empty string")
        else:
            resolved = _is_relative_inside(root, base_dir)
            if resolved is None:
                errors.append(f"rocm_base recipe_dir escapes the repo root: {base_dir}")
            else:
                for name in ("Dockerfile", "nfpm.yaml"):
                    if not (resolved / name).is_file():
                        errors.append(f"rocm_base is missing {base_dir}/{name}")
    runners = manifest.get("runners")
    if not isinstance(runners, list) or not runners:
        return errors + ["runners must be a non-empty array"]
    seen_ids: set[str] = set()
    for index, entry in enumerate(runners):
        where = f"runners[{index}]"
        if not isinstance(entry, dict):
            errors.append(f"{where} must be an object")
            continue
        entry_id = entry.get("id")
        if isinstance(entry_id, str) and entry_id:
            where = f"runner {entry_id!r}"
            if entry_id in seen_ids:
                errors.append(f"duplicate runner id: {entry_id}")
            seen_ids.add(entry_id)
        for key in ("id", "engine", "upstream_repo", "configuration", "recipe_dir"):
            value = entry.get(key)
            if not isinstance(value, str) or not value.strip():
                errors.append(f"{where}: {key} must be a non-empty string")
        upstream_repo = entry.get("upstream_repo")
        if (
            isinstance(upstream_repo, str)
            and upstream_repo
            and not REPO_RE.match(upstream_repo)
        ):
            errors.append(f"{where}: upstream_repo must be owner/repo: {upstream_repo}")
        channels = entry.get("channels")
        if (
            not isinstance(channels, dict)
            or "nightly" not in channels
            or "verified" not in channels
        ):
            errors.append(f"{where}: channels must carry nightly and verified keys")
        recipe_dir = entry.get("recipe_dir")
        configuration = entry.get("configuration")
        if not isinstance(recipe_dir, str) or not recipe_dir:
            continue
        if Path(recipe_dir).is_absolute():
            errors.append(f"{where}: recipe_dir must be relative: {recipe_dir}")
            continue
        resolved = _is_relative_inside(root, recipe_dir)
        if resolved is None:
            errors.append(f"{where}: recipe_dir escapes the repo root: {recipe_dir}")
            continue
        for name in ("Dockerfile", "nfpm.yaml", "build.sh"):
            if not (resolved / name).is_file():
                errors.append(f"{where}: missing building path {recipe_dir}/{name}")
        build_sh = resolved / "build.sh"
        if build_sh.is_file() and isinstance(configuration, str) and configuration:
            try:
                text = build_sh.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                errors.append(f"{where}: cannot read {recipe_dir}/build.sh: {exc}")
                continue
            accepted = accepted_configurations(text)
            if accepted is None:
                errors.append(
                    f"{where}: {recipe_dir}/build.sh has no CONFIGURATION case to verify against"
                )
            elif configuration not in accepted:
                errors.append(
                    f"{where}: configuration {configuration!r} is not buildable by "
                    f"{recipe_dir}/build.sh (accepted: {sorted(accepted)}); "
                    "the manifest must not advertise unbuildable configurations"
                )
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify every runners.json entry has a building path."
    )
    parser.add_argument("--runners-json", default="runners.json")
    parser.add_argument("--root", default=".")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    path = Path(args.runners_json)
    if not path.is_absolute():
        path = (root / path).resolve()
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise fail(f"runners.json not found: {path}")
    except json.JSONDecodeError as exc:
        raise fail(f"runners.json is not valid JSON: {path}: {exc}")
    except UnicodeDecodeError as exc:
        raise fail(f"runners.json is not valid UTF-8: {path}: {exc}")
    errors = check_manifest(manifest, root)
    if errors:
        for message in errors:
            print(f"ERROR: {message}", file=sys.stderr)
        return 1
    count = len(manifest.get("runners", [])) if isinstance(manifest, dict) else 0
    print(f"runners.json consistency OK: {count} entries, all configurations buildable")
    return 0


if __name__ == "__main__":
    sys.exit(main())
