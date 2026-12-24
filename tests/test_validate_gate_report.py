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
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "validate-gate-report.py"
NIGHTLY_SHA = "a" * 64
NIGHTLY_VERSION = "b1.2.3"
NIGHTLY_URL = "https://example.invalid/pkg.tar.gz"
RUNNER_ID = "llama-cpp-rocm-gfx1151"
_ENV_FALLBACKS = {"RUNNER_ID", "GATE_REPORT", "RUNNERS_JSON"}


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
    def run_validator(
        self,
        report: object,
        manifest_obj: object = None,
        cli_id: str = RUNNER_ID,
        extra_args: list[str] | None = None,
    ) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "gate-report.json").write_text(json.dumps(report), encoding="utf-8")
            (root / "runners.json").write_text(
                json.dumps(manifest_obj if manifest_obj is not None else manifest()),
                encoding="utf-8",
            )
            env = {k: v for k, v in os.environ.items() if k not in _ENV_FALLBACKS}
            return subprocess.run(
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
