#!/usr/bin/env python3
"""Render the MBufo nfpm template into an effective config.

nfpm 2.49.2 expands ``${VAR}`` in scalar fields but does not expand
``${VAR:-default}`` and never expands ``contents[].src``/``dst`` (see
docs/NOTES.md). This renderer substitutes the runner version, the
absolute staging tree paths for ``bin/`` and ``share/``, and emits the
per-packager ROCm dependency constraint (deb ``(>= v)``; rpm ``>= v``).
The checked-in ``nfpm.yaml`` stays valid YAML and is never packaged
directly. The template is read from stdin and the rendered config is
written to stdout so the helper never opens caller-selected paths.
Per-packager runtime dependencies (verified against the Ubuntu 24.04
build tree and RPM package names) are emitted as ``overrides`` because
nfpm replaces the base ``depends`` list there.
"""

from __future__ import annotations

import argparse
import json
import re
import sys

VERSION_RE = re.compile(r"^[0-9][A-Za-z0-9.+~-]*$")
ROCM_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+~-]*$")
ROCM_DEP = "strixd-rocm-nightly-gfx1151"
RUNTIME_DEPS = {
    "deb": (
        "libicu74 | libicu76",
        "libcurl4t64 | libcurl4",
        "libssl3t64 | libssl3",
        "libpng16-16t64 | libpng16-16",
        "libjpeg-turbo8 | libjpeg8",
        "libwebp7",
        "libsndfile1",
        "libgomp1",
    ),
    "rpm": (
        "libicu",
        "libcurl",
        "openssl-libs",
        "libpng",
        "libjpeg-turbo",
        "libwebp",
        "libsndfile",
        "libgomp",
    ),
}


def fail(message: str) -> "SystemExit":
    print(f"ERROR: {message}", file=sys.stderr)
    return SystemExit(1)


def _validate_versions(version: str, rocm_pin: str) -> None:
    if not VERSION_RE.match(version) or ".." in version:
        raise ValueError(f"invalid runner version: {version!r}")
    if rocm_pin and (not ROCM_VERSION_RE.match(rocm_pin) or ".." in rocm_pin):
        raise ValueError(f"invalid ROCm pin version: {rocm_pin!r}")


def _with_packager_depends(text: str, rocm_pin: str) -> str:
    if "overrides:" in text:
        raise ValueError("template already has overrides:; refusing to merge ambiguously")
    if not re.search(rf"(?m)^\s+-\s+{re.escape(ROCM_DEP)}\s*$", text):
        raise ValueError(f"template base depends must include {ROCM_DEP}")
    deb_pin = f"{ROCM_DEP} (>= {rocm_pin})" if rocm_pin else ROCM_DEP
    rpm_pin = f"{ROCM_DEP} >= {rocm_pin}" if rocm_pin else ROCM_DEP
    lines = ["overrides:", "  deb:", "    depends:", f"      - {deb_pin}"]
    lines.extend(f"      - {dep}" for dep in RUNTIME_DEPS["deb"])
    lines.extend(["  rpm:", "    depends:", f"      - {rpm_pin}"])
    lines.extend(f"      - {dep}" for dep in RUNTIME_DEPS["rpm"])
    return text.rstrip("\n") + "\n" + "\n".join(lines) + "\n"


def render(
    template: str,
    *,
    version: str,
    stage_root: str,
    rocm_pin: str = "",
) -> str:
    _validate_versions(version, rocm_pin)
    if not stage_root or not stage_root.startswith("/"):
        raise ValueError(f"stage root must be an absolute path: {stage_root!r}")
    if '"' in stage_root or "\n" in stage_root:
        raise ValueError(f"stage root contains unsupported characters: {stage_root!r}")

    text = template
    if '"${RUNNER_VERSION:-0.1.0}"' not in text:
        raise ValueError("template is missing the version placeholder")
    text = text.replace('"${RUNNER_VERSION:-0.1.0}"', json.dumps(version))
    text = text.replace("${RUNNER_VERSION}", version)
    text = text.replace("$RUNNER_VERSION", version)

    root = stage_root.rstrip("/")
    for subdir in ("bin/", "share/"):
        placeholder = f"./build/mbufo/{subdir}"
        if placeholder not in text:
            raise ValueError(f"template is missing staging placeholder {placeholder}")
        text = text.replace(placeholder, json.dumps(f"{root}/{subdir}"))

    if not re.search(r"(?m)^depends:\s*$", text):
        raise ValueError("template is missing a top-level depends list")
    if ROCM_DEP not in text:
        raise ValueError(f"template must depend on {ROCM_DEP}")

    text = _with_packager_depends(text, rocm_pin)
    if re.search(r"\$\{?RUNNER_VERSION", text) or "./build/mbufo" in text:
        raise ValueError("template contains unrendered placeholders")
    return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--stage-root", required=True)
    parser.add_argument("--rocm-pin", default="")
    args = parser.parse_args(argv)

    try:
        template = sys.stdin.read()
        rendered = render(
            template,
            version=args.version,
            stage_root=args.stage_root,
            rocm_pin=args.rocm_pin,
        )
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise fail(str(exc))
    sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    sys.exit(main())
