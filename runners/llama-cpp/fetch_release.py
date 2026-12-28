#!/usr/bin/env python3
"""Fetch, verify and unpack the pinned llama.cpp Runner archives (#245).

rocm-gfx1151 uses lemonade-sdk/llamacpp-rocm b1420 (flat zip with bundled
ROCm runtime, pinned checksums.txt + qualification JSON); vulkan uses
ggml-org/llama.cpp b13731 (tar.gz with one top-level directory, same
llama.cpp build 13731). Downloads are HTTPS-only, the archive SHA-256 is
pinned in release.json and cross-checked against pinned upstream metadata,
and extraction fails closed on unsafe members, special files, unsafe
permissions, missing paths or non-executable binaries. Stdlib only; curl
does downloads.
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
RELEASE_JSON_NAME = "release.json"
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
URL_RE = re.compile(
    r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/"
    r"releases/download/[A-Za-z0-9._+-]+/[A-Za-z0-9._+-]+$"
)
CONFIGS = ("rocm-gfx1151", "vulkan")
SCRIPT_PATH = Path(__file__).resolve()
SCRIPT_DIR = SCRIPT_PATH.parent
_FORBIDDEN_MODE = (
    stat.S_ISUID | stat.S_ISGID | stat.S_ISVTX | stat.S_IWGRP | stat.S_IWOTH
)
_ALLOWED_MODE = (
    stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH
)
_READ_BITS = stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH
_EXEC_BITS = stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH


class VerifyError(RuntimeError):
    pass


def _req(cond: bool, msg: str) -> None:
    if not cond:
        raise VerifyError(msg)


def _is_sha(value: object) -> bool:
    return isinstance(value, str) and bool(SHA_RE.match(value))


def _safe_asset(value: object, label: str) -> str:
    _req(
        isinstance(value, str) and bool(TOKEN_RE.match(value)) and ".." not in value,
        f"{label} is not a safe asset name: {value!r}",
    )
    return str(value)


def _clean_absolute(raw: str | Path, label: str) -> Path:
    text = os.fspath(raw) if isinstance(raw, (str, Path)) else ""
    _req(isinstance(text, str) and bool(text) and "\x00" not in text, f"{label} is invalid")
    path = Path(text)
    _req(path.is_absolute(), f"{label} must be an absolute path")
    _req(
        all(part not in ("", ".", "..") for part in path.parts[1:]),
        f"{label} contains unsafe path components",
    )
    cur = Path(path.anchor)
    for part in path.parts[1:]:
        cur = cur / part
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            break
        except OSError as exc:
            raise VerifyError(f"{label} cannot be inspected: {exc}")
        _req(not stat.S_ISLNK(st.st_mode), f"{label} must not traverse symlinks")
    return path


def _safe_component(name: str, label: str) -> str:
    _req(
        isinstance(name, str)
        and bool(name)
        and name not in (".", "..")
        and "/" not in name
        and "\\" not in name
        and "\x00" not in name,
        f"{label} is not a safe name: {name!r}",
    )
    return name


def _assert_contained(root: Path, path: Path, label: str) -> Path:
    root_r = root.resolve(strict=True)
    try:
        resolved = path.resolve(strict=False)
    except OSError as exc:
        raise VerifyError(f"cannot resolve {label}: {exc}")
    if not resolved.is_relative_to(root_r):
        raise VerifyError(f"{label} escapes trusted root: {path.name}")
    return resolved


def _safe_child(base: Path, name: str, label: str) -> Path:
    base_r = base.resolve(strict=True)
    _req(base_r.is_dir(), f"{label} root is not a directory")
    child = base_r / _safe_component(name, label)
    _req(
        child.resolve(strict=False).parent == base_r,
        f"{label} escapes trusted root: {name!r}",
    )
    return child


def _open_regular_fd(path: Path, root: Path, label: str) -> int:
    _assert_contained(root, path, label)
    try:
        st = os.lstat(path)
    except OSError:
        raise VerifyError(f"{label} not found: {path.name}")
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise VerifyError(f"{label} must be a regular file: {path.name}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        raise VerifyError(f"cannot open {label}: {path.name}")
    try:
        fst = os.fstat(fd)
    except OSError:
        os.close(fd)
        raise VerifyError(f"cannot inspect {label}: {path.name}")
    if not stat.S_ISREG(fst.st_mode):
        os.close(fd)
        raise VerifyError(f"{label} must be a regular file: {path.name}")
    return fd


def _read_regular_text(path: Path, root: Path, label: str) -> str:
    fd = _open_regular_fd(path, root, label)
    try:
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            fd = -1
            return handle.read()
    except (OSError, ValueError) as exc:
        raise VerifyError(f"{label} is not readable UTF-8 text: {exc}")
    finally:
        if fd >= 0:
            os.close(fd)


def _sha256_detail(path: Path, root: Path) -> tuple[str, int]:
    fd = _open_regular_fd(path, root, "archive")
    try:
        size = os.fstat(fd).st_size
        digest = hashlib.sha256()
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        return digest.hexdigest(), size
    finally:
        if fd >= 0:
            os.close(fd)


def load_release(path: Path, root: Path) -> dict:
    _req(
        path.name == RELEASE_JSON_NAME,
        f"release metadata must be named {RELEASE_JSON_NAME}",
    )
    text = _read_regular_text(path, root, "release metadata")
    try:
        meta = json.loads(text)
    except ValueError as exc:
        raise VerifyError(f"release metadata is not valid JSON: {exc}")
    _req(
        isinstance(meta, dict) and meta.get("schema") == SCHEMA,
        f"release metadata must be an object with schema {SCHEMA!r}",
    )
    commit = meta.get("llama_cpp_commit")
    _req(
        isinstance(commit, str) and bool(COMMIT_RE.match(commit)),
        "release metadata llama_cpp_commit must be a 40-hex commit",
    )
    build = meta.get("llama_cpp_build")
    _req(
        isinstance(build, int) and not isinstance(build, bool) and build > 0,
        "release metadata llama_cpp_build must be a positive integer",
    )
    _req(isinstance(meta.get("configurations"), dict),
         "release metadata configurations must be an object")
    return meta


def _validate_repo_tag(cfg: dict, name: str) -> None:
    repo = cfg.get("repository")
    _req(isinstance(repo, str) and bool(REPO_RE.match(repo)), f"{name}: repository must be owner/repo")
    tag = cfg.get("tag")
    _req(isinstance(tag, str) and bool(TOKEN_RE.match(tag)), f"{name}: invalid pinned release tag")
    _req(cfg.get("license") == "MIT", f"{name}: pinned license must be MIT")


def _validate_archive_meta(meta: dict, cfg: dict, name: str) -> None:
    _safe_asset(cfg.get("archive"), f"{name}: archive")
    _req(_is_sha(cfg.get("archive_sha256")), f"{name}: archive_sha256 must be 64 lowercase hex")
    size = cfg.get("archive_bytes")
    _req(
        isinstance(size, int) and not isinstance(size, bool) and size > 0,
        f"{name}: archive_bytes must be a positive integer",
    )
    _req(
        cfg.get("llama_cpp_commit") == meta["llama_cpp_commit"]
        and cfg.get("llama_cpp_build") == meta["llama_cpp_build"],
        f"{name}: llama.cpp pin does not match release metadata",
    )


def _validate_format(cfg: dict, name: str) -> None:
    fmt = cfg.get("format")
    _req(fmt in ("zip", "tar.gz"), f"{name}: format must be zip or tar.gz")
    strip = cfg.get("strip_components")
    expected = 0 if fmt == "zip" else 1
    _req(
        isinstance(strip, int) and not isinstance(strip, bool) and strip == expected,
        f"{name}: invalid strip_components for {fmt}",
    )
    if fmt == "tar.gz":
        top = cfg.get("topdir")
        _req(isinstance(top, str) and bool(TOKEN_RE.match(top)),
             f"{name}: tar.gz metadata must pin a safe topdir")


def _validate_asset_sources(cfg: dict, configuration: str, name: str) -> None:
    rocm = cfg.get("rocm_version")
    if configuration == "rocm-gfx1151":
        _req(isinstance(rocm, str) and bool(TOKEN_RE.match(rocm)),
             f"{name}: rocm_version must be pinned")
        _req(isinstance(cfg.get("checksums"), dict) and isinstance(cfg.get("qualification"), dict),
             f"{name}: checksums and qualification metadata required")
    else:
        _req(rocm is None, f"{name}: rocm_version must be null")
    for key in ("checksums", "qualification"):
        if key not in cfg:
            continue
        item = cfg[key]
        _req(isinstance(item, dict), f"{name}: {key} must be an object")
        _safe_asset(item.get("asset"), f"{name}: {key}.asset")
        _req(_is_sha(item.get("sha256")), f"{name}: {key}.sha256 must be 64 lowercase hex")


def _validate_required_meta(cfg: dict, name: str) -> None:
    required = cfg.get("required_files")
    _req(isinstance(required, list) and bool(required), f"{name}: required_files must be a list")
    for entry in required:
        _req(isinstance(entry, str) and bool(entry), f"{name}: invalid required_files entry")
        _validate_member(entry)
    _req(len(set(required)) == len(required), f"{name}: required_files has duplicates")
    executables = cfg.get("required_executables", [])
    _req(isinstance(executables, list), f"{name}: required_executables must be a list")
    for binary in executables:
        _req(
            isinstance(binary, str) and binary in required,
            f"{name}: required_executables must be a subset of required_files",
        )


def validate_config(meta: dict, configuration: str) -> dict:
    if configuration not in CONFIGS:
        raise VerifyError(f"unknown configuration: {configuration} (expected {' or '.join(CONFIGS)})")
    configs = meta["configurations"]
    _req(configuration in configs, f"no pinned release for configuration {configuration}")
    cfg = configs[configuration]
    _req(isinstance(cfg, dict), f"{configuration} must be an object")
    _validate_repo_tag(cfg, configuration)
    _validate_archive_meta(meta, cfg, configuration)
    _validate_format(cfg, configuration)
    _validate_asset_sources(cfg, configuration, configuration)
    _validate_required_meta(cfg, configuration)
    return cfg


def asset_url(cfg: dict, asset: str) -> str:
    name = _safe_asset(asset, "asset")
    url = f"https://github.com/{cfg['repository']}/releases/download/{cfg['tag']}/{name}"
    _req(bool(URL_RE.match(url)), "unsafe download URL")
    return url


def _download(url: str, dest: Path, root: Path) -> None:
    _req(bool(URL_RE.match(url)), "unsafe download URL")
    _assert_contained(root, dest, "download destination")
    cmd = [
        "curl", "--proto", "=https", "--proto-redir", "=https", "--fail",
        "--location", "--silent", "--show-error", "--retry", "3",
        "--retry-delay", "5", "--connect-timeout", "30", "--max-time", "1800",
        "--output", str(dest), url,
    ]
    try:
        subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=1900,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        raise VerifyError(f"download failed for {dest.name}")
    print(f"downloaded {dest.name}")


def _pinned_asset(cfg: dict, key: str, tmp: Path) -> Path | None:
    if key not in cfg:
        return None
    asset = _safe_asset(cfg[key]["asset"], key)
    dest = _safe_child(tmp, asset, f"{key} download")
    _download(asset_url(cfg, asset), dest, tmp)
    digest, _size = _sha256_detail(dest, tmp)
    if digest != cfg[key]["sha256"]:
        raise VerifyError(f"{asset} SHA-256 mismatch: expected {cfg[key]['sha256']}, got {digest}")
    print(f"verified {asset} sha256={digest}")
    return dest


def _checksum_line(line: str, lineno: int) -> tuple[str, str]:
    match = re.match(r"^([0-9a-f]{64}) {2}(.+)$", line)
    if match is None:
        raise VerifyError(f"checksums.txt line {lineno} is malformed")
    return match.group(1), match.group(2)


def _verify_checksums(cfg: dict, path: Path, root: Path) -> None:
    text = _read_regular_text(path, root, "checksums.txt")
    matches = []
    for lineno, line in enumerate(text.splitlines(), 1):
        digest, filename = _checksum_line(line, lineno)
        if filename == cfg["archive"]:
            matches.append(digest)
    _req(bool(matches), f"checksums.txt does not list {cfg['archive']}")
    _req(len(matches) == 1, f"checksums.txt lists {cfg['archive']} more than once")
    _req(
        matches[0] == cfg["archive_sha256"],
        f"checksums.txt digest mismatch for {cfg['archive']}: "
        f"expected {cfg['archive_sha256']}, got {matches[0]}",
    )
    print(f"checksums.txt confirms {cfg['archive']}")


def _require_dict(qual: dict, key: str) -> dict:
    value = qual.get(key)
    _req(isinstance(value, dict), f"{key} block missing")
    return value


def _check_qual_summary(qual: dict) -> None:
    _req(qual.get("overall") == "pass", "overall is not pass")
    _req(qual.get("qualified") is True, "qualified is not true")
    _req(qual.get("published") is True, "published is not true")
    _req(qual.get("blocked_by") == [], "blocked_by is not empty")


def _check_qual_build(qual: dict, meta: dict, cfg: dict) -> None:
    build = _require_dict(qual, "build")
    _req(build.get("artifact") == cfg["archive"], "artifact mismatch")
    _req(build.get("release_tag") == cfg["tag"], "release tag mismatch")
    _req(build.get("rocm_version") == cfg["rocm_version"], "ROCm version mismatch")
    _req(build.get("upstream_sha") == meta["llama_cpp_commit"], "llama.cpp commit mismatch")
    _req("gfx1151" in (build.get("gpu_targets") or []), "gpu_targets lacks gfx1151")
    _req(build.get("hardware_gfx_target") == "gfx1151", "hardware target mismatch")
    _req(build.get("hardware_validated") is True, "hardware validation missing")


def _check_qual_gfx(qual: dict) -> None:
    gfx = _require_dict(qual, "gfx")
    _req(gfx.get("missing_from_binary") == [], "gfx targets missing from binary")
    _req("gfx1151" in (gfx.get("hardware_validated") or []), "gfx1151 not hardware validated")


def _check_qual_versions(qual: dict, meta: dict, cfg: dict) -> None:
    versions = _require_dict(qual, "versions")
    _req(versions.get("rocm_nightly") == cfg["rocm_version"], "versions.rocm_nightly mismatch")
    _req(versions.get("llamacpp_commit") == meta["llama_cpp_commit"], "versions.llamacpp_commit mismatch")
    _req(
        versions.get("binary_reports_commit") == meta["llama_cpp_commit"][:9],
        "binary commit mismatch",
    )
    _req(versions.get("binary_reports_build") == meta["llama_cpp_build"], "binary build mismatch")


def _check_qual_tiers(qual: dict, cfg: dict) -> None:
    tiers = _require_dict(qual, "tiers")
    for tier_name in ("tier0", "tier1"):
        tier = tiers.get(tier_name)
        _req(isinstance(tier, dict), f"{tier_name} block missing")
        _req(tier.get("status") == "pass", f"{tier_name} is not pass")
    tests = tiers["tier0"].get("tests")
    _req(isinstance(tests, list), "tier0 tests missing")
    t010 = next((t for t in tests if isinstance(t, dict) and t.get("id") == "T0.10"), None)
    _req(t010 is not None and t010.get("status") == "pass", "T0.10 did not pass")
    details = (t010 or {}).get("details") or {}
    _req(isinstance(details, dict), "T0.10 details missing")
    _req(details.get("expected_sha256") == cfg["archive_sha256"], "T0.10 expected sha mismatch")
    _req(details.get("sha256") == cfg["archive_sha256"], "T0.10 sha mismatch")
    _req(details.get("expected_bytes") == cfg["archive_bytes"], "T0.10 expected bytes mismatch")
    _req(details.get("bytes") == cfg["archive_bytes"], "T0.10 bytes mismatch")


def _parse_qual_manifest(qual: dict, cfg: dict) -> dict[str, int]:
    bundle = _require_dict(qual, "bundle")
    raw = bundle.get("manifest")
    _req(isinstance(raw, list) and bool(raw), "bundle manifest missing")
    manifest: dict[str, int] = {}
    for entry in raw:
        _req(isinstance(entry, list) and len(entry) == 2, "bundle manifest entry malformed")
        name, size = entry
        _req(
            isinstance(name, str)
            and isinstance(size, int)
            and not isinstance(size, bool)
            and size >= 0,
            "bundle manifest entry malformed",
        )
        _validate_member(name)
        _req(name not in manifest, f"bundle manifest duplicate {name}")
        manifest[name] = size
    _req(bundle.get("files") == len(manifest), "bundle files count does not match manifest")
    for required in cfg["required_files"]:
        _req(required in manifest, f"qualification manifest missing required file {required}")
    return manifest


def _verify_qualification(meta: dict, cfg: dict, path: Path, root: Path) -> dict[str, int]:
    text = _read_regular_text(path, root, "qualification metadata")
    try:
        qual = json.loads(text)
    except ValueError as exc:
        raise VerifyError(f"qualification metadata is not valid JSON: {exc}")
    try:
        _req(isinstance(qual, dict), "root must be an object")
        _check_qual_summary(qual)
        _check_qual_build(qual, meta, cfg)
        _check_qual_gfx(qual)
        _check_qual_versions(qual, meta, cfg)
        _check_qual_tiers(qual, cfg)
        manifest = _parse_qual_manifest(qual, cfg)
    except VerifyError as exc:
        raise VerifyError(f"qualification metadata invalid: {exc}")
    print(f"qualification confirms {cfg['archive']} (T0/T1 pass, gfx1151 hardware validated)")
    return manifest


def _validate_member(name: str) -> None:
    if not isinstance(name, str) or not name or name.startswith("/") or "\\" in name or "\x00" in name:
        raise VerifyError(f"unsafe archive member: {name!r}")
    if any(part in ("", ".", "..") for part in name.rstrip("/").split("/")):
        raise VerifyError(f"unsafe archive member: {name!r}")


def _contained_target(base: Path, name: str) -> Path:
    _validate_member(name)
    base_r = base.resolve(strict=True)
    target = base_r.joinpath(*name.rstrip("/").split("/"))
    if not target.resolve().is_relative_to(base_r):
        raise VerifyError(f"archive member escapes destination: {name!r}")
    return target


def _validated_file_mode(raw_mode: int, name: str) -> int:
    perm = stat.S_IMODE(raw_mode)
    if perm & _FORBIDDEN_MODE or perm & ~_ALLOWED_MODE:
        raise VerifyError(f"unsafe permissions in archive: {name}")
    if perm & _READ_BITS != _READ_BITS:
        raise VerifyError(f"archive file is not readable by the runner user: {name}")
    exec_bits = perm & _EXEC_BITS
    if exec_bits not in (0, _EXEC_BITS):
        raise VerifyError(f"unsafe executable bits in archive: {name}")
    return perm


def _ensure_unique(name: str, seen: set[str]) -> None:
    if name in seen:
        raise VerifyError(f"duplicate archive member: {name!r}")
    seen.add(name)


def _check_manifest_files(actual: dict[str, int], manifest: dict[str, int] | None) -> None:
    if manifest is None or actual == manifest:
        return
    missing = sorted(set(manifest) - set(actual))
    extra = sorted(set(actual) - set(manifest))
    raise VerifyError(
        "archive files do not match qualification bundle manifest "
        f"(missing={missing[:5]}, extra={extra[:5]})"
    )


def _check_required_present(cfg: dict, present: set[str]) -> None:
    for required in cfg["required_files"]:
        if required not in present:
            raise VerifyError(f"missing required file in archive: {required}")


def _check_required_executables(cfg: dict, modes: dict[str, int]) -> None:
    for binary in cfg.get("required_executables", []):
        mode = modes.get(binary)
        if mode is None or not mode & stat.S_IXUSR:
            raise VerifyError(f"required file is not executable in archive: {binary}")


def _zip_mode(info: zipfile.ZipInfo) -> int:
    return (info.external_attr >> 16) & 0xFFFF


def _zip_entry(info: zipfile.ZipInfo) -> tuple[str, bool, int]:
    mode = _zip_mode(info)
    if stat.S_ISLNK(mode):
        raise VerifyError(f"unsafe archive member (symlink): {info.filename!r}")
    is_dir = info.is_dir() or stat.S_ISDIR(mode)
    name = info.filename.rstrip("/") if is_dir else info.filename
    _validate_member(name)
    if is_dir:
        return name, True, 0
    if stat.S_IFMT(mode) not in (0, stat.S_IFREG):
        raise VerifyError(f"unsafe archive member (special file): {name!r}")
    return name, False, _validated_file_mode(mode, name)


def _scan_zip(
    zf: zipfile.ZipFile, cfg: dict, manifest: dict[str, int] | None
) -> tuple[dict[str, zipfile.ZipInfo], set[str], dict[str, int]]:
    files: dict[str, zipfile.ZipInfo] = {}
    dirs: set[str] = set()
    modes: dict[str, int] = {}
    seen: set[str] = set()
    for info in zf.infolist():
        name, is_dir, mode = _zip_entry(info)
        _ensure_unique(name, seen)
        if is_dir:
            dirs.add(name)
            continue
        files[name] = info
        modes[name] = mode
    _check_manifest_files({n: info.file_size for n, info in files.items()}, manifest)
    _check_required_present(cfg, set(files))
    _check_required_executables(cfg, modes)
    return files, dirs, modes


def _write_zip_files(
    zf: zipfile.ZipFile,
    files: dict[str, zipfile.ZipInfo],
    dirs: set[str],
    modes: dict[str, int],
    out: Path,
) -> None:
    root = out.resolve(strict=True)
    for dirname in sorted(dirs):
        _contained_target(root, dirname).mkdir(parents=True, exist_ok=True)
    for name in sorted(files):
        dest = _contained_target(root, name)
        if not dest.resolve().is_relative_to(root):
            raise VerifyError(f"archive member escapes destination: {name!r}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(files[name]) as source, dest.open("xb") as target:
            shutil.copyfileobj(source, target)
        os.chmod(dest, modes[name])


def _extract_zip(
    cfg: dict, archive: Path, out: Path, manifest: dict[str, int] | None
) -> int:
    with zipfile.ZipFile(archive) as zf:
        files, dirs, modes = _scan_zip(zf, cfg, manifest)
        _write_zip_files(zf, files, dirs, modes, out)
        return len(files)


def _validate_link(name: str, linkname: str) -> None:
    if not linkname or linkname.startswith("/") or "\\" in linkname:
        raise VerifyError(f"unsafe archive symlink {name!r} -> {linkname!r}")
    target = os.path.normpath(str(PurePosixPath(name).parent / linkname))
    if target.startswith("../") or target in ("..", "."):
        raise VerifyError(f"unsafe archive symlink {name!r} -> {linkname!r}")


def _tar_member_name(member: tarfile.TarInfo, strip: int, topdir: str | None) -> str | None:
    raw = member.name
    _validate_member(raw.rstrip("/") if member.isdir() else raw)
    parts = raw.rstrip("/").split("/")
    if strip:
        if len(parts) < strip or parts[0] != topdir:
            raise VerifyError(f"unexpected archive layout: {raw!r} is outside topdir {topdir!r}")
        parts = parts[strip:]
        if not parts:
            return None
    name = "/".join(parts)
    _validate_member(name)
    return name


def _scan_tar(
    tf: tarfile.TarFile, cfg: dict
) -> tuple[dict[str, tarfile.TarInfo], set[str], dict[str, tarfile.TarInfo], dict[str, int]]:
    strip, topdir = cfg["strip_components"], cfg.get("topdir")
    files: dict[str, tarfile.TarInfo] = {}
    dirs: set[str] = set()
    links: dict[str, tarfile.TarInfo] = {}
    modes: dict[str, int] = {}
    seen: set[str] = set()
    for member in tf.getmembers():
        name = _tar_member_name(member, strip, topdir)
        if name is None:
            continue
        _ensure_unique(name, seen)
        if member.isdir():
            dirs.add(name)
        elif member.issym():
            _validate_link(name, member.linkname)
            links[name] = member
        elif member.isfile():
            files[name] = member
            modes[name] = _validated_file_mode(member.mode, name)
        else:
            raise VerifyError(f"unsafe archive member (special file): {name!r}")
    present = set(files) | set(links) | set(dirs)
    _check_required_present(cfg, present)
    _check_required_executables(cfg, modes)
    return files, dirs, links, modes


def _write_tar_files(
    tf: tarfile.TarFile,
    files: dict[str, tarfile.TarInfo],
    dirs: set[str],
    modes: dict[str, int],
    out: Path,
) -> None:
    root = out.resolve(strict=True)
    for dirname in sorted(dirs):
        _contained_target(root, dirname).mkdir(parents=True, exist_ok=True)
    for name in sorted(files):
        dest = _contained_target(root, name)
        if not dest.resolve().is_relative_to(root):
            raise VerifyError(f"archive member escapes destination: {name!r}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        source = tf.extractfile(files[name])
        if source is None:
            raise VerifyError(f"cannot read archive member: {name}")
        with source, dest.open("xb") as target:
            shutil.copyfileobj(source, target)
        os.chmod(dest, modes[name])


def _validate_archive_linkname(name: str, linkname: str) -> None:
    if not linkname or linkname.startswith("/") or "\\" in linkname or "\x00" in linkname:
        raise VerifyError(f"unsafe archive symlink: {name!r} -> {linkname!r}")
    if any(part in ("", ".", "..") for part in linkname.split("/")):
        raise VerifyError(f"unsafe archive symlink: {name!r} -> {linkname!r}")


def _ensure_new_link_dest(dest: Path, name: str) -> None:
    if dest.exists() or dest.is_symlink():
        raise VerifyError(f"archive symlink already exists: {name!r}")


def _verify_archive_link(root: Path, name: str) -> None:
    _validate_member(name)
    dest = root.joinpath(*name.rstrip("/").split("/"))
    try:
        resolved = dest.resolve(strict=True)
    except OSError as exc:
        raise VerifyError(f"broken archive symlink: {name!r}: {exc}")
    if not resolved.is_relative_to(root) or not dest.resolve().is_relative_to(root):
        raise VerifyError(f"unsafe archive symlink: {name!r}")


def _write_tar_links(out: Path, links: dict[str, tarfile.TarInfo]) -> int:
    root = out.resolve(strict=True)
    for name in sorted(links):
        linkname = links[name].linkname
        _validate_archive_linkname(name, linkname)
        _validate_member(name)
        name_parts = name.rstrip("/").split("/")
        current = root
        for part in name_parts:
            current = current / part
            if current.is_symlink() or not current.resolve(strict=False).is_relative_to(root):
                raise VerifyError(f"unsafe archive symlink path: {name!r}")
        dest = root.joinpath(*name_parts)
        resolved_dest = dest.resolve(strict=False)
        if not resolved_dest.is_relative_to(root):
            raise VerifyError(f"archive symlink escapes destination: {name!r}")
        target = (dest.parent / linkname).resolve(strict=False)
        if not target.is_relative_to(root):
            raise VerifyError(f"archive symlink target escapes destination: {name!r}")
        _ensure_new_link_dest(dest, name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Re-check both operands at the write sink with abspath/commonpath
        # containment so archive entry names can never escape `out`.
        root_abs = os.path.abspath(str(root))
        dest_abs = os.path.abspath(str(resolved_dest))
        if os.path.commonpath((root_abs, dest_abs)) != root_abs or dest_abs == root_abs:
            raise VerifyError(f"archive symlink destination escapes root: {name!r}")
        link_parts = linkname.split("/")
        if (
            linkname.startswith("/")
            or "\\" in linkname
            or "\x00" in linkname
            or any(part in ("", ".", "..") for part in link_parts)
        ):
            raise VerifyError(f"unsafe archive symlink target: {name!r}")
        target_abs = os.path.abspath(str(dest.parent / linkname))
        if os.path.commonpath((root_abs, target_abs)) != root_abs:
            raise VerifyError(f"archive symlink target escapes root: {name!r}")
        os.symlink(linkname, dest_abs)
    for name in sorted(links):
        _verify_archive_link(root, name)
    return len(links)


def _extract_tar(cfg: dict, archive: Path, out: Path) -> int:
    with tarfile.open(archive, mode="r:gz") as tf:
        files, dirs, links, modes = _scan_tar(tf, cfg)
        _write_tar_files(tf, files, dirs, modes, out)
        return len(files) + _write_tar_links(out, links)


def _check_tree_file(root: Path, name: str) -> Path:
    target = _contained_target(root, name)
    try:
        resolved = target.resolve(strict=True)
    except (OSError, RuntimeError):
        raise VerifyError(f"missing required file in tree: {name}")
    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise VerifyError(f"missing required file in tree: {name}")
    return resolved


def _check_tree_executable(root: Path, name: str) -> None:
    resolved = _check_tree_file(root, name)
    if not os.access(resolved, os.X_OK):
        raise VerifyError(f"required file is not executable: {name}")


def check_tree(cfg: dict, root: Path) -> None:
    root_r = root.resolve(strict=True)
    _req(root_r.is_dir(), f"check-tree root is not a directory: {root.name}")
    for name in cfg["required_files"]:
        _check_tree_file(root_r, name)
    for name in cfg.get("required_executables", []):
        _check_tree_executable(root_r, name)


def _validated_output_path(raw: str | Path) -> tuple[Path, Path]:
    path = _clean_absolute(raw, "--out")
    parent = path.parent
    try:
        pst = os.lstat(parent)
    except OSError:
        raise VerifyError(f"--out parent directory not found: {parent.name}")
    if stat.S_ISLNK(pst.st_mode) or not stat.S_ISDIR(pst.st_mode):
        raise VerifyError("--out parent must be a real directory")
    parent_r = parent.resolve(strict=True)
    out = _safe_child(parent_r, path.name, "--out")
    try:
        ost = os.lstat(out)
    except FileNotFoundError:
        pass
    else:
        if stat.S_ISLNK(ost.st_mode) or not stat.S_ISDIR(ost.st_mode):
            raise VerifyError("--out must be a real directory")
        if any(out.iterdir()):
            raise VerifyError(f"output directory is not empty: {out.name}")
    return out, parent_r


def _validated_tree_path(raw: str | Path) -> tuple[Path, Path]:
    tree = _clean_absolute(raw, "--check-tree")
    try:
        st = os.lstat(tree)
    except OSError:
        raise VerifyError(f"--check-tree directory not found: {tree.name}")
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise VerifyError("--check-tree must be a real directory")
    tree_r = tree.resolve(strict=True)
    parent_r = tree.parent.resolve(strict=True)
    _req(parent_r.is_dir(), "--check-tree parent must be a directory")
    return tree_r, parent_r


def _resolve_release_path(
    raw: str | Path | None, extra_roots: list[Path]
) -> tuple[Path, Path]:
    if raw is None:
        path = SCRIPT_DIR / RELEASE_JSON_NAME
        _assert_contained(SCRIPT_DIR, path, "release metadata")
        return path, SCRIPT_DIR
    path = _clean_absolute(raw, "--release")
    _req(
        path.name == RELEASE_JSON_NAME,
        f"--release must name {RELEASE_JSON_NAME}",
    )
    for root in [SCRIPT_DIR, *extra_roots]:
        root_r = root.resolve(strict=True)
        if not path.is_relative_to(root_r):
            continue
        try:
            resolved = path.resolve(strict=True)
        except OSError:
            raise VerifyError(f"release metadata not found: {path.name}")
        _req(resolved == path, "--release must not resolve through symlinks")
        return path, root_r
    raise VerifyError("--release escapes trusted roots")


def _download_and_verify(meta: dict, cfg: dict, tmp: Path) -> tuple[Path, dict[str, int] | None]:
    checksums = _pinned_asset(cfg, "checksums", tmp)
    if checksums is not None:
        _verify_checksums(cfg, checksums, tmp)
    qualification = _pinned_asset(cfg, "qualification", tmp)
    manifest = None
    if qualification is not None:
        manifest = _verify_qualification(meta, cfg, qualification, tmp)
    asset = _safe_asset(cfg["archive"], "archive")
    archive = _safe_child(tmp, asset, "archive")
    _download(asset_url(cfg, asset), archive, tmp)
    digest, size = _sha256_detail(archive, tmp)
    if digest != cfg["archive_sha256"]:
        raise VerifyError(
            f"{asset} SHA-256 mismatch: expected {cfg['archive_sha256']}, got {digest}"
        )
    if size != cfg["archive_bytes"]:
        raise VerifyError(
            f"{asset} size mismatch: expected {cfg['archive_bytes']}, got {size}"
        )
    print(f"verified {asset} sha256={digest} bytes={size}")
    return archive, manifest


def _publish_directory(staging: Path, out: Path, out_root: Path) -> None:
    root_r = out_root.resolve(strict=True)
    for candidate in (staging, out):
        resolved = candidate.resolve(strict=False)
        if not resolved.is_relative_to(root_r):
            raise VerifyError(f"output path escapes trusted root: {candidate.name}")
    if out.resolve().parent != root_r:
        raise VerifyError(f"output directory escapes trusted root: {out.name}")
    if out.exists():
        out.rmdir()
    os.replace(staging, out)


def _fetch_verified(meta: dict, cfg: dict, out: Path, out_root: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="llama-cpp-fetch-") as raw_tmp:
        tmp = Path(raw_tmp).resolve(strict=True)
        archive, manifest = _download_and_verify(meta, cfg, tmp)
        staging = Path(tempfile.mkdtemp(prefix=f".{out.name}.tmp-", dir=str(out_root)))
        try:
            shutil.copymode(SCRIPT_PATH, staging)
            if cfg["format"] == "zip":
                count = _extract_zip(cfg, archive, staging, manifest)
            else:
                count = _extract_tar(cfg, archive, staging)
            check_tree(cfg, staging)
            _publish_directory(staging, out, out_root)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        print(f"extracted {count} files into {out.name}")


def fetch(configuration: str, release_path: str | Path | None, out: str | Path) -> None:
    out_path, out_root = _validated_output_path(out)
    release_file, release_root = _resolve_release_path(release_path, [out_root])
    meta = load_release(release_file, release_root)
    cfg = validate_config(meta, configuration)
    _fetch_verified(meta, cfg, out_path, out_root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configuration", required=True, help="rocm-gfx1151 or vulkan")
    parser.add_argument("--release", default=None,
                        help=f"pinned release metadata JSON named {RELEASE_JSON_NAME} (default: beside script)")
    parser.add_argument("--out", help="output directory for the unpacked flat tree")
    parser.add_argument("--check-tree", metavar="DIR",
                        help="validate a supplied flat tree instead of downloading")
    args = parser.parse_args(argv)
    try:
        if args.check_tree:
            tree, tree_root = _validated_tree_path(args.check_tree)
            release_file, release_root = _resolve_release_path(args.release, [tree_root])
            meta = load_release(release_file, release_root)
            cfg = validate_config(meta, args.configuration)
            check_tree(cfg, tree)
            print(f"tree check OK: {args.configuration} ({len(cfg['required_files'])} required files)")
            return 0
        if not args.out:
            raise VerifyError("--out is required unless --check-tree is given")
        fetch(args.configuration, args.release, args.out)
    except VerifyError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
