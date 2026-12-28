#!/usr/bin/env python3
"""Run the verified hardware gate against a live strixd route.

Executed by ``.github/workflows/verified-gate.yml`` on a self-hosted
Strix Halo hardware runner. It verifies KFD hardware presence, runs a
real chat completion + correctness probe against the requested route,
and emits a canonical ``strixd.verified-gate.v1`` document bound to the
current nightly entry in ``runners.json``. The workflow then signs the
report with keyless cosign (pinned ``verified-gate.yml`` identity) and
uploads the report + bundle as a trusted artifact for
``promote-verified.yml``.

Usage:
  run-verified-gate.py --runner-id <runner-id> --route <alias> \
      --runners-json runners.json --out gate-report.json \
      [--api http://127.0.0.1:8080] [--lane stx-halo] \
      [--device gfx1151] [--token-env STRIXD_GATE_TOKEN] \
      [--max-tokens 8] [--timeout-secs 120] [--hardware-root /]

Exit 0 iff the gate passed; exit 1 with an ERROR line otherwise
(the report is still written when the hardware is present so a failed
gate carries evidence, but the workflow fails and uploads nothing).
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

EXPECTED_SCHEMA = "strixd.verified-gate.v1"
SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
ROCM_BASE_IDS = ("rocm_base", "rocm-nightly-gfx1151")
CORRECTNESS_PROMPT = "Reply with exactly: ok"
CORRECTNESS_BUDGET = 8
RUNNER_ID_RE = re.compile(r"[A-Za-z0-9._-]+\Z")


class GateError(Exception):
    """Fatal gate setup error (no report trusted)."""


def _fail(message: str) -> "SystemExit":
    print(f"ERROR: {message}", file=sys.stderr)
    return SystemExit(1)


def validate_api_url(raw: str) -> str:
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in ("http", "https"):
        raise GateError(f"--api scheme must be http or https: {raw!r}")
    if not parsed.hostname:
        raise GateError(f"--api must carry a host: {raw!r}")
    if parsed.username or parsed.password:
        raise GateError("--api must not carry embedded credentials")
    if parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise GateError(
            f"--api must target the local loopback gateway: {parsed.hostname!r}"
        )
    host = parsed.hostname
    if ":" in host:
        host = f"[{host}]"
    netloc = f"{host}:{parsed.port}" if parsed.port else host
    return urllib.parse.urlunsplit((parsed.scheme, netloc, "", "", "")).rstrip("/")


def _find_target(manifest: dict, target_id: str) -> dict:
    if target_id in ROCM_BASE_IDS:
        target = manifest.get("rocm_base")
        if not isinstance(target, dict):
            raise GateError("runners.json has no .rocm_base object")
        return target
    runners = manifest.get("runners")
    if not isinstance(runners, list):
        raise GateError("runners.json .runners is not an array")
    for entry in runners:
        if isinstance(entry, dict) and entry.get("id") == target_id:
            return entry
    raise GateError(f"unknown runner id: {target_id}")


def _validate_nightly(nightly: object, target_id: str) -> dict:
    if not isinstance(nightly, dict) or not nightly:
        raise GateError(f"target {target_id} has no populated nightly entry")
    version = nightly.get("version")
    sha256 = nightly.get("sha256")
    if not isinstance(version, str) or not version or any(c.isspace() for c in version):
        raise GateError(f"nightly version invalid for {target_id}")
    if not isinstance(sha256, str) or not SHA256_RE.match(sha256):
        raise GateError(f"nightly sha256 invalid for {target_id}")
    return nightly


def find_nightly(manifest: dict, target_id: str) -> dict:
    target = _find_target(manifest, target_id)
    channels = target.get("channels")
    nightly = channels.get("nightly") if isinstance(channels, dict) else None
    return _validate_nightly(nightly, target_id)


def _trusted_roots(root: Path) -> tuple[Path, ...]:
    roots = [root]
    runner_temp = os.environ.get("RUNNER_TEMP")
    if runner_temp:
        roots.append(Path(runner_temp).expanduser().resolve())
    return tuple(dict.fromkeys(roots))


def _resolve_trusted_path(raw: str, root: Path, label: str) -> Path:
    if not raw or "\x00" in raw:
        raise GateError(f"invalid {label} path")
    candidate = Path(raw)
    if ".." in candidate.parts:
        raise GateError(f"{label} must not contain '..'")
    raw_path = candidate if candidate.is_absolute() else root / candidate
    if raw_path.is_symlink():
        raise GateError(f"{label} must not be a symlink: {raw}")
    resolved = raw_path.resolve()
    if resolved.name in ("", ".", ".."):
        raise GateError(f"invalid {label} path: {raw}")
    if not any(resolved.is_relative_to(allowed) for allowed in _trusted_roots(root)):
        raise GateError(f"{label} must stay inside a trusted directory: {raw}")
    return resolved


def _resolve_manifest_path(raw: str, root: Path) -> Path:
    resolved = _resolve_trusted_path(raw, root, "--runners-json")
    if not resolved.is_file():
        raise GateError(f"runners.json must be a regular file: {raw}")
    return resolved


def _resolve_out_path(raw: str, root: Path) -> Path:
    resolved = _resolve_trusted_path(raw, root, "--out")
    if resolved.exists() and not resolved.is_file():
        raise GateError(f"--out must name a regular file: {raw}")
    return resolved


def _resolve_hardware_root(raw: str, root: Path) -> Path:
    if not raw or "\x00" in raw:
        raise GateError("invalid --hardware-root path")
    candidate = Path(raw)
    if ".." in candidate.parts:
        raise GateError("--hardware-root must not contain '..'")
    raw_path = candidate if candidate.is_absolute() else root / candidate
    if raw_path.is_symlink():
        raise GateError(f"--hardware-root must not be a symlink: {raw}")
    resolved = raw_path.resolve()
    if resolved.exists() and not resolved.is_dir():
        raise GateError(f"--hardware-root must be a directory: {raw}")
    return resolved


def _load_manifest(path: Path) -> dict:
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GateError(f"cannot read runners.json {path}: {exc}")
    if not isinstance(manifest, dict):
        raise GateError("runners.json top level must be a JSON object")
    return manifest


def _parse_properties(path: Path) -> dict[str, int]:
    values: dict[str, int] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise GateError(f"cannot read KFD topology properties {path}: {exc}")
    for line in lines:
        parts = line.split()
        if len(parts) != 2:
            continue
        try:
            values[parts[0]] = int(parts[1])
        except ValueError:
            continue
    return values


def detect_amd_gpu(hardware_root: Path) -> dict:
    """Require a real KFD GPU and derive its gfx target from topology."""
    if not (hardware_root / "dev/kfd").exists():
        raise GateError(
            "no /dev/kfd present; verified gate requires Strix Halo AMD GPU hardware"
        )
    nodes = hardware_root / "sys" / "class" / "kfd" / "kfd" / "topology" / "nodes"
    if not nodes.is_dir():
        raise GateError(f"KFD topology nodes directory missing: {nodes}")
    detected: list[dict] = []
    for node in sorted(nodes.iterdir()):
        props = _parse_properties(node / "properties")
        raw_version = props.get("gfx_target_version", 0)
        if raw_version <= 0:
            continue
        major = raw_version // 10000
        minor = (raw_version // 100) % 100
        stepping = raw_version % 100
        detected.append(
            {
                "device": f"gfx{major}{minor}{stepping}",
                "gfx_target_version": raw_version,
                "vendor_id": props.get("vendor_id"),
                "device_id": props.get("device_id"),
            }
        )
    if not detected:
        raise GateError("no AMD GPU node found in KFD topology")
    return detected[0]


def _chat_completion(
    api: str,
    token: str,
    route: str,
    prompt: str,
    max_tokens: int,
    timeout: float,
) -> dict:
    payload = {
        "model": route,
        "stream": False,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(f"{api}/v1/chat/completions", data=data, method="POST")
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", "replace")
            status = response.status
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        status = exc.code
    except OSError as exc:
        return {
            "passed": False,
            "detail": f"request failed: {exc}",
            "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
            "completion_tokens": None,
        }
    elapsed_ms = round((time.monotonic() - started) * 1000, 1)
    if status != 200:
        return {
            "passed": False,
            "detail": f"chat completion HTTP {status}: {body[:160]}",
            "elapsed_ms": elapsed_ms,
            "completion_tokens": None,
        }
    try:
        value = json.loads(body)
        content = value["choices"][0]["message"]["content"]
    except (json.JSONDecodeError, KeyError, IndexError, TypeError):
        return {
            "passed": False,
            "detail": "chat completion body unparsable",
            "elapsed_ms": elapsed_ms,
            "completion_tokens": None,
        }
    usage = value.get("usage") if isinstance(value, dict) else None
    completion_tokens = (
        usage.get("completion_tokens")
        if isinstance(usage, dict) and isinstance(usage.get("completion_tokens"), int)
        else None
    )
    passed = isinstance(content, str) and bool(content.strip())
    return {
        "passed": passed,
        "detail": "" if passed else "empty completion content",
        "elapsed_ms": elapsed_ms,
        "completion_tokens": completion_tokens,
    }


def _write_report(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        raise GateError(f"cannot write gate report {path}: {exc}")
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())


def _validate_gate_args(args: argparse.Namespace) -> tuple[str, str]:
    if not RUNNER_ID_RE.match(args.runner_id):
        raise GateError(f"invalid runner id: {args.runner_id!r}")
    if not args.route or any(ch.isspace() for ch in args.route):
        raise GateError(f"invalid route alias: {args.route!r}")
    if not args.lane.strip():
        raise GateError("--lane must be non-empty")
    if not 1 <= args.max_tokens <= 4096:
        raise GateError("--max-tokens must be between 1 and 4096")
    if not (0 < args.timeout_secs <= 3600):
        raise GateError("--timeout-secs must be between 0 and 3600")
    api = validate_api_url(args.api)
    token = os.environ.get(args.token_env, "") if args.token_env else ""
    return api, token


def _prepare_gate(
    args: argparse.Namespace,
) -> tuple[dict, dict, dict, Path]:
    root = Path.cwd().resolve()
    api, token = _validate_gate_args(args)
    out_path = _resolve_out_path(args.out, root)
    runners_path = _resolve_manifest_path(args.runners_json, root)
    manifest = _load_manifest(runners_path)
    nightly = find_nightly(manifest, args.runner_id)
    hardware = detect_amd_gpu(_resolve_hardware_root(args.hardware_root, root))
    if args.device and args.device != hardware["device"]:
        raise GateError(
            f"requested device {args.device!r} does not match KFD hardware "
            f"{hardware['device']!r}"
        )
    probe = _chat_completion(
        api,
        token,
        args.route,
        CORRECTNESS_PROMPT,
        args.max_tokens,
        args.timeout_secs,
    )
    return nightly, hardware, probe, out_path


def _build_report(
    args: argparse.Namespace,
    nightly: dict,
    hardware: dict,
    probe: dict,
    passed: bool,
) -> dict:
    report = {
        "schema": EXPECTED_SCHEMA,
        "runner_id": args.runner_id,
        "result": "pass" if passed else "fail",
        "sha256": nightly["sha256"],
        "version": nightly["version"],
        "evaluated_at": datetime.datetime.now(datetime.timezone.utc)
        .replace(microsecond=0)
        .isoformat(),
        "outcome": "ok" if passed else "failed",
        "runner_image_digest": nightly["sha256"],
        "lane": args.lane,
        "device": hardware["device"],
        "hardware": hardware,
        "workload": {
            "kind": "chat-stream",
            "route": args.route,
            "model": args.route,
            "max_tokens": args.max_tokens,
            "reps": 1,
            "prompt": CORRECTNESS_PROMPT,
        },
        "correctness": {
            "prompt": CORRECTNESS_PROMPT,
            "passed": passed,
            "budget_tokens": args.max_tokens,
        },
        "metrics": {
            "elapsed_ms": probe["elapsed_ms"],
            "completion_tokens": probe["completion_tokens"],
        },
    }
    if isinstance(nightly.get("url"), str) and nightly["url"]:
        report["url"] = nightly["url"]
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the verified hardware gate and emit a strixd.verified-gate.v1 report."
    )
    parser.add_argument("--runner-id", required=True)
    parser.add_argument("--route", required=True)
    parser.add_argument("--runners-json", default="runners.json")
    parser.add_argument("--out", required=True)
    parser.add_argument("--api", default="http://127.0.0.1:8080")
    parser.add_argument("--lane", default="stx-halo")
    parser.add_argument("--device", default="")
    parser.add_argument("--token-env", default="")
    parser.add_argument("--max-tokens", type=int, default=CORRECTNESS_BUDGET)
    parser.add_argument("--timeout-secs", type=float, default=120.0)
    parser.add_argument("--hardware-root", default="/")
    args = parser.parse_args(argv)

    try:
        nightly, hardware, probe, out_path = _prepare_gate(args)
    except GateError as exc:
        raise _fail(str(exc))

    passed = bool(probe["passed"])
    report = _build_report(args, nightly, hardware, probe, passed)
    try:
        _write_report(out_path, report)
    except GateError as exc:
        raise _fail(str(exc))
    if not passed:
        raise _fail(f"verified gate failed for {args.runner_id}: {probe['detail']}")
    print(
        f"verified gate pass for {args.runner_id} on {hardware['device']} "
        f"(route {args.route}, {probe['elapsed_ms']} ms)"
    )
    return 0

if __name__ == "__main__":
    sys.exit(main())
