#!/usr/bin/env python3
"""Render the llama.cpp nfpm template: substitute version/staging paths and
emit the per-packager runtime deps from release.json as overrides."""
from __future__ import annotations
import argparse
import json
import re
import sys
from pathlib import Path

VERSION_RE = re.compile(r"^\d[A-Za-z0-9.+~-]*$")
ROCM_DEP = "strixd-rocm-nightly-gfx1151"


def fail(message: str) -> "SystemExit":
    print(f"ERROR: {message}", file=sys.stderr)
    return SystemExit(1)


def _validate_packager_deps(deps: object, packager: str, configuration: str) -> None:
    entries = deps.get(packager) if isinstance(deps, dict) else None
    if not isinstance(entries, list) or not entries or not all(
        isinstance(dep, str) and dep.strip() for dep in entries
    ):
        raise ValueError(f"{configuration}: invalid {packager} runtime dependencies")
    if any(dep.strip() == ROCM_DEP for dep in entries):
        raise ValueError(f"{configuration}: self-contained archive must not depend on {ROCM_DEP}")


def _config(release: dict | None, configuration: str) -> dict:
    if release is None:
        release = json.loads(Path(__file__).with_name("release.json").read_text(encoding="utf-8"))
    config = release.get("configurations", {}).get(configuration)
    if not isinstance(config, dict):
        raise ValueError(f"unsupported configuration: {configuration!r}")
    deps = config.get("runtime_dependencies")
    for packager in ("deb", "rpm"):
        _validate_packager_deps(deps, packager, configuration)
    return config


def _validate_inputs(version: str, bin_dir: str, share_dir: str) -> None:
    if not VERSION_RE.match(version) or ".." in version:
        raise ValueError(f"invalid runner version: {version!r}")
    for path in (bin_dir, share_dir):
        if not path or not path.startswith("/") or '"' in path or "\n" in path:
            raise ValueError(f"staging dir must be an absolute safe path: {path!r}")


def _render_staging_paths(text: str, bin_dir: str, share_dir: str) -> str:
    for subdir, path in (("bin/", bin_dir), ("share/", share_dir)):
        placeholder = f"./build/llama-cpp/{subdir}"
        if placeholder not in text:
            raise ValueError(f"template is missing staging placeholder {placeholder}")
        text = text.replace(placeholder, json.dumps(path.rstrip("/") + "/"))
    return text


def _append_packager_overrides(text: str, config: dict) -> str:
    if not re.search(r"(?m)^depends:\s*", text) or "overrides:" in text:
        raise ValueError("template needs a top-level depends list and no existing overrides")
    deps = config["runtime_dependencies"]
    lines = ["overrides:"]
    for packager in ("deb", "rpm"):
        lines += [f"  {packager}:", "    depends:"]
        lines += [f"      - {dep}" for dep in deps[packager]]
    return text.rstrip("\n") + "\n" + "\n".join(lines) + "\n"


def _validate_rendered(text: str, version: str) -> None:
    if re.search(r"\$\{?RUNNER_VERSION", text) or "./build/llama-cpp" in text:
        raise ValueError("template contains unrendered placeholders")
    version_field = re.search(r'(?m)^version\s*:\s*"?([^\s"]+)"?', text)
    if not version_field or version_field.group(1) != version:
        raise ValueError("Runner version missing from rendered nfpm config")
    if ROCM_DEP in text:
        raise ValueError(f"rendered config must not depend on {ROCM_DEP}")


def _render_versioned_template(template: str, version: str) -> str:
    if '"${RUNNER_VERSION:-0.1.0}"' not in template:
        raise ValueError("template is missing the version placeholder")
    text = template.replace('"${RUNNER_VERSION:-0.1.0}"', json.dumps(version))
    return text.replace("${RUNNER_VERSION}", version).replace("$RUNNER_VERSION", version)


def render(template: str, *, version: str, bin_dir: str, share_dir: str,
           configuration: str, release: dict | None = None) -> str:
    _validate_inputs(version, bin_dir, share_dir)
    config = _config(release, configuration)
    text = _render_versioned_template(template, version)
    text = _render_staging_paths(text, bin_dir, share_dir)
    text = _append_packager_overrides(text, config)
    _validate_rendered(text, version)
    return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--bin-dir", required=True)
    parser.add_argument("--share-dir", required=True)
    parser.add_argument("--configuration", required=True)
    args = parser.parse_args(argv)
    try:
        rendered = render(sys.stdin.read(), version=args.version, bin_dir=args.bin_dir,
                          share_dir=args.share_dir, configuration=args.configuration)
    except (OSError, ValueError) as exc:
        raise fail(str(exc))
    sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    sys.exit(main())
