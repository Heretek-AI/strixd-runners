#!/usr/bin/env python3
"""Wiring guards for the signed verified-gate promotion flow (issue #244).

Pins the trust boundary:
* gate reports require a detached cosign bundle verified against the
  dedicated verified-gate.yml workflow identity (not an arbitrary URL);
* promote-verified.yml downloads only an artifact from a successful
  main-branch verified-gate.yml run, checks its metadata/metadata/files,
  installs cosign before validation, and never exposes write tokens on
  the validation steps;
* ci.yml installs cosign before the manifest gates that verify signed
  catalog provenance for populated verified channels.
"""

from __future__ import annotations

import importlib.util
import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
VALIDATE = REPO_ROOT / "scripts" / "validate-gate-report.py"
PROMOTE = WORKFLOWS / "promote-verified.yml"
GATE_WORKFLOW = WORKFLOWS / "verified-gate.yml"
CI = WORKFLOWS / "ci.yml"
VERIFIED_SAN = (
    "https://github.com/Heretek-AI/strixd-runners/"
    ".github/workflows/verified-gate.yml@refs/heads/main"
)


def _load_validator_module():
    spec = importlib.util.spec_from_file_location("validate_gate_report", VALIDATE)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class GatePromotionWiringTest(unittest.TestCase):
    def test_validator_pins_verified_gate_workflow_identity(self) -> None:
        module = _load_validator_module()
        pattern = module.GATE_REPORT_IDENTITY_REGEXP
        self.assertTrue(re.search(pattern, VERIFIED_SAN))
        self.assertFalse(
            re.search(
                pattern,
                "https://github.com/Heretek-AI/strixd-runners/"
                ".github/workflows/promote-verified.yml@refs/heads/main",
            )
        )
        self.assertFalse(
            re.search(
                pattern,
                "https://github.com/Heretek-AI/strixd-runners/"
                ".github/workflows/verified-gate.yml@refs/heads/other",
            )
        )
        self.assertFalse(
            re.search(
                pattern,
                "https://github.com/Heretek-AI/strixd/.github/workflows/"
                "verified-gate.yml@refs/heads/main",
            )
        )
        self.assertEqual(
            module.GATE_REPORT_OIDC_ISSUER,
            "https://token.actions.githubusercontent.com",
        )

    def test_promote_workflow_uses_trusted_signed_artifact_not_url(self) -> None:
        text = PROMOTE.read_text(encoding="utf-8")
        self.assertNotIn("gate_report_url", text)
        self.assertNotIn("GATE_REPORT_URL", text)
        self.assertIsNone(re.search(r"curl[^\n]*GATE_REPORT|GATE_REPORT[^\n]*curl", text))
        self.assertIn("gate_run_id", text)
        self.assertIn("gh run download", text)
        self.assertIn("actions/runs/", text)
        self.assertIn(".github/workflows/verified-gate.yml", text)
        self.assertIn('run.get("event") == "workflow_dispatch"', text)
        self.assertIn('run.get("head_branch") == "main"', text)
        self.assertIn('run.get("conclusion") == "success"', text)
        self.assertIn('allowed = {"gate-report.json", "gate-report.json.bundle"}', text)
        self.assertIn("--report \"$RUNNER_TEMP/gate/gate-report.json\"", text)
        self.assertIn("--bundle \"$RUNNER_TEMP/gate/gate-report.json.bundle\"", text)
        self.assertNotIn("--verify-key", text)
        self.assertNotIn("--skip", text.lower())
        # Validation must run only after cosign is installed.
        self.assertLess(
            text.index("name: Install cosign 3.1.7"),
            text.index("name: Validate signed gate report against nightly"),
        )
        self.assertLess(
            text.index("name: Download signed gate report"),
            text.index("name: Validate signed gate report against nightly"),
        )
        # Least privilege: read-only GITHUB_TOKEN on the job; app token
        # (scoped to contents/PR write) is what lands the registry PR.
        self.assertIn("actions: read", text)
        self.assertIn("id-token: write", text)
        self.assertIn("permission-contents: write", text)
        self.assertNotIn("\n      contents: write", text)
        self.assertIn("scripts/land-registry-change.sh", text)
        self.assertIn("actions/create-github-app-token@", text)

    def test_verified_gate_workflow_runs_on_hardware_and_signs(self) -> None:
        text = GATE_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("workflow_dispatch:", text)
        self.assertIn("runs-on: [self-hosted, stx-halo, rocm, gfx1151]", text)
        self.assertIn("scripts/run-verified-gate.py", text)
        self.assertIn("id-token: write", text)
        self.assertIn("cosign sign-blob --yes", text)
        self.assertIn("cosign verify-blob", text)
        self.assertIn(
            "^https://github[.]com/Heretek-AI/strixd-runners/[.]github/workflows/verified-gate[.]yml@refs/heads/main$",
            text,
        )
        self.assertIn("https://token.actions.githubusercontent.com", text)
        self.assertIn("actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02", text)
        self.assertIn("name: verified-gate-${{ inputs.runner_id }}", text)
        self.assertIn("gate-report.json.bundle", text)
        self.assertIn("ref: main", text)

    def test_ci_installs_cosign_before_manifest_provenance_gates(self) -> None:
        text = CI.read_text(encoding="utf-8")
        cosign = text.index("name: Install cosign 3.1.7")
        consistency = text.index("name: Check runners.json entries correspond to building paths")
        publication = text.index("name: Check publication gate")
        self.assertLess(cosign, consistency)
        self.assertLess(cosign, publication)
        self.assertIn("scripts/check-runners-consistency.py", text)
        self.assertIn("scripts/check-publication-gate.py", text)
        self.assertIn("bash scripts/sign-runners-json.sh --verify", text)


if __name__ == "__main__":
    unittest.main()
