#!/usr/bin/env python3
"""Tests for scripts/publish-apt-rpm-repo.sh signing paths."""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "publish-apt-rpm-repo.sh"


def _ar_member(name: str, data: bytes) -> bytes:
    header = f"{name:<16}{0:<12}{0:<6}{0:<6}{'100644':<8}{len(data):<10}`\n".encode(
        "ascii"
    )
    payload = data + (b"\n" if len(data) % 2 else b"")
    return header + payload


def _tar_gz_member(name: str, content: bytes) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo(name)
        info.size = len(content)
        tf.addfile(info, io.BytesIO(content))
    return buf.getvalue()


def _make_deb(path: Path) -> None:
    control = (
        "Package: test-pkg\n"
        "Version: 1.0\n"
        "Architecture: amd64\n"
        "Maintainer: Test <test@example.test>\n"
        "Description: test package\n"
    ).encode("utf-8")
    control_tar = _tar_gz_member("./control", control)
    data_tar = _tar_gz_member(
        "./usr/share/doc/test-pkg/copyright", b"test package\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        b"!<arch>\n"
        + _ar_member("debian-binary", b"2.0\n")
        + _ar_member("control.tar.gz", control_tar)
        + _ar_member("data.tar.gz", data_tar)
    )


def _write_fake_createrepo(bin_dir: Path) -> None:
    script = bin_dir / "createrepo_c"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import pathlib, sys\n"
        "out = pathlib.Path(sys.argv[-1])\n"
        "(out / 'repodata').mkdir(parents=True, exist_ok=True)\n"
        "(out / 'repodata' / 'repomd.xml').write_text('<repomd/>\\n')\n",
        encoding="utf-8",
    )
    script.chmod(0o755)


def _gpg(home: Path, *args: str, input_text: str | None = None) -> str:
    result = subprocess.run(
        [
            "gpg",
            "--homedir",
            str(home),
            "--batch",
            "--yes",
            "--no-tty",
            "--pinentry-mode",
            "loopback",
            *args,
        ],
        input=input_text,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(f"gpg failed: {result.stderr}")
    return result.stdout


def _test_workspace(root: Path) -> tuple[Path, Path, Path]:
    pkg_dir = root / "packages" / "target-a"
    _make_deb(pkg_dir / "test-pkg_1.0_amd64.deb")
    (pkg_dir / "test-pkg-1.0-1.x86_64.rpm").write_bytes(b"stub rpm\n")
    bin_dir = root / "bin"
    bin_dir.mkdir()
    _write_fake_createrepo(bin_dir)
    out_dir = root / "pages"
    return root / "packages", out_dir, bin_dir


@unittest.skipUnless(shutil.which("gpg"), "gpg is not installed")
class PublishRepoSigningTests(unittest.TestCase):
    def _run(
        self,
        root: Path,
        pkg_dir: Path,
        out_dir: Path,
        bin_dir: Path,
        extra_env: dict[str, str],
    ) -> subprocess.CompletedProcess[str]:
        env = {
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "PKG_DIR": str(pkg_dir),
            "OUT_DIR": str(out_dir),
            "REPO_DATE": "Thu, 25 Dec 2026 00:00:00 UTC",
            "PYTHONDONTWRITEBYTECODE": "1",
            **extra_env,
        }
        return subprocess.run(
            ["bash", str(SCRIPT), "--pkg-dir", str(pkg_dir), "--out-dir", str(out_dir)],
            cwd=root,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_signed_repository_produces_inrelease_release_gpg_and_repomd_asc(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg_dir, out_dir, bin_dir = _test_workspace(root)
            gnupg_home = root / "signer-home"
            gnupg_home.mkdir(mode=0o700)
            _gpg(
                gnupg_home,
                "--passphrase",
                "",
                "--quick-generate-key",
                "Strixd Test Signer <signer@example.test>",
                "rsa2048",
                "sign",
                "1d",
            )
            listing = _gpg(
                gnupg_home,
                "--with-colons",
                "--list-secret-keys",
            )
            fingerprint = next(
                line.split(":")[9]
                for line in listing.splitlines()
                if line.startswith("fpr:")
            )
            key_asc = root / "signing-key.asc"
            key_asc.write_text(
                _gpg(
                    gnupg_home,
                    "--passphrase",
                    "",
                    "--armor",
                    "--export-secret-keys",
                    fingerprint,
                ),
                encoding="utf-8",
            )
            install_script = root / "install.sh"
            install_script.write_text("#!/usr/bin/env bash\necho installer\n", encoding="utf-8")
            result = self._run(
                root,
                pkg_dir,
                out_dir,
                bin_dir,
                {
                    "APT_GPG_KEY_FILE": str(key_asc),
                    "INSTALL_SCRIPT": str(install_script),
                    "INSTALL_VERSION": "run-123",
                },
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(fingerprint, result.stdout)

            dist = out_dir / "apt" / "dists" / "nightly"
            inrelease = (dist / "InRelease").read_text(encoding="utf-8")
            self.assertTrue(inrelease.startswith("-----BEGIN PGP SIGNED MESSAGE-----"))
            self.assertTrue((dist / "Release.gpg").is_file())
            self.assertTrue((out_dir / "rpm" / "repodata" / "repomd.xml.asc").is_file())
            public_key = out_dir / "strixd-nightly.asc"
            self.assertTrue(public_key.is_file())
            self.assertIn(
                "-----BEGIN PGP PUBLIC KEY BLOCK-----", public_key.read_text()
            )

            verify_home = root / "verify-home"
            verify_home.mkdir(mode=0o700)
            _gpg(verify_home, "--import", str(public_key))
            for sig, data in (
                ("InRelease", None),
                ("Release.gpg", "Release"),
                ("repodata/repomd.xml.asc", "repodata/repomd.xml"),
            ):
                if sig == "InRelease":
                    target = str(dist / "InRelease")
                    cmd = ["--verify", target]
                elif sig == "Release.gpg":
                    cmd = ["--verify", str(dist / sig), str(dist / data)]
                else:
                    rpm = out_dir / "rpm"
                    cmd = [
                        "--verify",
                        str(rpm / "repodata" / "repomd.xml.asc"),
                        str(rpm / "repodata" / "repomd.xml"),
                    ]
                args = [
                    "gpg",
                    "--homedir",
                    str(verify_home),
                    "--batch",
                    "--no-tty",
                    *cmd,
                ]
                verified = subprocess.run(
                    args, text=True, capture_output=True, check=False
                )
                self.assertEqual(verified.returncode, 0, f"{sig}: {verified.stderr}")

            self.assertTrue((out_dir / "install.sh").is_file())
            self.assertTrue((out_dir / "install.sh.asc").is_file())
            self.assertTrue((out_dir / "install-run-123.sh").is_file())
            self.assertTrue((out_dir / "install-run-123.sh.asc").is_file())
            for sig_name, target_name in (
                ("install.sh.asc", "install.sh"),
                ("install-run-123.sh.asc", "install-run-123.sh"),
            ):
                verified_install = subprocess.run(
                    [
                        "gpg",
                        "--homedir",
                        str(verify_home),
                        "--batch",
                        "--no-tty",
                        "--verify",
                        str(out_dir / sig_name),
                        str(out_dir / target_name),
                    ],
                    text=True,
                    capture_output=True,
                    check=False,
                )
                self.assertEqual(
                    verified_install.returncode,
                    0,
                    f"{sig_name}: {verified_install.stderr}",
                )

            index = (out_dir / "index.html").read_text(encoding="utf-8")
            self.assertIn(fingerprint, index)
            self.assertIn("install.sh", index)
            self.assertIn("signed-by=/etc/apt/keyrings/strixd-nightly.gpg", index)
            self.assertIn("repo_gpgcheck=1", index)
            self.assertIn("strixd-nightly.asc", index)

    def test_unsigned_fallback_is_unchanged_without_key_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg_dir, out_dir, bin_dir = _test_workspace(root)
            result = self._run(root, pkg_dir, out_dir, bin_dir, {})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("UNSIGNED", result.stderr)
            dist = out_dir / "apt" / "dists" / "nightly"
            self.assertEqual(
                (dist / "InRelease").read_bytes(), (dist / "Release").read_bytes()
            )
            self.assertFalse((dist / "Release.gpg").exists())
            self.assertFalse((out_dir / "strixd-nightly.asc").exists())
            self.assertFalse((out_dir / "rpm" / "repodata" / "repomd.xml.asc").exists())
            self.assertIn("[trusted=yes]", (out_dir / "index.html").read_text())

    def test_missing_key_file_fails_before_writing_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg_dir, out_dir, bin_dir = _test_workspace(root)
            result = self._run(
                root,
                pkg_dir,
                out_dir,
                bin_dir,
                {"APT_GPG_KEY_FILE": str(root / "missing.asc")},
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("APT_GPG_KEY_FILE not found", result.stderr)
            self.assertFalse(out_dir.exists())


if __name__ == "__main__":
    unittest.main()
