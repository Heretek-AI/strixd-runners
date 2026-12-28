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

A populated ``verified`` channel also requires a valid cosign-signed
``<runners-json>.bundle`` covering the exact manifest bytes; direct
verified edits bypassing promotion fail closed.

Exit 1 with ``ERROR:`` lines on stderr naming every offending entry.
No network calls are made (except cosign bundle verification when a
``verified`` channel is populated). Input paths are confined to the
repo root (``--root``, default the current directory).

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

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from verified_provenance import (  # noqa: E402
    ProvenanceError,
    has_populated_verified,
    verify_catalog_bundle,
)

EXPECTED_SCHEMA = "strixd.runners.v1"
REPO_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
REQUIRED_STRING_FIELDS = (
    "id",
    "engine",
    "upstream_repo",
    "configuration",
    "recipe_dir",
)
BUILDING_FILES = ("Dockerfile", "nfpm.yaml", "build.sh")
BASE_FILES = ("Dockerfile", "nfpm.yaml")


def fail(message: str) -> "SystemExit":
    print(f"ERROR: {message}", file=sys.stderr)
    return SystemExit(1)


def _resolve_inside(root: Path, raw: str) -> Path | None:
    """Resolve ``raw`` inside ``root``; ``None`` when it escapes."""
    base = root.resolve()
    candidate = Path(raw)
    resolved = (candidate if candidate.is_absolute() else base / candidate).resolve()
    return resolved if resolved.is_relative_to(base) else None


def _split_pattern_body(arm: str) -> tuple[str, str] | None:
    """Split ``pattern) body`` at the first unquoted, unescaped ``)``."""
    quote: str | None = None
    escaped = False
    for index, ch in enumerate(arm):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and quote != "'":
            escaped = True
            continue
        if quote is not None:
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            quote = ch
        elif ch == ")":
            return arm[:index], arm[index + 1 :]
    return None


def _decode_shell_word(word: str) -> tuple[str, bool]:
    """Decode one Bash pattern word to its literal match string.

    Returns ``(literal, has_unquoted_glob)``. Single quotes are fully
    literal; double quotes keep a backslash literal except before
    ``$ ` " \\`` and newline (Bash rules); unquoted backslashes
    escape the next character. Unquoted glob characters flag the
    word as non-literal so the caller fails closed.
    """
    out: list[str] = []
    glob = False
    quote: str | None = None
    escaped = False
    for ch in word:
        if escaped:
            if quote == '"' and ch not in '$`"\\\n':
                out.append("\\")
            out.append(ch)
            escaped = False
            continue
        if quote == "'":
            if ch == "'":
                quote = None
            else:
                out.append(ch)
            continue
        if ch == "\\" and quote != "'":
            escaped = True
            continue
        if quote == '"':
            if ch == '"':
                quote = None
            else:
                out.append(ch)
            continue
        if ch in "'\"":
            quote = ch
        elif ch in "*?[]":
            glob = True
            out.append(ch)
        else:
            out.append(ch)
    if escaped:
        out.append("\\")
    return "".join(out), glob


def _pattern_alternatives(pattern: str) -> set[str]:
    """Literal alternatives of a case pattern list.

    Splits on ``|`` outside quotes, decodes Bash quoting per word,
    and drops non-literal (glob) alternatives — fail closed.
    """
    pattern = pattern.strip()
    if pattern.startswith("("):
        pattern = pattern[1:]
    accepted: set[str] = set()
    quote: str | None = None
    escaped = False
    # Split on unquoted | by scanning with quote state.
    parts: list[str] = []
    buf: list[str] = []
    for ch in pattern:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\" and quote != "'":
            buf.append(ch)
            escaped = True
            continue
        if quote is not None:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            buf.append(ch)
            quote = ch
        elif ch == "|":
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    for word in parts:
        literal, glob = _decode_shell_word(word.strip())
        if literal and not glob:
            accepted.add(literal)
    return accepted


def _accepted_from_arm(arm: str) -> set[str]:
    """Accepted patterns of one case arm; empty unless its body accepts.

    The arm is ``pattern) body ;;`` (the ``;;`` is already stripped by
    the caller). Only an empty body or a lone ``:`` no-op counts as
    accepting, so a rejection arm such as ``vulkan) (exit 1) ;;``
    never contributes.
    """
    arm = "\n".join(
        line for line in arm.splitlines() if not line.strip().startswith("#")
    )
    split = _split_pattern_body(arm)
    if split is None:
        return set()
    pattern, body = split
    if body.strip() not in ("", ":"):
        return set()
    return _pattern_alternatives(pattern)


def accepted_configurations(build_sh_text: str) -> set[str] | None:
    """Parse accepting empty arms of the CONFIGURATION case block.

    Arms are split on ``;;`` across line boundaries, so ``);;`` and
    a ``;;`` on the following line both count. Returns ``None`` when
    no ``case "$CONFIGURATION"`` block exists.
    """
    match = re.search(
        r'^[ \t]*case\s+"?\$CONFIGURATION"?\s+in\b(?P<body>.*?)((?:^[ \t]*esac\b)|(?:;;[ \t]*esac\b))',
        build_sh_text,
        re.DOTALL | re.MULTILINE,
    )
    if match is None:
        return None
    accepted: set[str] = set()
    for arm in match.group("body").split(";;"):
        accepted.update(_accepted_from_arm(arm))
    return accepted


def _check_rocm_base(manifest: dict, root: Path) -> list[str]:
    rocm_base = manifest.get("rocm_base")
    if not isinstance(rocm_base, dict):
        return ["rocm_base must be an object"]
    base_dir = rocm_base.get("recipe_dir", "runners/rocm-nightly-gfx1151")
    if not isinstance(base_dir, str) or not base_dir:
        return ["rocm_base.recipe_dir must be a non-empty string"]
    resolved = _resolve_inside(root, base_dir)
    if resolved is None:
        return [f"rocm_base recipe_dir escapes the repo root: {base_dir}"]
    return [
        f"rocm_base is missing {base_dir}/{name}"
        for name in BASE_FILES
        if not (resolved / name).is_file()
    ]


def _entry_name(entry: dict, index: int, seen_ids: set[str]) -> tuple[str, list[str]]:
    where = f"runners[{index}]"
    errors: list[str] = []
    entry_id = entry.get("id")
    if isinstance(entry_id, str) and entry_id:
        where = f"runner {entry_id!r}"
        if entry_id in seen_ids:
            errors.append(f"duplicate runner id: {entry_id}")
        seen_ids.add(entry_id)
    return where, errors


def _check_entry_fields(entry: dict, where: str) -> list[str]:
    errors = [
        f"{where}: {key} must be a non-empty string"
        for key in REQUIRED_STRING_FIELDS
        if not isinstance(entry.get(key), str) or not entry.get(key, "").strip()
    ]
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
    return errors


def _check_configuration(
    resolved: Path, where: str, recipe_dir: str, configuration: object
) -> list[str]:
    build_sh = resolved / "build.sh"
    if (
        not build_sh.is_file()
        or not isinstance(configuration, str)
        or not configuration
    ):
        return []
    try:
        text = build_sh.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [f"{where}: cannot read {recipe_dir}/build.sh: {exc}"]
    accepted = accepted_configurations(text)
    if accepted is None:
        return [
            f"{where}: {recipe_dir}/build.sh has no CONFIGURATION case to verify against"
        ]
    if configuration not in accepted:
        return [
            f"{where}: configuration {configuration!r} is not buildable by "
            f"{recipe_dir}/build.sh (accepted: {sorted(accepted)}); "
            "the manifest must not advertise unbuildable configurations"
        ]
    return []


def _check_building_path(entry: dict, where: str, root: Path) -> list[str]:
    recipe_dir = entry.get("recipe_dir")
    if not isinstance(recipe_dir, str) or not recipe_dir:
        return []
    if Path(recipe_dir).is_absolute():
        return [f"{where}: recipe_dir must be relative: {recipe_dir}"]
    resolved = _resolve_inside(root, recipe_dir)
    if resolved is None:
        return [f"{where}: recipe_dir escapes the repo root: {recipe_dir}"]
    errors = [
        f"{where}: missing building path {recipe_dir}/{name}"
        for name in BUILDING_FILES
        if not (resolved / name).is_file()
    ]
    errors.extend(
        _check_configuration(resolved, where, recipe_dir, entry.get("configuration"))
    )
    return errors


def _check_entry(
    entry: object, index: int, seen_ids: set[str], root: Path
) -> list[str]:
    if not isinstance(entry, dict):
        return [f"runners[{index}] must be an object"]
    where, errors = _entry_name(entry, index, seen_ids)
    errors.extend(_check_entry_fields(entry, where))
    errors.extend(_check_building_path(entry, where, root))
    return errors


def check_manifest(
    manifest: object, root: Path, manifest_path: Path | None = None
) -> list[str]:
    if not isinstance(manifest, dict):
        return ["runners.json top level must be a JSON object"]
    errors: list[str] = []
    if manifest.get("schema") != EXPECTED_SCHEMA:
        errors.append(f"schema must be {EXPECTED_SCHEMA!r}")
    errors.extend(_check_rocm_base(manifest, root))
    runners = manifest.get("runners")
    if not isinstance(runners, list) or not runners:
        return errors + ["runners must be a non-empty array"]
    seen_ids: set[str] = set()
    for index, entry in enumerate(runners):
        errors.extend(_check_entry(entry, index, seen_ids, root))
    if has_populated_verified(manifest):
        if manifest_path is None:
            errors.append(
                "verified channel is populated but manifest path is unavailable "
                "for signed catalog provenance verification"
            )
        else:
            try:
                verify_catalog_bundle(manifest_path, root=root)
            except ProvenanceError as exc:
                errors.append(str(exc))
    return errors


def _load_manifest(path: Path) -> dict:
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise fail(f"runners.json not found: {path}")
    except json.JSONDecodeError as exc:
        raise fail(f"runners.json is not valid JSON: {path}: {exc}")
    except UnicodeDecodeError as exc:
        raise fail(f"runners.json is not valid UTF-8: {path}: {exc}")
    if not isinstance(manifest, dict):
        raise fail("runners.json top level must be a JSON object")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify every runners.json entry has a building path."
    )
    parser.add_argument("--runners-json", default="runners.json")
    parser.add_argument("--root", default=".")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    candidate = Path(args.runners_json)
    resolved = (
        candidate if candidate.is_absolute() else Path.cwd().resolve() / candidate
    ).resolve()
    if not resolved.is_relative_to(root):
        raise fail(
            f"refusing to access a path outside the repo root: {args.runners_json}"
        )
    path = resolved
    manifest = _load_manifest(path)
    errors = check_manifest(manifest, root, path)
    if errors:
        for message in errors:
            print(f"ERROR: {message}", file=sys.stderr)
        return 1
    print(
        f"runners.json consistency OK: {len(manifest.get('runners', []))} entries, "
        "all configurations buildable"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
