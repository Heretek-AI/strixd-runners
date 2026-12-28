#!/usr/bin/env python3
"""Behavioral tests for ``scripts/run-verified-gate.py`` (issue #244).

Runs against a local loopback HTTP stub (ephemeral port) and a fake
sysfs/KFD hardware root, proving the gate emits validator-acceptable
evidence only on hardware with a real successful completion and fails
closed by default (no hardware, HTTP error, non-loopback API, device
mismatch).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "run-verified-gate.py"
VALIDATOR = REPO_ROOT / "scripts" / "validate-gate-report.py"
RUNNER_ID = "llama-cpp-rocm-gfx1151"
SHA = "a" * 64
URL = "https://example.invalid/pkg.deb"
VERSION = "b1.2.3"


class _GateHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        server = self.server
        server.requests.append(  # type: ignore[attr-defined]
            {
                "path": self.path,
                "auth": self.headers.get("Authorization", ""),
                "body": json.loads(body.decode("utf-8")),
            }
        )
        payload = json.dumps(server.payload).encode("utf-8")  # type: ignore[attr-defined]
        self.send_response(server.status_code)  # type: ignore[attr-defined]
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        return


def _manifest() -> dict:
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
                    "nightly": {"version": VERSION, "url": URL, "sha256": SHA},
                    "verified": None,
                },
            }
        ],
    }


class RunVerifiedGateTest(unittest.TestCase):
    def start_server(self, status_code: int = 200, payload: dict | None = None):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _GateHandler)
        server.status_code = status_code  # type: ignore[attr-defined]
        server.payload = payload or {  # type: ignore[attr-defined]
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"completion_tokens": 1},
        }
        server.requests = []  # type: ignore[attr-defined]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server, f"http://127.0.0.1:{server.server_address[1]}"

    def make_hardware_root(self, root: Path, present: bool = True) -> Path:
        hw = root / "hw"
        if present:
            (hw / "dev").mkdir(parents=True)
            (hw / "dev" / "kfd").write_text("kfd\n", encoding="utf-8")
            node = hw / "sys" / "class" / "kfd" / "kfd" / "topology" / "nodes" / "1"
            node.mkdir(parents=True)
            (node / "properties").write_text(
                "gfx_target_version 110501\nvendor_id 4098\ndevice_id 5510\n",
                encoding="utf-8",
            )
        return hw

    def run_gate(
        self,
        *,
        status_code: int = 200,
        payload: dict | None = None,
        hardware_present: bool = True,
        extra_args: list[str] | None = None,
        extra_env: dict[str, str] | None = None,
        out_name: str = "gate-report.json",
    ) -> tuple[subprocess.CompletedProcess, dict | None, list[dict], Path]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "runners.json").write_text(json.dumps(_manifest()), encoding="utf-8")
        hw = self.make_hardware_root(root, present=hardware_present)
        server, api = self.start_server(status_code=status_code, payload=payload)
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in {"GATE_TEST_TOKEN", "RUNNER_ID"}
        }
        if extra_env:
            env.update(extra_env)
        args = [
            sys.executable,
            str(SCRIPT),
            "--runner-id",
            RUNNER_ID,
            "--route",
            "llama-test",
            "--runners-json",
            "runners.json",
            "--api",
            api,
            "--lane",
            "lane-0",
            "--hardware-root",
            str(hw),
            "--out",
            out_name,
            *(extra_args or []),
        ]
        result = subprocess.run(
            args,
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        report_path = root / out_name
        report = (
            json.loads(report_path.read_text(encoding="utf-8"))
            if report_path.is_file()
            else None
        )
        return result, report, server.requests, root

    def test_pass_emits_validator_acceptable_evidence(self) -> None:
        result, report, requests, root = self.run_gate()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNotNone(report)
        assert report is not None
        self.assertEqual(report["schema"], "strixd.verified-gate.v1")
        self.assertEqual(report["runner_id"], RUNNER_ID)
        self.assertEqual(report["result"], "pass")
        self.assertEqual(report["sha256"], SHA)
        self.assertEqual(report["version"], VERSION)
        self.assertEqual(report["url"], URL)
        self.assertEqual(report["runner_image_digest"], SHA)
        self.assertEqual(report["outcome"], "ok")
        self.assertEqual(report["lane"], "lane-0")
        self.assertEqual(report["device"], "gfx1151")
        self.assertTrue(report["correctness"]["passed"])
        self.assertEqual(requests[0]["path"], "/v1/chat/completions")
        self.assertEqual(requests[0]["body"]["model"], "llama-test")
        # The report validates with the real validator once signed (fake
        # cosign seam keeps the unit test offline/Rekor-free).
        (root / "gate-report.json.bundle").write_text("{}\n", encoding="utf-8")
        fake = root / "cosign"
        fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake.chmod(0o755)
        env = dict(os.environ)
        env["COSIGN_BIN"] = str(fake)
        for key in ("GATE_REPORT_BUNDLE", "GATE_REPORT_VERIFY_KEY", "RUNNER_ID"):
            env.pop(key, None)
        validated = subprocess.run(
            [
                sys.executable,
                str(VALIDATOR),
                "--id",
                RUNNER_ID,
                "--report",
                "gate-report.json",
                "--bundle",
                "gate-report.json.bundle",
                "--runners-json",
                "runners.json",
            ],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(validated.returncode, 0, validated.stderr)

    def test_http_failure_writes_fail_report_and_exits_nonzero(self) -> None:
        result, report, _, _ = self.run_gate(
            status_code=500, payload={"error": "boom"}
        )
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("ERROR:", result.stderr)
        self.assertIsNotNone(report)
        assert report is not None
        self.assertEqual(report["result"], "fail")
        self.assertEqual(report["outcome"], "failed")
        self.assertFalse(report["correctness"]["passed"])

    def test_missing_hardware_refused_without_report(self) -> None:
        result, report, requests, _ = self.run_gate(hardware_present=False)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("/dev/kfd", result.stderr)
        self.assertIsNone(report)
        self.assertEqual(requests, [])

    def test_device_mismatch_refused_without_report(self) -> None:
        result, report, requests, _ = self.run_gate(
            extra_args=["--device", "gfx1150"]
        )
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("does not match", result.stderr)
        self.assertIsNone(report)
        self.assertEqual(requests, [])

    def test_non_loopback_api_refused(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "runners.json").write_text(json.dumps(_manifest()), encoding="utf-8")
        hw = self.make_hardware_root(root)
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--runner-id",
                RUNNER_ID,
                "--route",
                "llama-test",
                "--runners-json",
                "runners.json",
                "--api",
                "https://example.com",
                "--lane",
                "lane-0",
                "--hardware-root",
                str(hw),
                "--out",
                "gate-report.json",
            ],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("loopback", result.stderr)
        self.assertFalse((root / "gate-report.json").exists())

    def test_path_traversal_inputs_refused_before_network(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        work = base / "work"
        work.mkdir()
        (work / "runners.json").write_text(json.dumps(_manifest()), encoding="utf-8")
        hw = self.make_hardware_root(work)
        (base / "outside.json").write_text(json.dumps(_manifest()), encoding="utf-8")
        base_cmd = [
            sys.executable,
            str(SCRIPT),
            "--runner-id",
            RUNNER_ID,
            "--route",
            "llama-test",
            "--api",
            "http://127.0.0.1:1",
            "--lane",
            "lane-0",
            "--hardware-root",
            str(hw),
        ]
        for out_arg, manifest_arg, expected in (
            ("../escape.json", "runners.json", "--out"),
            ("gate-report.json", "../outside.json", "--runners-json"),
            ("gate-report.json", str(base / "outside.json"), "--runners-json"),
        ):
            with self.subTest(out=out_arg, manifest=manifest_arg):
                result = subprocess.run(
                    [
                        *base_cmd,
                        "--out",
                        out_arg,
                        "--runners-json",
                        manifest_arg,
                    ],
                    cwd=work,
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=False,
                )
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(expected, result.stderr)
                self.assertFalse((work / "gate-report.json").exists())
                self.assertFalse((base / "escape.json").exists())

    def test_token_sent_only_to_loopback_and_not_emitted(self) -> None:
        result, report, requests, _ = self.run_gate(
            extra_args=["--token-env", "GATE_TEST_TOKEN"],
            extra_env={"GATE_TEST_TOKEN": "s3cret-token"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNotNone(report)
        self.assertEqual(requests[0]["auth"], "Bearer s3cret-token")
        self.assertNotIn("s3cret-token", result.stdout + result.stderr)
        self.assertNotIn("s3cret-token", json.dumps(report))


if __name__ == "__main__":
    unittest.main()
