#!/usr/bin/env python3
"""Tests for scripts/install.sh (S-76 signed bootstrap)."""

from __future__ import annotations

import os
import subprocess
import tempfile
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


class InstallScriptBehavioralTests(unittest.TestCase):
    """Behavioral fingerprint test with stubbed PATH and no real root/apt.

    N6 regression: a fake gpg that reports a wrong fingerprint must make
    install.sh fail before any keyring/sources/apt mutation. The mutant
    ``[[ "$got_fpr" == "$EXPECTED_KEY_FPR" ]] || die`` -> ``true || die``
    proceeds through the stubs and exits 0, failing this test.
    """

    def make_stubs(self, root: Path, fpr: str) -> tuple[Path, Path, Path]:
        bin_dir = root / "bin"
        bin_dir.mkdir()
        log = root / "stub.log"
        log.write_text("", encoding="utf-8")
        tmpdir = root / "tmp"
        tmpdir.mkdir()

        def write_stub(name: str, body: str) -> None:
            path = bin_dir / name
            path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
            path.chmod(0o755)

        write_stub("id", "printf '0\\n'\n")
        write_stub(
            "uname",
            'if [ "${1:-}" = "-m" ]; then echo x86_64; else echo x86_64; fi\n',
        )
        write_stub(
            "curl",
            """printf 'curl %s\\n' "$*" >> "$STUB_LOG"
out=""
prev=""
for arg in "$@"; do
  if [ "$prev" = "-o" ]; then out="$arg"; fi
  prev="$arg"
done
if [ -n "$out" ]; then printf 'FAKE KEY\\n' > "$out"; fi
exit 0
""",
        )
        write_stub(
            "gpg",
            """printf 'gpg %s\\n' "$*" >> "$STUB_LOG"
case " $* " in
  *" --show-keys "*) printf 'fpr:::::::::%s:\\n' "$STUB_FPR" ;;
  *" --dearmor "*)
    out=""
    prev=""
    for arg in "$@"; do
      if [ "$prev" = "--output" ]; then out="$arg"; fi
      prev="$arg"
    done
    if [ -n "$out" ]; then printf 'FAKE KEYRING\\n' > "$out"; fi
    ;;
esac
exit 0
""",
        )
        write_stub(
            "install",
            """printf 'install %s\\n' "$*" >> "$STUB_LOG"
exit 0
""",
        )
        write_stub(
            "apt-get",
            """printf 'apt-get %s\\n' "$*" >> "$STUB_LOG"
exit 0
""",
        )
        write_stub("strixd", "exit 0\n")
        osrel = root / "os-release"
        osrel.write_text("ID=ubuntu\nID_LIKE=debian\n", encoding="utf-8")
        return bin_dir, log, tmpdir

    def run_install(self, fpr: str) -> tuple[subprocess.CompletedProcess, str]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        bin_dir, log, tmpdir = self.make_stubs(root, fpr)
        env = dict(os.environ)
        env["PATH"] = f"{bin_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}"
        env["STUB_LOG"] = str(log)
        env["STUB_FPR"] = fpr
        env["TMPDIR"] = str(tmpdir)
        env["STRIXD_OS_RELEASE_FILE"] = str(root / "os-release")
        result = subprocess.run(
            ["bash", str(SCRIPT)],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        return result, log.read_text(encoding="utf-8")

    def test_wrong_fingerprint_fails_before_keyring_or_apt_mutation(self) -> None:
        result, log = self.run_install("0" * 40)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("fingerprint mismatch", result.stderr)
        self.assertIn(FINGERPRINT, result.stderr)
        self.assertNotIn("install -d", log)
        self.assertNotIn("sudo", log)
        self.assertNotIn("apt-get", log)
        self.assertNotIn("--dearmor", log)

    def test_expected_fingerprint_completes_with_stubbed_system(self) -> None:
        result, log = self.run_install(FINGERPRINT)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Installed from signed strixd repository: strixd", result.stdout)
        self.assertIn("--show-keys", log)
        self.assertIn("--dearmor", log)
        self.assertIn("/etc/apt/keyrings", log)
        self.assertIn("/etc/apt/sources.list.d/strixd-nightly.list", log)
        self.assertIn("apt-get update", log)


if __name__ == "__main__":
    unittest.main()
