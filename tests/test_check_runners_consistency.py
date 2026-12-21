#!/usr/bin/env python3
"""Tests for ``scripts/check-runners-consistency.py`` (S-14/S-13).

Pins the gate that stopped ``runners.json`` advertising unbuildable
configurations: accepting case-arm parsing (including rejection
arms, quoted patterns, and comment handling) plus a manifest-level
check that a ``vulkan`` entry for a ROCm-only Engine fails while
the matching ``rocm-gfx1151`` entry passes.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "check-runners-consistency.py"
_spec = importlib.util.spec_from_file_location("consistency", SCRIPT)
assert _spec is not None and _spec.loader is not None
consistency = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(consistency)


def case_block(body: str) -> str:
    return f'case "$CONFIGURATION" in\n{body}\nesac\n'


class AcceptedConfigurationsTest(unittest.TestCase):
    def test_simple_accept_and_reject(self) -> None:
        text = case_block('rocm-gfx1151) ;;\nvulkan) die "no" ;;\n*) die "x" ;;')
        self.assertEqual(consistency.accepted_configurations(text), {"rocm-gfx1151"})

    def test_multi_alternative(self) -> None:
        text = case_block("rocm-gfx1151 | vulkan) ;;")
        self.assertEqual(
            consistency.accepted_configurations(text), {"rocm-gfx1151", "vulkan"}
        )

    def test_no_space_and_next_line_terminators(self) -> None:
        self.assertEqual(
            consistency.accepted_configurations(case_block("rocm-gfx1151);;")),
            {"rocm-gfx1151"},
        )
        self.assertEqual(
            consistency.accepted_configurations(case_block("rocm-gfx1151)\n;;")),
            {"rocm-gfx1151"},
        )

    def test_rejection_subshell_body_not_accepted(self) -> None:
        text = case_block("vulkan) (exit 1) ;;\nrocm-gfx1151) ;;")
        self.assertEqual(consistency.accepted_configurations(text), {"rocm-gfx1151"})

    def test_colon_noop_accepts(self) -> None:
        text = case_block("rocm-gfx1151) : ;;")
        self.assertEqual(consistency.accepted_configurations(text), {"rocm-gfx1151"})

    def test_quoted_pipe_is_one_literal(self) -> None:
        text = case_block('"rocm-gfx1151|vulkan") ;;')
        self.assertEqual(
            consistency.accepted_configurations(text), {"rocm-gfx1151|vulkan"}
        )

    def test_unquoted_escape_decodes(self) -> None:
        text = case_block(r"rocm\-gfx1151) ;;")
        self.assertEqual(consistency.accepted_configurations(text), {"rocm-gfx1151"})

    def test_glob_alternative_fails_closed(self) -> None:
        text = case_block("[v]ulkan) ;;")
        self.assertEqual(consistency.accepted_configurations(text), set())

    def test_commented_header_does_not_shadow(self) -> None:
        text = '# case "$CONFIGURATION" in x) ;; esac\n' + case_block(
            "rocm-gfx1151) ;;"
        )
        self.assertEqual(consistency.accepted_configurations(text), {"rocm-gfx1151"})

    def test_no_case_returns_none(self) -> None:
        self.assertIsNone(consistency.accepted_configurations("echo hi\n"))


class ManifestConsistencyCliTest(unittest.TestCase):
    def write_tree(self, root: Path, configuration: str) -> dict:
        recipe = root / "runners" / "fake"
        recipe.mkdir(parents=True)
        (recipe / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
        (recipe / "nfpm.yaml").write_text("name: fake\n", encoding="utf-8")
        (recipe / "build.sh").write_text(
            '#!/usr/bin/env bash\ncase "$CONFIGURATION" in\n'
            'rocm-gfx1151) ;;\nvulkan) die "no vulkan" ;;\nesac\n',
            encoding="utf-8",
        )
        base = root / "runners" / "rocm-nightly-gfx1151"
        base.mkdir(parents=True)
        (base / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
        (base / "nfpm.yaml").write_text("name: base\n", encoding="utf-8")
        return {
            "schema": "strixd.runners.v1",
            "rocm_base": {
                "target": "gfx1151",
                "source_index": "https://example.invalid/",
                "channels": {"nightly": None, "verified": None},
            },
            "runners": [
                {
                    "id": "fake-rocm-gfx1151",
                    "engine": "fake",
                    "upstream_repo": "owner/fake",
                    "configuration": configuration,
                    "recipe_dir": "runners/fake",
                    "channels": {"nightly": None, "verified": None},
                }
            ],
        }

    def run_cli(self, root: Path, manifest_obj: dict) -> subprocess.CompletedProcess:
        (root / "runners.json").write_text(json.dumps(manifest_obj), encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(root)],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    def test_rocm_entry_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = self.run_cli(root, self.write_tree(root, "rocm-gfx1151"))
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_vulkan_entry_for_rocm_only_engine_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = self.run_cli(root, self.write_tree(root, "vulkan"))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("not buildable", result.stderr)


if __name__ == "__main__":
    unittest.main()
