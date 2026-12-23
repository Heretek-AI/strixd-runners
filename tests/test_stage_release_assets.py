#!/usr/bin/env python3
"""Tests for ``scripts/stage-release-assets.sh`` (issue #6).

Regression context (2026-12-23 nightly run 51413462784): every
build leg succeeded, then publish died uploading the llama-cpp
ROCm tarball — GitHub release assets are capped at < 2 GiB
(HTTP 422) and deb+rpm together were ~2.2 GiB. Assets are now
staged per-package (`<target>-<package>.deb/.rpm`), each well
under the cap, and the runners.json nightly URL names the
.deb asset whose SHA-256 the channel records.
"""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "stage-release-assets.sh"


def make_pkg_dir(root: Path, target: str, deb_bytes: int) -> Path:
    pkg = root / "pkgs" / f"packages-{target}"
    pkg.mkdir(parents=True)
    (pkg / f"runner-{target}.deb").write_bytes(b"D" * deb_bytes)
    (pkg / f"runner-{target}.rpm").write_bytes(b"R" * (deb_bytes // 2))
    return pkg


def run_stage(pkgs: Path, out: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(SCRIPT), "--pkg-dir", str(pkgs), "--out-dir", str(out)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


class StageReleaseAssetsTests(unittest.TestCase):
    def test_stages_prefixed_deb_and_rpm_assets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_pkg_dir(root, "llama-cpp-rocm-gfx1151", 100_000)
            result = run_stage(root / "pkgs", root / "out")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(
                (
                    root
                    / "out"
                    / "llama-cpp-rocm-gfx1151-runner-llama-cpp-rocm-gfx1151.deb"
                ).is_file()
            )
            self.assertTrue(
                (
                    root
                    / "out"
                    / "llama-cpp-rocm-gfx1151-runner-llama-cpp-rocm-gfx1151.rpm"
                ).is_file()
            )
            # No tarball staging anymore (the 2 GiB failure mode).
            self.assertFalse(list((root / "out").glob("*.tar.gz*")))

    def test_missing_deb_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "pkgs" / "packages-empty"
            pkg.mkdir(parents=True)
            (pkg / "only.rpm").write_bytes(b"R" * 10)
            result = run_stage(root / "pkgs", root / "out")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("exactly one .deb", result.stderr)

    def test_nightly_workflow_uses_the_script_and_urls_the_deb(self) -> None:
        workflow = (
            REPO_ROOT / ".github" / "workflows" / "nightly-build.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("stage-release-assets.sh", workflow)
        # The recorded nightly URL must name the .deb asset whose
        # digest is published — never a tarball or split part.
        self.assertIn("${id}-${deb}", workflow)
        self.assertNotIn("packages-${id}.tar.gz", workflow)


if __name__ == "__main__":
    unittest.main()
