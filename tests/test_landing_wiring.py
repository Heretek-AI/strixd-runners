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

    def test_nightly_supports_pages_refresh_dispatch_input(self) -> None:
        text = (WORKFLOWS / "nightly-build.yml").read_text(encoding="utf-8")
        self.assertIn("      refresh_pages:\n", text)
        self.assertIn("REFRESH_PAGES: ${{ inputs.refresh_pages }}", text)
        self.assertIn("refresh_pages requested; skipping change detection and rebuild.", text)
        self.assertIn("inputs.refresh_pages == true", text)

    def test_nightly_supports_target_filter_dispatch_input(self) -> None:
        # Operational verification path: force-build only named targets
        # from a main-ref workflow_dispatch (keeps OIDC identity main).
        text = (WORKFLOWS / "nightly-build.yml").read_text(encoding="utf-8")
        self.assertIn("      targets:\n", text)
        self.assertIn("FORCE_TARGETS: ${{ inputs.targets }}", text)
        self.assertIn("unknown target id(s)", text)
        self.assertIn("targets filter applied", text)

    def test_pages_job_seeds_from_latest_per_target_releases(self) -> None:
        # Regression: seeding from only the single latest release drops
        # targets absent from an incremental release; seed the newest
        # complete pair per target while skipping the current matrix.
        text = (WORKFLOWS / "nightly-build.yml").read_text(encoding="utf-8")
        self.assertIn("Seed unchanged packages from per-target releases", text)
        self.assertIn("python3 scripts/seed-pages-packages.py", text)
        self.assertIn("MATRIX_JSON: ${{ needs.changes.outputs.matrix }}", text)
        self.assertNotIn("Seed unchanged packages from latest release", text)

    def test_pages_upload_action_pins_nested_upload_artifact(self) -> None:
        # Regression (2026-12-24 run 51670139087): upload-pages-artifact v3
        # referenced actions/upload-artifact@v4 (a tag), rejected by the
        # org's sha_pinning_required policy at job setup. v4.0.0 pins
        # the nested upload to the allowlisted full SHA.
        text = (WORKFLOWS / "nightly-build.yml").read_text(encoding="utf-8")
        self.assertIn(
            "actions/upload-pages-artifact@7b1f4a764d45c48632c6b24a0339c27f5614fb0b # v4.0.0",
            text,
        )
        self.assertNotIn(
            "actions/upload-pages-artifact@56afc609e74202658d3ffba0e8f6dda462b719fa",
            text,
        )

    def test_admit_onboarding_uses_workspace_contained_built_file(self) -> None:
        # Regression: admit-onboarding-runners.py enforces workspace-
        # contained paths; passing $RUNNER_TEMP/built.json directly failed
        # the publish job before any signing/landing.
        text = (WORKFLOWS / "nightly-build.yml").read_text(encoding="utf-8")
        block = text.split("Update runners.json nightly channels", 1)[1].split(
            "Publication gate (strict", 1
        )[0]
        self.assertIn('cp "$RUNNER_TEMP/built.json" .built-targets.json', block)
        self.assertIn("--built .built-targets.json", block)
        self.assertNotIn('--built "$RUNNER_TEMP/built.json"', block)
        self.assertIn("trap 'rm -f .built-targets.json' EXIT", block)

    def test_app_token_steps_pin_v3_5_and_scope_permissions(self) -> None:
        # Regression (run 51688450079 + PR #57 CI): v1.11.7 warned that
        # permission-* inputs are unsupported; removing them tripped
        # zizmor's high-severity dangerous use of GitHub App tokens for
        # blanket installation permissions. v3.5.0 supports scoped
        # permission inputs and must keep both in every landing job.
        for filename in ("nightly-build.yml", "promote-verified.yml"):
            text = (WORKFLOWS / filename).read_text(encoding="utf-8")
            self.assertIn(
                "actions/create-github-app-token@acaece7d8da19e4b5d04e168913c70a76932682e # v3.5.0",
                text,
                filename,
            )
            self.assertIn("permission-contents: write", text, filename)
            self.assertIn("permission-pull-requests: write", text, filename)
            self.assertIn("app-id: ${{ vars.APP_ID }}", text, filename)
            self.assertNotIn("${ vars.APP_ID }", text, filename)
            self.assertIn("Normalize GitHub App private key (PKCS#8)", text, filename)
            self.assertIn("openssl pkcs8 -topk8 -nocrypt", text, filename)
            self.assertIn(
                "private-key: ${{ steps.app_key.outputs.private_key }}",
                text,
                filename,
            )

    def test_app_doc_documents_auto_merge_prerequisite(self) -> None:
        # Regression: landing failed with enablePullRequestAutoMerge until
        # repository allow_auto_merge was enabled.
        text = (REPO_ROOT / "docs" / "GITHUB_APP.md").read_text(encoding="utf-8")
        self.assertIn("Allow auto-merge", text)
        self.assertIn("allow_auto_merge", text)

    def test_pages_job_fetches_authenticated_core_release_and_checks_parity(self) -> None:
        text = (WORKFLOWS / "nightly-build.yml").read_text(encoding="utf-8")
        pages = text.split("\n  pages:\n", 1)[1]
        self.assertIn("fetch-core-release.py discover", pages)
        self.assertIn("fetch-core-release.py stage", pages)
        self.assertIn("check-pages-parity.py", pages)
        self.assertIn("core-release/verified.json", pages)
        self.assertIn("INSTALL_SCRIPT: scripts/install.sh", pages)
        self.assertIn("INSTALL_VERSION: ${{ github.run_id }}", pages)

    def test_watchdog_verifies_signed_installer_and_key(self) -> None:
        text = (WORKFLOWS / "watchdog.yml").read_text(encoding="utf-8")
        self.assertIn("Verify signed installer and public key", text)
        self.assertIn("7F50FDB068975D3AE939DD353A519E42A0332B16", text)
        self.assertIn("INSTALLER_RESULT: ${{ steps.installer.outputs.result }}", text)
        self.assertIn('"${INSTALLER_RESULT:-}" = "failed"', text)

    def test_pages_job_signs_repository_with_gpg_secret(self) -> None:
        # Signed APT/RPM repository: Pages materializes the GPG secret
        # (never inline in the script invocation), passes file paths to
        # the publisher, and always cleans the key material up.
        text = (WORKFLOWS / "nightly-build.yml").read_text(encoding="utf-8")
        pages = text.split("\n  pages:\n", 1)[1]
        self.assertIn("sudo apt-get install -y -qq createrepo-c dpkg-dev gnupg", pages)
        self.assertIn("APT_GPG_PRIVATE_KEY: ${{ secrets.APT_GPG_PRIVATE_KEY }}", pages)
        self.assertIn("APT_GPG_PASSPHRASE: ${{ secrets.APT_GPG_PASSPHRASE }}", pages)
        self.assertIn("APT_GPG_KEY_FILE: ${{ runner.temp }}/apt-signing-key.asc", pages)
        self.assertIn("Remove APT/RPM signing key material", pages)
        self.assertIn("if: always()", pages.split("Remove APT/RPM signing key material", 1)[1][:120])

    def test_landing_script_requires_app_token(self) -> None:
        script = (REPO_ROOT / "scripts" / "land-registry-change.sh").read_text(
            encoding="utf-8"
        )
        self.assertIn("LANDING_TOKEN", script)
        self.assertIn("--auto --merge", script)


if __name__ == "__main__":
    unittest.main()
