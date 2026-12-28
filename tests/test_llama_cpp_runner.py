#!/usr/bin/env python3
"""Tests for the prebuilt llama.cpp Runner archives (issue #245).

Pins the upstream release metadata, exercises download + SHA-256 +
qualification verification and fail-closed unpacking with synthetic
archives, checks configuration rejection, and verifies the rendered
nfpm package metadata and staged tree for both configurations.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
LLAMA_DIR = REPO_ROOT / "runners" / "llama-cpp"
BUILD_SH = LLAMA_DIR / "build.sh"
RELEASE_JSON = LLAMA_DIR / "release.json"
FETCH_RELEASE = LLAMA_DIR / "fetch_release.py"
RENDER_NFPM = LLAMA_DIR / "render_nfpm.py"

ROCM_ARCHIVE = "llama-b1420-ubuntu-rocm-gfx1151-x64.zip"
ROCM_ARCHIVE_SHA = "2e51994e69139411fa1eb9c2c807018eaf1af25f015d120832f1a1775d92e4fd"
ROCM_CHECKSUMS_SHA = "c1bc3f1b37c4c4e012f48d9137014f409ce63d1c8eb32eebe3cf27fcc7ed6f20"
ROCM_QUALIFICATION_SHA = "a6eb5e7c2ee8bb4c895a2f0ac264d362fdf7de4c14294fb82dca29c74b1c264e"
VULKAN_ARCHIVE = "llama-b13731-bin-ubuntu-vulkan-x64.tar.gz"
VULKAN_ARCHIVE_SHA = "f0ee3292df6e2fcdf71dafc6469f0f7173689f60d0ded1b3454a0a70fa1510dd"
LLAMA_COMMIT = "3c13a6e30951f860e91391cc898ed1407daa3c73"
LLAMA_BUILD = 13731


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class PinnedReleaseMetadataTest(unittest.TestCase):
    def test_pinned_release_metadata(self) -> None:
        meta = json.loads(RELEASE_JSON.read_text(encoding="utf-8"))
        self.assertEqual(meta["schema"], "strixd.llama-cpp.release.v1")
        self.assertEqual(meta["llama_cpp_commit"], LLAMA_COMMIT)
        self.assertEqual(meta["llama_cpp_build"], LLAMA_BUILD)
        rocm = meta["configurations"]["rocm-gfx1151"]
        self.assertEqual(rocm["repository"], "lemonade-sdk/llamacpp-rocm")
        self.assertEqual(rocm["tag"], "b1420")
        self.assertEqual(rocm["published_at"], "2026-12-27T14:44:07Z")
        self.assertEqual(
            rocm["repository_commit"],
            "24834bb28d43da9f2803a1c8e1aa5e1a77157675",
        )
        self.assertEqual(rocm["license"], "MIT")
        self.assertEqual(rocm["archive"], ROCM_ARCHIVE)
        self.assertEqual(rocm["archive_sha256"], ROCM_ARCHIVE_SHA)
        self.assertEqual(rocm["archive_bytes"], 742880671)
        self.assertEqual(rocm["rocm_version"], "10.4.0a20261227")
        self.assertEqual(rocm["format"], "zip")
        self.assertEqual(rocm["strip_components"], 0)
        self.assertEqual(rocm["checksums"]["asset"], "checksums.txt")
        self.assertEqual(rocm["checksums"]["sha256"], ROCM_CHECKSUMS_SHA)
        self.assertEqual(
            rocm["qualification"]["asset"],
            "qualification-llama-b1420-ubuntu-rocm-gfx1151-x64.json",
        )
        self.assertEqual(
            rocm["qualification"]["sha256"], ROCM_QUALIFICATION_SHA
        )
        for required in (
            "LICENSE",
            "llama-server",
            "llama-cli",
            "ggml-rpc-server",
            "libggml-hip.so",
            "libggml-base.so",
            "libllama-server-impl.so",
            ".kpack/blas_lib_gfx1151.kpack",
        ):
            self.assertIn(required, rocm["required_files"])

        vulkan = meta["configurations"]["vulkan"]
        self.assertEqual(vulkan["repository"], "ggml-org/llama.cpp")
        self.assertEqual(vulkan["tag"], "b13731")
        self.assertEqual(vulkan["license"], "MIT")
        self.assertEqual(vulkan["archive"], VULKAN_ARCHIVE)
        self.assertEqual(vulkan["archive_sha256"], VULKAN_ARCHIVE_SHA)
        self.assertEqual(vulkan["archive_bytes"], 29531576)
        self.assertEqual(vulkan["format"], "tar.gz")
        self.assertEqual(vulkan["strip_components"], 1)
        self.assertEqual(vulkan["topdir"], "llama-b13731")
        self.assertEqual(vulkan["llama_cpp_commit"], LLAMA_COMMIT)
        self.assertEqual(vulkan["llama_cpp_build"], LLAMA_BUILD)
        for required in (
            "LICENSE",
            "llama-server",
            "llama-cli",
            "libggml-vulkan.so",
            "libggml-base.so",
            "libllama-server-impl.so",
        ):
            self.assertIn(required, vulkan["required_files"])

    def test_provenance_and_license_files(self) -> None:
        notice = (REPO_ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        provenance = (LLAMA_DIR / "PROVENANCE.md").read_text(encoding="utf-8")
        llama_license = (REPO_ROOT / "licenses" / "llama.cpp-MIT.txt").read_text(
            encoding="utf-8"
        )
        rocm_license = (
            REPO_ROOT / "licenses" / "llamacpp-rocm-MIT.txt"
        ).read_text(encoding="utf-8")
        for text in (notice, provenance):
            for needle in (
                "lemonade-sdk/llamacpp-rocm",
                "b1420",
                "24834bb28d43da9f2803a1c8e1aa5e1a77157675",
                "ggml-org/llama.cpp",
                "b13731",
                "3c13a6e30951f860e91391cc898ed1407daa3c73",
                ROCM_ARCHIVE_SHA,
                VULKAN_ARCHIVE_SHA,
                "MIT",
                "licenses/llama.cpp-MIT.txt",
                "licenses/llamacpp-rocm-MIT.txt",
            ):
                self.assertIn(needle, text)
        self.assertIn("Copyright (c) 2023-2026 The ggml authors", llama_license)
        self.assertIn("Copyright (c) 2025 llamacpp-rocm", rocm_license)
        self.assertIn("MIT License", llama_license)
        self.assertIn("MIT License", rocm_license)
        self.assertIn("bundled ROCm", provenance)
        self.assertIn("no self-update", provenance)

    def test_obsolete_source_build_removed(self) -> None:
        dockerfile = (LLAMA_DIR / "Dockerfile").read_text(encoding="utf-8")
        build_sh = BUILD_SH.read_text(encoding="utf-8")
        for text, label in ((dockerfile, "Dockerfile"), (build_sh, "build.sh")):
            for forbidden in (
                "-DGGML_HIP=ON",
                "-DGGML_VULKAN=ON",
                "HIPCXX=",
                "hipconfig",
                "cmake ",
                "git clone",
                "~65 min compile",
                "resolve-rocm-nightly.sh",
            ):
                with self.subTest(file=label, forbidden=forbidden):
                    self.assertNotIn(forbidden, text)
        self.assertIn("fetch_release.py", dockerfile)
        self.assertIn("release.json", dockerfile)
        self.assertIn("fetch_release.py", build_sh)
        self.assertIn("render_nfpm.py", build_sh)
        self.assertIn("USER strixd", dockerfile)
        self.assertIn("llama-server", dockerfile)
        self.assertIn('CMD ["/opt/strixd/runners/llama-cpp/bin/llama-server", "--version"]', dockerfile)

    def test_workflow_dispatch_decouples_llama_cpp_from_rocm_base(self) -> None:
        workflow = (
            REPO_ROOT / ".github" / "workflows" / "nightly-build.yml"
        ).read_text(encoding="utf-8")
        self.assertIn('if [ "$ENGINE" != "llama-cpp" ]', workflow)
        self.assertIn("llama-cpp is self-contained", workflow)
        # The llama-cpp leg calls build.sh without --rocm-version or
        # --upstream-ref (pinned archives own both).
        start = workflow.index("llama-cpp)")
        block = workflow[start : start + 400]
        self.assertIn('"$RECIPE_DIR/build.sh" --configuration "$CONFIGURATION"', block)
        self.assertIn('"${build_args[@]}"', block)


class WorkflowPinnedMetadataTest(unittest.TestCase):
    def test_changes_matrix_pins_llama_cpp_metadata(self) -> None:
        workflow = (
            REPO_ROOT / ".github" / "workflows" / "nightly-build.yml"
        ).read_text(encoding="utf-8")
        self.assertIn('release_json="$(cat runners/llama-cpp/release.json)"', workflow)
        self.assertIn('runners_json="$(cat runners.json)"', workflow)
        self.assertIn('$rel.configurations[$entry.configuration]', workflow)
        self.assertIn('$pin.repository_commit // $rel.llama_cpp_commit', workflow)
        self.assertIn('($force == true)', workflow)
        marker = "--argjson force \"$force_mode\" '"
        start = workflow.index(marker) + len(marker)
        end = workflow.index("')", start)
        program = workflow[start:end]

        release = json.loads(RELEASE_JSON.read_text(encoding="utf-8"))
        runners = json.loads((REPO_ROOT / "runners.json").read_text(encoding="utf-8"))
        sample = [
            {
                "id": "libosmos-rocm-gfx1151",
                "engine": "libosmos",
                "upstream_repo": "mrsirg97-rgb/libosmos",
                "configuration": "rocm-gfx1151",
                "recipe_dir": "runners/libosmos",
                "upstream_sha": "live-sha",
                "upstream_tag": "live-tag",
                "rocm_version": "10.4.0a20261227",
                "rocm_url": "https://example.invalid/rocm",
                "rocm_filename": "therock.tar.gz",
            },
            {
                "id": "llama-cpp-vulkan",
                "engine": "llama-cpp",
                "upstream_repo": "ggml-org/llama.cpp",
                "configuration": "vulkan",
                "recipe_dir": "runners/llama-cpp",
                "upstream_sha": "live-llama-sha",
                "upstream_tag": "v9.9.9",
                "rocm_version": None,
                "rocm_url": None,
                "rocm_filename": None,
            },
        ]

        def run(force: bool, runners_obj: dict) -> list[dict]:
            result = subprocess.run(
                [
                    "jq",
                    "-c",
                    "--argjson",
                    "rel",
                    json.dumps(release),
                    "--argjson",
                    "runners",
                    json.dumps(runners_obj),
                    "--argjson",
                    "force",
                    "true" if force else "false",
                    program,
                ],
                input=json.dumps(sample),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

        normal = run(False, runners)
        by_id = {entry["id"]: entry for entry in normal}
        self.assertEqual(by_id["libosmos-rocm-gfx1151"]["upstream_tag"], "live-tag")
        self.assertEqual(by_id["libosmos-rocm-gfx1151"]["upstream_sha"], "live-sha")
        self.assertEqual(by_id["llama-cpp-rocm-gfx1151"]["upstream_tag"], "b1420")
        self.assertEqual(
            by_id["llama-cpp-rocm-gfx1151"]["upstream_sha"],
            "24834bb28d43da9f2803a1c8e1aa5e1a77157675",
        )
        self.assertEqual(by_id["llama-cpp-vulkan"]["upstream_tag"], "b13731")
        self.assertEqual(
            by_id["llama-cpp-vulkan"]["upstream_sha"], LLAMA_COMMIT
        )
        for entry in normal:
            if entry["engine"] == "llama-cpp":
                self.assertNotIn("v9.9.9", entry.get("upstream_tag") or "")
                self.assertNotIn("live-llama-sha", entry.get("upstream_sha") or "")

        updated = json.loads(json.dumps(runners))
        for entry in updated["runners"]:
            if entry["engine"] == "llama-cpp":
                entry["channels"]["nightly"]["version"] = release["configurations"][
                    entry["configuration"]
                ]["tag"]
        normal_unchanged = run(False, updated)
        self.assertEqual(
            [entry["id"] for entry in normal_unchanged],
            ["libosmos-rocm-gfx1151"],
        )

        forced = run(True, updated)
        forced_by_id = {entry["id"]: entry for entry in forced}
        self.assertIn("llama-cpp-rocm-gfx1151", forced_by_id)
        self.assertIn("llama-cpp-vulkan", forced_by_id)
        self.assertEqual(forced_by_id["llama-cpp-rocm-gfx1151"]["upstream_tag"], "b1420")
        self.assertEqual(forced_by_id["llama-cpp-vulkan"]["upstream_tag"], "b13731")

    def test_publish_collect_uses_pinned_llama_cpp_tag(self) -> None:
        workflow = (
            REPO_ROOT / ".github" / "workflows" / "nightly-build.yml"
        ).read_text(encoding="utf-8")
        collect_start = workflow.index("Collect built targets")
        collect_end = workflow.index("Stage release assets", collect_start)
        collect = workflow[collect_start:collect_end]
        self.assertIn('release_json="$(cat runners/llama-cpp/release.json)"', collect)
        self.assertIn(
            '.configurations[$cfg].tag // empty', collect
        )
        self.assertIn('if [[ "$engine" = "llama-cpp" ]]', collect)
        self.assertIn('elif [[ "$id" = "rocm-nightly-gfx1151" ]]', collect)
        self.assertIn('version_val="${upstream_tag:-}"', collect)
        self.assertIn(".engine // """, collect)
        self.assertIn(".configuration // """, collect)
        # Build dispatch: pinned matrix tag drives UPSTREAM_TAG; only
        # non-llama engines receive --upstream-ref/--rocm-version.
        build_start = workflow.index("Dispatch engine build")
        build_end = workflow.index("Report produced packages", build_start)
        build = workflow[build_start:build_end]
        self.assertIn('if [ "$ENGINE" != "llama-cpp" ]', build)
        self.assertIn('build_args=(--upstream-ref "$upstream_ref" "${build_args[@]}")', build)
        self.assertIn('--configuration "$CONFIGURATION" "${build_args[@]}"', build)


class BuildScriptCliTest(unittest.TestCase):
    def test_help_lists_configurations(self) -> None:
        result = subprocess.run(
            ["bash", str(BUILD_SH), "--help"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        for needle in (
            "--configuration",
            "rocm-gfx1151",
            "vulkan",
            "--skip-oci",
            "--bin-dir",
            "pinned",
        ):
            self.assertIn(needle, result.stdout)

    def test_value_options_reject_missing_value(self) -> None:
        for option in (
            "--configuration",
            "--runner-version",
            "--bin-dir",
            "--output-dir",
            "--image",
            "--tag",
        ):
            with self.subTest(option=option):
                result = subprocess.run(
                    ["bash", str(BUILD_SH), option],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(result.returncode, 2)
                self.assertIn(f"ERROR: {option} needs a value", result.stderr)

    def test_rejects_unsupported_and_unknown_configurations(self) -> None:
        cases = (
            (["--configuration", "cuda"], "unknown configuration"),
            (["--configuration", "rocm-gfx1150"], "rocm-gfx1150"),
            (["--skip-oci"], "requires --bin-dir"),
            (["--skip-oci", "--bin-dir", "/nonexistent"], "not a directory"),
            (["--skip-oci", "--skip-packages"], "leave nothing to do"),
            (["--push", "--skip-oci", "--bin-dir", "/nonexistent"], "--push requires"),
            (["--bogus-flag"], "unknown argument"),
        )
        for args, expected in cases:
            with self.subTest(args=args):
                result = subprocess.run(
                    ["bash", str(BUILD_SH), *args],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(expected, result.stderr)


# --- Synthetic download / verification fixtures -------------------------


def _write_fake_curl(bin_dir: Path) -> None:
    curl = bin_dir / "curl"
    curl.write_text(
        """#!/usr/bin/env bash
set -euo pipefail
printf '%s\\n' "$*" >> "${FAKE_CURL_LOG:?}"
out=""
url=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    -o|--output)
      out="$2"
      shift 2
      ;;
    --proto|--proto-redir|--max-time|--connect-timeout|--retry|--retry-delay)
      shift 2
      ;;
    --fail|--location|--silent|--show-error)
      shift
      ;;
    http://*|https://*)
      url="$1"
      shift
      ;;
    *)
      printf 'fake curl: unexpected arg: %s\\n' "$1" >&2
      exit 2
      ;;
  esac
done
printf 'URL=%s\\n' "$url" >> "${FAKE_CURL_LOG:?}"
[ -n "$out" ] && [ -n "$url" ] || { echo "fake curl: missing -o/url" >&2; exit 2; }
asset="${url##*/}"
src="${FAKE_CURL_DIR:?}/$asset"
if [ ! -f "$src" ]; then
  echo "fake curl: 404 $url" >&2
  exit 22
fi
cp -- "$src" "$out"
""",
        encoding="utf-8",
    )
    curl.chmod(0o755)


def _qualification(config: str, meta: dict, archive_sha: str, archive_size: int, manifest: list) -> dict:
    commit = meta["llama_cpp_commit"]
    build = meta["llama_cpp_build"]
    rocm = config["rocm_version"]
    return {
        "overall": "pass",
        "qualified": True,
        "published": True,
        "blocked_by": [],
        "build": {
            "artifact": config["archive"],
            "release_tag": config["tag"],
            "rocm_version": rocm,
            "upstream_sha": commit,
            "gpu_targets": ["gfx1151"],
            "hardware_gfx_target": "gfx1151",
            "hardware_validated": True,
        },
        "gfx": {
            "requested": ["gfx1151"],
            "present_in_binary": ["gfx1151"],
            "missing_from_binary": [],
            "hardware_validated": ["gfx1151"],
        },
        "versions": {
            "rocm_nightly": rocm,
            "llamacpp_commit": commit,
            "binary_reports_commit": commit[:9],
            "binary_reports_build": build,
        },
        "bundle": {
            "files": len(manifest),
            "bytes": sum(size for _, size in manifest),
            "manifest": manifest,
        },
        "tiers": {
            "tier0": {
                "status": "pass",
                "counts": {"fail": 0},
                "tests": [
                    {
                        "id": "T0.10",
                        "status": "pass",
                        "details": {
                            "expected_sha256": archive_sha,
                            "expected_bytes": archive_size,
                            "sha256": archive_sha,
                            "bytes": archive_size,
                        },
                    }
                ],
            },
            "tier1": {"status": "pass", "counts": {"fail": 0}},
        },
    }


def _make_fixture(
    tmp: Path,
    *,
    configuration: str = "rocm-gfx1151",
    archive_tamper: bytes | None = None,
    unsafe_member: str | None = None,
    missing_required: str | None = None,
    bad_mode: bool = False,
    unsafe_mode: bool = False,
    extra_member: str | None = None,
) -> tuple[Path, Path, Path, dict]:
    """Create a synthetic pinned release fixture + fake curl."""
    files: dict[str, bytes] = {
        "LICENSE": b"MIT License test fixture\n",
        "llama-server": b"#!/bin/sh\nexit 0\n",
        "llama-cli": b"#!/bin/sh\nexit 0\n",
        "llama-bench": b"#!/bin/sh\nexit 0\n",
        "libggml-base.so": b"stub lib\n",
    }
    if configuration == "rocm-gfx1151":
        files.update(
            {
                "libggml-hip.so": b"stub hip\n",
                "ggml-rpc-server": b"#!/bin/sh\nexit 0\n",
                ".kpack/blas_lib_gfx1151.kpack": b"kpack\n",
                "rocblas/library/gfx1151/data.dat": b"rocblas\n",
            }
        )
    else:
        files.update(
            {
                "libggml-vulkan.so": b"stub vulkan\n",
                "ggml-rpc-server": b"#!/bin/sh\nexit 0\n",
            }
        )
    required_files = sorted(files)
    if missing_required:
        files.pop(missing_required, None)
    manifest = [[name, len(data)] for name, data in sorted(files.items())]
    if extra_member:
        archive_extra = (extra_member, b"extra\n")
    else:
        archive_extra = None

    archive_dir = tmp / "assets"
    archive_dir.mkdir()
    if configuration == "rocm-gfx1151":
        archive_name = "llama-test-ubuntu-rocm-gfx1151-x64.zip"
        archive_path = archive_dir / archive_name
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for name, data in sorted(files.items()):
                info = zipfile.ZipInfo(name)
                mode = 0o644 if bad_mode and name == "llama-server" else (
                    0o755 if name in ("llama-server", "llama-cli", "llama-bench", "ggml-rpc-server") else 0o644
                )
                if unsafe_mode and name == "LICENSE":
                    mode = 0o666
                info.external_attr = (mode & 0xFFFF) << 16
                zf.writestr(info, data)
            if archive_extra:
                info = zipfile.ZipInfo(archive_extra[0])
                info.external_attr = 0o644 << 16
                zf.writestr(info, archive_extra[1])
            if unsafe_member:
                info = zipfile.ZipInfo(unsafe_member)
                info.external_attr = 0o644 << 16
                zf.writestr(info, b"evil\n")
        topdir = None
        strip = 0
        repo = "lemonade-sdk/llamacpp-rocm"
        tag = "b1420"
        rocm_version = "10.4.0a20261227"
    else:
        archive_name = "llama-test-bin-ubuntu-vulkan-x64.tar.gz"
        archive_path = archive_dir / archive_name
        topdir = "llama-b13731"
        strip = 1
        repo = "ggml-org/llama.cpp"
        tag = "b13731"
        rocm_version = None
        with tarfile.open(archive_path, "w:gz") as tf:
            for name, data in sorted(files.items()):
                if name == "libggml-base.so":
                    continue
                info = tarfile.TarInfo(f"{topdir}/{name}")
                info.size = len(data)
                info.mode = 0o644 if bad_mode and name == "llama-server" else (
                    0o755 if name in ("llama-server", "llama-cli", "llama-bench", "ggml-rpc-server") else 0o644
                )
                if unsafe_mode and name == "LICENSE":
                    info.mode = 0o666
                tf.addfile(info, io.BytesIO(data))
            # Legitimate relative symlink chain next to the libs.
            link = tarfile.TarInfo(f"{topdir}/libggml-base.so")
            link.type = tarfile.SYMTYPE
            link.linkname = "libggml-base.so.1"
            tf.addfile(link)
            link2 = tarfile.TarInfo(f"{topdir}/libggml-base.so.1")
            link2.type = tarfile.SYMTYPE
            link2.linkname = "libggml-base.so.real"
            tf.addfile(link2)
            real = tarfile.TarInfo(f"{topdir}/libggml-base.so.real")
            real.size = len(files["libggml-base.so"])
            real.mode = 0o755
            tf.addfile(real, io.BytesIO(files["libggml-base.so"]))
            if archive_extra:
                extra = tarfile.TarInfo(f"{topdir}/{archive_extra[0]}")
                extra.size = len(archive_extra[1])
                extra.mode = 0o644
                tf.addfile(extra, io.BytesIO(archive_extra[1]))
            if unsafe_member:
                bad = tarfile.TarInfo(unsafe_member)
                bad.size = 1
                bad.mode = 0o644
                tf.addfile(bad, io.BytesIO(b"x"))
    archive_sha = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    archive_bytes = archive_path.stat().st_size
    meta = {
        "schema": "strixd.llama-cpp.release.v1",
        "llama_cpp_commit": LLAMA_COMMIT,
        "llama_cpp_build": LLAMA_BUILD,
        "configurations": {
            configuration: {
                "repository": repo,
                "tag": tag,
                "published_at": "2026-12-27T00:00:00Z",
                "repository_commit": "24834bb28d43da9f2803a1c8e1aa5e1a77157675",
                "license": "MIT",
                "archive": archive_name,
                "archive_sha256": archive_sha,
                "archive_bytes": archive_bytes,
                "format": "zip" if strip == 0 else "tar.gz",
                "strip_components": strip,
                **({"topdir": topdir} if topdir else {}),
                "rocm_version": rocm_version,
                "llama_cpp_commit": LLAMA_COMMIT,
                "llama_cpp_build": LLAMA_BUILD,
                "required_files": required_files,
                "required_executables": ["llama-server", "llama-cli"],
            }
        },
    }
    config = meta["configurations"][configuration]
    if configuration == "rocm-gfx1151":
        checksums = archive_dir / "checksums.txt"
        checksums.write_text(f"{archive_sha}  {archive_name}\n", encoding="utf-8")
        config["checksums"] = {
            "asset": "checksums.txt",
            "sha256": hashlib.sha256(checksums.read_bytes()).hexdigest(),
        }
        qual = archive_dir / "qualification-test.json"
        qual.write_text(
            json.dumps(
                _qualification(config, meta, archive_sha, archive_bytes, manifest)
            ),
            encoding="utf-8",
        )
        config["qualification"] = {
            "asset": "qualification-test.json",
            "sha256": hashlib.sha256(qual.read_bytes()).hexdigest(),
        }
        if archive_tamper is not None:
            # Update archive bytes after pinning so SHA verification fails.
            archive_path.write_bytes(archive_tamper + archive_path.read_bytes())
    release_path = tmp / "release.json"
    release_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    bin_dir = tmp / "bin"
    bin_dir.mkdir()
    _write_fake_curl(bin_dir)
    return release_path, bin_dir, archive_dir, meta


def _run_fetch(
    release_path: Path,
    bin_dir: Path,
    out: Path,
    *,
    configuration: str = "rocm-gfx1151",
    curl_extra_env: dict[str, str] | None = None,
) -> tuple[subprocess.CompletedProcess[str], str]:
    log = out.parent / "curl.log"
    env = dict(os.environ)
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["FAKE_CURL_DIR"] = str(bin_dir.parent / "assets")
    env["FAKE_CURL_LOG"] = str(log)
    if curl_extra_env:
        env.update(curl_extra_env)
    result = subprocess.run(
        [
            sys.executable,
            str(FETCH_RELEASE),
            "--configuration",
            configuration,
            "--release",
            str(release_path),
            "--out",
            str(out),
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    text = log.read_text(encoding="utf-8") if log.exists() else ""
    return result, text


class FetchReleaseBehaviorTest(unittest.TestCase):
    def test_good_rocam_archive_and_flags(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            release_path, bin_dir, _, _ = _make_fixture(tmp)
            out = tmp / "out"
            result, log = _run_fetch(release_path, bin_dir, out)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((out / "llama-server").is_file())
            self.assertTrue(os.access(out / "llama-server", os.X_OK))
            self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o755)
            self.assertEqual(stat.S_IMODE((out / "llama-server").stat().st_mode), 0o755)
            self.assertEqual(stat.S_IMODE((out / "LICENSE").stat().st_mode), 0o644)
            self.assertEqual((out / "LICENSE").read_text(), "MIT License test fixture\n")
            self.assertIn("--proto =https", log)
            self.assertIn("--proto-redir =https", log)
            self.assertNotIn("--insecure", log)
            self.assertNotIn(" -k", log)
            self.assertIn(
                "URL=https://github.com/lemonade-sdk/llamacpp-rocm/releases/download/b1420/llama-test-ubuntu-rocm-gfx1151-x64.zip",
                log,
            )
            self.assertIn("https://github.com/lemonade-sdk/llamacpp-rocm/releases/download/b1420/checksums.txt", log)
            self.assertIn("https://github.com/lemonade-sdk/llamacpp-rocm/releases/download/b1420/qualification-test.json", log)

    def test_bad_archive_sha_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            release_path, bin_dir, _, _ = _make_fixture(tmp, archive_tamper=b"tampered")
            out = tmp / "out"
            result, _ = _run_fetch(release_path, bin_dir, out)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("SHA-256", result.stderr)
            self.assertFalse((out / "llama-server").exists())

    def test_missing_asset_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            release_path, bin_dir, assets, meta = _make_fixture(tmp)
            (assets / meta["configurations"]["rocm-gfx1151"]["archive"]).unlink()
            out = tmp / "out"
            result, _ = _run_fetch(release_path, bin_dir, out)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("download failed", result.stderr)

    def test_tampered_checksums_file_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            release_path, bin_dir, assets, meta = _make_fixture(tmp)
            (assets / "checksums.txt").write_text(
                "0" * 64 + "  " + meta["configurations"]["rocm-gfx1151"]["archive"] + "\n",
                encoding="utf-8",
            )
            out = tmp / "out"
            result, _ = _run_fetch(release_path, bin_dir, out)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("checksums.txt", result.stderr)

    def test_failed_qualification_metadata_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            release_path, bin_dir, assets, meta = _make_fixture(tmp)
            qual_path = assets / "qualification-test.json"
            qual = json.loads(qual_path.read_text(encoding="utf-8"))
            qual["gfx"]["hardware_validated"] = []
            qual["build"]["hardware_validated"] = False
            qual_bytes = json.dumps(qual).encode()
            qual_path.write_bytes(qual_bytes)
            meta["configurations"]["rocm-gfx1151"]["qualification"]["sha256"] = (
                hashlib.sha256(qual_bytes).hexdigest()
            )
            release_path.write_text(json.dumps(meta), encoding="utf-8")
            out = tmp / "out"
            result, _ = _run_fetch(release_path, bin_dir, out)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("qualification", result.stderr)

    def test_archive_not_in_manifest_and_bad_checksum_line_fail(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            release_path, bin_dir, assets, meta = _make_fixture(tmp)
            (assets / "checksums.txt").write_text(
                meta["configurations"]["rocm-gfx1151"]["archive_sha256"]
                + "  other.zip\n",
                encoding="utf-8",
            )
            # Keep pinned checksum in sync with mutated checksums file.
            new_checksums = assets / "checksums.txt"
            meta["configurations"]["rocm-gfx1151"]["checksums"]["sha256"] = (
                hashlib.sha256(new_checksums.read_bytes()).hexdigest()
            )
            release_path.write_text(json.dumps(meta), encoding="utf-8")
            result, _ = _run_fetch(release_path, bin_dir, tmp / "out")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("checksums.txt", result.stderr)

    def test_unsafe_zip_member_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            release_path, bin_dir, _, _ = _make_fixture(tmp, unsafe_member="../escape")
            result, _ = _run_fetch(release_path, bin_dir, tmp / "out")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("unsafe", result.stderr)
            self.assertFalse((tmp / "escape").exists())

    def test_missing_required_file_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            release_path, bin_dir, _, _ = _make_fixture(tmp, missing_required="llama-server")
            result, _ = _run_fetch(release_path, bin_dir, tmp / "out")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("missing required file", result.stderr)

    def test_extra_file_not_in_qualification_manifest_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            release_path, bin_dir, _, _ = _make_fixture(tmp, extra_member="unexpected.bin")
            result, _ = _run_fetch(release_path, bin_dir, tmp / "out")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("manifest", result.stderr)

    def test_non_executable_required_binary_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            release_path, bin_dir, _, _ = _make_fixture(tmp, bad_mode=True)
            result, _ = _run_fetch(release_path, bin_dir, tmp / "out")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("executable", result.stderr)


    def test_archive_unsafe_permissions_rejected(self) -> None:
        for configuration in ("rocm-gfx1151", "vulkan"):
            with self.subTest(configuration=configuration), tempfile.TemporaryDirectory() as raw:
                tmp = Path(raw)
                release_path, bin_dir, _, _ = _make_fixture(
                    tmp, configuration=configuration, unsafe_mode=True
                )
                result, _ = _run_fetch(
                    release_path, bin_dir, tmp / "out", configuration=configuration
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("unsafe permissions", result.stderr)
                self.assertFalse((tmp / "out").exists())

    def test_release_path_name_symlink_and_root_restrictions(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            release_path, bin_dir, _, _ = _make_fixture(tmp)
            wrong_name = tmp / "evil.json"
            wrong_name.write_bytes(release_path.read_bytes())
            result, _ = _run_fetch(wrong_name, bin_dir, tmp / "out")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("must name release.json", result.stderr)
            link_dir = tmp / "linked"
            link_dir.symlink_to(tmp, target_is_directory=True)
            result, _ = _run_fetch(link_dir / "release.json", bin_dir, tmp / "out")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("symlink", result.stderr)
            with tempfile.TemporaryDirectory() as other_raw:
                other = Path(other_raw)
                result, _ = _run_fetch(release_path, bin_dir, other / "out")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("escapes trusted root", result.stderr)

    def test_output_symlink_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            release_path, bin_dir, _, _ = _make_fixture(tmp)
            real = tmp / "real"
            real.mkdir()
            (tmp / "out").symlink_to(real, target_is_directory=True)
            result, _ = _run_fetch(release_path, bin_dir, tmp / "out")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("symlink", result.stderr)

    def test_good_vulkan_tar_archive_and_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            release_path, bin_dir, _, _ = _make_fixture(tmp, configuration="vulkan")
            out = tmp / "out"
            result, log = _run_fetch(
                release_path, bin_dir, out, configuration="vulkan"
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((out / "llama-server").is_file())
            self.assertTrue((out / "libggml-vulkan.so").is_file())
            self.assertTrue((out / "libggml-base.so").is_file())
            self.assertFalse((out / "libggml-base.so").is_symlink())
            self.assertEqual(
                (out / "libggml-base.so").read_bytes(),
                (out / "libggml-base.so.real").read_bytes(),
            )
            self.assertIn(
                "URL=https://github.com/ggml-org/llama.cpp/releases/download/b13731/llama-test-bin-ubuntu-vulkan-x64.tar.gz",
                log,
            )

    def test_unsafe_tar_member_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            release_path, bin_dir, _, _ = _make_fixture(
                tmp, configuration="vulkan", unsafe_member="../../escape"
            )
            result, _ = _run_fetch(
                release_path, bin_dir, tmp / "out", configuration="vulkan"
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("unsafe", result.stderr)

    def test_check_tree_validates_staged_tree(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            release_path, _bin_dir, _assets, meta = _make_fixture(tmp)
            # Build a valid tree from the fixture metadata and check it.
            tree = tmp / "tree"
            tree.mkdir()
            for name in meta["configurations"]["rocm-gfx1151"]["required_files"]:
                path = tree / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("stub\n", encoding="utf-8")
                if name in ("llama-server", "llama-cli"):
                    path.chmod(0o755)
            result = subprocess.run(
                [
                    sys.executable,
                    str(FETCH_RELEASE),
                    "--configuration",
                    "rocm-gfx1151",
                    "--release",
                    str(release_path),
                    "--check-tree",
                    str(tree),
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            (tree / "llama-server").chmod(0o644)
            result = subprocess.run(
                [
                    sys.executable,
                    str(FETCH_RELEASE),
                    "--configuration",
                    "rocm-gfx1151",
                    "--release",
                    str(release_path),
                    "--check-tree",
                    str(tree),
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("executable", result.stderr)


# --- nfpm rendering + packaging ----------------------------------------


def _write_fake_nfpm(directory: Path) -> Path:
    fake = directory / "nfpm"
    fake.write_text(
        """#!/usr/bin/env python3
import os
import re
import shutil
import sys
from pathlib import Path

args = sys.argv[1:]
config = pkg = out = None
i = 0
while i < len(args):
    if args[i] == "-f":
        config = Path(args[i + 1])
        i += 2
    elif args[i] == "-p":
        pkg = args[i + 1]
        i += 2
    elif args[i] == "-t":
        out = Path(args[i + 1])
        i += 2
    else:
        i += 1
capture = Path(os.environ["FAKE_NFPM_CAPTURE"])
shutil.copy2(config, capture)
snapshot = os.environ.get("FAKE_NFPM_SNAPSHOT")
if snapshot:
    text = config.read_text(encoding="utf-8")
    sources = re.findall(r'src: "([^"]+)"', text)
    if len(sources) < 2:
        print("missing staging src entries", file=sys.stderr)
        sys.exit(1)
    for key, source in zip(("bin", "share"), sources[:2]):
        dest = Path(snapshot) / key
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, dest, dirs_exist_ok=True, symlinks=True)
out.mkdir(parents=True, exist_ok=True)
if pkg == "deb":
    (out / "strixd-runner-llama-cpp_0.1.0_amd64.deb").write_text("", encoding="utf-8")
elif pkg == "rpm":
    (out / "strixd-runner-llama-cpp-0.1.0-1.x86_64.rpm").write_text("", encoding="utf-8")
else:
    print(f"unknown packager: {pkg}", file=sys.stderr)
    sys.exit(1)
""",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    return fake


def _make_stub_tree(tmp: Path, configuration: str) -> Path:
    meta = json.loads(RELEASE_JSON.read_text(encoding="utf-8"))
    config = meta["configurations"][configuration]
    tree = tmp / f"tree-{configuration}"
    for name in config["required_files"]:
        path = tree / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if name in config.get("required_executables", []):
            shutil.copy2("/bin/true", path)
            path.chmod(0o755)
        else:
            path.write_text("stub\n", encoding="utf-8")
    return tree


class LlamaCppNfpmPackagingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.render_nfpm = _load_module("llama_cpp_render_nfpm", RENDER_NFPM)

    def test_render_nfpm_rocm_and_vulkan_dependencies(self) -> None:
        template = (LLAMA_DIR / "nfpm.yaml").read_text(encoding="utf-8")
        rocm = self.render_nfpm.render(
            template,
            version="1.2.0",
            bin_dir="/tmp/stage/llama-cpp/bin",
            share_dir="/tmp/stage/llama-cpp/share",
            configuration="rocm-gfx1151",
        )
        self.assertIn('version: "1.2.0"', rocm)
        self.assertIn('src: "/tmp/stage/llama-cpp/bin/"', rocm)
        self.assertIn('src: "/tmp/stage/llama-cpp/share/"', rocm)
        self.assertIn("dst: /opt/strixd/runners/llama-cpp/bin", rocm)
        self.assertIn("dst: /opt/strixd/runners/llama-cpp/share", rocm)
        self.assertIn("  deb:\n    depends:\n      - libc6\n", rocm)
        self.assertIn("      - libgcc-s1\n", rocm)
        self.assertIn("      - libstdc++6\n", rocm)
        self.assertIn("  rpm:\n    depends:\n      - glibc\n", rocm)
        self.assertIn("      - libgcc\n", rocm)
        self.assertIn("      - libstdc++\n", rocm)
        self.assertNotIn("strixd-rocm-nightly-gfx1151", rocm)
        self.assertNotIn("libvulkan1", rocm)
        self.assertNotIn("./build/llama-cpp", rocm)
        self.assertNotIn("${RUNNER_VERSION", rocm)

        vulkan = self.render_nfpm.render(
            template,
            version="1.2.0",
            bin_dir="/tmp/stage/llama-cpp/bin",
            share_dir="/tmp/stage/llama-cpp/share",
            configuration="vulkan",
        )
        for dep in (
            "libgomp1",
            "libssl3t64 | libssl3",
            "zlib1g",
            "libzstd1",
            "libvulkan1",
        ):
            self.assertIn(f"      - {dep}\n", vulkan)
        for dep in ("libgomp", "openssl-libs", "zlib", "libzstd", "vulkan-loader"):
            self.assertIn(f"      - {dep}\n", vulkan)
        self.assertNotIn("strixd-rocm-nightly-gfx1151", vulkan)

        with self.assertRaises(ValueError):
            self.render_nfpm.render(
                template,
                version="1.2.0",
                bin_dir="/tmp/stage/bin",
                share_dir="/tmp/stage/share",
                configuration="cuda",
            )
        with self.assertRaises(ValueError):
            self.render_nfpm.render(
                "no placeholders\n",
                version="1.2.0",
                bin_dir="/tmp/stage/bin",
                share_dir="/tmp/stage/share",
                configuration="rocm-gfx1151",
            )
        with self.assertRaises(ValueError):
            self.render_nfpm.render(
                template,
                version="../bad",
                bin_dir="/tmp/stage/bin",
                share_dir="/tmp/stage/share",
                configuration="rocm-gfx1151",
            )

    def test_packaging_rocm_and_vulkan_with_fake_nfpm(self) -> None:
        for configuration in ("rocm-gfx1151", "vulkan"):
            with self.subTest(configuration=configuration), tempfile.TemporaryDirectory() as raw:
                tmp = Path(raw)
                tree = _make_stub_tree(tmp, configuration)
                fake = _write_fake_nfpm(tmp)
                capture = tmp / "rendered-nfpm.yaml"
                snapshot = tmp / "snapshot"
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
                        str(tree),
                        "--configuration",
                        configuration,
                        "--runner-version",
                        "1.2.0",
                        "--output-dir",
                        str(tmp / "out"),
                    ],
                    cwd=REPO_ROOT,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=120,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                rendered = capture.read_text(encoding="utf-8")
                self.assertIn('version: "1.2.0"', rendered)
                self.assertIn("/opt/strixd/runners/llama-cpp/bin", rendered)
                self.assertIn("/opt/strixd/runners/llama-cpp/share", rendered)
                self.assertIn(f'src: "{tree}/"', rendered)
                self.assertTrue((tmp / "out" / configuration / "strixd-runner-llama-cpp_0.1.0_amd64.deb").is_file())
                self.assertTrue((tmp / "out" / configuration / "strixd-runner-llama-cpp-0.1.0-1.x86_64.rpm").is_file())
                # Attribution is staged into the package share tree.
                for rel in (
                    "licenses/llama-cpp/PROVENANCE.md",
                    "licenses/llama-cpp/THIRD_PARTY_NOTICES.md",
                    "licenses/llama-cpp/licenses/llama.cpp-MIT.txt",
                    "licenses/llama-cpp/licenses/llamacpp-rocm-MIT.txt",
                ):
                    self.assertTrue(
                        (snapshot / "share" / rel).is_file(),
                        f"missing staged attribution {rel}",
                    )

    def test_packaging_rejects_missing_required_library(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            tree = _make_stub_tree(tmp, "rocm-gfx1151")
            (tree / "libggml-hip.so").unlink()
            fake = _write_fake_nfpm(tmp)
            env = dict(os.environ)
            env["NFPM_BIN"] = str(fake)
            env["FAKE_NFPM_CAPTURE"] = str(tmp / "rendered.yaml")
            result = subprocess.run(
                [
                    "bash",
                    str(BUILD_SH),
                    "--skip-oci",
                    "--bin-dir",
                    str(tree),
                    "--configuration",
                    "rocm-gfx1151",
                    "--output-dir",
                    str(tmp / "out"),
                ],
                cwd=REPO_ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("missing required file", result.stderr)


if __name__ == "__main__":
    unittest.main()
