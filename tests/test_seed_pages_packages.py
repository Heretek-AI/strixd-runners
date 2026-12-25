#!/usr/bin/env python3
"""Tests for scripts/seed-pages-packages.py."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "seed-pages-packages.py"
REPO = "Heretek-AI/strixd-runners"

RELEASES = [
    {
        "tag_name": "nightly-new",
        "created_at": "2026-03-01T00:00:00Z",
        "draft": False,
        "assets": [
            {"name": "b-2.deb"},
            {"name": "b-2.rpm"},
            {"name": "c-2.deb"},
        ],
    },
    {
        "tag_name": "nightly-draft",
        "created_at": "2026-04-01T00:00:00Z",
        "draft": True,
        "assets": [
            {"name": "d-9.deb"},
            {"name": "d-9.rpm"},
            {"name": "e-1.deb"},
            {"name": "e-1.rpm"},
        ],
    },
    {
        "tag_name": "nightly-mid",
        "created_at": "2026-02-01T00:00:00Z",
        "draft": False,
        "assets": [
            {"name": "c-1.deb"},
            {"name": "c-1.x86_64.rpm"},
            {"name": "rocm-nightly-gfx1151-strixd-rocm_1_amd64.deb"},
            {"name": "rocm-nightly-gfx1151-strixd-rocm-1.x86_64.rpm"},
        ],
    },
    {
        "tag_name": "nightly-old",
        "created_at": "2026-01-01T00:00:00Z",
        "draft": False,
        "assets": [
            {"name": "a-1.deb"},
            {"name": "a-1.rpm"},
            {"name": "b-1.deb"},
            {"name": "b-1.rpm"},
            {"name": "d-1.deb"},
            {"name": "d-1.rpm"},
        ],
    },
]

MANIFEST = {
    "schema": "strixd.runners.v1",
    "runners": [
        {"id": "a"},
        {"id": "b"},
        {"id": "c"},
        {"id": "d"},
        {"id": "e"},
    ],
}


def _load_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("seed_pages_packages", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _ApiServer:
    def __init__(self) -> None:
        self.downloads: list[str] = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: object) -> None:
                pass

            def do_GET(self) -> None:  # noqa: N802 - http.server API
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path == f"/repos/{REPO}/releases":
                    body = json.dumps(RELEASES).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                prefix = f"/{REPO}/releases/download/"
                if parsed.path.startswith(prefix):
                    name = urllib.parse.unquote(parsed.path.rsplit("/", 1)[-1])
                    self.server.downloads.append(parsed.path)  # type: ignore[attr-defined]
                    body = f"stub-{name}\n".encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.downloads = self.downloads  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> "_ApiServer":
        self.thread.start()
        return self

    def __exit__(self, *_args: object) -> None:
        self.server.shutdown()
        self.server.server_close()


def _temp_dir() -> tempfile.TemporaryDirectory[str]:
    root = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir())
    root.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(dir=root)


class SeedPagesPackagesTests(unittest.TestCase):
    def test_seeds_latest_complete_pair_per_target_skipping_matrix(self) -> None:
        module = _load_module()
        with _temp_dir() as tmp, _ApiServer() as api:
            root = Path(tmp)
            pkg_dir = root / "packages"
            seeded = module.seed(
                MANIFEST,
                pkg_dir,
                json.dumps([{"id": "b"}]),
                100,
                REPO,
                "test-token",
                api_base=api.base_url,
                download_base=api.base_url,
            )
            self.assertEqual(
                sorted(path.name for path in pkg_dir.iterdir()),
                ["seed-a", "seed-c", "seed-d", "seed-rocm-nightly-gfx1151"],
            )
            self.assertEqual(
                sorted(path.name for path in (pkg_dir / "seed-a").iterdir()),
                ["a-1.deb", "a-1.rpm"],
            )
            self.assertEqual(
                sorted(path.name for path in (pkg_dir / "seed-c").iterdir()),
                ["c-1.deb", "c-1.x86_64.rpm"],
            )
            self.assertEqual(
                sorted(path.name for path in (pkg_dir / "seed-d").iterdir()),
                ["d-1.deb", "d-1.rpm"],
            )
            self.assertEqual(
                (pkg_dir / "seed-a" / "a-1.deb").read_text(encoding="utf-8"),
                "stub-a-1.deb\n",
            )
            self.assertEqual(
                sorted(seeded), ["a", "c", "d", "rocm-nightly-gfx1151"]
            )
            self.assertFalse((pkg_dir / "seed-b").exists())
            self.assertFalse((pkg_dir / "seed-e").exists())
            self.assertTrue(
                all("nightly-draft" not in path for path in api.downloads),
                api.downloads,
            )
            self.assertTrue(
                all("c-2.deb" not in path for path in api.downloads),
                "incomplete deb-only pair must not be selected",
            )
            self.assertEqual(len(api.downloads), 8)
            self.assertTrue(
                all(
                    path.startswith(f"/{REPO}/releases/download/")
                    for path in api.downloads
                )
            )

    def test_skips_http_when_every_target_is_in_matrix(self) -> None:
        module = _load_module()
        with _temp_dir() as tmp:
            pkg_dir = Path(tmp) / "packages"
            seeded = module.seed(
                MANIFEST,
                pkg_dir,
                json.dumps(
                    [{"id": target} for target in
                     ["rocm-nightly-gfx1151", "a", "b", "c", "d", "e"]]
                ),
                100,
                REPO,
                "",
                api_base="http://127.0.0.1:1",
                download_base="http://127.0.0.1:1",
            )
            self.assertEqual(seeded, [])

    def test_cli_requires_pkg_dir_under_runner_temp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "runners.json"
            manifest.write_text(json.dumps(MANIFEST), encoding="utf-8")
            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--pkg-dir",
                    "/etc",
                    "--runners-json",
                    str(manifest),
                ],
                env={
                    **os.environ,
                    "RUNNER_TEMP": tmp,
                    "PYTHONDONTWRITEBYTECODE": "1",
                },
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("escapes allowed root", result.stderr)

    def test_missing_pkg_dir_fails(self) -> None:
        result = subprocess.run(
            [sys.executable, str(SCRIPT)],
            env={
                key: value
                for key, value in os.environ.items()
                if key not in ("PKG_DIR", "GITHUB_REPOSITORY")
            },
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--pkg-dir", result.stderr)


if __name__ == "__main__":
    unittest.main()
