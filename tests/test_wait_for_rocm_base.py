#!/usr/bin/env python3
"""Tests for ``scripts/wait-for-rocm-base.sh`` (issue #6 race fix).

A fake ``docker`` on PATH fails `manifest inspect` a controlled
number of times before succeeding, so the poll loop is exercised
without any network or registry. Regression context: nightly
engine legs used to race the parallel ROCm base leg and die at
FROM resolution because the same-day base tag did not exist yet.
"""

from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "wait-for-rocm-base.sh"
TAG = "10.4.0a20261223"


def make_fake_docker(directory: Path, succeed_on: int) -> dict[str, str]:
    """Write a fake `docker` that succeeds on invocation `succeed_on`."""
    counter = directory / "calls"
    counter.write_text("0", encoding="utf-8")
    fake = directory / "docker"
    fake.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        f'counter="{counter}"\n'
        'n="$(cat "$counter")"\n'
        "n=$((n + 1))\n"
        'printf \'%s\' "$n" > "$counter"\n'
        '[ "$1" = "manifest" ] && [ "$2" = "inspect" ] || exit 99\n'
        f'[ "$n" -ge {succeed_on} ] || exit 1\n'
        'printf \'{"Descriptor":{"mediaType":"application/vnd.oci.image.manifest.v1+json"}}\'\n',
        encoding="utf-8",
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    env = dict(os.environ)
    env["PATH"] = f"{directory}:{env['PATH']}"
    # Isolate from ambient container/registry overrides so the
    # fake docker below is authoritative.
    env["CONTAINER_ENGINE"] = "docker"
    env.pop("IMAGE_TAG", None)
    env.pop("IMAGE", None)
    return env


def run_wait(env: dict[str, str], *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(SCRIPT), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )


class WaitForRocmBaseTests(unittest.TestCase):
    def test_waits_until_tag_visible_then_succeeds(self) -> None:
        # Regression: engine legs must not dispatch before the
        # same-day base tag exists; the gate polls until it does.
        with tempfile.TemporaryDirectory() as tmp:
            env = make_fake_docker(Path(tmp), succeed_on=3)
            result = run_wait(
                env, "--tag", TAG, "--max-attempts", "5", "--interval-secs", "0"
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = (Path(tmp) / "calls").read_text(encoding="utf-8")
            self.assertEqual(calls, "3")
            self.assertIn(
                f"ghcr.io/heretek-ai/strixd-rocm-nightly-gfx1151:{TAG}", result.stdout
            )

    def test_exhausts_attempts_and_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = make_fake_docker(Path(tmp), succeed_on=99)
            result = run_wait(
                env, "--tag", TAG, "--max-attempts", "2", "--interval-secs", "0"
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("timed out waiting", result.stderr)
            calls = (Path(tmp) / "calls").read_text(encoding="utf-8")
            self.assertEqual(calls, "2")

    def test_missing_tag_is_usage_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = make_fake_docker(Path(tmp), succeed_on=1)
            result = run_wait(env, "--max-attempts", "1", "--interval-secs", "0")
            self.assertEqual(result.returncode, 2)
            self.assertIn("--tag", result.stderr)

    def test_invalid_tag_rejected_without_polling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = make_fake_docker(Path(tmp), succeed_on=1)
            result = run_wait(
                env, "--tag", "bad tag!", "--max-attempts", "1", "--interval-secs", "0"
            )
            # Validation errors are usage errors (exit 2); only
            # attempt exhaustion (timeout) exits 1.
            self.assertEqual(result.returncode, 2)
            self.assertIn("invalid OCI tag", result.stderr)
            calls = (Path(tmp) / "calls").read_text(encoding="utf-8")
            self.assertEqual(calls, "0")

    def test_workflow_gates_engine_legs_on_the_wait(self) -> None:
        # Wiring guard: the nightly workflow must invoke the gate
        # for rocm-gfx1151 engine legs (the regression was engine
        # legs dispatching straight into a missing base tag). The
        # check requires an executable invocation line (not just a
        # mention in a comment) before the first build.sh dispatch.
        lines = (
            (REPO_ROOT / ".github" / "workflows" / "nightly-build.yml")
            .read_text(encoding="utf-8")
            .splitlines()
        )
        wait_lines = [
            index
            for index, line in enumerate(lines)
            if line.strip().startswith("./scripts/wait-for-rocm-base.sh")
        ]
        self.assertTrue(
            wait_lines,
            "nightly-build.yml must invoke ./scripts/wait-for-rocm-base.sh",
        )
        dispatch_lines = [
            index
            for index, line in enumerate(lines)
            if '"$RECIPE_DIR/build.sh"' in line
        ]
        self.assertTrue(dispatch_lines, "expected engine build.sh dispatch")
        self.assertLess(wait_lines[0], dispatch_lines[0])
        # Single-resolution guard: the changes job stamps one
        # resolved ROCm version onto null-version matrix entries
        # so the base leg and every engine leg agree on the tag.
        workflow_text = "\n".join(lines)
        self.assertIn(
            'map(if (.configuration == "rocm-gfx1151" or .configuration == "rocm-gfx1151-npu") and .rocm_version == null',
            workflow_text,
        )


if __name__ == "__main__":
    unittest.main()
