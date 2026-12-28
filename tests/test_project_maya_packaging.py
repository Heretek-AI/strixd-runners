#!/usr/bin/env python3
"""Packaging tests for the project-maya Runner (issue #235)."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MAYA_DIR = REPO_ROOT / "runners" / "project-maya"
BUILD_SH = MAYA_DIR / "build.sh"
LAUNCHER = MAYA_DIR / "maya.sh"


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
if [ -n "${FAKE_NFPM_SNAPSHOT:-}" ]; then
  src=$(sed -n 's/^ *\\(- \\)\\?src: *"\\(.*\\)"$/\\2/p' "$config" | head -n 1)
  root=$(dirname "${src%/}")
  cp -a "$root/." "$FAKE_NFPM_SNAPSHOT/"
fi
mkdir -p "$out"
case "$pkg" in
  deb) : > "$out/strixd-runner-project-maya_0.1.0_amd64.deb" ;;
  rpm) : > "$out/strixd-runner-project-maya-0.1.0-1.x86_64.rpm" ;;
  *) echo "unknown packager: $pkg" >&2; exit 1 ;;
esac
""",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    return fake


def _make_maya_tree(directory: Path, *, include_server_tree: bool = True) -> Path:
    root = directory / "maya-tree"
    (root / "bin").mkdir(parents=True)
    for engine in ("maya", "maya-ds4", "maya-mm3"):
        shutil.copy2("/bin/true", root / "bin" / engine)
        (root / "bin" / engine).chmod(0o755)
    if include_server_tree:
        lib = root / "lib" / "project-maya"
        (lib / "serve").mkdir(parents=True)
        (lib / "tools" / "strata").mkdir(parents=True)
        (lib / "maya.py").write_text(
            "#!/usr/bin/env python3\n"
            "import sys\n"
            "print('stub maya.py', ' '.join(sys.argv[1:]))\n",
            encoding="utf-8",
        )
        for rel in (
            "setup.py",
            "VERSION",
            "serve/server.py",
            "serve/frontend.py",
            "tools/maya_names.py",
            "tools/maya_quants.py",
            "tools/strata/maya_sync.py",
        ):
            (lib / rel).write_text("# stub\n", encoding="utf-8")
    return root


def _run_build(
    root: Path, tmp: Path
) -> tuple[subprocess.CompletedProcess[str], Path, Path]:
    capture = tmp / "rendered-nfpm.yaml"
    snapshot = tmp / "snapshot"
    fake = _write_fake_nfpm(tmp)
    env = dict(os.environ)
    env["NFPM_BIN"] = str(fake)
    env["FAKE_NFPM_CAPTURE"] = str(capture)
    env["FAKE_NFPM_SNAPSHOT"] = str(snapshot)
    result = subprocess.run(
        [
            "bash",
            str(BUILD_SH),
            "--skip-oci",
            "--bin-dir",
            str(root),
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
    return result, capture, snapshot


class ProjectMayaPackagingTest(unittest.TestCase):
    def test_dockerfile_ships_launcher_and_python_server_tree(self) -> None:
        dockerfile = (MAYA_DIR / "Dockerfile").read_text(encoding="utf-8")
        nfpm = (MAYA_DIR / "nfpm.yaml").read_text(encoding="utf-8")
        build_sh = BUILD_SH.read_text(encoding="utf-8")
        self.assertIn("COPY maya.sh /opt/strixd/runners/project-maya/bin/maya.sh", dockerfile)
        self.assertIn("maya.py", dockerfile)
        self.assertIn("/src/project-maya/serve", dockerfile)
        self.assertIn("/src/project-maya/tools", dockerfile)
        self.assertIn("python3-jinja2", dockerfile)
        self.assertIn("maya.sh --help", dockerfile)
        self.assertIn("./build/project-maya/lib/", nfpm)
        self.assertIn(
            "dst: /opt/strixd/runners/project-maya/lib/project-maya", nfpm
        )
        self.assertIn("PROJECT_MAYA_LIB_DIR", LAUNCHER.read_text(encoding="utf-8"))
        self.assertIn("bin/maya.sh", build_sh)
        self.assertIn("lib/project-maya/maya.py", build_sh)
        self.assertTrue(LAUNCHER.stat().st_mode & stat.S_IXUSR)

    def test_rejects_supplied_tree_without_launcher_server_tree(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            root = _make_maya_tree(tmp, include_server_tree=False)
            result, _, _ = _run_build(root, tmp)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("maya.py", result.stderr)
        self.assertIn("lib/project-maya", result.stderr)

    def test_rendered_nfpm_ships_launcher_tree_and_python_deps(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            root = _make_maya_tree(tmp)
            result, capture, snapshot = _run_build(root, tmp)
            self.assertEqual(result.returncode, 0, result.stderr)
            rendered = capture.read_text(encoding="utf-8")
            self.assertIn("/opt/strixd/runners/project-maya/bin", rendered)
            self.assertIn(
                "/opt/strixd/runners/project-maya/lib/project-maya", rendered
            )
            self.assertIn("/lib/project-maya/", rendered)
            self.assertIn("      - python3\n", rendered)
            self.assertIn("      - python3-jinja2\n", rendered)
            self.assertIn("strixd-rocm-nightly-gfx1151 (>= 10.4.0a20261226)", rendered)
            self.assertNotIn("./build/project-maya", rendered)
            launcher = snapshot / "bin" / "maya.sh"
            self.assertTrue(launcher.is_file(), snapshot)
            self.assertTrue(os.access(launcher, os.X_OK))
            self.assertTrue((snapshot / "lib" / "project-maya" / "maya.py").is_file())
            self.assertTrue(
                (snapshot / "lib" / "project-maya" / "serve" / "server.py").is_file()
            )
            self.assertTrue(
                (snapshot / "lib" / "project-maya" / "build-hip" / "maya").exists()
            )

    def test_launcher_runs_shipped_maya_py_with_system_python_without_venv(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            root = tmp / "root"
            (root / "bin").mkdir(parents=True)
            lib = root / "lib" / "project-maya"
            lib.mkdir(parents=True)
            shutil.copy2(LAUNCHER, root / "bin" / "maya.sh")
            (root / "bin" / "maya.sh").chmod(0o755)
            (lib / "maya.py").write_text(
                "import os, sys\n"
                "print('args=' + ' '.join(sys.argv[1:]))\n"
                "print('MAYA_SH=' + os.environ.get('MAYA_SH', ''))\n"
                "print('PYTHONDONTWRITEBYTECODE=' + os.environ.get('PYTHONDONTWRITEBYTECODE', ''))\n",
                encoding="utf-8",
            )
            result = subprocess.run(
                [
                    str(root / "bin" / "maya.sh"),
                    "--config",
                    "/models/maya.json",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    "18123",
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(
                "args=--config /models/maya.json --host 127.0.0.1 --port 18123",
                result.stdout,
            )
            self.assertIn("MAYA_SH=1", result.stdout)
            self.assertIn("PYTHONDONTWRITEBYTECODE=1", result.stdout)
            self.assertFalse((root / "bin" / ".venv").exists())

    def test_launcher_rejects_old_python(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            fake = tmp / "fake-python"
            fake.write_text(
                "#!/bin/sh\n"
                "if [ \"$1\" = \"--version\" ]; then echo \"Python 3.9.0\"; exit 0; fi\n"
                "exit 1\n",
                encoding="utf-8",
            )
            fake.chmod(0o755)
            env = dict(os.environ)
            env["MAYA_PYTHON"] = str(fake)
            result = subprocess.run(
                ["sh", str(LAUNCHER), "--help"],
                cwd=REPO_ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("3.10", result.stderr)


if __name__ == "__main__":
    unittest.main()
