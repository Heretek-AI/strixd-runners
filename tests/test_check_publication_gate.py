#!/usr/bin/env python3
"""Tests for ``scripts/check-publication-gate.py`` (S-35, runners side).

Pins: all-null back-compat passes in default mode; strict mode
refuses null nightly channels naming the entry; mixed
populated/null fails default mode; ``supports.min_build``
below-floor refusal naming the entry; ``supports`` shape
validation (unknown keys, bool/zero floor, bad draft_kinds);
verified==nightly equality; malformed channel triples; and
``supports`` preservation through ``update-runners-json.py``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GATE = REPO_ROOT / "scripts" / "check-publication-gate.py"
UPDATER = REPO_ROOT / "scripts" / "update-runners-json.py"
SHA = "e" * 64
URL = "https://example.invalid/pkg.tar.gz"
_ENV_FALLBACKS = {
    "RUNNERS_JSON",
    "RUNNER_ID",
    "CHANNEL",
    "VERSION",
    "URL",
    "SHA256",
    "COSIGN_BIN",
    "STRIXD_CATALOG_VERIFY_KEY",
}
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


def cosign_bin() -> str | None:
    env_bin = os.environ.get("COSIGN_BIN")
    if env_bin and Path(env_bin).is_file():
        return env_bin
    return shutil.which("cosign")


def triple(version: str = "b12000") -> dict:
    return {"version": version, "url": URL, "sha256": SHA}


def entry(
    entry_id: str = "llama-cpp-rocm-gfx1151",
    nightly: object = None,
    verified: object = None,
    supports: object = None,
) -> dict:
    result = {
        "id": entry_id,
        "engine": "llama-cpp",
        "upstream_repo": "ggml-org/llama.cpp",
        "configuration": "rocm-gfx1151",
        "recipe_dir": "runners/llama-cpp",
        "channels": {"nightly": nightly, "verified": verified},
    }
    if supports is not None:
        result["supports"] = supports
    return result


def manifest(entries: list, rocm_nightly: object = None) -> dict:
    return {
        "schema": "strixd.runners.v1",
        "rocm_base": {
            "target": "gfx1151",
            "source_index": "https://nightly.repo.amd.com/rocm/core/tarball/",
            "channels": {"nightly": rocm_nightly, "verified": None},
        },
        "runners": entries,
    }


class PublicationGateTest(unittest.TestCase):
    last_cosign_argv: str = ""

    def run_gate(
        self,
        manifest_obj: dict,
        *extra: str,
        with_bundle: bool = False,
        fake_cosign_rc: int | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "runners.json").write_text(
                json.dumps(manifest_obj), encoding="utf-8"
            )
            env = {k: v for k, v in os.environ.items() if k not in _ENV_FALLBACKS}
            argv_log = root / "cosign.log"
            if with_bundle:
                (root / "runners.json.bundle").write_text(
                    '{"fake": true}\n', encoding="utf-8"
                )
            if fake_cosign_rc is not None:
                fake = root / "cosign"
                fake.write_text(_FAKE_COSIGN, encoding="utf-8")
                fake.chmod(0o755)
                env["COSIGN_BIN"] = str(fake)
                env["FAKE_COSIGN_LOG"] = str(argv_log)
                env["FAKE_COSIGN_RC"] = str(fake_cosign_rc)
            if extra_env:
                env.update(extra_env)
            result = subprocess.run(
                [sys.executable, str(GATE), *extra],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.last_cosign_argv = (
                argv_log.read_text(encoding="utf-8") if argv_log.exists() else ""
            )
            return result

    def full_manifest(self, **entry_kwargs: object) -> dict:
        return manifest(
            [entry(nightly=triple(), **entry_kwargs)],
            rocm_nightly=triple("10.4.0"),
        )

    def test_all_null_passes_default(self) -> None:
        result = self.run_gate(manifest([entry()]))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_strict_refuses_null_naming_entry(self) -> None:
        result = self.run_gate(manifest([entry()]), "--require-populated")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("llama-cpp-rocm-gfx1151", result.stderr)
        self.assertIn("rocm_base", result.stderr)

    def test_mixed_populated_fails_default(self) -> None:
        result = self.run_gate(self.full_manifest())
        self.assertEqual(result.returncode, 0, result.stderr)
        mixed = manifest(
            [entry(nightly=triple()), entry("gufo-rocm-gfx1151")],
            rocm_nightly=triple("10.4.0"),
        )
        mixed_result = self.run_gate(mixed)
        self.assertNotEqual(mixed_result.returncode, 0)
        self.assertIn("gufo-rocm-gfx1151", mixed_result.stderr)

    def test_below_floor_refused_naming_entry(self) -> None:
        supports = {"draft_kinds": [], "min_build": 11840}
        result = self.run_gate(
            manifest(
                [entry(nightly=triple("b11000"), supports=supports)],
                rocm_nightly=triple("10.4.0"),
            )
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("llama-cpp-rocm-gfx1151", result.stderr)
        self.assertIn("below", result.stderr)

    def test_at_floor_passes(self) -> None:
        supports = {"draft_kinds": ["lilicorr"], "min_build": 11669}
        result = self.run_gate(self.full_manifest(supports=supports))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_supports_unknown_key_fails(self) -> None:
        result = self.run_gate(manifest([entry(supports={"bogus": True})]))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unknown keys", result.stderr)

    def test_supports_bool_min_build_fails(self) -> None:
        result = self.run_gate(manifest([entry(supports={"min_build": True})]))
        self.assertNotEqual(result.returncode, 0)

    def test_supports_zero_min_build_fails(self) -> None:
        result = self.run_gate(manifest([entry(supports={"min_build": 0})]))
        self.assertNotEqual(result.returncode, 0)

    def test_supports_bad_draft_kinds_fails(self) -> None:
        result = self.run_gate(manifest([entry(supports={"draft_kinds": ["a", "a"]})]))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unique", result.stderr)

    def test_supports_accel_token_passes(self) -> None:
        # W4-03: additive accel floor token validates.
        supports = {"draft_kinds": [], "min_build": None, "accel": "accel0"}
        result = self.run_gate(self.full_manifest(supports=supports))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_supports_bad_accel_fails(self) -> None:
        for bad in ["", " ", "has space", "trail ", 0, True]:
            result = self.run_gate(manifest([entry(supports={"accel": bad})]))
            self.assertEqual(result.returncode, 1, f"accel={bad!r} must fail")
            self.assertIn("supports.accel", result.stderr)

    def test_direct_verified_population_without_signed_bundle_fails(self) -> None:
        result = self.run_gate(self.full_manifest(verified=triple()))
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("bundle", result.stderr.lower())

    def test_direct_verified_population_with_invalid_signature_fails(self) -> None:
        result = self.run_gate(
            self.full_manifest(verified=triple()),
            with_bundle=True,
            fake_cosign_rc=1,
        )
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("signature", result.stderr.lower())

    def test_verified_with_valid_signed_catalog_bundle_passes(self) -> None:
        result = self.run_gate(
            self.full_manifest(verified=triple()),
            with_bundle=True,
            fake_cosign_rc=0,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        argv = self.last_cosign_argv
        self.assertIn("verify-blob", argv)
        self.assertIn(_CATALOG_IDENTITY, argv)
        self.assertIn("--certificate-oidc-issuer", argv)
        self.assertIn(_ISSUER, argv)
        self.assertIn("runners.json", argv)

    def test_verified_with_missing_cosign_fails_closed(self) -> None:
        result = self.run_gate(
            self.full_manifest(verified=triple()),
            with_bundle=True,
            extra_env={"COSIGN_BIN": "/nonexistent/cosign"},
        )
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("cosign", result.stderr.lower())

    @unittest.skipUnless(cosign_bin(), "cosign binary not available")
    def test_verified_with_local_key_signed_catalog_and_tamper(self) -> None:
        cosign = cosign_bin()
        assert cosign is not None
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest_obj = self.full_manifest(verified=triple())
            (root / "runners.json").write_text(
                json.dumps(manifest_obj), encoding="utf-8"
            )
            env = {k: v for k, v in os.environ.items() if k not in _ENV_FALLBACKS}
            env["COSIGN_BIN"] = cosign
            env["COSIGN_PASSWORD"] = "testpass"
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
                env=env,
            )
            self.assertEqual(gen.returncode, 0, gen.stderr)
            sign = subprocess.run(
                [
                    "bash",
                    str(REPO_ROOT / "scripts" / "sign-runners-json.sh"),
                    "--file",
                    "runners.json",
                    "--key",
                    str(root / "cosign.key"),
                    "--bundle",
                    str(root / "runners.json.bundle"),
                ],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            self.assertEqual(sign.returncode, 0, sign.stderr)
            env["STRIXD_CATALOG_VERIFY_KEY"] = str(root / "cosign.pub")
            good = subprocess.run(
                [sys.executable, str(GATE)],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(good.returncode, 0, good.stderr)
            with (root / "runners.json").open("a", encoding="utf-8") as fh:
                fh.write("\n")
            tampered = subprocess.run(
                [sys.executable, str(GATE)],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertNotEqual(tampered.returncode, 0, tampered.stdout)
            self.assertIn("signature", tampered.stderr.lower())

    def test_verified_mismatch_fails(self) -> None:
        result = self.run_gate(
            manifest(
                [entry(nightly=triple(), verified=triple("b12001"))],
                rocm_nightly=triple("10.4.0"),
            )
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not equal", result.stderr)

    def test_malformed_sha_fails(self) -> None:
        bad = triple()
        bad["sha256"] = "E" * 64
        result = self.run_gate(
            manifest([entry(nightly=bad)], rocm_nightly=triple("10.4.0"))
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("sha256", result.stderr)

    def test_supports_preserved_through_updater(self) -> None:
        supports = {"draft_kinds": ["lilicorr"], "min_build": 11669}
        manifest_obj = manifest([entry(supports=supports)])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "runners.json").write_text(
                json.dumps(manifest_obj), encoding="utf-8"
            )
            env = {k: v for k, v in os.environ.items() if k not in _ENV_FALLBACKS}
            result = subprocess.run(
                [
                    sys.executable,
                    str(UPDATER),
                    "--file",
                    "runners.json",
                    "--id",
                    "llama-cpp-rocm-gfx1151",
                    "--channel",
                    "nightly",
                    "--version",
                    "b12000",
                    "--url",
                    URL,
                    "--sha256",
                    SHA,
                ],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            updated = json.loads((root / "runners.json").read_text(encoding="utf-8"))
            self.assertEqual(updated["runners"][0]["supports"], supports)


if __name__ == "__main__":
    unittest.main()
