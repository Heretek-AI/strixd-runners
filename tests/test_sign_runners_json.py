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

    def test_keyless_sign_passes_yes_to_cosign(self) -> None:
        # Regression (nightly 51478673794): cosign's interactive
        # confirmation prompt declines on EOF stdin in CI; the
        # keyless path must pass --yes.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "runners.json").write_text(
                '{"schema": "strixd.runners.v1"}\n', encoding="utf-8"
            )
            argv_log = root / "argv.log"
            fake = root / "cosign"
            fake.write_text(
                "#!/bin/sh\n"
                f"printf '%s\\n' \"$*\" >> {argv_log}\n"
                'for a in "$@"; do :; done\n'
                "exit 0\n",
                encoding="utf-8",
            )
            fake.chmod(0o755)
            result = self.run_harness(
                root, "--keyless", extra_env={"COSIGN_BIN": str(fake)}
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("sign-blob --yes", argv_log.read_text(encoding="utf-8"))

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

    def test_default_identity_regexp_is_san_form(self) -> None:
        import re

        script = (REPO_ROOT / "scripts" / "sign-runners-json.sh").read_text(
            encoding="utf-8"
        )
        match = re.search(r'COSIGN_IDENTITY_REGEXP:-([^}"]+)', script)
        self.assertIsNotNone(match)
        pattern = match.group(1)  # type: ignore[union-attr]
        for subject, expected in [
            (
                "https://github.com/Heretek-AI/strixd-runners/.github/workflows/nightly-build.yml@refs/heads/main",
                True,
            ),
            (
                "https://github.com/Heretek-AI/strixd-runners/.github/workflows/promote-verified.yml@refs/heads/main",
                True,
            ),
            (
                "https://github.com/Heretek-AI/strixd/.github/workflows/release.yml@refs/heads/main",
                False,
            ),
            (
                "repo:Heretek-AI/strixd-runners:.github/workflows/nightly-build.yml@refs/heads/main",
                False,
            ),
        ]:
            self.assertEqual(bool(re.search(pattern, subject)), expected, subject)

    def test_all_identity_pins_are_san_form(self) -> None:
        import re

        base = "https://github.com/Heretek-AI/strixd-runners/.github/workflows"
        nightly = f"{base}/nightly-build.yml@refs/heads/main"
        promote = f"{base}/promote-verified.yml@refs/heads/main"
        matrix = [
            (nightly, True),
            (promote, True),
            (f"{base}/ci.yml@refs/heads/main", False),
            (
                f"https://github.com/Heretek-AI/strixd/.github/workflows/release.yml@refs/heads/main",
                False,
            ),
            (f"{base}/nightly-build.yml@refs/heads/feature-x", False),
            (
                "https://githubXcom/Heretek-AI/strixd-runners/.github/workflows/nightly-build.yml@refs/heads/main",
                False,
            ),
            (
                "repo:Heretek-AI/strixd-runners:.github/workflows/nightly-build.yml@refs/heads/main",
                False,
            ),
            # Anchor/escape boundary negatives: a weakened pin
            # (lost ^, $, or \.yml escape) must fail these.
            (f"prefix-{nightly}", False),
            (f"prefix-{promote}", False),
            (f"{nightly}-other", False),
            (f"{promote}-other", False),
            (nightly.replace(".yml", "Xyml"), False),
            (promote.replace(".yml", "Xyml"), False),
            (nightly.replace("github.com", "githubXcom"), False),
            (promote.replace("github.com", "githubXcom"), False),
        ]
        sites = {
            "harness default": (
                REPO_ROOT / "scripts" / "sign-runners-json.sh",
                r"COSIGN_IDENTITY_REGEXP:-([^}]+)",
            ),
            "watchdog": (
                REPO_ROOT / ".github" / "workflows" / "watchdog.yml",
                r"WATCHDOG_IDENTITY_REGEXP: '([^']+)'",
            ),
            "nightly pin": (
                REPO_ROOT / ".github" / "workflows" / "nightly-build.yml",
                r"nightly-build[^']*--identity-regexp '([^']+)'|--identity-regexp '([^']*nightly[^']+)'",
            ),
            "promote pin": (
                REPO_ROOT / ".github" / "workflows" / "promote-verified.yml",
                r"--identity-regexp '([^']*promote[^']+)'",
            ),
        }
        for label, (path, rx) in sites.items():
            text = path.read_text(encoding="utf-8")
            found = re.search(rx, text)
            self.assertIsNotNone(found, label)
            pattern = next(g for g in found.groups() if g)  # type: ignore[union-attr]
            # Test the production regexp byte-for-byte: no escape
            # normalization (a dropped backslash must fail here).
            if label in ("nightly pin", "promote pin"):
                own = nightly if label == "nightly pin" else promote
                other = promote if label == "nightly pin" else nightly
                self.assertTrue(re.search(pattern, own), f"{label} must accept own SAN")
                self.assertFalse(
                    re.search(pattern, other), f"{label} must reject sibling SAN"
                )
                for subject, exp in matrix:
                    if subject in (own, other):
                        continue
                    self.assertEqual(
                        bool(re.search(pattern, subject)), exp, f"{label}: {subject}"
                    )
            else:
                for subject, exp in matrix:
                    self.assertEqual(
                        bool(re.search(pattern, subject)), exp, f"{label}: {subject}"
                    )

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
