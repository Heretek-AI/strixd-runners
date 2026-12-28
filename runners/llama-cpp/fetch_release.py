#!/usr/bin/env python3
"""Fetch, verify and unpack the pinned llama.cpp Runner archives (#245).

rocm-gfx1151 uses lemonade-sdk/llamacpp-rocm b1420 (flat zip with bundled
ROCm runtime, pinned checksums.txt + qualification JSON); vulkan uses
ggml-org/llama.cpp b13731 (tar.gz with one top-level directory, same
llama.cpp build 13731). Downloads are HTTPS-only, the archive SHA-256 is
pinned in release.json and cross-checked against pinned upstream metadata,
and extraction fails closed on unsafe members, special files, missing
paths or non-executable binaries. Stdlib only; curl does downloads
(CURL_BIN overrides for tests).
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

SCHEMA = "strixd.llama-cpp.release.v1"
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
CONFIGS = ("rocm-gfx1151", "vulkan")


class VerifyError(RuntimeError):
    pass


def _req(cond: bool, msg: str) -> None:
    if not cond:
        raise VerifyError(msg)


def _safe_asset(value: object, label: str) -> str:
    _req(isinstance(value, str) and bool(TOKEN_RE.match(value)) and ".." not in value,
         f"{label} is not a safe asset name: {value!r}")
    return str(value)


def load_release(path: Path) -> dict:
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise VerifyError(f"release metadata not found: {path}")
    except (OSError, json.JSONDecodeError) as exc:
        raise VerifyError(f"cannot read release metadata {path}: {exc}")
    _req(isinstance(meta, dict) and meta.get("schema") == SCHEMA,
         f"release metadata must be an object with schema {SCHEMA!r}")
    _req(isinstance(meta.get("llama_cpp_commit"), str)
         and bool(COMMIT_RE.match(meta["llama_cpp_commit"])),
         "release metadata llama_cpp_commit must be a 40-hex commit")
    build = meta.get("llama_cpp_build")
    _req(isinstance(build, int) and not isinstance(build, bool) and build > 0,
         "release metadata llama_cpp_build must be a positive integer")
    _req(isinstance(meta.get("configurations"), dict),
         "release metadata configurations must be an object")
    return meta


def validate_config(meta: dict, configuration: str) -> dict:
    if configuration not in CONFIGS:
        raise VerifyError(f"unknown configuration: {configuration} (expected {' or '.join(CONFIGS)})")
    configs = meta["configurations"]
    _req(configuration in configs, f"no pinned release for configuration {configuration}")
    cfg = configs[configuration]
    _req(isinstance(cfg, dict), f"{configuration} must be an object")
    _req(isinstance(cfg.get("repository"), str) and bool(REPO_RE.match(cfg["repository"])),
         f"{configuration}: repository must be owner/repo")
    _req(isinstance(cfg.get("tag"), str) and bool(TOKEN_RE.match(cfg["tag"])),
         f"{configuration}: invalid pinned release tag")
    _req(cfg.get("license") == "MIT", f"{configuration}: pinned license must be MIT")
    _safe_asset(cfg.get("archive"), f"{configuration}: archive")
    _req(isinstance(cfg.get("archive_sha256"), str) and bool(SHA_RE.match(cfg["archive_sha256"])),
         f"{configuration}: archive_sha256 must be 64 lowercase hex")
    size = cfg.get("archive_bytes")
    _req(isinstance(size, int) and not isinstance(size, bool) and size > 0,
         f"{configuration}: archive_bytes must be a positive integer")
    _req(cfg.get("llama_cpp_commit") == meta["llama_cpp_commit"]
         and cfg.get("llama_cpp_build") == meta["llama_cpp_build"],
         f"{configuration}: llama.cpp pin does not match release metadata")
    fmt = cfg.get("format")
    _req(fmt in ("zip", "tar.gz"), f"{configuration}: format must be zip or tar.gz")
    strip = cfg.get("strip_components")
    _req(isinstance(strip, int) and not isinstance(strip, bool)
         and strip == (0 if fmt == "zip" else 1),
         f"{configuration}: invalid strip_components for {fmt}")
    if fmt == "tar.gz":
        _req(isinstance(cfg.get("topdir"), str) and bool(TOKEN_RE.match(cfg["topdir"])),
             f"{configuration}: tar.gz metadata must pin a safe topdir")
    if configuration == "rocm-gfx1151":
        _req(isinstance(cfg.get("rocm_version"), str) and bool(TOKEN_RE.match(cfg["rocm_version"])),
             f"{configuration}: rocm_version must be pinned")
        _req(isinstance(cfg.get("checksums"), dict) and isinstance(cfg.get("qualification"), dict),
             f"{configuration}: checksums and qualification metadata required")
    else:
        _req(cfg.get("rocm_version") is None, f"{configuration}: rocm_version must be null")
    for key in ("checksums", "qualification"):
        if key in cfg:
            item = cfg[key]
            _req(isinstance(item, dict), f"{configuration}: {key} must be an object")
            _safe_asset(item.get("asset"), f"{configuration}: {key}.asset")
            _req(isinstance(item.get("sha256"), str) and bool(SHA_RE.match(item["sha256"])),
                 f"{configuration}: {key}.sha256 must be 64 lowercase hex")
    required = cfg.get("required_files")
    _req(isinstance(required, list) and required and all(isinstance(x, str) and x for x in required)
         and len(set(required)) == len(required),
         f"{configuration}: required_files must be a non-empty unique path list")
    for name in required:
        _validate_member(name)
    executables = cfg.get("required_executables", [])
    _req(isinstance(executables, list) and all(isinstance(x, str) and x for x in executables)
         and set(executables).issubset(required),
         f"{configuration}: required_executables must be a subset of required_files")
    return cfg


def asset_url(cfg: dict, asset: str) -> str:
    name = _safe_asset(asset, "asset")
    return f"https://github.com/{cfg['repository']}/releases/download/{cfg['tag']}/{name}"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _download(url: str, dest: Path) -> None:
    cmd = [os.environ.get("CURL_BIN", "curl"), "--proto", "=https", "--proto-redir", "=https",
           "--fail", "--location", "--silent", "--show-error", "--retry", "3",
           "--retry-delay", "5", "--connect-timeout", "30", "--max-time", "1800",
           "--output", str(dest), url]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=1900, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise VerifyError(f"download failed for {url}: {exc}")
    if result.returncode != 0 or not dest.is_file():
        raise VerifyError(f"download failed for {url}: {result.stderr.strip() or 'curl exit ' + str(result.returncode)}")
    print(f"downloaded {dest.name} ({dest.stat().st_size} bytes)")


def _pinned_asset(cfg: dict, key: str, tmp: Path) -> Path | None:
    if key not in cfg:
        return None
    asset = cfg[key]["asset"]
    dest = tmp / asset
    _download(asset_url(cfg, asset), dest)
    actual = _sha256(dest)
    if actual != cfg[key]["sha256"]:
        raise VerifyError(f"{asset} SHA-256 mismatch: expected {cfg[key]['sha256']}, got {actual}")
    print(f"verified {asset} sha256={actual}")
    return dest


def _verify_checksums(cfg: dict, path: Path) -> None:
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise VerifyError(f"checksums.txt is not valid UTF-8: {exc}")
    matches = []
    for lineno, line in enumerate(text.splitlines(), 1):
        match = re.match(r"^([0-9a-f]{64})  (.+)$", line)
        if match is None:
            raise VerifyError(f"checksums.txt line {lineno} is malformed")
        if match.group(2) == cfg["archive"]:
            matches.append(match.group(1))
    _req(bool(matches), f"checksums.txt does not list {cfg['archive']}")
    _req(len(matches) == 1, f"checksums.txt lists {cfg['archive']} more than once")
    _req(matches[0] == cfg["archive_sha256"],
         f"checksums.txt digest mismatch for {cfg['archive']}: expected {cfg['archive_sha256']}, got {matches[0]}")
    print(f"checksums.txt confirms {cfg['archive']}")


def _verify_qualification(meta: dict, cfg: dict, path: Path) -> dict[str, int]:
    try:
        qual = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise VerifyError(f"qualification metadata is not valid JSON: {exc}")
    try:
        _req(isinstance(qual, dict), "root must be an object")
        _req(qual.get("overall") == "pass" and qual.get("qualified") is True
             and qual.get("published") is True and qual.get("blocked_by") == [],
             "qualification is not a clean published pass")
        build = qual.get("build") or {}
        _req(isinstance(build, dict) and build.get("artifact") == cfg["archive"]
             and build.get("release_tag") == cfg["tag"]
             and build.get("rocm_version") == cfg["rocm_version"]
             and build.get("upstream_sha") == meta["llama_cpp_commit"]
             and "gfx1151" in (build.get("gpu_targets") or [])
             and build.get("hardware_gfx_target") == "gfx1151"
             and build.get("hardware_validated") is True,
             "qualification build/provenance or gfx1151 hardware validation mismatch")
        gfx = qual.get("gfx") or {}
        _req(isinstance(gfx, dict) and gfx.get("missing_from_binary") == []
             and "gfx1151" in (gfx.get("hardware_validated") or []),
             "qualification gfx validation missing")
        versions = qual.get("versions") or {}
        _req(isinstance(versions, dict) and versions.get("rocm_nightly") == cfg["rocm_version"]
             and versions.get("llamacpp_commit") == meta["llama_cpp_commit"]
             and versions.get("binary_reports_commit") == meta["llama_cpp_commit"][:9]
             and versions.get("binary_reports_build") == meta["llama_cpp_build"],
             "qualification versions/binary provenance mismatch")
        tiers = qual.get("tiers") or {}
        _req(isinstance(tiers, dict) and all(
            isinstance(tiers.get(name), dict) and tiers[name].get("status") == "pass"
            for name in ("tier0", "tier1")), "qualification tiers not pass")
        tests = tiers["tier0"].get("tests") or []
        t010 = next((t for t in tests if isinstance(t, dict) and t.get("id") == "T0.10"), None)
        details = (t010 or {}).get("details") or {}
        _req(t010 is not None and t010.get("status") == "pass"
             and details.get("expected_sha256") == cfg["archive_sha256"]
             and details.get("sha256") == cfg["archive_sha256"]
             and details.get("expected_bytes") == cfg["archive_bytes"]
             and details.get("bytes") == cfg["archive_bytes"],
             "T0.10 archive integrity check SHA-256/size mismatch")
        bundle = qual.get("bundle") or {}
        _req(isinstance(bundle, dict) and isinstance(bundle.get("manifest"), list)
             and bundle["manifest"], "bundle manifest missing")
        manifest: dict[str, int] = {}
        for entry in bundle["manifest"]:
            _req(isinstance(entry, list) and len(entry) == 2 and isinstance(entry[0], str)
                 and isinstance(entry[1], int) and not isinstance(entry[1], bool) and entry[1] >= 0,
                 "bundle manifest entry malformed")
            _validate_member(entry[0])
            _req(entry[0] not in manifest, f"bundle manifest duplicate {entry[0]}")
            manifest[entry[0]] = entry[1]
        _req(bundle.get("files") == len(manifest), "bundle files count does not match manifest")
        for required in cfg["required_files"]:
            _req(required in manifest, f"qualification manifest missing required file {required}")
    except VerifyError as exc:
        raise VerifyError(f"qualification metadata invalid: {exc}")
    print(f"qualification confirms {cfg['archive']} (T0/T1 pass, gfx1151 hardware validated)")
    return manifest


def _validate_member(name: str) -> None:
    if not isinstance(name, str) or not name or name.startswith("/") or "\\" in name or "\x00" in name:
        raise VerifyError(f"unsafe archive member: {name!r}")
    if any(part in ("", ".", "..") for part in name.rstrip("/").split("/")):
        raise VerifyError(f"unsafe archive member: {name!r}")


def _zip_mode(info: zipfile.ZipInfo) -> int:
    return (info.external_attr >> 16) & 0xFFFF


def _extract_zip(cfg: dict, archive: Path, out: Path, manifest: dict[str, int] | None) -> int:
    with zipfile.ZipFile(archive) as zf:
        files: dict[str, zipfile.ZipInfo] = {}
        dirs: set[str] = set()
        for info in zf.infolist():
            raw = info.filename
            _validate_member(raw.rstrip("/") if info.is_dir() else raw)
            name = raw.rstrip("/")
            mode = _zip_mode(info)
            if stat.S_ISLNK(mode):
                raise VerifyError(f"unsafe archive member (symlink): {name!r}")
            if info.is_dir() or stat.S_ISDIR(mode):
                dirs.add(name)
                continue
            if stat.S_IFMT(mode) not in (0, stat.S_IFREG):
                raise VerifyError(f"unsafe archive member (special file): {name!r}")
            _req(name not in files and name not in dirs, f"duplicate archive member: {name!r}")
            files[name] = info
        actual = {name: info.file_size for name, info in files.items()}
        if manifest is not None and actual != manifest:
            missing = sorted(set(manifest) - set(actual))
            extra = sorted(set(actual) - set(manifest))
            raise VerifyError("archive files do not match qualification bundle manifest "
                              f"(missing={missing[:5]}, extra={extra[:5]})")
        for required in cfg["required_files"]:
            _req(required in files, f"missing required file in archive: {required}")
        for binary in cfg.get("required_executables", []):
            _req(bool(_zip_mode(files[binary]) & 0o111),
                 f"required file is not executable in archive: {binary}")
        out.mkdir(parents=True, exist_ok=True)
        for dirname in sorted(dirs):
            (out / dirname).mkdir(parents=True, exist_ok=True)
        for name in sorted(files):
            info = files[name]
            dest = out / PurePosixPath(name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, dest.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            os.chmod(dest, (_zip_mode(info) & 0o777) or 0o644)
        return len(files)


def _validate_link(name: str, linkname: str) -> None:
    if not linkname or linkname.startswith("/") or "\\" in linkname:
        raise VerifyError(f"unsafe archive symlink {name!r} -> {linkname!r}")
    target = os.path.normpath(str(PurePosixPath(name).parent / linkname))
    if target.startswith("../") or target in ("..", "."):
        raise VerifyError(f"unsafe archive symlink {name!r} -> {linkname!r}")


def _extract_tar(cfg: dict, archive: Path, out: Path) -> int:
    strip, topdir = cfg["strip_components"], cfg.get("topdir")
    with tarfile.open(archive, mode="r:gz") as tf:
        files: dict[str, tarfile.TarInfo] = {}
        dirs: set[str] = set()
        links: dict[str, tarfile.TarInfo] = {}
        for member in tf.getmembers():
            raw = member.name
            _validate_member(raw.rstrip("/") if member.isdir() else raw)
            parts = raw.rstrip("/").split("/")
            if strip:
                _req(len(parts) >= strip and parts[0] == topdir,
                     f"unexpected archive layout: {raw!r} is outside topdir {topdir!r}")
                parts = parts[strip:]
                if not parts:
                    continue
            name = "/".join(parts)
            _validate_member(name)
            _req(name not in files and name not in dirs and name not in links,
                 f"duplicate archive member: {name!r}")
            if member.isdir():
                dirs.add(name)
            elif member.issym():
                _validate_link(name, member.linkname)
                links[name] = member
            elif member.isfile():
                files[name] = member
            else:
                raise VerifyError(f"unsafe archive member (special file): {name!r}")
        for required in cfg["required_files"]:
            _req(required in files or required in links or required in dirs,
                 f"missing required file in archive: {required}")
        for binary in cfg.get("required_executables", []):
            info = files.get(binary)
            _req(info is not None and bool(info.mode & 0o111),
                 f"required file is not executable in archive: {binary}")
        out.mkdir(parents=True, exist_ok=True)
        for dirname in sorted(dirs):
            (out / dirname).mkdir(parents=True, exist_ok=True)
        for name in sorted(files):
            member = files[name]
            dest = out / PurePosixPath(name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            source = tf.extractfile(member)
            _req(source is not None, f"cannot read archive member: {name}")
            with source, dest.open("wb") as dst:
                shutil.copyfileobj(source, dst)
            os.chmod(dest, (member.mode & 0o777) or 0o644)
        for name in sorted(links):
            dest = out / PurePosixPath(name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(links[name].linkname, dest)
        root = out.resolve()
        for name in sorted(links):
            resolved = (out / PurePosixPath(name)).resolve()
            _req(resolved.is_relative_to(root) and resolved.exists(),
                 f"unsafe or broken archive symlink: {name!r} -> {links[name].linkname!r}")
        return len(files) + len(links)


def check_tree(cfg: dict, root: Path) -> None:
    root = root.resolve()
    for name in cfg["required_files"]:
        _validate_member(name)
        path = root / PurePosixPath(name)
        try:
            resolved = path.resolve(strict=True)
        except (OSError, RuntimeError):
            raise VerifyError(f"missing required file in tree: {name}")
        _req(resolved.is_relative_to(root) and path.exists(), f"missing required file in tree: {name}")
    for name in cfg.get("required_executables", []):
        path = root / PurePosixPath(name)
        _req(path.is_file() and os.access(path, os.X_OK), f"required file is not executable: {name}")


def fetch(configuration: str, release_path: Path, out: Path) -> None:
    meta = load_release(release_path)
    cfg = validate_config(meta, configuration)
    manifest: dict[str, int] | None = None
    with tempfile.TemporaryDirectory(prefix="llama-cpp-fetch-") as raw_tmp:
        tmp = Path(raw_tmp)
        checksums = _pinned_asset(cfg, "checksums", tmp)
        if checksums is not None:
            _verify_checksums(cfg, checksums)
        qualification = _pinned_asset(cfg, "qualification", tmp)
        if qualification is not None:
            manifest = _verify_qualification(meta, cfg, qualification)
        asset = cfg["archive"]
        archive = tmp / asset
        _download(asset_url(cfg, asset), archive)
        actual = _sha256(archive)
        if actual != cfg["archive_sha256"]:
            raise VerifyError(f"{asset} SHA-256 mismatch: expected {cfg['archive_sha256']}, got {actual}")
        actual_bytes = archive.stat().st_size
        if actual_bytes != cfg["archive_bytes"]:
            raise VerifyError(f"{asset} size mismatch: expected {cfg['archive_bytes']}, got {actual_bytes}")
        print(f"verified {asset} sha256={actual} bytes={actual_bytes}")
        out = Path(out)
        if out.exists():
            _req(out.is_dir() and not any(out.iterdir()), f"output directory is not empty: {out}")
        out.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=f".{out.name}.tmp-", dir=str(out.parent)))
        try:
            os.chmod(staging, 0o755)
            count = (_extract_zip(cfg, archive, staging, manifest) if cfg["format"] == "zip"
                     else _extract_tar(cfg, archive, staging))
            check_tree(cfg, staging)
            if out.exists():
                out.rmdir()
            os.replace(staging, out)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        print(f"extracted {count} files into {out}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configuration", required=True, help="rocm-gfx1151 or vulkan")
    parser.add_argument("--release", default=str(Path(__file__).with_name("release.json")),
                        help="pinned release metadata JSON (default: beside this script)")
    parser.add_argument("--out", help="output directory for the unpacked flat tree")
    parser.add_argument("--check-tree", metavar="DIR",
                        help="validate a supplied flat tree instead of downloading")
    args = parser.parse_args(argv)
    try:
        meta = load_release(Path(args.release))
        cfg = validate_config(meta, args.configuration)
        if args.check_tree:
            check_tree(cfg, Path(args.check_tree))
            print(f"tree check OK: {args.configuration} ({len(cfg['required_files'])} required files)")
            return 0
        if not args.out:
            raise VerifyError("--out is required unless --check-tree is given")
        fetch(args.configuration, Path(args.release), Path(args.out))
    except VerifyError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
