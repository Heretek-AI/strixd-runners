#!/usr/bin/env python3
"""Signed-catalog provenance checks for populated ``verified`` channels.

A ``verified`` channel may only be populated by the keyless-signed
promotion path. Direct PR edits to ``verified`` (including
``update-runners-json.py --channel verified`` on a checkout that has
not been re-signed) are refused unless ``runners.json.bundle`` verifies
against ``runners.json`` with cosign using the confirmed workflow
identities.

Keyless verification uses the same allowlist and OIDC issuer as
``scripts/sign-runners-json.sh``. Tests/offline runs may inject
``COSIGN_BIN`` (a fake/real cosign binary) or
``STRIXD_CATALOG_VERIFY_KEY`` (a local public key used with
``--insecure-ignore-tlog=true``); neither variable is set by CI.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

CATALOG_IDENTITY_REGEXP = (
    r"^https://github[.]com/Heretek-AI/strixd-runners/"
    r"[.]github/workflows/(nightly-build|promote-verified)[.]yml@refs/heads/main$"
)
CATALOG_OIDC_ISSUER = "https://token.actions.githubusercontent.com"
COSIGN_BIN_ENV = "COSIGN_BIN"
VERIFY_KEY_ENV = "STRIXD_CATALOG_VERIFY_KEY"


class ProvenanceError(Exception):
    """Signed-catalog provenance failed closed."""


def has_populated_verified(manifest: dict) -> bool:
    """True when any target carries a non-null ``channels.verified``."""
    targets: list[dict] = []
    rocm_base = manifest.get("rocm_base")
    if isinstance(rocm_base, dict):
        targets.append(rocm_base)
    runners = manifest.get("runners")
    if isinstance(runners, list):
        targets.extend(entry for entry in runners if isinstance(entry, dict))
    for entry in targets:
        channels = entry.get("channels")
        if isinstance(channels, dict) and channels.get("verified") is not None:
            return True
    return False


def _resolve_bundle_paths(manifest_path: Path, root: Path) -> tuple[Path, Path]:
    manifest_path = manifest_path.resolve()
    root = root.resolve()
    if not manifest_path.is_relative_to(root):
        raise ProvenanceError(
            f"runners.json escapes the allowed root: {manifest_path}"
        )
    bundle = manifest_path.with_name(manifest_path.name + ".bundle")
    if bundle.is_symlink():
        raise ProvenanceError(
            f"verified channel is populated but signed catalog bundle is a symlink: {bundle.name}"
        )
    if not bundle.is_file():
        raise ProvenanceError(
            "verified channel is populated but signed catalog bundle is missing: "
            f"{bundle.name}; direct verified edits bypassing promotion are refused"
        )
    resolved_bundle = bundle.resolve()
    if not resolved_bundle.is_relative_to(root):
        raise ProvenanceError(
            f"signed catalog bundle escapes the allowed root: {bundle.name}"
        )
    return manifest_path, resolved_bundle


def _build_cosign_command(
    cosign: str, manifest_path: Path, bundle_path: Path
) -> list[str]:
    verify_key = os.environ.get(VERIFY_KEY_ENV, "")
    if verify_key:
        key_path = Path(verify_key)
        if not key_path.is_file():
            raise ProvenanceError(f"catalog verification key not found: {verify_key}")
        return [
            cosign,
            "verify-blob",
            "--key",
            str(key_path),
            "--bundle",
            str(bundle_path),
            "--insecure-ignore-tlog=true",
            str(manifest_path),
        ]
    return [
        cosign,
        "verify-blob",
        "--bundle",
        str(bundle_path),
        "--certificate-identity-regexp",
        CATALOG_IDENTITY_REGEXP,
        "--certificate-oidc-issuer",
        CATALOG_OIDC_ISSUER,
        str(manifest_path),
    ]


def _run_cosign(cmd: list[str], cosign: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except FileNotFoundError:
        raise ProvenanceError(
            f"cosign not found (set {COSIGN_BIN_ENV}): {cosign}"
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ProvenanceError(f"cosign verification failed to run: {exc}")


def _cosign_failure_detail(result: subprocess.CompletedProcess) -> str:
    detail = (result.stderr or result.stdout or "").strip().replace("\n", " ")
    if len(detail) > 500:
        detail = detail[:500] + "..."
    return detail or f"cosign exited {result.returncode}"


def verify_catalog_bundle(manifest_path: Path, *, root: Path) -> None:
    """Verify ``<manifest>.bundle`` against ``manifest_path`` or raise."""
    manifest_path, resolved_bundle = _resolve_bundle_paths(manifest_path, root)
    cosign = os.environ.get(COSIGN_BIN_ENV) or "cosign"
    cmd = _build_cosign_command(cosign, manifest_path, resolved_bundle)
    result = _run_cosign(cmd, cosign)
    if result.returncode != 0:
        raise ProvenanceError(
            "signed catalog bundle signature verification failed for populated "
            f"verified channel: {_cosign_failure_detail(result)}"
        )
