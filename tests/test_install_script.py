#!/usr/bin/env python3
"""Tests for scripts/install.sh (S-76 signed bootstrap)."""

from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "install.sh"
FINGERPRINT = "7F50FDB068975D3AE939DD353A519E42A0332B16"


def _debian_like() -> bool:
    try:
        text = Path("/etc/os-release").read_text(encoding="utf-8")
    except OSError:
        return False
    return any(line in text for line in ("ID=ubuntu", "ID=debian"))


class InstallScriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        result = subprocess.run(
            ["bash", "-n", str(SCRIPT)], text=True, capture_output=True, check=False
        )
        if result.returncode != 0:
            raise AssertionError(result.stderr)

    def test_pins_key_and_fingerprint_and_never_trusted_yes(self) -> None:
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn(FINGERPRINT, text)
        self.assertIn("https://heretek-ai.github.io/strixd-runners", text)
        self.assertIn("signed-by=", text)
        self.assertNotIn("trusted=yes", text)

    def test_rejects_unknown_channel_and_runner(self) -> None:
        for args, expected in (
            (["--channel", "bogus"], "unsupported channel"),
            (["--runner", "bogus"], "unknown runner"),
        ):
            result = subprocess.run(
                ["bash", str(SCRIPT), "--dry-run", *args],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            if _debian_like():
                self.assertIn(expected, result.stderr)

    @unittest.skipUnless(_debian_like(), "dry-run CLI test requires Debian/Ubuntu")
    def test_dry_run_prints_plan_without_writes(self) -> None:
        result = subprocess.run(
            ["bash", str(SCRIPT), "--dry-run", "--runner", "gufo"],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[dry-run]", result.stdout)
        self.assertIn(FINGERPRINT, result.stdout)
        self.assertIn("strixd strixd-runner-gufo", result.stdout)
        self.assertIn("apt-get install", result.stdout)


if __name__ == "__main__":
    unittest.main()
