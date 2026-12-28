#!/usr/bin/env python3
"""Behavioral tests for ``scripts/resolve-rocm-nightly.sh`` (N8, issue #278).

Runs the real shell script with a stubbed ``curl`` in PATH serving a
fixture AMD tarball index (the script enforces https via curl flags, so
the HTTP transport is stubbed instead of switching to http). Proves the
newest matching non-test tarball is selected and missing/empty/failure
cases fail closed. The ``candidates[-1]`` -> ``candidates[0]`` mutation
selects the oldest tarball and fails the newest-selection test.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "resolve-rocm-nightly.sh"
INDEX_URL = "https://fixtures.invalid/rocm/core/tarball/"


def _html(files: list[dict]) -> str:
    return (
        "<!doctype html><html><script>\n"
        f"const files = {json.dumps(files)};\n"
        "</script></html>\n"
    )


class ResolveRocmNightlyTest(unittest.TestCase):
    def run_resolver(
        self,
        html: str | None,
        *,
        arch: str | None = None,
        curl_fail: bool = False,
    ) -> tuple[subprocess.CompletedProcess, str]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        fixture = root / "index.html"
        if html is not None:
            fixture.write_text(html, encoding="utf-8")
        stub_dir = root / "bin"
        stub_dir.mkdir()
        log = root / "curl.log"
        log.write_text("", encoding="utf-8")
        curl = stub_dir / "curl"
        curl.write_text(
            "#!/bin/sh\n"
            'printf \'curl %s\\n\' "$*" >> "$STUB_LOG"\n'
            'if [ "${STUB_CURL_FAIL:-0}" != "0" ]; then\n'
            '  echo "curl: (22) injected failure" >&2\n'
            "  exit 22\n"
            "fi\n"
            'cat "$ROCM_INDEX_FIXTURE"\n',
            encoding="utf-8",
        )
        curl.chmod(0o755)
        env = dict(os.environ)
        env["PATH"] = f"{stub_dir}:{env.get('PATH', '/usr/bin:/bin')}"
        env["ROCM_INDEX_FIXTURE"] = str(fixture)
        env["STUB_LOG"] = str(log)
        env["STUB_CURL_FAIL"] = "1" if curl_fail else "0"
        env["ROCM_TARBALL_INDEX_URL"] = INDEX_URL
        args = [str(SCRIPT)]
        if arch is not None:
            args.append(arch)
        result = subprocess.run(
            args,
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        return result, log.read_text(encoding="utf-8")

    def test_selects_newest_non_test_matching_tarball(self) -> None:
        fixture = _html(
            [
                {
                    "name": "therock-dist-linux-gfx1151-10.4.0a20261220.tar.gz",
                    "mtime": 1000.0,
                },
                {
                    "name": "therock-dist-linux-gfx1151-10.4.0a20261227.tar.gz",
                    "mtime": 2000.0,
                },
                {
                    "name": "therock-dist-linux-gfx1151-tests-10.4.0a20261228.tar.gz",
                    "mtime": 3000.0,
                },
                {
                    "name": "therock-dist-linux-gfx1150-10.4.0a20261229.tar.gz",
                    "mtime": 4000.0,
                },
                {
                    "name": "therock-dist-linux-gfx1151-10.4.0a20261227.tar.gz.sig",
                    "mtime": 5000.0,
                },
            ]
        )
        result, log = self.run_resolver(fixture)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["arch"], "gfx1151")
        self.assertEqual(payload["version"], "10.4.0a20261227")
        self.assertEqual(
            payload["filename"], "therock-dist-linux-gfx1151-10.4.0a20261227.tar.gz"
        )
        self.assertEqual(
            payload["url"],
            INDEX_URL + "therock-dist-linux-gfx1151-10.4.0a20261227.tar.gz",
        )
        self.assertEqual(payload["mtime"], 2000.0)
        self.assertIn("--proto =https", log)
        self.assertIn("--proto-redir =https", log)
        self.assertIn(INDEX_URL, log)

    def test_missing_files_array_fails_closed(self) -> None:
        result, _ = self.run_resolver("<html><body>no index array here</body></html>")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("could not locate const files", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_empty_files_array_fails_closed(self) -> None:
        result, _ = self.run_resolver(_html([]))
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("no tarball found for arch=gfx1151", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_tests_only_archive_fails_closed(self) -> None:
        result, _ = self.run_resolver(
            _html(
                [
                    {
                        "name": "therock-dist-linux-gfx1151-tests-10.4.0a20261228.tar.gz",
                        "mtime": 3000.0,
                    }
                ]
            )
        )
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("no tarball found for arch=gfx1151", result.stderr)

    def test_curl_failure_fails_closed(self) -> None:
        result, _ = self.run_resolver(_html([]), curl_fail=True)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("injected failure", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_custom_arch_selects_that_arch_only(self) -> None:
        fixture = _html(
            [
                {
                    "name": "therock-dist-linux-gfx1151-10.4.0a20261227.tar.gz",
                    "mtime": 2000.0,
                },
                {
                    "name": "therock-dist-linux-gfx1150-10.4.0a20261226.tar.gz",
                    "mtime": 1500.0,
                },
            ]
        )
        result, _ = self.run_resolver(fixture, arch="gfx1150")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["arch"], "gfx1150")
        self.assertEqual(payload["version"], "10.4.0a20261226")


if __name__ == "__main__":
    unittest.main()
