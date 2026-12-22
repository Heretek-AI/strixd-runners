#!/usr/bin/env python3
"""Tests for ``scripts/sign-runners-json.sh`` (S-43 prep harness).

The harness is dry-run by default; keyless signing uses the
confirmed identity (Depth-0, 2026-12-21) with an env kill-switch.
Local-key
sign/verify/tamper runs only when a cosign binary is available
(COSIGN_BIN or PATH); CI installs a pinned cosign.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "sign-runners-json.sh"


def cosign_bin() -> str | None:
    env_bin = os.environ.get("COSIGN_BIN")
    if env_bin and Path(env_bin).is_file():
        return env_bin
    return shutil.which("cosign")


class SignHarnessTest(unittest.TestCase):
    def run_harness(
        self, cwd: Path, *args: str, extra_env: dict | None = None
    ) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env.pop("SIGNED_CATALOG_IDENTITY_CONFIRMED", None)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [str(SCRIPT), *args],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

    def test_dry_run_default_signs_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "runners.json").write_text(
                '{"schema": "strixd.runners.v1"}\n', encoding="utf-8"
            )
            result = self.run_harness(root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("dry-run", result.stdout)
            self.assertFalse((root / "runners.json.bundle").exists())

    def test_keyless_kill_switch_refuses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "runners.json").write_text("{}\n", encoding="utf-8")
            result = self.run_harness(
                root, "--keyless", extra_env={"SIGNED_CATALOG_IDENTITY_CONFIRMED": "0"}
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("kill-switch", result.stderr)

    def test_keyless_verify_uses_confirmed_defaults(self) -> None:
        # No identity args: the confirmed defaults apply, so the
        # failure moves past identity validation to the bundle /
        # cosign stage (never the identity-required refusal).
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "runners.json").write_text("{}\n", encoding="utf-8")
            result = self.run_harness(root, "--verify")
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("--identity-regexp", result.stderr)

    def test_keyless_verify_kill_switch_refuses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "runners.json").write_text("{}\n", encoding="utf-8")
            (root / "runners.json.bundle").write_text("{}\n", encoding="utf-8")
            result = self.run_harness(
                root, "--verify", extra_env={"SIGNED_CATALOG_IDENTITY_CONFIRMED": "0"}
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("kill-switch", result.stderr)

    @unittest.skipUnless(cosign_bin(), "cosign binary not available")
    def test_local_key_sign_verify_and_tamper(self) -> None:
        cosign = cosign_bin()
        assert cosign is not None
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog = {"schema": "strixd.runners.v1", "runners": []}
            (root / "runners.json").write_text(json.dumps(catalog), encoding="utf-8")
            env = {"COSIGN_BIN": cosign, "COSIGN_PASSWORD": "testpass"}
            gen = subprocess.run(
                [
                    cosign,
                    "generate-key-pair",
                    "--output-key-prefix",
                    str(root / "cosign"),
                ],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
                env={**os.environ, "COSIGN_PASSWORD": "testpass"},
            )
            self.assertEqual(gen.returncode, 0, gen.stderr)
            sign = self.run_harness(
                root, "--key", str(root / "cosign.key"), extra_env=env
            )
            self.assertEqual(sign.returncode, 0, sign.stderr)
            self.assertTrue((root / "runners.json.bundle").is_file())
            verify = self.run_harness(
                root,
                "--verify",
                "--verify-key",
                str(root / "cosign.pub"),
                extra_env=env,
            )
            self.assertEqual(verify.returncode, 0, verify.stderr)
            tampered = dict(catalog, runners=[{"id": "evil"}])
            (root / "runners.json").write_text(json.dumps(tampered), encoding="utf-8")
            bad = self.run_harness(
                root,
                "--verify",
                "--verify-key",
                str(root / "cosign.pub"),
                extra_env=env,
            )
            self.assertNotEqual(bad.returncode, 0)


if __name__ == "__main__":
    unittest.main()
