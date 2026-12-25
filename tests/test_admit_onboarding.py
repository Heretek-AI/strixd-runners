#!/usr/bin/env python3
"""Tests for scripts/admit-onboarding-runners.py (R6 runner onboarding)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "admit-onboarding-runners.py"
ONBOARDING = REPO_ROOT / "scripts" / "onboarding-runners.json"


class AdmitOnboardingTests(unittest.TestCase):
    def _fixture(self, root: Path) -> None:
        (root / "runners.json").write_text(
            json.dumps(
                {
                    "schema": "strixd.runners.v1",
                    "rocm_base": {
                        "target": "gfx1151",
                        "source_index": "https://example.invalid/",
                        "channels": {"nightly": None, "verified": None},
                    },
                    "runners": [
                        {
                            "id": "existing-rocm-gfx1151",
                            "engine": "llama-cpp",
                            "upstream_repo": "ggml-org/llama.cpp",
                            "configuration": "rocm-gfx1151",
                            "recipe_dir": "runners/llama-cpp",
                            "channels": {
                                "nightly": {
                                    "version": "1.0.0",
                                    "url": "https://example.invalid/x.deb",
                                    "sha256": "0" * 64,
                                },
                                "verified": None,
                            },
                        }
                    ],
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        (root / "onboarding.json").write_text(
            json.dumps(
                [
                    {
                        "id": "gufo-rocm-gfx1151",
                        "engine": "gufo",
                        "upstream_repo": "gufo-org/gufo",
                        "configuration": "rocm-gfx1151",
                        "recipe_dir": "runners/gufo",
                    },
                    {
                        "id": "other-rocm-gfx1151",
                        "engine": "other",
                        "upstream_repo": "org/other",
                        "configuration": "rocm-gfx1151",
                        "recipe_dir": "runners/other",
                    },
                ],
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        (root / "built.json").write_text(
            json.dumps([{"id": "gufo-rocm-gfx1151"}, {"id": "existing-rocm-gfx1151"}]),
            encoding="utf-8",
        )

    def _run(self, root: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--file",
                "runners.json",
                "--onboarding",
                "onboarding.json",
                "--built",
                "built.json",
            ],
            cwd=root,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            text=True,
            capture_output=True,
            check=False,
        )

    def test_admits_only_built_missing_entries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._fixture(root)
            result = self._run(root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("gufo-rocm-gfx1151", result.stdout)
            manifest = json.loads((root / "runners.json").read_text(encoding="utf-8"))
            ids = [entry["id"] for entry in manifest["runners"]]
            self.assertEqual(ids, ["existing-rocm-gfx1151", "gufo-rocm-gfx1151"])
            gufo = manifest["runners"][1]
            self.assertEqual(
                list(gufo.keys()),
                [
                    "id",
                    "engine",
                    "upstream_repo",
                    "configuration",
                    "recipe_dir",
                    "channels",
                ],
            )
            self.assertEqual(gufo["channels"], {"nightly": None, "verified": None})
            # Unbuilt onboarding entry is not admitted; existing untouched.
            self.assertNotIn("other-rocm-gfx1151", ids)
            existing = manifest["runners"][0]
            self.assertEqual(existing["channels"]["nightly"]["version"], "1.0.0")

            # Idempotent second run.
            again = self._run(root)
            self.assertEqual(again.returncode, 0, again.stderr)
            self.assertIn("no onboarding runners", again.stdout)
            manifest_again = json.loads(
                (root / "runners.json").read_text(encoding="utf-8")
            )
            self.assertEqual(manifest_again, manifest)

    def test_rejects_malformed_onboarding_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._fixture(root)
            onboarding = json.loads(
                (root / "onboarding.json").read_text(encoding="utf-8")
            )
            del onboarding[0]["recipe_dir"]
            (root / "onboarding.json").write_text(
                json.dumps(onboarding), encoding="utf-8"
            )
            result = self._run(root)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("recipe_dir", result.stderr)
            manifest = json.loads((root / "runners.json").read_text(encoding="utf-8"))
            self.assertEqual(len(manifest["runners"]), 1)

    def test_real_onboarding_file_is_well_formed(self) -> None:
        data = json.loads(ONBOARDING.read_text(encoding="utf-8"))
        self.assertIsInstance(data, list)
        for entry in data:
            # W4-03: entries carry exactly the five required keys,
            # optionally followed by `supports` (copied verbatim on
            # admission) — anything else is rejected at admission.
            self.assertIn(
                list(entry.keys()),
                [
                    ["id", "engine", "upstream_repo", "configuration", "recipe_dir"],
                    [
                        "id",
                        "engine",
                        "upstream_repo",
                        "configuration",
                        "recipe_dir",
                        "supports",
                    ],
                ],
            )
            recipe_dir = REPO_ROOT / entry["recipe_dir"]
            self.assertTrue((recipe_dir / "Dockerfile").is_file(), entry["id"])
            self.assertTrue((recipe_dir / "build.sh").is_file(), entry["id"])


if __name__ == "__main__":
    unittest.main()
