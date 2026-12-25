#!/usr/bin/env python3
"""Tests for scripts/check-pages-parity.py."""

from __future__ import annotations

import gzip
import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "check-pages-parity.py"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_pages_parity", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_pages(root: Path) -> tuple[Path, Path, Path]:
    apt = root / "pages" / "apt"
    dist = apt / "dists" / "nightly"
    pool = apt / "pool" / "main"
    rpm = root / "pages" / "rpm"
    files = {
        "core": b"core-deb",
        "rocm": b"rocm-deb",
        "lib": b"libosmos-deb",
    }
    (pool / "core-strixd").mkdir(parents=True)
    (pool / "seed-rocm").mkdir(parents=True)
    (pool / "lib").mkdir(parents=True)
    (rpm / "core-strixd").mkdir(parents=True)
    (pool / "core-strixd" / "strixd_0.1.1_amd64.deb").write_bytes(files["core"])
    (rpm / "core-strixd" / "strixd_0.1.1-1.x86_64.rpm").write_bytes(b"core-rpm")
    (pool / "seed-rocm" / "rocm.deb").write_bytes(files["rocm"])
    (pool / "lib" / "libosmos.deb").write_bytes(files["lib"])
    stanzas = []
    for pkg, version, rel, data in (
        ("strixd", "0.1.1", "pool/main/core-strixd/strixd_0.1.1_amd64.deb", files["core"]),
        ("strixd-rocm", "10.4", "pool/main/seed-rocm/rocm.deb", files["rocm"]),
        ("strixd-runner-libosmos", "0.37.1", "pool/main/lib/libosmos.deb", files["lib"]),
    ):
        stanzas.append(
            f"Package: {pkg}\nVersion: {version}\nFilename: {rel}\n"
            f"Size: {len(data)}\nSHA256: {_sha(data)}\n"
        )
    packages = "\n".join(stanzas).encode()
    arch = dist / "main" / "binary-amd64"
    arch.mkdir(parents=True)
    (arch / "Packages").write_bytes(packages)
    (arch / "Packages.gz").write_bytes(gzip.compress(packages, mtime=0))
    entries = []
    for rel in ("main/binary-amd64/Packages", "main/binary-amd64/Packages.gz"):
        data = (dist / rel).read_bytes()
        entries.append(f" {_sha(data)} {len(data):>16} {rel}")
    release = "Origin: test\nSHA256:\n" + "\n".join(entries) + "\n"
    (dist / "Release").write_text(release)
    manifest = root / "runners.json"
    manifest.write_text(
        json.dumps(
            {
                "rocm_base": {
                    "channels": {
                        "nightly": {
                            "version": "10.4",
                            "url": "https://github.com/x/y/releases/download/n/rocm.deb",
                            "sha256": _sha(files["rocm"]),
                        }
                    }
                },
                "runners": [
                    {
                        "id": "lib",
                        "channels": {
                            "nightly": {
                                "version": "0.37.1",
                                "url": "https://github.com/x/y/releases/download/n/libosmos.deb",
                                "sha256": _sha(files["lib"]),
                            }
                        },
                    }
                ],
            }
        )
    )
    core = root / "stable.json"
    core.write_text(
        json.dumps(
            {
                "version": "v0.1.1",
                "url_deb": "https://github.com/Heretek-AI/strixd/releases/download/v0.1.1/strixd_0.1.1_amd64.deb",
                "url_rpm": "https://github.com/Heretek-AI/strixd/releases/download/v0.1.1/strixd_0.1.1-1.x86_64.rpm",
                "sha256_deb": _sha(files["core"]),
                "sha256_rpm": _sha(b"core-rpm"),
            }
        )
    )
    return root / "pages", manifest, core


class ParityTests(unittest.TestCase):
    def test_valid_tree_passes_and_tamper_fails(self) -> None:
        module = _load()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pages, manifest, core = _write_pages(root)
            self.assertEqual(module.check(pages, manifest, core), [])
            target = pages / "apt" / "pool" / "main" / "core-strixd" / "strixd_0.1.1_amd64.deb"
            target.write_bytes(b"tampered")
            errors = module.check(pages, manifest, core)
            self.assertTrue(errors)
            self.assertTrue(any("Packages" in error or "core deb" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
