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

Usage:
  validate-gate-report.py --id <runner-id> --report <gate-report.json>
      [--runners-json runners.json]

Environment fallbacks: RUNNER_ID, GATE_REPORT, RUNNERS_JSON.
No network calls are made.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
EXPECTED_SCHEMA = "strixd.verified-gate.v1"
ROCM_BASE_IDS = ("rocm_base", "rocm-nightly-gfx1151")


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate a strixd verified-gate report against runners.json."
    )
    parser.add_argument("--id", default=os.environ.get("RUNNER_ID", ""))
    parser.add_argument("--report", default=os.environ.get("GATE_REPORT", ""))
    parser.add_argument(
        "--runners-json", default=os.environ.get("RUNNERS_JSON", "runners.json")
    )
    args = parser.parse_args(argv)

    if not args.id:
        raise fail("--id (or RUNNER_ID) is required")
    if not args.report:
        raise fail("--report (or GATE_REPORT) is required")

    try:
        report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise fail(f"gate report not found: {args.report}")
    except json.JSONDecodeError as exc:
        raise fail(f"gate report is not valid JSON: {exc}")
    if not isinstance(report, dict):
        raise fail("gate report top level must be a JSON object")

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
    if "evaluated_at" in report and report["evaluated_at"] is not None:
        evaluated_at = report["evaluated_at"]
        if not isinstance(evaluated_at, str):
            raise fail("gate report evaluated_at must be a string when present")
        # RFC 3339 (seconds optional, numeric offset or Z). Normalize
        # Z → +00:00, then parse with the stdlib.
        import datetime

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
    if (
        "metrics" in report
        and report["metrics"] is not None
        and not isinstance(report["metrics"], dict)
    ):
        raise fail("gate report metrics must be an object when present")

    try:
        manifest = json.loads(Path(args.runners_json).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise fail(f"runners.json not found: {args.runners_json}")
    except json.JSONDecodeError as exc:
        raise fail(f"runners.json is not valid JSON: {exc}")
    if not isinstance(manifest, dict):
        raise fail("runners.json top level must be a JSON object")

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
