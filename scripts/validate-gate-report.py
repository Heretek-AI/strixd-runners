#!/usr/bin/env python3
"""Validate a strixd verified-gate report before promotion.

The gate schema (``strixd.verified-gate.v1``) is defined in
``docs/NOTES.md`` (R6). Required fields: ``schema``, ``runner_id``,
``result`` (``"pass"`` | ``"fail"``), ``sha256`` and ``version``.
Optional: ``url``, ``hardware`` (object), ``evaluated_at`` (RFC 3339
string), ``metrics`` (free-form object). Unknown top-level keys are
ignored (forward-compatible); unknown required-field shapes fail.

Checks (exit 1 on any failure):
  * valid JSON object with ``schema == "strixd.verified-gate.v1"``
  * ``result == "pass"``
  * ``runner_id`` matches ``--id`` and the nightly entry id in
    ``runners.json``
  * ``sha256`` is 64 lowercase hex and EQUALS the current nightly
    ``sha256`` (promote exactly what was gated)
  * ``version`` equals the current nightly ``version``
  * ``url`` (when present) is a valid https URL and, when the nightly
    entry carries one, equals it

Evidence requirements for ``result == "pass"`` (S-38):
  * ``outcome == "ok"``
  * ``runner_image_digest`` present, 64 lowercase hex, and equal
    to the gated ``sha256``
  * ``lane`` and ``device`` present (non-empty strings)
  * ``correctness`` block present: object with ``prompt``
    (non-empty string), ``passed`` (``true``), ``budget_tokens``
    (positive int)
  * ``workload`` echo present (object)
  * ``evaluated_at`` present, RFC 3339 with offset, within the
    freshness window (default 24h; ``--max-age-hours``, 0 = off)
    and not more than 5 minutes in the future

Evidence authenticity (fail-closed):
  * the report must carry a detached cosign bundle (default
    ``<report>.bundle``; override with ``--bundle``) produced by the
    pinned ``verified-gate.yml`` workflow identity and verified with
    ``cosign verify-blob`` before any report fields are trusted
  * ``--verify-key <public-key>`` (or ``GATE_REPORT_VERIFY_KEY``)
    verifies an offline/local-key bundle (tests/local only; the
    promotion workflow uses the pinned keyless identity)
  * unsigned reports, missing bundles, wrong identities, and failed
    signatures are refused

Usage:
  validate-gate-report.py --id <runner-id> --report <gate-report.json>
      [--bundle <gate-report.json.bundle>] [--verify-key <pub>]
      [--runners-json runners.json]

Environment fallbacks: RUNNER_ID, GATE_REPORT, GATE_REPORT_BUNDLE,
GATE_REPORT_VERIFY_KEY, RUNNERS_JSON, COSIGN_BIN.
No network calls are made by this script itself; keyless cosign
verification uses transparency-log verification via the cosign binary.
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path

SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
EXPECTED_SCHEMA = "strixd.verified-gate.v1"
ROCM_BASE_IDS = ("rocm_base", "rocm-nightly-gfx1151")
GATE_REPORT_IDENTITY_REGEXP = (
    r"^https://github[.]com/Heretek-AI/strixd-runners/"
    r"[.]github/workflows/verified-gate[.]yml@refs/heads/main$"
)
GATE_REPORT_OIDC_ISSUER = "https://token.actions.githubusercontent.com"
COSIGN_BIN_ENV = "COSIGN_BIN"
VERIFY_KEY_ENV = "GATE_REPORT_VERIFY_KEY"


def fail(message: str) -> "SystemExit":
    print(f"ERROR: {message}", file=sys.stderr)
    return SystemExit(1)


def is_valid_https_url(value: object) -> bool:
    if not isinstance(value, str) or any(ch.isspace() for ch in value):
        return False
    if not value.startswith("https://"):
        return False
    rest = value[len("https://") :]
    authority = re.split(r"[/?#]", rest, maxsplit=1)[0]
    if authority.startswith("["):
        host = authority.split("]", 1)[0].lstrip("[")
    else:
        host = authority.split(":", 1)[0]
    return bool(host)


def find_nightly(manifest: dict, target_id: str) -> dict:
    if target_id in ROCM_BASE_IDS:
        target = manifest.get("rocm_base")
        if not isinstance(target, dict):
            raise fail("runners.json has no .rocm_base object")
    else:
        runners = manifest.get("runners")
        if not isinstance(runners, list):
            raise fail("runners.json .runners is not an array")
        target = None
        for entry in runners:
            if isinstance(entry, dict) and entry.get("id") == target_id:
                target = entry
                break
        if target is None:
            raise fail(f"unknown runner id: {target_id}")
    channels = target.get("channels")
    if not isinstance(channels, dict):
        raise fail(f"target {target_id} has no .channels object")
    nightly = channels.get("nightly")
    if not isinstance(nightly, dict) or not nightly:
        raise fail(f"target {target_id} has no populated nightly entry to compare")
    return nightly


def _allowed_roots() -> tuple[Path, ...]:
    roots = [Path.cwd().resolve()]
    runner_temp = os.environ.get("RUNNER_TEMP", "")
    if runner_temp:
        roots.append(Path(runner_temp).expanduser().resolve())
    return tuple(dict.fromkeys(roots))


def _resolve_input_path(raw_path: str) -> Path:
    """Resolve a CLI-supplied input path inside an allowed root.

    The promotion workflow reads the downloaded report from
    ``$RUNNER_TEMP`` and the registry from the checkout. Accepting
    only those roots makes the file-access boundary explicit.
    """
    expanded = Path(raw_path).expanduser()
    for root in _allowed_roots():
        candidate = (
            (root / expanded).resolve()
            if not expanded.is_absolute()
            else expanded.resolve()
        )
        if candidate.is_relative_to(root):
            return candidate
    raise fail(f"refusing to access a path outside the allowed roots: {raw_path}")


def _load_json_object(path: Path, label: str, display_path: str) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise fail(f"{label} not found: {display_path}")
    except json.JSONDecodeError as exc:
        raise fail(f"{label} is not valid JSON: {exc}")
    if not isinstance(value, dict):
        raise fail(f"{label} top level must be a JSON object")
    return value


def _verify_report_signature(
    report_path: Path, bundle_path: Path, verify_key_raw: str
) -> None:
    """Verify the gate report's detached cosign bundle, fail closed."""
    if not report_path.is_file():
        raise fail(f"gate report not found: {report_path.name}")
    if not bundle_path.is_file():
        raise fail(
            "gate report signature bundle not found: "
            f"{bundle_path.name}; unsigned reports are refused"
        )
    cosign = os.environ.get(COSIGN_BIN_ENV) or "cosign"
    if verify_key_raw:
        key_path = _resolve_input_path(verify_key_raw)
        if not key_path.is_file():
            raise fail(f"gate report verification key not found: {verify_key_raw}")
        cmd = [
            cosign,
            "verify-blob",
            "--key",
            str(key_path),
            "--bundle",
            str(bundle_path),
            "--insecure-ignore-tlog=true",
            str(report_path),
        ]
    else:
        cmd = [
            cosign,
            "verify-blob",
            "--bundle",
            str(bundle_path),
            "--certificate-identity-regexp",
            GATE_REPORT_IDENTITY_REGEXP,
            "--certificate-oidc-issuer",
            GATE_REPORT_OIDC_ISSUER,
            str(report_path),
        ]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except FileNotFoundError:
        raise fail(f"cosign not found (set {COSIGN_BIN_ENV}): {cosign}")
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise fail(f"gate report signature verification failed to run: {exc}")
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip().replace("\n", " ")
        if len(detail) > 500:
            detail = detail[:500] + "..."
        raise fail(
            "gate report signature verification failed: "
            f"{detail or f'cosign exited {result.returncode}'}"
        )


def _parse_evaluated_at(report: dict) -> datetime.datetime | None:
    if "evaluated_at" not in report or report["evaluated_at"] is None:
        return None
    evaluated_at = report["evaluated_at"]
    if not isinstance(evaluated_at, str):
        raise fail("gate report evaluated_at must be a string when present")

    # RFC 3339 (seconds optional, numeric offset or Z). Normalize
    # Z → +00:00, then parse with the stdlib.
    candidate = evaluated_at.strip()
    if candidate.endswith(("Z", "z")):
        candidate = candidate[:-1] + "+00:00"
    try:
        parsed = datetime.datetime.fromisoformat(candidate)
    except ValueError:
        raise fail(
            "gate report evaluated_at must be an RFC 3339 timestamp when present"
        )
    if parsed.tzinfo is None:
        raise fail(
            "gate report evaluated_at must carry a UTC offset (RFC 3339) when present"
        )
    return parsed


def _validate_evaluated_at(report: dict) -> None:
    _parse_evaluated_at(report)


def _validate_optional_fields(report: dict) -> None:
    if (
        "url" in report
        and report["url"] is not None
        and not is_valid_https_url(report["url"])
    ):
        raise fail(f"gate report url must be a valid https URL: {report['url']}")

    if (
        "hardware" in report
        and report["hardware"] is not None
        and not isinstance(report["hardware"], dict)
    ):
        raise fail("gate report hardware must be an object when present")

    _validate_evaluated_at(report)

    if (
        "metrics" in report
        and report["metrics"] is not None
        and not isinstance(report["metrics"], dict)
    ):
        raise fail("gate report metrics must be an object when present")


def _validate_evidence(report: dict, max_age_hours: float, now_raw: str | None) -> None:
    # S-38: a pass without correctness evidence must not promote.
    if report.get("outcome") != "ok":
        raise fail(
            "gate report outcome must be 'ok' for promotion "
            f"(got {report.get('outcome')!r})"
        )
    digest = report.get("runner_image_digest")
    if not isinstance(digest, str) or not SHA256_RE.match(digest):
        raise fail(
            "gate report runner_image_digest must be 64 lowercase hex characters"
        )
    if digest != report.get("sha256"):
        raise fail(
            "gate report runner_image_digest does not equal the gated sha256; "
            "evidence bound to a different artifact is refused"
        )
    for field in ("lane", "device"):
        value = report.get(field)
        if not isinstance(value, str) or not value.strip():
            raise fail(f"gate report {field} must be a non-empty string for promotion")
    workload = report.get("workload")
    if not isinstance(workload, dict):
        raise fail("gate report workload echo (object) is required for promotion")
    correctness = report.get("correctness")
    if not isinstance(correctness, dict):
        raise fail("gate report correctness block (object) is required for promotion")
    prompt = correctness.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise fail("gate report correctness.prompt must be a non-empty string")
    if correctness.get("passed") is not True:
        raise fail("gate report correctness.passed must be true for promotion")
    budget = correctness.get("budget_tokens")
    if not isinstance(budget, int) or isinstance(budget, bool) or budget <= 0:
        raise fail("gate report correctness.budget_tokens must be a positive integer")
    parsed = _parse_evaluated_at(report)
    if parsed is None:
        raise fail("gate report evaluated_at is required for promotion (freshness)")
    # Future-skew is always enforced; only the staleness window
    # can be opted out of with --max-age-hours 0.
    if now_raw:
        candidate = now_raw.strip()
        if candidate.endswith(("Z", "z")):
            candidate = candidate[:-1] + "+00:00"
        try:
            now = datetime.datetime.fromisoformat(candidate)
        except ValueError:
            raise fail("--now must be an RFC 3339 timestamp")
        if now.tzinfo is None:
            raise fail("--now must carry a UTC offset (RFC 3339)")
    else:
        now = datetime.datetime.now(datetime.timezone.utc)
    age = now - parsed
    if age < datetime.timedelta(minutes=-5):
        raise fail("gate report evaluated_at is more than 5m in the future (skew)")
    if max_age_hours > 0 and age > datetime.timedelta(hours=max_age_hours):
        raise fail(
            f"gate report evaluated_at is stale (age {age} exceeds {max_age_hours}h)"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate a strixd verified-gate report against runners.json."
    )
    parser.add_argument("--id", default=os.environ.get("RUNNER_ID", ""))
    parser.add_argument("--report", default=os.environ.get("GATE_REPORT", ""))
    parser.add_argument(
        "--bundle", default=os.environ.get("GATE_REPORT_BUNDLE", "")
    )
    parser.add_argument(
        "--verify-key", default=os.environ.get(VERIFY_KEY_ENV, "")
    )
    parser.add_argument(
        "--runners-json", default=os.environ.get("RUNNERS_JSON", "runners.json")
    )
    parser.add_argument(
        "--max-age-hours",
        type=float,
        default=24.0,
        help="freshness window for evaluated_at in hours (0 disables)",
    )
    parser.add_argument(
        "--now",
        default=None,
        help="RFC 3339 override of 'now' for freshness checks (tests)",
    )
    args = parser.parse_args(argv)

    if not math.isfinite(args.max_age_hours) or args.max_age_hours < 0:
        raise fail(
            "--max-age-hours must be a finite, non-negative number (0 disables staleness)"
        )
    if not args.id:
        raise fail("--id (or RUNNER_ID) is required")
    if not args.report:
        raise fail("--report (or GATE_REPORT) is required")

    report_path = _resolve_input_path(args.report)
    bundle_arg = args.bundle or f"{args.report}.bundle"
    bundle_path = _resolve_input_path(bundle_arg)
    _verify_report_signature(report_path, bundle_path, args.verify_key)
    report = _load_json_object(report_path, "gate report", args.report)

    _validate_optional_fields(report)

    if report.get("schema") != EXPECTED_SCHEMA:
        raise fail(
            f"gate report schema must be {EXPECTED_SCHEMA!r}: {report.get('schema')!r}"
        )

    runner_id = report.get("runner_id")
    if not isinstance(runner_id, str) or not runner_id:
        raise fail("gate report runner_id must be a non-empty string")

    # The ROCm base answers to both registry aliases; accept either
    # spelling on either side (strixd M11's emitted form is ours to
    # be liberal about).
    def _aliases(value: str) -> set:
        if value in ROCM_BASE_IDS:
            return set(ROCM_BASE_IDS)
        return {value}

    if not (_aliases(runner_id) & _aliases(args.id)):
        raise fail(
            f"gate report runner_id {runner_id!r} does not match --id {args.id!r}"
        )

    result = report.get("result")
    if result not in ("pass", "fail"):
        raise fail(f'gate report result must be "pass" or "fail": {result!r}')
    if result != "pass":
        raise fail('gate report result is not "pass"; refusing to promote')

    sha256 = report.get("sha256")
    if not isinstance(sha256, str) or not SHA256_RE.match(sha256):
        raise fail("gate report sha256 must be 64 lowercase hex characters")

    version = report.get("version")
    if (
        not isinstance(version, str)
        or not version
        or any(ch.isspace() for ch in version)
    ):
        raise fail("gate report version must be non-blank without whitespace")

    runners_path = _resolve_input_path(args.runners_json)
    manifest = _load_json_object(runners_path, "runners.json", args.runners_json)

    nightly = find_nightly(manifest, args.id)

    if nightly.get("sha256") != sha256:
        raise fail(
            "gate report sha256 does not equal the current nightly sha256; "
            "promoting a different artifact than the one gated is refused"
        )
    if nightly.get("version") != version:
        raise fail("gate report version does not equal the current nightly version")
    if (
        "url" in report
        and report["url"] is not None
        and nightly.get("url") != report["url"]
    ):
        raise fail("gate report url does not equal the current nightly url")

    # Evidence enforcement runs after the nightly identity checks
    # so sha/version/url refusals stay reachable (and reported
    # as such) regardless of evidence contents.
    _validate_evidence(report, args.max_age_hours, args.now)

    print(
        json.dumps(
            {
                "runner_id": runner_id,
                "version": version,
                "sha256": sha256,
                "result": "pass",
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
