#!/usr/bin/env python3
"""Golden-fixture tests for ``scripts/update-runners-json.py`` (S-13).

Covers the nightly write path, exact nightly->verified promotion,
``--force`` verified writes, the ``rocm_base`` alias target, and
fail cases: uppercase/short sha256, whitespace version, non-https
or host-less URLs, verified/nightly mismatch without ``--force``,
promotion from a null nightly, unknown ids, and missing fields.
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
SCRIPT = REPO_ROOT / "scripts" / "update-runners-json.py"
SHA = "c" * 64
URL = "https://example.invalid/pkg.tar.gz"
RUNNER_ID = "llama-cpp-rocm-gfx1151"
# Env fallbacks the updater honours; scrubbed so tests are hermetic.
_ENV_FALLBACKS = {"RUNNERS_JSON", "RUNNER_ID", "CHANNEL", "VERSION", "URL", "SHA256"}


def manifest(nightly: object = None) -> dict:
    return {
        "schema": "strixd.runners.v1",
        "rocm_base": {
            "target": "gfx1151",
            "source_index": "https://nightly.repo.amd.com/rocm/core/tarball/",
            "channels": {"nightly": None, "verified": None},
        },
        "runners": [
            {
                "id": RUNNER_ID,
                "engine": "llama-cpp",
                "upstream_repo": "ggml-org/llama.cpp",
                "configuration": "rocm-gfx1151",
                "recipe_dir": "runners/llama-cpp",
                "channels": {"nightly": nightly, "verified": None},
            }
        ],
    }


POPULATED = {"version": "b1.0", "url": URL, "sha256": SHA}


class UpdateRunnersJsonTest(unittest.TestCase):
    def run_updater(
        self, args: list[str], manifest_obj: dict
    ) -> tuple[subprocess.CompletedProcess, dict, Path]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        target = root / "runners.json"
        target.write_text(json.dumps(manifest_obj), encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k not in _ENV_FALLBACKS}
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--file", "runners.json", *args],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        return result, json.loads(target.read_text(encoding="utf-8")), root

    def explicit_args(self, **overrides: str) -> list[str]:
        values = {
            "version": "b1.0",
            "url": URL,
            "sha256": SHA,
        }
        values.update(overrides)
        return [
            "--id",
            RUNNER_ID,
            "--channel",
            "nightly",
            "--version",
            values["version"],
            "--url",
            values["url"],
            "--sha256",
            values["sha256"],
        ]

    def assert_fails(self, args: list[str], manifest_obj: dict | None = None) -> None:
        result, _, _ = self.run_updater(args, manifest_obj or manifest())
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("ERROR:", result.stderr)

    def test_nightly_write_passes_and_is_atomic(self) -> None:
        result, updated, root = self.run_updater(self.explicit_args(), manifest())
        self.assertEqual(result.returncode, 0, result.stderr)
        entry = updated["runners"][0]["channels"]["nightly"]
        self.assertEqual(entry, POPULATED)
        self.assertEqual(json.loads(result.stdout), POPULATED)
        leftovers = [
            p.name for p in root.iterdir() if p.name.startswith(".runners-json.")
        ]
        self.assertEqual(leftovers, [])

    def test_promote_verified_copies_nightly_exactly(self) -> None:
        args = ["--id", RUNNER_ID, "--channel", "verified"]
        result, updated, _ = self.run_updater(args, manifest(dict(POPULATED)))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(updated["runners"][0]["channels"]["verified"], POPULATED)

    def test_verified_force_write_passes(self) -> None:
        args = [
            "--id",
            RUNNER_ID,
            "--channel",
            "verified",
            "--version",
            "b2.0",
            "--url",
            URL,
            "--sha256",
            "d" * 64,
            "--force",
        ]
        result, updated, _ = self.run_updater(args, manifest(dict(POPULATED)))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            updated["runners"][0]["channels"]["verified"]["version"], "b2.0"
        )

    def test_rocm_base_target_passes(self) -> None:
        args = [
            "--id",
            "rocm_base",
            "--channel",
            "nightly",
            "--version",
            "10.4.0",
            "--url",
            URL,
            "--sha256",
            SHA,
        ]
        result, updated, _ = self.run_updater(args, manifest())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            updated["rocm_base"]["channels"]["nightly"]["version"], "10.4.0"
        )

    def test_uppercase_sha_fails(self) -> None:
        self.assert_fails(self.explicit_args(sha256=SHA.upper()))

    def test_short_sha_fails(self) -> None:
        self.assert_fails(self.explicit_args(sha256=SHA[:63]))

    def test_whitespace_version_fails(self) -> None:
        self.assert_fails(self.explicit_args(version="b1.0 beta"))

    def test_http_url_fails(self) -> None:
        self.assert_fails(self.explicit_args(url="http://example.invalid/pkg.tar.gz"))

    def test_hostless_url_fails(self) -> None:
        self.assert_fails(self.explicit_args(url="https:///pkg.tar.gz"))

    def test_verified_mismatch_without_force_fails(self) -> None:
        args = [
            "--id",
            RUNNER_ID,
            "--channel",
            "verified",
            "--version",
            "b9.9",
            "--url",
            URL,
            "--sha256",
            SHA,
        ]
        self.assert_fails(args, manifest(dict(POPULATED)))

    def test_verified_sha_prefix_mismatch_without_force_fails(self) -> None:
        # Same version/url as nightly; sha256 differs in the last
        # char (63-char shared prefix). Equality, not prefix, rules.
        args = [
            "--id",
            RUNNER_ID,
            "--channel",
            "verified",
            "--version",
            POPULATED["version"],
            "--url",
            URL,
            "--sha256",
            SHA[:63] + "d",
        ]
        self.assert_fails(args, manifest(dict(POPULATED)))

    def test_verified_url_mismatch_without_force_fails(self) -> None:
        args = [
            "--id",
            RUNNER_ID,
            "--channel",
            "verified",
            "--version",
            POPULATED["version"],
            "--url",
            "https://example.invalid/other.tar.gz",
            "--sha256",
            SHA,
        ]
        self.assert_fails(args, manifest(dict(POPULATED)))

    def test_promote_from_null_nightly_fails(self) -> None:
        self.assert_fails(["--id", RUNNER_ID, "--channel", "verified"], manifest())

    def run_updater_with_injected_failure(
        self, patch_source: str, manifest_obj: dict
    ) -> tuple[subprocess.CompletedProcess, str, str, list[str]]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        target = root / "runners.json"
        original = json.dumps(manifest_obj)
        target.write_text(original, encoding="utf-8")
        inject_dir = root / "inject"
        inject_dir.mkdir()
        (inject_dir / "sitecustomize.py").write_text(patch_source, encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k not in _ENV_FALLBACKS}
        env["PYTHONPATH"] = str(inject_dir)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--file", "runners.json", *self.explicit_args()],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        after = target.read_text(encoding="utf-8")
        leftovers = [
            p.name for p in root.iterdir() if p.name.startswith(".runners-json.")
        ]
        return result, original, after, leftovers

    def test_atomic_write_replace_failure_preserves_original_and_cleans_temp(self) -> None:
        patch = (
            "import os\n"
            "def _boom(src, dst):\n"
            "    raise OSError('injected os.replace failure')\n"
            "os.replace = _boom\n"
        )
        result, original, after, leftovers = self.run_updater_with_injected_failure(
            patch, manifest()
        )
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("injected os.replace failure", result.stderr)
        self.assertEqual(after, original)
        self.assertEqual(leftovers, [])

    def test_atomic_write_fsync_failure_preserves_original_and_cleans_temp(self) -> None:
        patch = (
            "import os\n"
            "def _boom(fd):\n"
            "    raise OSError('injected os.fsync failure')\n"
            "os.fsync = _boom\n"
        )
        result, original, after, leftovers = self.run_updater_with_injected_failure(
            patch, manifest()
        )
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("injected os.fsync failure", result.stderr)
        self.assertEqual(after, original)
        self.assertEqual(leftovers, [])

    def test_unknown_id_fails(self) -> None:
        args = self.explicit_args()
        args[args.index(RUNNER_ID)] = "nope-rocm-gfx1151"
        self.assert_fails(args)

    def test_missing_sha_fails(self) -> None:
        args = [
            "--id",
            RUNNER_ID,
            "--channel",
            "nightly",
            "--version",
            "b1.0",
            "--url",
            URL,
        ]
        self.assert_fails(args)


if __name__ == "__main__":
    unittest.main()
