#!/usr/bin/env python3
"""Tests for ``scripts/watchdog-pointers.py`` (S-45).

Pure-logic fixtures: awaiting-first-publish, healthy referenced
latest release, stale unreferenced latest release, pointer to an
unknown release, Pages Release/Packages hash agreement and
mismatch, and Packages stanza parsing. No network is used.
"""

from __future__ import annotations

import hashlib
import importlib.util
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "watchdog-pointers.py"
_spec = importlib.util.spec_from_file_location("watchdog", SCRIPT)
assert _spec is not None and _spec.loader is not None
watchdog = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(watchdog)

TAG_OLD = "nightly-20261220-1"
TAG_NEW = "nightly-20261221-2"


def manifest_with(tag: str | None) -> dict:
    nightly = None
    if tag is not None:
        nightly = {
            "version": "b1",
            "url": f"https://example.invalid/releases/download/{tag}/x.tar.gz",
            "sha256": "a" * 64,
        }
    return {
        "schema": "strixd.runners.v1",
        "rocm_base": {"channels": {"nightly": None, "verified": None}},
        "runners": [
            {
                "id": "llama-cpp-rocm-gfx1151",
                "channels": {"nightly": nightly, "verified": None},
            }
        ],
    }


def releases(*tags: str) -> list:
    return [{"tag_name": tag} for tag in tags]


def pages(
    packages: bytes = b"Package: fake\nFilename: pool/fake.deb\nSHA256: "
    + b"a" * 64
    + b"\n\n",
) -> tuple:
    packages_gz = b"fake-gz"
    lines = []
    for path, body in (
        ("main/binary-amd64/Packages", packages),
        ("main/binary-amd64/Packages.gz", packages_gz),
    ):
        lines.append(f"{hashlib.sha256(body).hexdigest()} {len(body):>16} {path}")
    release_text = "Origin: strixd-runners\nSHA256:\n" + "\n".join(lines) + "\n"
    return release_text, packages, packages_gz


class VerdictTest(unittest.TestCase):
    def test_awaiting_first_publish(self) -> None:
        verdict = watchdog.compute_verdict(
            manifest_with(None), [], watchdog.FetchError("https://x", 404)
        )
        self.assertEqual(verdict["state"], "awaiting-first-publish")
        self.assertEqual(verdict["problems"], [])

    def test_healthy_latest_referenced(self) -> None:
        verdict = watchdog.compute_verdict(
            manifest_with(TAG_NEW), releases(TAG_NEW, TAG_OLD), pages()
        )
        self.assertEqual(verdict["state"], "healthy")
        self.assertEqual(verdict["latest_nightly_release"], TAG_NEW)

    def test_stale_latest_unreferenced(self) -> None:
        verdict = watchdog.compute_verdict(
            manifest_with(TAG_OLD), releases(TAG_NEW, TAG_OLD), pages()
        )
        self.assertEqual(verdict["state"], "stale")
        self.assertTrue(any("not referenced" in p for p in verdict["problems"]))

    def test_pointer_to_unknown_release_stale(self) -> None:
        verdict = watchdog.compute_verdict(
            manifest_with("nightly-19990101-9"), releases(TAG_NEW), pages()
        )
        self.assertEqual(verdict["state"], "stale")
        self.assertTrue(any("unknown release" in p for p in verdict["problems"]))

    def test_release_without_pointers_stale(self) -> None:
        verdict = watchdog.compute_verdict(
            manifest_with(None), releases(TAG_NEW), pages()
        )
        self.assertEqual(verdict["state"], "stale")

    def test_pages_hash_mismatch_stale(self) -> None:
        release_text, packages_body, packages_gz = pages()
        tampered = (
            release_text.replace("a", "0", 1) if "a" in release_text else release_text
        )
        verdict = watchdog.compute_verdict(
            manifest_with(TAG_NEW),
            releases(TAG_NEW),
            (tampered, packages_body, packages_gz),
        )
        self.assertEqual(verdict["state"], "stale")
        self.assertTrue(any("mismatch" in p for p in verdict["problems"]))

    def test_pages_lacking_latest_deb_stale(self) -> None:
        # Internally consistent Pages, but the deb set is from an
        # older deploy: latest-release pointer sha absent.
        old_pages = pages(
            b"Package: fake\nFilename: pool/old.deb\nSHA256: " + b"c" * 64 + b"\n\n"
        )
        verdict = watchdog.compute_verdict(
            manifest_with(TAG_NEW), releases(TAG_NEW, TAG_OLD), old_pages
        )
        self.assertEqual(verdict["state"], "stale")
        self.assertTrue(any("stale Pages pointer" in p for p in verdict["problems"]))

    def test_pages_404_after_publish_stale(self) -> None:
        verdict = watchdog.compute_verdict(
            manifest_with(TAG_NEW),
            releases(TAG_NEW),
            watchdog.FetchError("https://x", 404),
        )
        self.assertEqual(verdict["state"], "stale")
        self.assertTrue(any("Pages probe failed" in p for p in verdict["problems"]))


class ParsersTest(unittest.TestCase):
    def test_nightly_tags_filters_and_orders(self) -> None:
        mixed = [
            {"tag_name": "v1.0"},
            {"tag_name": TAG_NEW},
            {"nope": 1},
            {"tag_name": TAG_OLD},
        ]
        self.assertEqual(watchdog.nightly_tags(mixed), [TAG_NEW, TAG_OLD])

    def test_parse_release_hashes(self) -> None:
        text, _, _ = pages()
        hashes = watchdog.parse_release_hashes(text)
        self.assertEqual(
            set(hashes), {"main/binary-amd64/Packages", "main/binary-amd64/Packages.gz"}
        )

    def test_parse_packages_stanzas(self) -> None:
        _, body, _ = pages()
        stanzas = watchdog.parse_packages(body.decode())
        self.assertEqual(len(stanzas), 1)
        self.assertEqual(stanzas[0]["Filename"], "pool/fake.deb")

    def test_next_link_parsing(self) -> None:
        header = '<https://api.github.com/x?page=2>; rel="next", <https://api.github.com/x?page=5>; rel="last"'
        self.assertEqual(watchdog._next_link(header), "https://api.github.com/x?page=2")
        self.assertIsNone(watchdog._next_link(""))

    def test_fetch_refuses_non_https(self) -> None:
        with self.assertRaises(watchdog.FetchError):
            watchdog.fetch_bytes("file:///etc/hostname")

    def test_fetch_releases_follows_pagination(self) -> None:
        import json as _json
        from unittest import mock

        def fake_fetch(url: str):
            if url.endswith("page=2"):
                return _json.dumps([{"tag_name": TAG_OLD}]).encode(), {}
            return _json.dumps([{"tag_name": TAG_NEW}]).encode(), {
                "link": '<https://api.github.com/x?page=2>; rel="next"'
            }

        with mock.patch.object(watchdog, "_fetch", side_effect=fake_fetch):
            got = watchdog.fetch_releases("https://api.github.com/x?page=1")
        self.assertEqual([r["tag_name"] for r in got], [TAG_NEW, TAG_OLD])

    def test_pointer_tags_extracts_release(self) -> None:
        pointers, unpopulated, shas = watchdog.pointer_tags(manifest_with(TAG_NEW))
        self.assertEqual(shas["llama-cpp-rocm-gfx1151"], "a" * 64)
        self.assertEqual(pointers["llama-cpp-rocm-gfx1151"], TAG_NEW)
        self.assertIn("rocm_base", unpopulated)


if __name__ == "__main__":
    unittest.main()
