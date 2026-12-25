#!/usr/bin/env python3
"""Tests for scripts/fetch-core-release.py."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "fetch-core-release.py"
REPO = "Heretek-AI/strixd"
VERSION = "v0.1.1"
DEB = "strixd_0.1.1_amd64.deb"
RPM = "strixd_0.1.1-1.x86_64.rpm"
DEB_BYTES = b"core-deb"
RPM_BYTES = b"core-rpm"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _load_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("fetch_core_release", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Server:
    def __init__(self) -> None:
        sums = f"{_sha(DEB_BYTES)}  {DEB}\n{_sha(RPM_BYTES)}  {RPM}\n".encode()
        release = {
            "tag_name": VERSION,
            "draft": False,
            "prerelease": False,
            "created_at": "2026-03-01T00:00:00Z",
            "assets": [
                {"name": "SHA256SUMS.txt", "digest": f"sha256:{_sha(sums)}"},
                {"name": DEB, "digest": f"sha256:{_sha(DEB_BYTES)}"},
                {"name": RPM, "digest": f"sha256:{_sha(RPM_BYTES)}"},
            ],
        }
        prerelease = {
            "tag_name": "v0.2.0-rc.1",
            "draft": False,
            "prerelease": True,
            "created_at": "2026-04-01T00:00:00Z",
            "assets": [{"name": "SHA256SUMS.txt", "digest": f"sha256:{_sha(sums)}"}],
        }
        files = {
            f"/{REPO}/releases/download/{VERSION}/SHA256SUMS.txt": sums,
            f"/{REPO}/releases/download/{VERSION}/{DEB}": DEB_BYTES,
            f"/{REPO}/releases/download/{VERSION}/{RPM}": RPM_BYTES,
        }

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: object) -> None:
                pass

            def do_GET(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0]
                if path == f"/repos/{REPO}/releases":
                    body = json.dumps([prerelease, release]).encode()
                elif path in files:
                    body = files[path]
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> "_Server":
        self.thread.start()
        return self

    def __exit__(self, *_args: object) -> None:
        self.server.shutdown()
        self.server.server_close()


def _tempdir(root: Path) -> tempfile.TemporaryDirectory[str]:
    root.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(dir=root)


class FetchCoreReleaseTests(unittest.TestCase):
    def test_discover_and_stage_checks_api_digests_and_checksums(self) -> None:
        module = _load_module()
        root = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir())
        old = os.environ.get("RUNNER_TEMP")
        with _tempdir(root) as tmp, _Server() as server:
            os.environ["RUNNER_TEMP"] = tmp
            module.API_BASE = server.url
            module.DOWNLOAD_BASE = server.url
            try:
                source = Path(tmp) / "core-release"
                pkg = Path(tmp) / "packages"
                tag = module.discover(str(source), REPO, "")
                self.assertEqual(tag, VERSION)
                self.assertTrue((source / "SHA256SUMS.txt").is_file())
                self.assertTrue((source / "release.json").is_file())
                module.stage(str(source), str(pkg), REPO, "")
                core = pkg / "core-strixd"
                self.assertEqual((core / DEB).read_bytes(), DEB_BYTES)
                self.assertEqual((core / RPM).read_bytes(), RPM_BYTES)
                verified = json.loads((source / "verified.json").read_text())
                self.assertEqual(verified["sha256_deb"], _sha(DEB_BYTES))
                self.assertEqual(verified["sha256_rpm"], _sha(RPM_BYTES))
                # Tampered release API digest is refused.
                release = json.loads((source / "release.json").read_text())
                release["assets"][1]["digest"] = "sha256:" + "0" * 64
                (source / "release.json").write_text(json.dumps(release))
                os.environ["RUNNER_TEMP"] = tmp
                with self.assertRaises(ValueError):
                    module.stage(str(source), str(pkg), REPO, "")
            finally:
                if old is None:
                    os.environ.pop("RUNNER_TEMP", None)
                else:
                    os.environ["RUNNER_TEMP"] = old


if __name__ == "__main__":
    unittest.main()
