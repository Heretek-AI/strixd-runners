#!/usr/bin/env python3
"""Atomically update one channel entry in ``runners.json``.

Mirrors the ``strixd-core`` ``RunnerRelease::validate`` contract
(``../strixd/crates/strixd-core/src/lib.rs``): only ``version``,
``url`` and ``sha256`` are ever written; ``version`` must be
non-blank without whitespace, ``url`` must be a valid ``https://``
URL, and ``sha256`` must be 64 lowercase hex characters. See
``docs/NOTES.md`` (R6) for the channel-shape convention.

Promotion mode (``--channel verified`` without ``--version`` etc.)
copies the current ``nightly`` entry exactly, unless ``--force`` is
given with explicit values. The result entry JSON is printed to
stdout; the file is updated via a temp file in the same directory +
``os.replace`` (atomic). No network calls are made.

Usage:
  update-runners-json.py --id <runner-id|rocm_base|rocm-nightly-gfx1151> \
      --channel nightly|verified --version <v> --url <https-url> \
      --sha256 <64-hex> [--file runners.json]
  update-runners-json.py --id <id> --channel verified   # promote nightly

Environment fallbacks: RUNNERS_JSON, RUNNER_ID, CHANNEL, VERSION,
URL, SHA256 (CLI flags win). ``--id rocm_base`` (also accepted:
``rocm-nightly-gfx1151``) targets ``.rocm_base`` instead of a runner.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path

SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")


def die(message: str) -> "SystemExit":
    print(f"ERROR: {message}", file=sys.stderr)
    return SystemExit(1)


def validate_version(version: str) -> None:
    if not version or any(ch.isspace() for ch in version):
        raise die("version must be non-blank and contain no whitespace")


def validate_url(url: str) -> None:
    if any(ch.isspace() for ch in url) or not url.startswith("https://"):
        raise die(f"url must be an https:// URL: {url}")
    rest = url[len("https://") :]
    authority = re.split(r"[/?#]", rest, maxsplit=1)[0]
    if authority.startswith("["):
        host = authority.split("]", 1)[0].lstrip("[")
    else:
        host = authority.split(":", 1)[0]
    if not host:
        raise die(f"url must have a non-empty host: {url}")


def validate_sha256(sha256: str) -> None:
    if not SHA256_RE.match(sha256):
        raise die("sha256 must be 64 lowercase hex characters")


def find_target(manifest: dict, target_id: str) -> dict:
    """Return the mutable ``channels``-holding dict for ``target_id``."""
    if target_id in ("rocm_base", "rocm-nightly-gfx1151"):
        rocm_base = manifest.get("rocm_base")
        if not isinstance(rocm_base, dict):
            raise die("runners.json has no .rocm_base object")
        return rocm_base
    runners = manifest.get("runners")
    if not isinstance(runners, list):
        raise die("runners.json .runners is not an array")
    for entry in runners:
        if isinstance(entry, dict) and entry.get("id") == target_id:
            return entry
    raise die(f"unknown runner id: {target_id}")


def _resolve_input_path(raw_path: str) -> Path:
    """Resolve ``raw_path`` relative to the current directory.

    The updater is a local CLI used from a checkout or CI workspace;
    anchoring the input to that workspace makes the accepted file
    boundary explicit instead of following an arbitrary path supplied
    by a caller.
    """
    base = Path.cwd().resolve()
    candidate = (base / raw_path).resolve()
    if not candidate.is_relative_to(base):
        raise die(
            f"refusing to access a path outside the working directory: {raw_path}"
        )
    return candidate


def _load_manifest(path: Path) -> dict:
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise die(f"runners.json not found: {path}")
    except json.JSONDecodeError as exc:
        raise die(f"runners.json is not valid JSON: {path}: {exc}")
    if not isinstance(manifest, dict):
        raise die("runners.json top level must be a JSON object")
    return manifest


def _promoted_entry(channels: dict, target_id: str) -> dict:
    nightly = channels.get("nightly")
    if not isinstance(nightly, dict) or not nightly:
        raise die(f"target {target_id} has no populated nightly entry to promote")
    # Re-validate the copied triple: the updater never promotes bytes
    # the sibling core validator would reject, even when runners.json
    # was hand-edited into a bad state.
    validate_version(nightly.get("version") or "")
    validate_url(nightly.get("url") or "")
    validate_sha256(nightly.get("sha256") or "")
    for key in ("version", "url", "sha256"):
        if not isinstance(nightly.get(key), str) or not nightly.get(key):
            raise die(
                f"nightly entry for {target_id} lacks a usable {key}; cannot promote"
            )
    return {
        "version": nightly["version"],
        "url": nightly["url"],
        "sha256": nightly["sha256"],
    }


def _explicit_entry(args, channels: dict, target_id: str) -> dict:
    explicit = {
        "version": args.version,
        "url": args.url,
        "sha256": args.sha256,
    }
    for key, value in explicit.items():
        if not value:
            raise die(
                f"--{key} is required (or env) for a direct {args.channel} update"
            )
    validate_version(explicit["version"])
    validate_url(explicit["url"])
    validate_sha256(explicit["sha256"])
    entry = {
        "version": explicit["version"],
        "url": explicit["url"],
        "sha256": explicit["sha256"],
    }
    if args.channel == "verified" and not args.force:
        nightly = channels.get("nightly")
        if not isinstance(nightly, dict):
            raise die(
                f"verified update for {target_id} requires an existing nightly "
                "entry (or --force)"
            )
        for key in ("version", "url", "sha256"):
            if nightly.get(key) != entry[key]:
                raise die(
                    f"verified {key} does not match nightly for {target_id}; "
                    "promote exactly what is gated (or pass --force)"
                )
    return entry


def _write_manifest_atomically(manifest: dict, path: Path) -> None:
    text = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=".runners-json.", dir=str(path.parent or ".")
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Atomically update one channel entry in runners.json."
    )
    parser.add_argument(
        "--file", default=os.environ.get("RUNNERS_JSON", "runners.json")
    )
    parser.add_argument("--id", default=os.environ.get("RUNNER_ID", ""))
    parser.add_argument(
        "--channel",
        choices=("nightly", "verified"),
        default=os.environ.get("CHANNEL", ""),
    )
    parser.add_argument("--version", default=os.environ.get("VERSION", ""))
    parser.add_argument("--url", default=os.environ.get("URL", ""))
    parser.add_argument("--sha256", default=os.environ.get("SHA256", ""))
    parser.add_argument(
        "--force",
        action="store_true",
        help="allow verified values that differ from the current nightly entry",
    )
    args = parser.parse_args(argv)

    if not args.id:
        raise die("--id (or RUNNER_ID) is required")
    if not args.channel:
        raise die("--channel (or CHANNEL) is required")

    path = _resolve_input_path(args.file)
    manifest = _load_manifest(path)

    target = find_target(manifest, args.id)
    channels = target.get("channels")
    if not isinstance(channels, dict):
        raise die(f"target {args.id} has no .channels object")

    explicit = {
        "version": args.version,
        "url": args.url,
        "sha256": args.sha256,
    }
    any_explicit = any(explicit.values())

    if args.channel == "verified" and not any_explicit:
        # Promotion path: copy nightly exactly (same version/url/sha256).
        entry = _promoted_entry(channels, args.id)
    else:
        entry = _explicit_entry(args, channels, args.id)

    channels[args.channel] = entry

    # Atomic write: temp file in the same directory + os.replace.
    # Key order/format preserved (insertion order, indent=2, trailing NL).
    _write_manifest_atomically(manifest, path)

    print(json.dumps(entry, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
