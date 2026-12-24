#!/usr/bin/env python3
"""Wiring guards for protected-branch landing (issue #6).

Regression context (2026-12-24): three successive nightly
publishes died at the landing step —
1. direct push to main rejected by ruleset (GH013),
2. workflow token cannot create PRs (org setting), and
3. bot-authored PR heads never trigger required checks, so
   auto-merge stalls forever on the missing hygiene check.
Landing must run as a GitHub App via
scripts/land-registry-change.sh in both nightly and promote
workflows; no workflow may push HEAD:main directly.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"


class LandingWiringTests(unittest.TestCase):
    def test_no_direct_push_to_main_anywhere(self) -> None:
        offenders: list[str] = []
        for path in sorted(WORKFLOWS.glob("*.yml")):
            text = path.read_text(encoding="utf-8")
            if re.search(r"HEAD:main\b|HEAD:refs/heads/main\b", text):
                offenders.append(path.name)
        self.assertEqual([], offenders)

    def test_nightly_lands_via_app_token_helper(self) -> None:
        text = (WORKFLOWS / "nightly-build.yml").read_text(encoding="utf-8")
        self.assertIn("actions/create-github-app-token@", text)
        self.assertIn("scripts/land-registry-change.sh", text)
        self.assertIn("LANDING_TOKEN:", text)

    def test_promote_lands_via_app_token_helper(self) -> None:
        text = (WORKFLOWS / "promote-verified.yml").read_text(encoding="utf-8")
        self.assertIn("actions/create-github-app-token@", text)
        self.assertIn("scripts/land-registry-change.sh", text)

    def test_pages_job_not_gated_on_publish(self) -> None:
        # A landing failure must not skip APT/RPM publication:
        # pages needs [changes, build], never publish.
        text = (WORKFLOWS / "nightly-build.yml").read_text(encoding="utf-8")
        pages_block = text.split("\n  pages:\n", 1)[1]
        self.assertIn("needs: [changes, build]", pages_block)
        self.assertNotIn("needs.publish", pages_block.split("steps:")[0])

    def test_pages_job_seeds_from_latest_release(self) -> None:
        text = (WORKFLOWS / "nightly-build.yml").read_text(encoding="utf-8")
        self.assertIn("Seed unchanged packages from latest release", text)
        self.assertIn("gh release download", text)

    def test_landing_script_requires_app_token(self) -> None:
        script = (REPO_ROOT / "scripts" / "land-registry-change.sh").read_text(
            encoding="utf-8"
        )
        self.assertIn("LANDING_TOKEN", script)
        self.assertIn("--auto --merge", script)


if __name__ == "__main__":
    unittest.main()
