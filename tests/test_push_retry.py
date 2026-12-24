#!/usr/bin/env python3
"""Wiring guard: every OCI push in the build scripts goes through
the bounded-retry `push_image` helper (issue #6).

Regression context (2026-12-24 nightly run 51538760187): the
crucible leg compiled for ~65 minutes, then GHCR returned
"unknown blob" mid-push and the leg failed — discarding the
image, packages, and the whole nightly publish. Pushes must
retry (3 attempts) instead of failing the leg on one transient
registry error.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

# A direct engine push outside the helper definition itself:
# quoted/unquoted $ENGINE, ${ENGINE}, and the literal engine
# names docker/podman are all equivalent spellings.
DIRECT_PUSH_RE = re.compile(r'(?:"?\$?\{?ENGINE\}?"?|\bdocker\b|\bpodman\b)\s+push\s')


class PushRetryTests(unittest.TestCase):
    def _scripts(self) -> list[Path]:
        engines = sorted(REPO_ROOT.glob("runners/*/build.sh"))
        rocm = REPO_ROOT / "scripts" / "build-rocm-base.sh"
        self.assertTrue(engines, "expected engine build.sh scripts")
        self.assertTrue(rocm.is_file(), "expected scripts/build-rocm-base.sh")
        return engines + [rocm]

    def test_every_push_goes_through_push_image_helper(self) -> None:
        for script in self._scripts():
            text = script.read_text(encoding="utf-8")
            with self.subTest(script=str(script.relative_to(REPO_ROOT))):
                self.assertIn("push_image() {", text)
                self.assertIn('die "push failed after 3 attempts:', text)
                # The only direct push allowed is inside the helper.
                helper_start = text.index("push_image() {")
                helper_end = text.index("\n}\n", helper_start)
                outside = text[:helper_start] + text[helper_end:]
                self.assertIsNone(
                    DIRECT_PUSH_RE.search(outside),
                    "direct $ENGINE push outside push_image helper",
                )
                self.assertIn("push_image ", text[helper_end:])

    def test_direct_push_spellings_are_detected(self) -> None:
        # Every equivalent direct-push spelling must be caught
        # outside the helper (the helper body itself is exempt
        # because the guard strips it before searching).
        spellings = [
            '"$ENGINE" push "$IMAGE:$IMAGE_TAG"',
            "$ENGINE push img",
            '"${ENGINE}" push img',
            "docker push img",
            "podman push img",
        ]
        for spelling in spellings:
            with self.subTest(spelling=spelling):
                self.assertIsNotNone(DIRECT_PUSH_RE.search(spelling))

    def test_helper_retries_three_times_with_backoff(self) -> None:
        for script in self._scripts():
            text = script.read_text(encoding="utf-8")
            with self.subTest(script=str(script.relative_to(REPO_ROOT))):
                self.assertIn('"$ENGINE" push "$1"', text)
                self.assertIn('[ "$attempt" -ge 3 ]', text)
                self.assertIn("sleep $((attempt * 10))", text)


if __name__ == "__main__":
    unittest.main()
