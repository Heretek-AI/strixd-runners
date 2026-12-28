#!/usr/bin/env python3
"""Packaging tests for the gufo Runner (issues #242/#243)."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GUFO_DIR = REPO_ROOT / "runners" / "gufo"
BUILD_SH = GUFO_DIR / "build.sh"


def _write_fake_nfpm(directory: Path) -> Path:
    fake = directory / "nfpm"
    fake.write_text(
        """#!/bin/sh
set -eu
config=""
pkg=""
out=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    -f) config="$2"; shift 2 ;;
    -p) pkg="$2"; shift 2 ;;
    -t) out="$2"; shift 2 ;;
    *) shift ;;
  esac
done
cp "$config" "$FAKE_NFPM_CAPTURE"
mkdir -p "$out"
case "$pkg" in
  deb) : > "$out/strixd-runner-gufo_0.1.0_amd64.deb" ;;
  rpm) : > "$out/strixd-runner-gufo-0.1.0-1.x86_64.rpm" ;;
  *) echo "unknown packager: $pkg" >&2; exit 1 ;;
esac
""",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    return fake


def _make_gufo_tree(
    directory: Path,
    *,
    gufo_source: Path = Path("/bin/true"),
    runtime_libs: tuple[str, ...] = (),
    xrt: bool = False,
) -> Path:
    root = directory / "gufo"
    (root / "bin").mkdir(parents=True)
    (root / "lib" / "gufo").mkdir(parents=True)
    shutil.copy2(gufo_source, root / "bin" / "gufo")
    (root / "bin" / "gufo").chmod(0o755)
    for module in ("libgufo_npu_xrt.so", "libloom_text_embed.so"):
        shutil.copy2("/bin/true", root / "lib" / "gufo" / module)
    if runtime_libs:
        runtime = root / "lib" / "runtime"
        runtime.mkdir(parents=True)
        for name in runtime_libs:
            (runtime / name).write_bytes(b"")
    if xrt:
        (root / "xrt" / "lib").mkdir(parents=True)
        (root / "xrt" / "share" / "cmake" / "XRT").mkdir(parents=True)
        for name in ("libxrt_coreutil.so.2", "libxrt_driver_xdna.so.2"):
            shutil.copy2("/bin/true", root / "xrt" / "lib" / name)
        (root / "xrt" / "share" / "cmake" / "XRT" / "xrt-config.cmake").write_text(
            "# stub\n", encoding="utf-8"
        )
    return root


def _run_build(
    root: Path, tmp: Path, *, configuration: str = "rocm-gfx1151"
) -> tuple[subprocess.CompletedProcess[str], Path]:
    capture = tmp / "rendered-nfpm.yaml"
    fake = _write_fake_nfpm(tmp)
    env = dict(os.environ)
    env["NFPM_BIN"] = str(fake)
    env["FAKE_NFPM_CAPTURE"] = str(capture)
    result = subprocess.run(
        [
            "bash",
            str(BUILD_SH),
            "--skip-oci",
            "--bin-dir",
            str(root),
            "--configuration",
            configuration,
            "--output-dir",
            str(tmp / "out"),
            "--pin-rocm-version",
            "10.4.0a20261226",
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    return result, capture


class GufoRuntimePackagingTest(unittest.TestCase):
    def test_nfpm_template_has_private_runtime_lib_ld_so_and_postinstall(self) -> None:
        nfpm = (GUFO_DIR / "nfpm.yaml").read_text(encoding="utf-8")
        self.assertIn("./build/gufo/lib/runtime/", nfpm)
        self.assertIn("/opt/strixd/runners/gufo/lib/runtime", nfpm)
        self.assertIn("./runners/gufo/strixd-runner-gufo.conf", nfpm)
        self.assertIn("/etc/ld.so.conf.d/strixd-runner-gufo.conf", nfpm)
        self.assertIn("./runners/gufo/postinstall.sh", nfpm)
        conf = (GUFO_DIR / "strixd-runner-gufo.conf").read_text(encoding="utf-8")
        self.assertIn("/opt/strixd/runners/gufo/lib/runtime", conf)
        postinstall = (GUFO_DIR / "postinstall.sh").read_text(encoding="utf-8")
        self.assertIn("ldconfig", postinstall)

    def test_rejects_unbundled_runtime_dependencies(self) -> None:
        # /bin/cat needs non-system libraries that the package must
        # bundle (ICU/libwebp/libopus and their closure); a tree with
        # no private runtime libs must fail closed.
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            root = _make_gufo_tree(tmp, gufo_source=Path("/bin/cat"))
            result, _ = _run_build(root, tmp)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("runtime", result.stderr.lower())

    def test_rendered_nfpm_bundles_runtime_libs_and_declares_deps(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            root = _make_gufo_tree(
                tmp,
                runtime_libs=(
                    "libicuuc.so.74",
                    "libicui18n.so.74",
                    "libicudata.so.74",
                    "libwebp.so.7",
                    "libopus.so.0",
                ),
                xrt=True,
            )
            result, capture = _run_build(root, tmp)
            self.assertEqual(result.returncode, 0, result.stderr)
            rendered = capture.read_text(encoding="utf-8")
        self.assertIn(str(root / "lib" / "runtime"), rendered)
        self.assertIn("/opt/strixd/runners/gufo/lib/runtime", rendered)
        self.assertIn("/etc/ld.so.conf.d/strixd-runner-gufo.conf", rendered)
        self.assertIn("postinstall:", rendered)
        self.assertIn("      - libgomp1\n", rendered)
        self.assertIn("      - libgomp\n", rendered)
        self.assertIn("      - ffmpeg\n", rendered)
        self.assertNotIn("libicu74", rendered)
        self.assertNotIn("./build/gufo", rendered)

    def test_nfpm_template_ships_xrt_payload_and_loader_config(self) -> None:
        nfpm = (GUFO_DIR / "nfpm.yaml").read_text(encoding="utf-8")
        self.assertIn("./build/gufo/xrt/", nfpm)
        self.assertIn("/opt/xilinx/xrt", nfpm)
        conf = (GUFO_DIR / "strixd-runner-gufo.conf").read_text(encoding="utf-8")
        self.assertIn("/opt/xilinx/xrt/lib", conf)
        build_sh = BUILD_SH.read_text(encoding="utf-8")
        self.assertIn('cp "$container_id:/opt/xilinx/xrt/."', build_sh)
        self.assertIn("libxrt_coreutil.so.2", build_sh)
        self.assertIn("libxrt_driver_xdna.so.2", build_sh)

    def test_rejects_missing_xrt_payload_for_both_configurations(self) -> None:
        for configuration in ("rocm-gfx1151", "rocm-gfx1151-npu"):
            with self.subTest(configuration=configuration):
                with tempfile.TemporaryDirectory() as raw:
                    tmp = Path(raw)
                    root = _make_gufo_tree(
                        tmp, runtime_libs=("libicuuc.so.74",), xrt=False
                    )
                    result, _ = _run_build(
                        root, tmp, configuration=configuration
                    )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("xrt", result.stderr.lower())

    def test_bundle_uses_safe_permissions_and_names(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            out = tmp / "runtime"
            result = subprocess.run(
                [
                    sys.executable,
                    str(GUFO_DIR / "runtime_libs.py"),
                    "bundle",
                    "--out-dir",
                    str(out),
                    "/usr/bin/sed",
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(stat.S_IMODE(out.stat().st_mode) & 0o022, 0)
            copied = list(out.iterdir())
            self.assertTrue(copied)
            for library in copied:
                with self.subTest(library=library.name):
                    mode = stat.S_IMODE(library.stat().st_mode)
                    self.assertTrue(mode & 0o400)
                    self.assertEqual(mode & 0o022, 0)
                    self.assertNotIn("/", library.name)

    def test_rendered_nfpm_ships_xrt_payload(self) -> None:
        for configuration in ("rocm-gfx1151", "rocm-gfx1151-npu"):
            with self.subTest(configuration=configuration):
                with tempfile.TemporaryDirectory() as raw:
                    tmp = Path(raw)
                    root = _make_gufo_tree(
                        tmp, runtime_libs=("libicuuc.so.74",), xrt=True
                    )
                    result, capture = _run_build(
                        root, tmp, configuration=configuration
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    rendered = capture.read_text(encoding="utf-8")
                self.assertIn(str(root / "xrt"), rendered)
                self.assertIn("/opt/xilinx/xrt", rendered)
                self.assertIn("/etc/ld.so.conf.d/strixd-runner-gufo.conf", rendered)
                self.assertNotIn("./build/gufo", rendered)


if __name__ == "__main__":
    unittest.main()
