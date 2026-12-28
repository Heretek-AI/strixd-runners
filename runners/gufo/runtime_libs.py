#!/usr/bin/env python3
"""Bundle and validate gufo's private runtime shared-library closure.

The OCI build image is Ubuntu 24.04; native packages must also run on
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
import re
import shutil
import subprocess
import sys
import tempfile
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
XRT_REQUIRED_LIBS = ("libxrt_coreutil.so.2", "libxrt_driver_xdna.so.2")
SONAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")


def fail(message: str) -> "SystemExit":
    print(f"ERROR: {message}", file=sys.stderr)
    return SystemExit(1)


def _allowed_roots() -> tuple[Path, ...]:
    candidates = (
        Path("/opt"),
        Path("/usr"),
        Path("/lib"),
        Path("/lib64"),
        Path(tempfile.gettempdir()),
        Path("/var/tmp"),
        Path.cwd(),
    )
    roots: list[Path] = []
    for candidate in candidates:
        try:
            resolved = candidate.resolve(strict=True)
        except OSError:
            continue
        roots.append(resolved)
    return tuple(roots)


def _safe_path(path: Path, label: str) -> Path:
    """Resolve *path* and require containment in trusted filesystem roots."""
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise ValueError(f"{label} not found: {path}: {exc}") from exc
    if not any(resolved == root or resolved.is_relative_to(root) for root in _allowed_roots()):
        raise ValueError(f"{label} is outside allowed roots: {resolved}")
    return resolved


def ldd_dependencies(
    binary: Path, *, env: dict[str, str] | None = None
) -> list[tuple[str, str | None]]:
    """Return ``(soname, resolved_path_or_None)`` from ``ldd BINARY``."""
    safe_binary = _safe_path(binary, "binary")
    if not safe_binary.is_file():
        raise ValueError(f"binary is not a file: {safe_binary}")
    try:
        result = subprocess.run(
            ["ldd", "--", str(safe_binary)],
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


def _is_packaged_soname(soname: str) -> bool:
    return soname in SYSTEM_SONAMES or soname in PACKAGE_DEP_SONAMES


def _validate_soname(soname: str) -> None:
    if not SONAME_RE.fullmatch(soname) or soname in (".", ".."):
        raise ValueError(f"invalid shared library name: {soname!r}")


def _copy_library(
    source: Path, soname: str, out_dir: Path, copied: dict[str, str]
) -> None:
    _validate_soname(soname)
    safe_source = _safe_path(source, "library source")
    safe_out = _safe_path(out_dir, "bundle output directory")
    previous = copied.get(soname)
    if previous is not None:
        if previous != str(safe_source):
            raise ValueError(f"ambiguous {soname}: {previous} and {safe_source}")
        return
    destination = safe_out / soname
    if destination.parent != safe_out:
        raise ValueError(f"invalid bundle destination for {soname!r}")
    shutil.copyfile(safe_source, destination)
    copied[soname] = str(safe_source)


def _bundle_dependency(
    binary: Path,
    soname: str,
    resolved: str | None,
    out_dir: Path,
    copied: dict[str, str],
) -> None:
    if resolved is None:
        raise ValueError(f"unresolved shared library for {binary}: {soname}")
    _validate_soname(soname)
    source = _safe_path(Path(resolved), "resolved library")
    if _is_external(source):
        return
    if not source.is_file():
        raise ValueError(f"resolved library is not a file: {source}")
    _copy_library(source, soname, out_dir, copied)


def bundle(binaries: list[Path], out_dir: Path) -> list[str]:
    if not binaries:
        raise ValueError("bundle requires at least one binary")
    # Resolve the output path before creating/copying into it; it may
    # not exist yet, so validate its parent and keep components strict.
    parent = _safe_path(out_dir.parent, "bundle output parent")
    if out_dir.name in ("", ".", "..") or "/" in out_dir.name:
        raise ValueError(f"invalid bundle output directory: {out_dir}")
    safe_out = parent / out_dir.name
    safe_out.mkdir(parents=False, exist_ok=True)
    copied: dict[str, str] = {}
    for binary in binaries:
        safe_binary = _safe_path(binary, "binary")
        if not safe_binary.is_file():
            raise ValueError(f"binary is not a file: {safe_binary}")
        for soname, resolved in ldd_dependencies(safe_binary):
            if _is_packaged_soname(soname):
                continue
            _bundle_dependency(safe_binary, soname, resolved, safe_out, copied)
    return sorted(copied)


def _layout_errors(
    binary: Path,
    runtime_dir: Path,
    xrt_dir: Path,
    modules: tuple[Path, ...],
) -> list[str]:
    if not binary.is_file():
        return [f"gufo binary is missing: {binary}"]
    errors: list[str] = []
    if not runtime_dir.is_dir():
        errors.append(f"bundled runtime library directory is missing: {runtime_dir}")
    errors.extend(
        f"gufo module is missing: {module}"
        for module in modules
        if not module.is_file()
    )
    for name in XRT_REQUIRED_LIBS:
        xrt_lib = xrt_dir / "lib" / name
        if not xrt_lib.is_file():
            errors.append(
                f"XRT payload is missing required library: {xrt_lib} "
                "(NPU module libgufo_npu_xrt.so needs libxrt_coreutil.so.2)"
            )
    return errors


def _library_env(root: Path, runtime_dir: Path, xrt_dir: Path) -> dict[str, str]:
    library_paths = [
        str(runtime_dir),
        str(root / "lib" / "gufo"),
        str(xrt_dir / "lib"),
        "/opt/strixd/rocm/current/lib",
        "/opt/strixd/rocm/current/lib64",
    ]
    env = dict(os.environ)
    env["LD_LIBRARY_PATH"] = ":".join(library_paths)
    return env


def _resolve_path(raw: str) -> Path:
    path = Path(raw)
    try:
        return path.resolve()
    except OSError:
        return path


def _is_allowed_resolved(path: Path, runtime_real: Path, xrt_real: Path) -> bool:
    if path.is_relative_to(runtime_real):
        return True
    if path.is_relative_to(xrt_real):
        return True
    return str(path).startswith("/opt/strixd/rocm/")


def _dependency_error(
    target_name: str,
    soname: str,
    resolved: str | None,
    runtime_real: Path,
    xrt_real: Path,
) -> str | None:
    if _is_packaged_soname(soname):
        return None
    if resolved is None:
        return f"missing shared library for {target_name}: {soname}"
    resolved_path = _resolve_path(resolved)
    if _is_allowed_resolved(resolved_path, runtime_real, xrt_real):
        return None
    return (
        f"unbundled runtime library for {target_name}: {soname} "
        f"(resolved from {resolved_path})"
    )


def _target_errors(
    target: Path, env: dict[str, str], runtime_real: Path, xrt_real: Path
) -> list[str]:
    try:
        dependencies = ldd_dependencies(target, env=env)
    except ValueError as exc:
        return [str(exc)]
    errors: list[str] = []
    for soname, resolved in dependencies:
        error = _dependency_error(
            target.name, soname, resolved, runtime_real, xrt_real
        )
        if error is not None:
            errors.append(error)
    return errors


def check_tree(raw_root: Path) -> list[str]:
    root = _safe_path(raw_root, "runner root")
    binary = root / "bin" / "gufo"
    runtime_dir = root / "lib" / "runtime"
    xrt_dir = root / "xrt"
    modules = (
        root / "lib" / "gufo" / "libgufo_npu_xrt.so",
        root / "lib" / "gufo" / "libloom_text_embed.so",
    )
    errors = _layout_errors(binary, runtime_dir, xrt_dir, modules)
    if errors:
        return errors
    env = _library_env(root, runtime_dir, xrt_dir)
    runtime_real = runtime_dir.resolve()
    xrt_real = xrt_dir.resolve()
    for target in (binary, *modules):
        errors.extend(_target_errors(target, env, runtime_real, xrt_real))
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
