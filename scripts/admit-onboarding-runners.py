#!/usr/bin/env python3
"""Admit built onboarding runners into ``runners.json`` (R6 onboarding).

New runners are staged in ``scripts/onboarding-runners.json`` so the
nightly matrix builds them before they enter the signed registry:
this script appends an entry for every onboarding id present in the
built-targets list and not yet in ``runners.json`` (metadata copied,
``channels`` initialized to the all-null shape). The nightly workflow
then populates the nightly channel (``update-runners-json.py``), runs
the strict publication gate, signs ``runners.json``, and lands the
registry change through the protected-branch flow.

Stdlib only, no network. Paths must stay inside the working directory;
the manifest is rewritten atomically preserving the update script's
formatting (insertion order, indent=2, trailing newline).

Usage:
  admit-onboarding-runners.py --built built.json \
      --onboarding scripts/onboarding-runners.json [--file runners.json]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

REQUIRED_FIELDS = ("id", "engine", "upstream_repo", "configuration", "recipe_dir")
ENTRY_KEYS = ("id", "engine", "upstream_repo", "configuration", "recipe_dir")
SUPPORTS_KEYS = {"draft_kinds", "min_build", "accel"}


def die(message: str) -> "SystemExit":
    print(f"ERROR: {message}", file=sys.stderr)
    return SystemExit(1)


def _resolve_input_path(raw_path: str) -> Path:
    base = Path.cwd().resolve()
    candidate = (base / raw_path).resolve()
    if not candidate.is_relative_to(base):
        raise die(
            f"refusing to access a path outside the working directory: {raw_path}"
        )
    return candidate


def _load_json(path: Path, label: str) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise die(f"{label} not found: {path}")
    except json.JSONDecodeError as exc:
        raise die(f"{label} is not valid JSON: {path}: {exc}")
    except OSError as exc:
        raise die(f"{label} cannot be read: {path}: {exc}")


def _write_manifest_atomically(manifest: dict, path: Path) -> None:
    text = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=".runners-json.", dir=str(path.parent or ".")
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
        raise


def _validate_entry(raw: object, label: str) -> dict:
    if not isinstance(raw, dict):
        raise die(f"{label}: entry must be an object")
    unknown = sorted(set(raw) - (set(ENTRY_KEYS) | {"supports", "channels"}))
    if unknown:
        raise die(f"{label}: unknown key(s): {', '.join(unknown)}")
    for field in REQUIRED_FIELDS:
        value = raw.get(field)
        if not isinstance(value, str) or not value:
            raise die(f"{label}: {field} must be a non-empty string")
    supports = raw.get("supports")
    if supports is not None:
        if not isinstance(supports, dict) or set(supports) - SUPPORTS_KEYS:
            raise die(
                f"{label}: supports must be an object with draft_kinds/min_build/accel only"
            )
    return raw


def admit(manifest: dict, onboarding: list[dict], built_ids: set[str]) -> list[str]:
    runners = manifest.get("runners")
    if not isinstance(runners, list):
        raise die("runners.json .runners is not an array")
    existing = {
        entry.get("id")
        for entry in runners
        if isinstance(entry, dict) and isinstance(entry.get("id"), str)
    }
    admitted: list[str] = []
    for raw in onboarding:
        entry = _validate_entry(raw, "onboarding entry")
        if entry["id"] in existing or entry["id"] not in built_ids:
            continue
        new_entry = {key: entry[key] for key in ENTRY_KEYS}
        if entry.get("supports") is not None:
            new_entry["supports"] = entry["supports"]
        new_entry["channels"] = {"nightly": None, "verified": None}
        runners.append(new_entry)
        existing.add(entry["id"])
        admitted.append(entry["id"])
    return admitted


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Admit built onboarding runners into runners.json."
    )
    parser.add_argument(
        "--file", default=os.environ.get("RUNNERS_JSON", "runners.json")
    )
    parser.add_argument(
        "--onboarding",
        default=os.environ.get(
            "ONBOARDING_RUNNERS_JSON", "scripts/onboarding-runners.json"
        ),
    )
    parser.add_argument("--built", required=True)
    args = parser.parse_args(argv)

    manifest_path = _resolve_input_path(args.file)
    onboarding_path = _resolve_input_path(args.onboarding)
    built_path = _resolve_input_path(args.built)

    manifest = _load_json(manifest_path, "runners.json")
    if not isinstance(manifest, dict):
        raise die("runners.json top level must be a JSON object")
    onboarding = _load_json(onboarding_path, "onboarding runners file")
    if not isinstance(onboarding, list):
        raise die("onboarding runners file must be a JSON array")
    built = _load_json(built_path, "built targets file")
    if not isinstance(built, list):
        raise die("built targets file must be a JSON array")
    built_ids = {
        item.get("id")
        for item in built
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }

    admitted = admit(manifest, onboarding, built_ids)
    if admitted:
        _write_manifest_atomically(manifest, manifest_path)
        print(f"admitted onboarding runner(s): {', '.join(admitted)}")
    else:
        print("no onboarding runners to admit")
    return 0


if __name__ == "__main__":
    sys.exit(main())
