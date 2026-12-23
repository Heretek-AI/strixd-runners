#!/usr/bin/env python3
"""Wiring guard: engine build.sh scripts must send optional
bearer auth to the GitHub API (issue #6 follow-up).

Regression context (2026-12-23 nightly): every engine leg died
resolving its upstream commit because unauthenticated
api.github.com calls from shared GitHub-hosted runner IPs hit
403 rate limits. build.sh scripts accept GITHUB_TOKEN/GH_TOKEN;
CI passes GH_TOKEN into the dispatch step.
"""

from __future__ import annotations

import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


class BuildApiAuthTests(unittest.TestCase):
    def test_every_engine_build_script_sends_optional_bearer_auth(self) -> None:
        scripts = sorted(REPO_ROOT.glob("runners/*/build.sh"))
        self.assertTrue(scripts, "expected engine build.sh scripts")
        for script in scripts:
            text = script.read_text(encoding="utf-8")
            if "api.github.com" not in text and "GITHUB_API_BASE" not in text:
                continue
            with self.subTest(script=str(script.relative_to(REPO_ROOT))):
                self.assertIn('api_token="${GITHUB_TOKEN:-${GH_TOKEN:-}}"', text)
                # Token via curl config on fd 3, never via argv
                # (-H appears in /proc cmdline on shared hosts).
                self.assertIn("auth_args=(--config /dev/fd/3)", text)
                self.assertIn(
                    'exec 3<<<"header = \\"Authorization: Bearer $api_token\\""',
                    text,
                )
                self.assertNotIn('-H "Authorization', text)


if __name__ == "__main__":
    unittest.main()
