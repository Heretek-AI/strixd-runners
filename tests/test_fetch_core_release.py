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
DEB = f"strixd_0.1.1_amd64.deb"
RPM = f"strixd_0.1.1-1.x86_64.rpm"
DEB_BYTES = b"core-deb"
RPM_BYTES = b"core-rpm"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


MANIFEST = {
    "schema_version": 1,
    "version": VERSION,
    "channel": "stable",
    "signer_identity": "https://github.com/Heretek-AI/strixd/.github/workflows/release.yml@refs/heads/main",
    "signer_issuer": "https://token.actions.githubusercontent.com",
    "url_deb": f"https://github.com/{REPO}/releases/download/{VERSION}/{DEB}",
    "url_rpm": f"https://github.com/{REPO}/releases/download/{VERSION}/{RPM}",
    "sha256_deb": _sha(DEB_BYTES),
    "sha256_rpm": _sha(RPM_BYTES),
    "min_schema_version": 7,
}


def _load_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("fetch_core_release", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Server:
    def __init__(self) -> None:
        manifest_bytes = json.dumps(MANIFEST).encode("utf-8")
        releases = [
            {
                "tag_name": "v0.2.0-rc.1",
                "draft": False,
                "prerelease": True,
                "created_at": "2026-04-01T00:00:00Z",
                "assets": [{"name": "stable.json"}, {"name": "stable.json.bundle"}],
            },
            {
                "tag_name": VERSION,
                "draft": False,
                "prerelease": False,
                "created_at": "2026-03-01T00:00:00Z",
                "assets": [{"name": "stable.json"}, {"name": "stable.json.bundle"}],
            },
            {
                "tag_name": "v0.1.0",
                "draft": True,
                "prerelease": False,
                "created_at": "2026-02-01T00:00:00Z",
                "assets": [{"name": "stable.json"}, {"name": "stable.json.bundle"}],
            },
        ]
        files = {
            f"/{REPO}/releases/download/{VERSION}/stable.json": manifest_bytes,
            f"/{REPO}/releases/download/{VERSION}/stable.json.bundle": b"{}",
            f"/{REPO}/releases/download/{VERSION}/{DEB}": DEB_BYTES,
            f"/{REPO}/releases/download/{VERSION}/{RPM}": RPM_BYTES,
        }

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: object) -> None:
                pass

            def do_GET(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0]
                if path == f"/repos/{REPO}/releases":
                    body = json.dumps(releases).encode()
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
    def test_discover_and_stage_checks_manifest_and_digests(self) -> None:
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
                self.assertTrue((source / "stable.json").is_file())
                self.assertTrue((source / "stable.json.bundle").is_file())
                module.stage(str(source), str(pkg), REPO, "")
                core = pkg / "core-strixd"
                self.assertEqual((core / DEB).read_bytes(), DEB_BYTES)
                self.assertEqual((core / RPM).read_bytes(), RPM_BYTES)
                # Tampered manifest is refused before download.
                manifest = json.loads((source / "stable.json").read_text())
                manifest["sha256_deb"] = "0" * 64
                (source / "stable.json").write_text(json.dumps(manifest))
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
