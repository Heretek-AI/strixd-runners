#!/usr/bin/env python3
"""MB-09 tests: MBufo provenance, packaging scaffold and admin-disable gate."""

from __future__ import annotations

import http.server
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MBUFO_DIR = REPO_ROOT / "runners" / "mbufo"
PINNED_COMMIT = "235c2736e5a3eb2a1a9e14245f09733e7db81d3b"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


verify_admin = _load_module(
    "mbufo_verify_admin_disabled", MBUFO_DIR / "verify_admin_disabled.py"
)
render_nfpm = _load_module("mbufo_render_nfpm", MBUFO_DIR / "render_nfpm.py")


class ProvenanceAndSecurityPatchTest(unittest.TestCase):
    def test_pinned_commit_and_attribution_gate(self) -> None:
        build_sh = (MBUFO_DIR / "build.sh").read_text(encoding="utf-8")
        dockerfile = (MBUFO_DIR / "Dockerfile").read_text(encoding="utf-8")
        provenance = (MBUFO_DIR / "PROVENANCE.md").read_text(encoding="utf-8")
        nfpm = (MBUFO_DIR / "nfpm.yaml").read_text(encoding="utf-8")

        for text, label in (
            (build_sh, "build.sh"),
            (dockerfile, "Dockerfile"),
            (provenance, "PROVENANCE.md"),
        ):
            with self.subTest(file=label):
                self.assertIn(PINNED_COMMIT, text)
                self.assertIn("dardeaw/MBufo", text)
        self.assertIn("Copyright (c) 2026 gufo contributors", provenance)
        self.assertIn("MIT", provenance)
        for notice in (
            "LICENSE",
            "NOTICE",
            "THIRD_PARTY_NOTICES.md",
            "third-party",
            "PROVENANCE.md",
        ):
            with self.subTest(notice=notice):
                self.assertIn(notice, provenance)
                self.assertIn(notice, dockerfile)
        self.assertIn("license: \"MIT\"", nfpm)
        self.assertIn('homepage: "https://github.com/dardeaw/MBufo"', nfpm)
        self.assertIn("strixd-rocm-nightly-gfx1151", nfpm)
        self.assertIn("./build/mbufo/bin/", nfpm)
        self.assertIn("./build/mbufo/share/", nfpm)

        # Fork release/CI gates are disabled upstream; pin commit only.
        self.assertIn("fork tags are mutable", build_sh)
        self.assertIn("Fork CI/release gate status", provenance)
        self.assertIn("release-please", provenance)
        self.assertIn("devlab-smoke", provenance)

        # GPU-only package: NPU assets/SDK are not in the repo.
        self.assertNotIn("-DMBUFO_ENABLE_NPU=ON", dockerfile)
        self.assertNotIn("libhrx.so.0;", dockerfile)
        self.assertIn("NPU is not packaged", provenance)
        self.assertNotIn("ffmpeg", dockerfile.lower())

    def test_admin_disable_patch_and_build_wiring(self) -> None:
        patch = (MBUFO_DIR / "patches" / "disable-admin.patch").read_text(
            encoding="utf-8"
        )
        compat = (MBUFO_DIR / "patches" / "gcc13-cmath.patch").read_text(
            encoding="utf-8"
        )
        dockerfile = (MBUFO_DIR / "Dockerfile").read_text(encoding="utf-8")
        build_sh = (MBUFO_DIR / "build.sh").read_text(encoding="utf-8")

        self.assertIn("MBUFO_DISABLE_ADMIN", patch)
        self.assertIn("src/cli/serve/http_server.cpp", patch)
        self.assertIn("LoadingResponder::serve", patch)
        self.assertIn("admin_disabled", patch)
        self.assertIn('req.path == "/admin"', patch)
        self.assertIn('rfind("/admin/"', patch)
        self.assertIn("Err(404", patch)
        self.assertIn('"not_found"', patch)
        self.assertIn("std::fabs(", compat)
        self.assertIn("std::rint(", compat)

        self.assertIn("-DMBUFO_DISABLE_ADMIN=ON", dockerfile)
        self.assertIn("git -C /src/mbufo apply --check /tmp/mbufo-patches/disable-admin.patch", dockerfile)
        self.assertIn("git -C /src/mbufo apply --check /tmp/mbufo-patches/gcc13-cmath.patch", dockerfile)
        self.assertIn("rm -f /src/mbufo/scripts/mbufo_self_update.sh", dockerfile)
        self.assertIn("verify_admin_disabled.py", dockerfile)
        self.assertIn("verify_admin_disabled.py", build_sh)
        self.assertIn("MBUFO_BIN_DIR", build_sh)
        self.assertIn("--skip-oci", build_sh)
        self.assertIn("self-update script must never be packaged", build_sh)
        self.assertIn("find \"$root\" -name 'mbufo_self_update.sh'", build_sh)
        self.assertIn("is not the pinned MBufo commit", build_sh)
        # Dockerfile RUN uses /bin/sh (dash): no bash-only substring expansion.
        self.assertNotIn("UPSTREAM_COMMIT:0", dockerfile)
        self.assertIn('*"$UPSTREAM_COMMIT"*)', dockerfile)
        self.assertIn('test "$UPSTREAM_COMMIT" = "$PINNED_UPSTREAM_COMMIT"', dockerfile)

    def test_build_script_interface_and_validation(self) -> None:
        script = MBUFO_DIR / "build.sh"
        help_result = subprocess.run(
            ["bash", str(script), "--help"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        for needle in (
            "rocm-gfx1151",
            "--upstream-commit",
            "MBUFO_DISABLE_ADMIN",
            "verify_admin_disabled.py",
            "--skip-oci",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, help_result.stdout)

        cases = (
            (["--configuration", "vulkan"], "unknown configuration"),
            (["--upstream-ref", "v1.9.2"], "40-hex commit"),
            (["--upstream-commit", "main"], "invalid UPSTREAM_COMMIT"),
            (["--upstream-commit", "0" * 40], "not the pinned MBufo commit"),
            (["--skip-oci", "--skip-packages"], "leave nothing to do"),
            (["--skip-oci"], "requires --bin-dir"),
        )
        for args, expected in cases:
            with self.subTest(args=args):
                result = subprocess.run(
                    ["bash", str(script), *args],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(expected, result.stderr)

        # Default invocation logs the pinned commit and never resolves a tag.
        result = subprocess.run(
            ["bash", str(script), "--skip-oci", "--bin-dir", "/nonexistent"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"Upstream commit: {PINNED_COMMIT}", result.stdout)
        self.assertIn("is not a directory", result.stderr)

    def test_nfpm_renderer(self) -> None:
        template = (MBUFO_DIR / "nfpm.yaml").read_text(encoding="utf-8")
        rendered = render_nfpm.render(
            template,
            version="1.9.2",
            stage_root="/tmp/stage/mbufo",
            rocm_pin="10.4.0a20261226",
        )
        self.assertIn('version: "1.9.2"', rendered)
        self.assertIn('src: "/tmp/stage/mbufo/bin/"', rendered)
        self.assertIn('src: "/tmp/stage/mbufo/share/"', rendered)
        self.assertIn("/opt/strixd/runners/mbufo/bin", rendered)
        self.assertIn("/opt/strixd/runners/mbufo/share", rendered)
        self.assertIn(
            "      - strixd-rocm-nightly-gfx1151 (>= 10.4.0a20261226)\n",
            rendered,
        )
        self.assertIn(
            "      - strixd-rocm-nightly-gfx1151 >= 10.4.0a20261226\n",
            rendered,
        )
        self.assertIn("      - libicu74 | libicu76\n", rendered)
        self.assertIn("      - libgomp1\n", rendered)
        self.assertIn("      - openssl-libs\n", rendered)
        self.assertIn("      - libgomp\n", rendered)
        self.assertNotIn("./build/mbufo", rendered)
        self.assertNotIn("${RUNNER_VERSION", rendered)

        unpinned = render_nfpm.render(
            template, version="0.1.0", stage_root="/tmp/stage/mbufo"
        )
        self.assertIn("overrides:\n", unpinned)
        self.assertIn("depends:\n  - strixd-rocm-nightly-gfx1151\n", unpinned)
        self.assertIn("      - strixd-rocm-nightly-gfx1151\n", unpinned)
        self.assertIn("      - libgomp1\n", unpinned)
        self.assertNotIn("strixd-rocm-nightly-gfx1151 >=", unpinned)
        self.assertNotIn("strixd-rocm-nightly-gfx1151 (>= ", unpinned)

        with self.assertRaises(ValueError):
            render_nfpm.render(
                template, version="1.9.2", stage_root="/tmp/stage/mbufo", rocm_pin="../bad"
            )
        with self.assertRaises(ValueError):
            render_nfpm.render("no placeholders\n", version="1.9.2", stage_root="/tmp/stage")

        cli_result = subprocess.run(
            [
                sys.executable,
                str(MBUFO_DIR / "render_nfpm.py"),
                "--version",
                "1.9.2",
                "--stage-root",
                "/tmp/stage/mbufo",
                "--rocm-pin",
                "10.4.0a20261226",
            ],
            input=template,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(cli_result.returncode, 0, cli_result.stderr)
        self.assertEqual(cli_result.stdout, rendered)


class _StubHandler(http.server.BaseHTTPRequestHandler):
    routes: dict[tuple[str, str], tuple[int, bytes]] = {}

    def _serve(self) -> None:
        key = (self.command, self.path)
        status, body = self.routes.get(key, (404, b'{"error":"not found"}'))
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._serve()

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length:
            self.rfile.read(length)
        self._serve()

    def log_message(self, format: str, *args: object) -> None:
        return


class VerifyAdminDisabledTest(unittest.TestCase):
    def _server(self, routes: dict[tuple[str, str], tuple[int, bytes]]):
        class Handler(_StubHandler):
            pass

        Handler.routes = routes
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return server, thread

    def _stop(self, server, thread) -> None:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    def test_accepts_patched_surface(self) -> None:
        routes: dict[tuple[str, str], tuple[int, bytes]] = {
            (method, path): (404, b'{"error":{"code":"not_found"}}')
            for method, path in verify_admin.ADMIN_ROUTES
        }
        routes[("GET", "/health")] = (200, b'{"status":"ok"}')
        routes[("GET", "/v1/models")] = (
            200,
            json.dumps({"object": "list", "data": []}).encode(),
        )
        routes[("GET", "/ready")] = (503, b'{"error":{"code":"not_ready"}}')
        server, thread = self._server(routes)
        try:
            port = server.server_address[1]
            checked = verify_admin.verify_routes("127.0.0.1", port)
            self.assertEqual(len(checked), len(verify_admin.ADMIN_ROUTES))
            verify_admin.verify_inference_surface("127.0.0.1", port)
        finally:
            self._stop(server, thread)

    def test_verifies_listener_owned_by_child(self) -> None:
        routes: dict[tuple[str, str], tuple[int, bytes]] = {}
        server, thread = self._server(routes)
        try:
            port = server.server_address[1]
            self.assertTrue(verify_admin._owns_listener(os.getpid(), port))
            free_port = verify_admin.choose_port("127.0.0.1")
            self.assertFalse(verify_admin._owns_listener(os.getpid(), free_port))
        finally:
            self._stop(server, thread)

    def test_rejects_any_non_404_admin_route(self) -> None:
        for method, path, status in (
            ("GET", "/", 200),
            ("GET", "/admin", 401),
            ("POST", "/admin/update/apply", 200),
            ("POST", "/admin/download", 500),
        ):
            with self.subTest(method=method, path=path):
                routes: dict[tuple[str, str], tuple[int, bytes]] = {
                    (m, p): (404, b"not found")
                    for m, p in verify_admin.ADMIN_ROUTES
                }
                routes[(method, path)] = (status, b"exposed")
                server, thread = self._server(routes)
                try:
                    port = server.server_address[1]
                    with self.assertRaises(verify_admin.AdminExposureError) as ctx:
                        verify_admin.verify_routes("127.0.0.1", port)
                    self.assertIn(path, str(ctx.exception))
                    self.assertIn(f"HTTP {status}", str(ctx.exception))
                finally:
                    self._stop(server, thread)

    def test_rejects_broken_inference_surface(self) -> None:
        routes: dict[tuple[str, str], tuple[int, bytes]] = {
            (m, p): (404, b"not found") for m, p in verify_admin.ADMIN_ROUTES
        }
        routes[("GET", "/health")] = (500, b"broken")
        server, thread = self._server(routes)
        try:
            port = server.server_address[1]
            with self.assertRaises(verify_admin.AdminExposureError):
                verify_admin.verify_inference_surface("127.0.0.1", port)
        finally:
            self._stop(server, thread)

    def test_cli_rejects_missing_runner_binary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(
                [sys.executable, str(MBUFO_DIR / "verify_admin_disabled.py")],
                cwd=tmp,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("admin-disabled check failed", result.stderr)
        self.assertIn("bin/mbufo", result.stderr)

    def test_cli_rejects_runner_binary_escaping_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bin").mkdir()
            (root / "bin" / "mbufo").symlink_to("/bin/true")
            result = subprocess.run(
                [sys.executable, str(MBUFO_DIR / "verify_admin_disabled.py")],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("escapes or misnames", result.stderr)


class DocumentationFollowupTest(unittest.TestCase):
    def test_runner_doc_records_security_limits_and_adapter_followups(self) -> None:
        doc_path = REPO_ROOT / "docs" / "MBUFO_RUNNER.md"
        doc = doc_path.read_text(encoding="utf-8")
        for needle in (
            PINNED_COMMIT,
            "Engine::Mbufo",
            "--served-model-name",
            "--multi-model",
            "NpuDeviceLock",
            "FastFlow SDK",
            "libhrx.so.0",
            ".xclbin",
            "scripts/check-drift.py",
            "MBUFO_DISABLE_ADMIN",
            "LoadingResponder",
            "/admin/update/apply",
            "MIT",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, doc)


if __name__ == "__main__":
    unittest.main()
