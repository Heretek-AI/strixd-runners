#!/usr/bin/env python3
"""Tests for ``scripts/check-publication-gate.py`` (S-35, runners side).

Pins: all-null back-compat passes in default mode; strict mode
refuses null nightly channels naming the entry; mixed
populated/null fails default mode; ``supports.min_build``
below-floor refusal naming the entry; ``supports`` shape
validation (unknown keys, bool/zero floor, bad draft_kinds);
verified==nightly equality; malformed channel triples; and
``supports`` preservation through ``update-runners-json.py``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GATE = REPO_ROOT / "scripts" / "check-publication-gate.py"
UPDATER = REPO_ROOT / "scripts" / "update-runners-json.py"
SHA = "e" * 64
URL = "https://example.invalid/pkg.tar.gz"
_ENV_FALLBACKS = {"RUNNERS_JSON", "RUNNER_ID", "CHANNEL", "VERSION", "URL", "SHA256"}


def triple(version: str = "b12000") -> dict:
    return {"version": version, "url": URL, "sha256": SHA}


def entry(
    entry_id: str = "llama-cpp-rocm-gfx1151",
    nightly: object = None,
    verified: object = None,
    supports: object = None,
) -> dict:
    result = {
        "id": entry_id,
        "engine": "llama-cpp",
        "upstream_repo": "ggml-org/llama.cpp",
        "configuration": "rocm-gfx1151",
        "recipe_dir": "runners/llama-cpp",
        "channels": {"nightly": nightly, "verified": verified},
    }
    if supports is not None:
        result["supports"] = supports
    return result


def manifest(entries: list, rocm_nightly: object = None) -> dict:
    return {
        "schema": "strixd.runners.v1",
        "rocm_base": {
            "target": "gfx1151",
            "source_index": "https://nightly.repo.amd.com/rocm/core/tarball/",
            "channels": {"nightly": rocm_nightly, "verified": None},
        },
        "runners": entries,
    }


class PublicationGateTest(unittest.TestCase):
    def run_gate(self, manifest_obj: dict, *extra: str) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "runners.json").write_text(
                json.dumps(manifest_obj), encoding="utf-8"
            )
            env = {k: v for k, v in os.environ.items() if k not in _ENV_FALLBACKS}
            return subprocess.run(
                [sys.executable, str(GATE), *extra],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )

    def full_manifest(self, **entry_kwargs: object) -> dict:
        return manifest(
            [entry(nightly=triple(), **entry_kwargs)],
            rocm_nightly=triple("10.4.0"),
        )

    def test_all_null_passes_default(self) -> None:
        result = self.run_gate(manifest([entry()]))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_strict_refuses_null_naming_entry(self) -> None:
        result = self.run_gate(manifest([entry()]), "--require-populated")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("llama-cpp-rocm-gfx1151", result.stderr)
        self.assertIn("rocm_base", result.stderr)

    def test_mixed_populated_fails_default(self) -> None:
        result = self.run_gate(self.full_manifest())
        self.assertEqual(result.returncode, 0, result.stderr)
        mixed = manifest(
            [entry(nightly=triple()), entry("gufo-rocm-gfx1151")],
            rocm_nightly=triple("10.4.0"),
        )
        mixed_result = self.run_gate(mixed)
        self.assertNotEqual(mixed_result.returncode, 0)
        self.assertIn("gufo-rocm-gfx1151", mixed_result.stderr)

    def test_below_floor_refused_naming_entry(self) -> None:
        supports = {"draft_kinds": [], "min_build": 11840}
        result = self.run_gate(
            manifest(
                [entry(nightly=triple("b11000"), supports=supports)],
                rocm_nightly=triple("10.4.0"),
            )
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("llama-cpp-rocm-gfx1151", result.stderr)
        self.assertIn("below", result.stderr)

    def test_at_floor_passes(self) -> None:
        supports = {"draft_kinds": ["lilicorr"], "min_build": 11669}
        result = self.run_gate(self.full_manifest(supports=supports))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_supports_unknown_key_fails(self) -> None:
        result = self.run_gate(manifest([entry(supports={"bogus": True})]))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unknown keys", result.stderr)

    def test_supports_bool_min_build_fails(self) -> None:
        result = self.run_gate(manifest([entry(supports={"min_build": True})]))
        self.assertNotEqual(result.returncode, 0)

    def test_supports_zero_min_build_fails(self) -> None:
        result = self.run_gate(manifest([entry(supports={"min_build": 0})]))
        self.assertNotEqual(result.returncode, 0)

    def test_supports_bad_draft_kinds_fails(self) -> None:
        result = self.run_gate(manifest([entry(supports={"draft_kinds": ["a", "a"]})]))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unique", result.stderr)

    def test_supports_accel_token_passes(self) -> None:
        # W4-03: additive accel floor token validates.
        supports = {"draft_kinds": [], "min_build": None, "accel": "accel0"}
        result = self.run_gate(self.full_manifest(supports=supports))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_supports_bad_accel_fails(self) -> None:
        for bad in ["", " ", "has space", "trail ", 0, True]:
            result = self.run_gate(manifest([entry(supports={"accel": bad})]))
            self.assertEqual(result.returncode, 1, f"accel={bad!r} must fail")
            self.assertIn("supports.accel", result.stderr)

    def test_verified_mismatch_fails(self) -> None:
        result = self.run_gate(
            manifest(
                [entry(nightly=triple(), verified=triple("b12001"))],
                rocm_nightly=triple("10.4.0"),
            )
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not equal", result.stderr)

    def test_malformed_sha_fails(self) -> None:
        bad = triple()
        bad["sha256"] = "E" * 64
        result = self.run_gate(
            manifest([entry(nightly=bad)], rocm_nightly=triple("10.4.0"))
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("sha256", result.stderr)

    def test_supports_preserved_through_updater(self) -> None:
        supports = {"draft_kinds": ["lilicorr"], "min_build": 11669}
        manifest_obj = manifest([entry(supports=supports)])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "runners.json").write_text(
                json.dumps(manifest_obj), encoding="utf-8"
            )
            env = {k: v for k, v in os.environ.items() if k not in _ENV_FALLBACKS}
            result = subprocess.run(
                [
                    sys.executable,
                    str(UPDATER),
                    "--file",
                    "runners.json",
                    "--id",
                    "llama-cpp-rocm-gfx1151",
                    "--channel",
                    "nightly",
                    "--version",
                    "b12000",
                    "--url",
                    URL,
                    "--sha256",
                    SHA,
                ],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            updated = json.loads((root / "runners.json").read_text(encoding="utf-8"))
            self.assertEqual(updated["runners"][0]["supports"], supports)


if __name__ == "__main__":
    unittest.main()
