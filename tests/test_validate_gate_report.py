#!/usr/bin/env python3
"""Golden-fixture tests for ``scripts/validate-gate-report.py`` (S-13).

Black-box CLI tests: a populated nightly entry plus a gate report
must pass only on exact sha256/version/url equality with nightly.
Fail cases cover wrong-case/short/prefix sha256, version and url
mismatches, non-pass results, bad schema, runner-id mismatch,
missing fields, and malformed optional fields.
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
SCRIPT = REPO_ROOT / "scripts" / "validate-gate-report.py"
GATE_IDENTITY = (
    r"^https://github[.]com/Heretek-AI/strixd-runners/"
    r"[.]github/workflows/verified-gate[.]yml@refs/heads/main$"
)
_OIDC_ISSUER = "https://token.actions.githubusercontent.com"
NIGHTLY_SHA = "a" * 64
NIGHTLY_VERSION = "b1.2.3"
NIGHTLY_URL = "https://example.invalid/pkg.tar.gz"
RUNNER_ID = "llama-cpp-rocm-gfx1151"
_ENV_FALLBACKS = {
    "RUNNER_ID",
    "GATE_REPORT",
    "GATE_REPORT_BUNDLE",
    "GATE_REPORT_VERIFY_KEY",
    "RUNNERS_JSON",
    "COSIGN_BIN",
}


def cosign_bin() -> str | None:
    env_bin = os.environ.get("COSIGN_BIN")
    if env_bin and Path(env_bin).is_file():
        return env_bin
    return shutil.which("cosign")


_FAKE_COSIGN = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_COSIGN_LOG"
if [ "${FAKE_COSIGN_RC:-0}" != "0" ]; then
  echo "injected cosign verification failure" >&2
  exit "${FAKE_COSIGN_RC:-1}"
fi
exit 0
"""


def manifest() -> dict:
    return {
        "schema": "strixd.runners.v1",
        "rocm_base": {
            "target": "gfx1151",
            "source_index": "https://nightly.repo.amd.com/rocm/core/tarball/",
            "channels": {"nightly": None, "verified": None},
        },
        "runners": [
            {
                "id": RUNNER_ID,
                "engine": "llama-cpp",
                "upstream_repo": "ggml-org/llama.cpp",
                "configuration": "rocm-gfx1151",
                "recipe_dir": "runners/llama-cpp",
                "channels": {
                    "nightly": {
                        "version": NIGHTLY_VERSION,
                        "url": NIGHTLY_URL,
                        "sha256": NIGHTLY_SHA,
                    },
                    "verified": None,
                },
            }
        ],
    }


def good_report(**overrides: object) -> dict:
    report = {
        "schema": "strixd.verified-gate.v1",
        "runner_id": RUNNER_ID,
        "result": "pass",
        "sha256": NIGHTLY_SHA,
        "version": NIGHTLY_VERSION,
        "url": NIGHTLY_URL,
        "hardware": {"device": "gfx1151"},
        "evaluated_at": "2026-12-21T06:00:00Z",
        "metrics": {"tok_s": 42},
        # S-38 evidence (required for pass).
        "outcome": "ok",
        "runner_image_digest": NIGHTLY_SHA,
        "lane": "lane-0",
        "device": "gfx1151",
        "workload": {"kind": "chat-stream", "reps": 3},
        "correctness": {
            "prompt": "Reply with exactly: ok",
            "passed": True,
            "budget_tokens": 8,
        },
    }
    report.update(overrides)
    return report


class ValidateGateReportTest(unittest.TestCase):
    last_cosign_argv: str = ""

    def run_validator(
        self,
        report: object,
        manifest_obj: object = None,
        cli_id: str = RUNNER_ID,
        extra_args: list[str] | None = None,
        *,
        with_bundle: bool = True,
        with_fake_cosign: bool = True,
        cosign_rc: int = 0,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "gate-report.json").write_text(json.dumps(report), encoding="utf-8")
            if with_bundle:
                (root / "gate-report.json.bundle").write_text(
                    '{"fake": true}\n', encoding="utf-8"
                )
            (root / "runners.json").write_text(
                json.dumps(manifest_obj if manifest_obj is not None else manifest()),
                encoding="utf-8",
            )
            env = {k: v for k, v in os.environ.items() if k not in _ENV_FALLBACKS}
            argv_log = root / "cosign.log"
            if with_fake_cosign:
                fake = root / "cosign"
                fake.write_text(_FAKE_COSIGN, encoding="utf-8")
                fake.chmod(0o755)
                env["COSIGN_BIN"] = str(fake)
                env["FAKE_COSIGN_LOG"] = str(argv_log)
                env["FAKE_COSIGN_RC"] = str(cosign_rc)
            if extra_env:
                env.update(extra_env)
            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--id",
                    cli_id,
                    "--report",
                    "gate-report.json",
                    "--runners-json",
                    "runners.json",
                    "--now",
                    "2026-12-21T07:00:00Z",
                    *(extra_args or []),
                ],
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

    def assert_passes(self, report: object) -> None:
        result = self.run_validator(report)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["sha256"], NIGHTLY_SHA)

    def assert_fails(self, report: object) -> None:
        result = self.run_validator(report)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("ERROR:", result.stderr)

    def test_exact_match_passes(self) -> None:
        self.assert_passes(good_report())

    def test_uppercase_sha_fails(self) -> None:
        self.assert_fails(good_report(sha256=NIGHTLY_SHA.upper()))

    def test_short_sha_fails(self) -> None:
        self.assert_fails(good_report(sha256=NIGHTLY_SHA[:63]))

    def test_prefix_only_sha_fails(self) -> None:
        # Shares a 63-char prefix with nightly; equality (not prefix)
        # semantics must refuse it.
        self.assert_fails(good_report(sha256=NIGHTLY_SHA[:63] + "b"))

    def test_different_sha_fails(self) -> None:
        self.assert_fails(good_report(sha256="b" * 64))

    def test_version_mismatch_fails(self) -> None:
        self.assert_fails(good_report(version="b1.2"))

    def test_url_mismatch_fails(self) -> None:
        self.assert_fails(good_report(url="https://example.invalid/other.tar.gz"))

    def test_http_url_fails(self) -> None:
        self.assert_fails(good_report(url="http://example.invalid/pkg.tar.gz"))

    def test_fail_result_fails(self) -> None:
        self.assert_fails(good_report(result="fail"))

    def test_bad_schema_fails(self) -> None:
        self.assert_fails(good_report(schema="strixd.verified-gate.v2"))

    def test_runner_id_mismatch_fails(self) -> None:
        self.assert_fails(good_report(runner_id="gufo-rocm-gfx1151"))

    def test_missing_sha_fails(self) -> None:
        report = good_report()
        del report["sha256"]
        self.assert_fails(report)

    def test_naive_evaluated_at_fails(self) -> None:
        self.assert_fails(good_report(evaluated_at="2026-12-21T06:00:00"))

    def test_non_object_hardware_fails(self) -> None:
        self.assert_fails(good_report(hardware="gfx1151"))

    def test_pass_without_correctness_block_refused(self) -> None:
        # S-38 acceptance: pass-without-correctness => validator non-zero.
        report = good_report()
        del report["correctness"]
        self.assert_fails(report)
        self.assert_fails(good_report(correctness={"prompt": "x", "passed": True}))
        self.assert_fails(
            good_report(
                correctness={
                    "prompt": "x",
                    "passed": False,
                    "budget_tokens": 8,
                }
            )
        )

    def test_pass_without_ok_outcome_refused(self) -> None:
        self.assert_fails(good_report(outcome="skipped-contended"))
        report = good_report()
        del report["outcome"]
        self.assert_fails(report)

    def test_digest_mismatch_refused(self) -> None:
        self.assert_fails(good_report(runner_image_digest="b" * 64))

    def test_stale_evaluated_at_refused(self) -> None:
        result = self.run_validator(
            good_report(),
            extra_args=["--now", "2026-12-23T06:00:00Z"],
        )
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("stale", result.stderr)

    def test_future_skew_refused_even_when_staleness_disabled(self) -> None:
        # --max-age-hours 0 disables only the age window; a
        # report from the future is still a skew refusal.
        result = self.run_validator(
            good_report(evaluated_at="2026-12-21T08:00:00Z"),
            extra_args=["--max-age-hours", "0"],
        )
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("future", result.stderr)

    def test_invalid_max_age_refused(self) -> None:
        for value in ("-1", "nan", "inf"):
            with self.subTest(value=value):
                result = self.run_validator(
                    good_report(), extra_args=["--max-age-hours", value]
                )
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("--max-age-hours", result.stderr)

    def test_future_evaluated_at_refused(self) -> None:
        result = self.run_validator(
            good_report(evaluated_at="2026-12-21T07:00:00Z"),
            extra_args=["--now", "2026-12-21T06:00:00Z"],
        )
        self.assertNotEqual(result.returncode, 0, result.stdout)

    def test_missing_lane_or_device_refused(self) -> None:
        self.assert_fails(good_report(lane=""))
        report = good_report()
        del report["device"]
        self.assert_fails(report)

    def test_unsigned_report_without_bundle_refused(self) -> None:
        result = self.run_validator(good_report(), with_bundle=False)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("bundle", result.stderr.lower())
        self.assertEqual(self.last_cosign_argv, "")

    def test_signature_verification_failure_refused(self) -> None:
        result = self.run_validator(good_report(), cosign_rc=1)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("signature", result.stderr.lower())

    def test_missing_cosign_refused(self) -> None:
        result = self.run_validator(
            good_report(),
            with_fake_cosign=False,
            extra_env={"COSIGN_BIN": "/nonexistent/cosign"},
        )
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("cosign", result.stderr.lower())

    def test_verification_uses_pinned_gate_workflow_identity(self) -> None:
        result = self.run_validator(good_report())
        self.assertEqual(result.returncode, 0, result.stderr)
        argv = self.last_cosign_argv
        self.assertIn("verify-blob", argv)
        self.assertIn("--bundle", argv)
        self.assertIn("gate-report.json.bundle", argv)
        self.assertIn("--certificate-identity-regexp", argv)
        self.assertIn(GATE_IDENTITY, argv)
        self.assertIn("--certificate-oidc-issuer", argv)
        self.assertIn(_OIDC_ISSUER, argv)

    def test_evidence_checked_after_signature_pass(self) -> None:
        result = self.run_validator(good_report(outcome="failed"))
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("outcome", result.stderr)
        self.assertNotEqual(self.last_cosign_argv, "")

    @unittest.skipUnless(cosign_bin(), "cosign binary not available")
    def test_local_key_signature_roundtrip_and_tamper_refused(self) -> None:
        cosign = cosign_bin()
        assert cosign is not None
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report_path = root / "gate-report.json"
            report_path.write_text(json.dumps(good_report()), encoding="utf-8")
            (root / "runners.json").write_text(
                json.dumps(manifest()), encoding="utf-8"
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
            config = root / "signing-config.json"
            cfg = subprocess.run(
                [cosign, "signing-config", "create", "--out", str(config)],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
                env=env,
            )
            self.assertEqual(cfg.returncode, 0, cfg.stderr)
            sign = subprocess.run(
                [
                    cosign,
                    "sign-blob",
                    "--key",
                    str(root / "cosign.key"),
                    "--signing-config",
                    str(config),
                    "--yes",
                    "--bundle",
                    str(root / "gate-report.json.bundle"),
                    str(report_path),
                ],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
                env=env,
            )
            self.assertEqual(sign.returncode, 0, sign.stderr)
            base_args = [
                sys.executable,
                str(SCRIPT),
                "--id",
                RUNNER_ID,
                "--report",
                "gate-report.json",
                "--bundle",
                "gate-report.json.bundle",
                "--verify-key",
                "cosign.pub",
                "--runners-json",
                "runners.json",
                "--now",
                "2026-12-21T07:00:00Z",
            ]
            good = subprocess.run(
                base_args,
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(good.returncode, 0, good.stderr)
            report_path.write_text(
                json.dumps(good_report(metrics={"tok_s": 999})), encoding="utf-8"
            )
            tampered = subprocess.run(
                base_args,
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertNotEqual(tampered.returncode, 0, tampered.stdout)
            self.assertIn("signature", tampered.stderr.lower())

    def test_rocm_base_alias_passes(self) -> None:
        # The ROCm base answers to both registry aliases on either
        # side (rocm_base / rocm-nightly-gfx1151).
        report = good_report(runner_id="rocm-nightly-gfx1151")
        manifest_obj = manifest()
        manifest_obj["rocm_base"]["channels"]["nightly"] = {
            "version": NIGHTLY_VERSION,
            "url": NIGHTLY_URL,
            "sha256": NIGHTLY_SHA,
        }
        result = self.run_validator(report, manifest_obj, cli_id="rocm_base")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_unknown_runner_in_manifest_fails(self) -> None:
        empty = manifest()
        empty["runners"] = []
        result = self.run_validator(good_report(), empty)
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
