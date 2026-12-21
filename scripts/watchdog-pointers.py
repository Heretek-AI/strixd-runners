#!/usr/bin/env python3
"""Pointer/catalog watchdog for strixd-runners (S-45).

Daily probes (see .github/workflows/watchdog.yml):

* live ``runners.json`` ``nightly`` pointers vs the latest
  ``nightly-*`` GitHub release: every pointer tag must name an
  existing release, and the latest release must be referenced by
  at least one pointer (a published release whose bot commit did
  not land is a stale pointer);
* the GitHub Pages APT ``Release`` file: its SHA256 section must
  match the live ``Packages``/``Packages.gz`` bodies, and
  ``Packages`` must parse with at least one stanza.

Before the first nightly publish (no release, all channels null,
Pages absent) the verdict is ``awaiting-first-publish``, which is
healthy-but-explicit — never a silent skip. The workflow maps
``stale`` to exactly one tracking issue (open/update on stale,
close on recovery).

Signed pointers (S-43): bundle verification is a workflow step
that activates only after the signing identity is confirmed;
this script does not judge signatures.

Exit codes: 0 healthy/awaiting, 1 stale (problems listed).
Prints one JSON verdict object to stdout; diagnostics to stderr.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import http.client
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_RUNNERS_URL = (
    "https://raw.githubusercontent.com/Heretek-AI/strixd-runners/main/runners.json"
)
DEFAULT_RELEASES_URL = (
    "https://api.github.com/repos/Heretek-AI/strixd-runners/releases?per_page=100"
)
DEFAULT_PAGES_BASE = "https://heretek-ai.github.io/strixd-runners/apt/dists/nightly"
RELEASE_TAG_RE = re.compile(r"/releases/download/([^/]+)/")


class FetchError(Exception):
    """A probe URL could not be fetched (status carried when known)."""

    def __init__(self, url: str, status: int | None = None) -> None:
        super().__init__(url)
        self.url = url
        self.status = status


def _fetch(url: str) -> tuple[bytes, dict]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise FetchError(url)
    request = urllib.request.Request(
        url, headers={"User-Agent": "strixd-runners-watchdog"}
    )
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token and parsed.hostname == "api.github.com":
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - fixed https URLs
            return response.read(), {k.lower(): v for k, v in response.headers.items()}
    except urllib.error.HTTPError as exc:
        raise FetchError(url, exc.code) from exc
    except (urllib.error.URLError, TimeoutError, ValueError, OSError, http.client.HTTPException) as exc:
        raise FetchError(url) from exc


def fetch_bytes(url: str) -> bytes:
    body, _headers = _fetch(url)
    return body


def fetch_releases(url: str, max_pages: int = 10) -> list:
    """All releases, following Link pagination (pointers age slowly).

    At most ``max_pages`` pages (100 releases each by default) are
    fetched; older pointers beyond that window would be reported
    unknown rather than silently trusted.
    """
    collected: list = []
    next_url: str | None = url
    for _ in range(max_pages):
        if next_url is None:
            break
        body, headers = _fetch(next_url)
        page = json.loads(body)
        if not isinstance(page, list):
            break
        collected.extend(page)
        next_url = _next_link(headers.get("link", ""))
    return collected


def _next_link(link_header: str) -> str | None:
    for part in link_header.split(","):
        pieces = [piece.strip() for piece in part.split(";")]
        if len(pieces) >= 2 and 'rel="next"' in pieces:
            target = pieces[0]
            if target.startswith("<") and target.endswith(">"):
                return target[1:-1]
    return None


def nightly_tags(releases: object) -> list[str]:
    """``nightly-*`` release tags in API order (newest first)."""
    if not isinstance(releases, list):
        return []
    tags = []
    for release in releases:
        if isinstance(release, dict):
            tag = release.get("tag_name")
            if isinstance(tag, str) and tag.startswith("nightly-"):
                tags.append(tag)
    return tags


def pointer_tags(
    manifest: object,
) -> tuple[dict[str, str], list[str], dict[str, str]]:
    """Map entry name -> nightly release tag + deb sha256, plus nulls."""
    pointers: dict[str, str] = {}
    shas: dict[str, str] = {}
    unpopulated: list[str] = []
    if not isinstance(manifest, dict):
        return pointers, unpopulated, shas
    targets = [("rocm_base", manifest.get("rocm_base"))]
    runners = manifest.get("runners")
    if isinstance(runners, list):
        targets.extend(
            (entry.get("id") if isinstance(entry, dict) else None, entry)
            for entry in runners
        )
    for name, entry in targets:
        if not isinstance(entry, dict):
            continue
        label = name if isinstance(name, str) and name else "<unknown>"
        channels = entry.get("channels")
        nightly = channels.get("nightly") if isinstance(channels, dict) else None
        url = nightly.get("url") if isinstance(nightly, dict) else None
        match = RELEASE_TAG_RE.search(url) if isinstance(url, str) else None
        if match:
            pointers[label] = match.group(1)
            sha = nightly.get("sha256") if isinstance(nightly, dict) else None
            if isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha):
                shas[label] = sha
        else:
            unpopulated.append(label)
    return pointers, unpopulated, shas


def parse_release_hashes(release_text: str) -> dict[str, str]:
    """SHA256 section of an APT Release file: path -> hex digest."""
    hashes: dict[str, str] = {}
    in_sha256 = False
    for raw in release_text.splitlines():
        line = raw.strip()
        if line.startswith("SHA256:"):
            in_sha256 = True
            continue
        if in_sha256:
            if not line:
                break
            parts = line.split()
            if len(parts) == 3 and re.fullmatch(r"[0-9a-f]{64}", parts[0]):
                hashes[parts[2].lstrip("./")] = parts[0]
    return hashes


def parse_packages(text: str) -> list[dict[str, str]]:
    """Binary-package stanzas (only Filename/SHA256 kept)."""
    stanzas: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for raw in [*text.splitlines(), ""]:
        line = raw.strip()
        if not line:
            if current:
                stanzas.append(current)
            current = {}
            continue
        key, sep, value = line.partition(":")
        if sep and key in ("Filename", "SHA256"):
            current[key] = value.strip()
    return stanzas


def verdict_runners(pointers: dict[str, str], tags: list[str]) -> list[str]:
    """Pointer problems against the known nightly release tags."""
    problems: list[str] = []
    known = set(tags)
    for name, tag in sorted(pointers.items()):
        if tag not in known:
            problems.append(
                f"runner {name!r} nightly points at unknown release {tag!r}"
            )
    if tags and pointers and tags[0] not in pointers.values():
        problems.append(
            f"latest nightly release {tags[0]!r} is not referenced by any runners.json nightly pointer (stale pointer)"
        )
    if tags and not pointers:
        problems.append(
            f"nightly release {tags[0]!r} exists but every runners.json nightly channel is null"
        )
    return problems


def verdict_pages(
    hashes: dict[str, str],
    bodies: dict[str, bytes],
    packages_text: str,
    expected_deb_shas: set[str] | None = None,
) -> list[str]:
    """Pages APT problems: Release agreement + current-deb cross-check."""
    problems: list[str] = []
    for path, body in bodies.items():
        expected = hashes.get(path)
        if expected is None:
            problems.append(f"Pages Release has no SHA256 entry for {path}")
        elif hashlib.sha256(body).hexdigest() != expected:
            problems.append(f"Pages Release SHA256 mismatch for {path}")
    stanzas = [
        s
        for s in parse_packages(packages_text)
        if s.get("Filename") and s.get("SHA256")
    ]
    if not stanzas:
        problems.append("Pages Packages has no stanza with Filename + SHA256")
    if expected_deb_shas:
        present = {s["SHA256"].lower() for s in stanzas}
        for sha in sorted(expected_deb_shas):
            if sha not in present:
                problems.append(
                    f"Pages Packages lacks the latest-release deb sha256 {sha} (stale Pages pointer)"
                )
    return problems


def compute_verdict(
    manifest: object,
    releases: object,
    pages: tuple[str, bytes, bytes] | FetchError | None,
) -> dict:
    """Assemble the JSON verdict from fetched probe bodies."""
    tags = nightly_tags(releases)
    pointers, _unpopulated, shas = pointer_tags(manifest)
    problems = verdict_runners(pointers, tags)
    if pages is None:
        pages_note = "not probed"
    elif isinstance(pages, FetchError):
        if pages.status == 404 and not tags:
            pages_note = "absent (awaiting first publish)"
        else:
            problems.append(
                f"Pages probe failed: HTTP {pages.status or 'error'} for {pages.url}"
            )
            pages_note = "failed"
    else:
        release_text, packages_body, packages_gz_body = pages
        if isinstance(release_text, bytes):
            release_text = release_text.decode("utf-8", errors="replace")
        hashes = parse_release_hashes(release_text)
        bodies = {
            "main/binary-amd64/Packages": packages_body,
            "main/binary-amd64/Packages.gz": packages_gz_body,
        }
        latest_shas = {
            shas[name] for name, tag in pointers.items() if tags and tag == tags[0]
        }
        problems.extend(
            verdict_pages(
                hashes,
                bodies,
                packages_body.decode("utf-8", errors="replace"),
                latest_shas or None,
            )
        )
        pages_note = "checked"
    if problems:
        state = "stale"
    elif not tags:
        state = "awaiting-first-publish"
    else:
        state = "healthy"
    return {
        "state": state,
        "problems": problems,
        "latest_nightly_release": tags[0] if tags else None,
        "pointer_releases": sorted(set(pointers.values())),
        "pages": pages_note,
    }


def _fetch_pages(base: str) -> tuple[str, bytes, bytes] | FetchError:
    try:
        release = fetch_bytes(f"{base}/Release")
        packages = fetch_bytes(f"{base}/main/binary-amd64/Packages")
        packages_gz = fetch_bytes(f"{base}/main/binary-amd64/Packages.gz")
        return release.decode("utf-8", errors="replace"), packages, packages_gz
    except FetchError as exc:
        return exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Pointer/catalog watchdog probes (S-45)."
    )
    parser.add_argument("--runners-url", default=DEFAULT_RUNNERS_URL)
    parser.add_argument("--releases-url", default=DEFAULT_RELEASES_URL)
    parser.add_argument("--pages-base", default=DEFAULT_PAGES_BASE)
    args = parser.parse_args(argv)
    problems: list[str] = []
    try:
        manifest = json.loads(fetch_bytes(args.runners_url))
    except FetchError as exc:
        manifest = None
        problems.append(
            f"runners.json fetch failed: HTTP {exc.status or 'error'} for {exc.url}"
        )
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        manifest = None
        problems.append(f"runners.json is not valid JSON: {exc}")
    try:
        releases = fetch_releases(args.releases_url)
    except FetchError as exc:
        releases = []
        problems.append(
            f"releases fetch failed: HTTP {exc.status or 'error'} for {exc.url}"
        )
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        releases = []
        problems.append(f"releases response is not valid JSON: {exc}")
    pages = _fetch_pages(args.pages_base)
    verdict = compute_verdict(manifest, releases, pages)
    verdict["problems"] = [*problems, *verdict["problems"]]
    if verdict["problems"]:
        verdict["state"] = "stale"
    print(json.dumps(verdict, indent=2, sort_keys=True))
    return 1 if verdict["state"] == "stale" else 0


if __name__ == "__main__":
    sys.exit(main())
