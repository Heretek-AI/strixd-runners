#!/usr/bin/env python3
"""Tests for ``scripts/check-runners-consistency.py`` (S-14/S-13).

Pins the gate that stopped ``runners.json`` advertising unbuildable
configurations: accepting case-arm parsing (including rejection
arms, quoted patterns, and comment handling) plus a manifest-level
check that a ``vulkan`` entry for a ROCm-only Engine fails while
the matching ``rocm-gfx1151`` entry passes.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "check-runners-consistency.py"
_CATALOG_IDENTITY = (
    r"^https://github[.]com/Heretek-AI/strixd-runners/"
    r"[.]github/workflows/(nightly-build|promote-verified)[.]yml@refs/heads/main$"
)
_ISSUER = "https://token.actions.githubusercontent.com"
_FAKE_COSIGN = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_COSIGN_LOG"
if [ "${FAKE_COSIGN_RC:-0}" != "0" ]; then
  echo "injected cosign verification failure" >&2
  exit "${FAKE_COSIGN_RC:-1}"
fi
exit 0
"""
_spec = importlib.util.spec_from_file_location("consistency", SCRIPT)
assert _spec is not None and _spec.loader is not None
consistency = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(consistency)


def case_block(body: str) -> str:
    return f'case "$CONFIGURATION" in\n{body}\nesac\n'


class AcceptedConfigurationsTest(unittest.TestCase):
    def test_simple_accept_and_reject(self) -> None:
        text = case_block('rocm-gfx1151) ;;\nvulkan) die "no" ;;\n*) die "x" ;;')
        self.assertEqual(consistency.accepted_configurations(text), {"rocm-gfx1151"})

    def test_multi_alternative(self) -> None:
        text = case_block("rocm-gfx1151 | vulkan) ;;")
        self.assertEqual(
            consistency.accepted_configurations(text), {"rocm-gfx1151", "vulkan"}
        )

    def test_no_space_and_next_line_terminators(self) -> None:
        self.assertEqual(
            consistency.accepted_configurations(case_block("rocm-gfx1151);;")),
            {"rocm-gfx1151"},
        )
        self.assertEqual(
            consistency.accepted_configurations(case_block("rocm-gfx1151)\n;;")),
            {"rocm-gfx1151"},
        )

    def test_rejection_subshell_body_not_accepted(self) -> None:
        text = case_block("vulkan) (exit 1) ;;\nrocm-gfx1151) ;;")
        self.assertEqual(consistency.accepted_configurations(text), {"rocm-gfx1151"})

    def test_colon_noop_accepts(self) -> None:
        text = case_block("rocm-gfx1151) : ;;")
        self.assertEqual(consistency.accepted_configurations(text), {"rocm-gfx1151"})

    def test_quoted_pipe_is_one_literal(self) -> None:
        text = case_block('"rocm-gfx1151|vulkan") ;;')
        self.assertEqual(
            consistency.accepted_configurations(text), {"rocm-gfx1151|vulkan"}
        )

    def test_unquoted_escape_decodes(self) -> None:
        text = case_block(r"rocm\-gfx1151) ;;")
        self.assertEqual(consistency.accepted_configurations(text), {"rocm-gfx1151"})

    def test_glob_alternative_fails_closed(self) -> None:
        text = case_block("[v]ulkan) ;;")
        self.assertEqual(consistency.accepted_configurations(text), set())

    def test_commented_header_does_not_shadow(self) -> None:
        text = '# case "$CONFIGURATION" in x) ;; esac\n' + case_block(
            "rocm-gfx1151) ;;"
        )
        self.assertEqual(consistency.accepted_configurations(text), {"rocm-gfx1151"})

    def test_no_case_returns_none(self) -> None:
        self.assertIsNone(consistency.accepted_configurations("echo hi\n"))


class ManifestConsistencyCliTest(unittest.TestCase):
    def write_tree(self, root: Path, configuration: str) -> dict:
        recipe = root / "runners" / "fake"
        recipe.mkdir(parents=True)
        (recipe / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
        (recipe / "nfpm.yaml").write_text("name: fake\n", encoding="utf-8")
        (recipe / "build.sh").write_text(
            '#!/usr/bin/env bash\ncase "$CONFIGURATION" in\n'
            'rocm-gfx1151) ;;\nvulkan) die "no vulkan" ;;\nesac\n',
            encoding="utf-8",
        )
        base = root / "runners" / "rocm-nightly-gfx1151"
        base.mkdir(parents=True)
        (base / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
        (base / "nfpm.yaml").write_text("name: base\n", encoding="utf-8")
        return {
            "schema": "strixd.runners.v1",
            "rocm_base": {
                "target": "gfx1151",
                "source_index": "https://example.invalid/",
                "channels": {"nightly": None, "verified": None},
            },
            "runners": [
                {
                    "id": "fake-rocm-gfx1151",
                    "engine": "fake",
                    "upstream_repo": "owner/fake",
                    "configuration": configuration,
                    "recipe_dir": "runners/fake",
                    "channels": {"nightly": None, "verified": None},
                }
            ],
        }

    def run_cli(self, root: Path, manifest_obj: dict) -> subprocess.CompletedProcess:
        (root / "runners.json").write_text(json.dumps(manifest_obj), encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(root)],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    def run_cli_with_provenance(
        self,
        root: Path,
        manifest_obj: dict,
        *,
        with_bundle: bool = False,
        fake_cosign_rc: int | None = None,
    ) -> tuple[subprocess.CompletedProcess, str]:
        (root / "runners.json").write_text(json.dumps(manifest_obj), encoding="utf-8")
        env = {
            k: v
            for k, v in os.environ.items()
            if k
            not in {
                "COSIGN_BIN",
                "STRIXD_CATALOG_VERIFY_KEY",
            }
        }
        log = root / "cosign.log"
        if with_bundle:
            (root / "runners.json.bundle").write_text(
                '{"fake": true}\n', encoding="utf-8"
            )
        if fake_cosign_rc is not None:
            fake = root / "cosign"
            fake.write_text(_FAKE_COSIGN, encoding="utf-8")
            fake.chmod(0o755)
            env["COSIGN_BIN"] = str(fake)
            env["FAKE_COSIGN_LOG"] = str(log)
            env["FAKE_COSIGN_RC"] = str(fake_cosign_rc)
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(root)],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        argv = log.read_text(encoding="utf-8") if log.exists() else ""
        return result, argv

    def direct_verified_manifest(self, root: Path) -> dict:
        manifest_obj = self.write_tree(root, "rocm-gfx1151")
        nightly = {
            "version": "b1.0",
            "url": "https://example.invalid/pkg.deb",
            "sha256": "a" * 64,
        }
        manifest_obj["runners"][0]["channels"]["nightly"] = nightly
        manifest_obj["runners"][0]["channels"]["verified"] = dict(nightly)
        return manifest_obj

    def test_direct_verified_population_without_signed_bundle_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result, _ = self.run_cli_with_provenance(
                root, self.direct_verified_manifest(root)
            )
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn("bundle", result.stderr.lower())

    def test_direct_verified_population_with_invalid_signature_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result, _ = self.run_cli_with_provenance(
                root,
                self.direct_verified_manifest(root),
                with_bundle=True,
                fake_cosign_rc=1,
            )
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn("signature", result.stderr.lower())

    def test_direct_verified_population_with_valid_signed_bundle_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result, argv = self.run_cli_with_provenance(
                root,
                self.direct_verified_manifest(root),
                with_bundle=True,
                fake_cosign_rc=0,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("verify-blob", argv)
            self.assertIn(_CATALOG_IDENTITY, argv)
            self.assertIn("--certificate-oidc-issuer", argv)
            self.assertIn(_ISSUER, argv)

    def test_rocm_entry_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = self.run_cli(root, self.write_tree(root, "rocm-gfx1151"))
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_vulkan_entry_for_rocm_only_engine_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = self.run_cli(root, self.write_tree(root, "vulkan"))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("not buildable", result.stderr)


if __name__ == "__main__":
    unittest.main()
