#!/usr/bin/env python3
"""Bundle and validate gufo's private runtime shared-library closure.

The OCI build image is Ubuntu 24.04; natives packages must also run on
hosts with different library ABIs (e.g. Ubuntu 26.04 with ICU 78 while
gufo links ICU 74). Every non-system, non-ROCm/XRT shared library that
``gufo`` (and the dlopen'd modules) resolves in the build image is
copied into the Runner's private ``lib/runtime`` directory, and the
native package ships an ld.so.conf entry plus a postinstall ldconfig.

Subcommands:
  bundle --out-dir DIR BINARY...
      Copy the non-allowlisted ldd closure of BINARY... into DIR.
  check --root ROOT
      Validate a staged Runner tree (bin/gufo, lib/gufo modules and
      lib/runtime) so every dependency resolves from the bundled
      private libraries, the ROCm base package, or the system allowlist.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

# glibc/libstdc++/libgcc ABI supplied by every supported base system.
SYSTEM_SONAMES = frozenset(
    {
        "libc.so.6",
        "libm.so.6",
        "libgcc_s.so.1",
        "libstdc++.so.6",
        "ld-linux-x86-64.so.2",
        "libpthread.so.0",
        "libdl.so.2",
        "librt.so.1",
        "libresolv.so.2",
        "libutil.so.1",
    }
)
# OpenMP runtime is declared as a package dependency (libgomp1/libgomp).
PACKAGE_DEP_SONAMES = frozenset({"libgomp.so.1"})
# Provided by the separately packaged ROCm nightly base / XRT payload or
# by the Runner's own modules (never copied into lib/runtime).
EXTERNAL_PREFIXES = (
    "/opt/strixd/rocm/",
    "/opt/xilinx/",
    "/opt/strixd/runners/",
)


def fail(message: str) -> "SystemExit":
    print(f"ERROR: {message}", file=sys.stderr)
    return SystemExit(1)


def ldd_dependencies(
    binary: Path, *, env: dict[str, str] | None = None
) -> list[tuple[str, str | None]]:
    """Return ``(soname, resolved_path_or_None)`` from ``ldd BINARY``."""
    try:
        result = subprocess.run(
            ["ldd", str(binary)],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
            env=env,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"ldd failed for {binary}: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        if "not a dynamic executable" in detail or "statically linked" in detail:
            return []
        raise ValueError(f"ldd failed for {binary}: {detail}")
    entries: list[tuple[str, str | None]] = []
    for line in result.stdout.splitlines():
        parts = line.strip().split()
        if len(parts) >= 3 and parts[1] == "=>":
            soname = parts[0]
            target = parts[2]
            entries.append((soname, None if target == "not found" else target))
        elif line.strip() in ("statically linked", "not a dynamic executable"):
            return []
    return entries


def _is_external(path: Path) -> bool:
    text = str(path)
    return any(text.startswith(prefix) for prefix in EXTERNAL_PREFIXES)


def bundle(binaries: list[Path], out_dir: Path) -> list[str]:
    if not binaries:
        raise ValueError("bundle requires at least one binary")
    out_dir.mkdir(parents=True, exist_ok=True)
    copied: dict[str, str] = {}
    for binary in binaries:
        if not binary.is_file():
            raise ValueError(f"binary not found: {binary}")
        for soname, resolved in ldd_dependencies(binary):
            if soname in SYSTEM_SONAMES or soname in PACKAGE_DEP_SONAMES:
                continue
            if resolved is None:
                raise ValueError(f"unresolved shared library for {binary}: {soname}")
            source = Path(resolved).resolve()
            if _is_external(source):
                continue
            if "/" in soname or soname in ("", ".", ".."):
                raise ValueError(f"invalid shared library name: {soname!r}")
            if not source.is_file():
                raise ValueError(f"resolved library is not a file: {source}")
            destination = out_dir / soname
            previous = copied.get(soname)
            if previous is not None and previous != str(source):
                raise ValueError(
                    f"ambiguous {soname}: {previous} and {source}"
                )
            if previous is None:
                shutil.copyfile(source, destination)
                os.chmod(destination, 0o644)
                copied[soname] = str(source)
    return sorted(copied)


def check_tree(root: Path) -> list[str]:
    errors: list[str] = []
    binary = root / "bin" / "gufo"
    runtime_dir = root / "lib" / "runtime"
    xrt_dir = root / "xrt"
    modules = (
        root / "lib" / "gufo" / "libgufo_npu_xrt.so",
        root / "lib" / "gufo" / "libloom_text_embed.so",
    )
    if not binary.is_file():
        return [f"gufo binary is missing: {binary}"]
    if not runtime_dir.is_dir():
        errors.append(f"bundled runtime library directory is missing: {runtime_dir}")
    for module in modules:
        if not module.is_file():
            errors.append(f"gufo module is missing: {module}")
    for name in ("libxrt_coreutil.so.2", "libxrt_driver_xdna.so.2"):
        xrt_lib = xrt_dir / "lib" / name
        if not xrt_lib.is_file():
            errors.append(
                f"XRT payload is missing required library: {xrt_lib} "
                "(NPU module libgufo_npu_xrt.so needs libxrt_coreutil.so.2)"
            )
    if errors:
        return errors

    library_paths = [
        str(runtime_dir),
        str(root / "lib" / "gufo"),
        str(xrt_dir / "lib"),
        "/opt/strixd/rocm/current/lib",
        "/opt/strixd/rocm/current/lib64",
    ]
    env = dict(os.environ)
    env["LD_LIBRARY_PATH"] = ":".join(library_paths)
    runtime_real = runtime_dir.resolve()
    xrt_real = xrt_dir.resolve()
    for target in (binary, *modules):
        try:
            dependencies = ldd_dependencies(target, env=env)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        for soname, resolved in dependencies:
            if soname in SYSTEM_SONAMES or soname in PACKAGE_DEP_SONAMES:
                continue
            if resolved is None:
                errors.append(f"missing shared library for {target.name}: {soname}")
                continue
            resolved_path = Path(resolved)
            try:
                resolved_path = resolved_path.resolve()
            except OSError:
                pass
            if resolved_path.is_relative_to(runtime_real):
                continue
            if resolved_path.is_relative_to(xrt_real):
                continue
            if str(resolved_path).startswith("/opt/strixd/rocm/"):
                continue
            errors.append(
                f"unbundled runtime library for {target.name}: {soname} "
                f"(resolved from {resolved_path})"
            )
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    bundle_parser = sub.add_parser("bundle")
    bundle_parser.add_argument("--out-dir", required=True)
    bundle_parser.add_argument("binaries", nargs="+")
    check_parser = sub.add_parser("check")
    check_parser.add_argument("--root", required=True)
    args = parser.parse_args(argv)

    try:
        if args.command == "bundle":
            copied = bundle(
                [Path(item) for item in args.binaries], Path(args.out_dir)
            )
            for name in copied:
                print(name)
            return 0
        errors = check_tree(Path(args.root))
    except (OSError, ValueError) as exc:
        raise fail(str(exc))
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
