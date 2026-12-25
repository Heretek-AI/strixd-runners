#!/usr/bin/env python3
"""Tests for scripts/seed-pages-packages.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "seed-pages-packages.py"

FAKE_GH = r"""#!/usr/bin/env python3
import fnmatch
import json
import os
import sys
from pathlib import Path

releases = json.loads(Path(os.environ["FAKE_RELEASES"]).read_text(encoding="utf-8"))
log = Path(os.environ["FAKE_GH_LOG"])
with log.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\n")
args = sys.argv[1:]
if args[:2] == ["release", "list"]:
    out = [
        {key: value for key, value in release.items() if key != "assets"}
        for release in releases
    ]
    print(json.dumps(out))
    raise SystemExit(0)
if args[:2] == ["release", "view"]:
    tag = args[2]
    release = next(release for release in releases if release["tagName"] == tag)
    print(json.dumps({"assets": [{"name": name} for name in release["assets"]]}))
    raise SystemExit(0)
if args[:2] == ["release", "download"]:
    tag = args[2]
    release = next(release for release in releases if release["tagName"] == tag)
    pattern = args[args.index("--pattern") + 1]
    destination = Path(args[args.index("--dir") + 1])
    destination.mkdir(parents=True, exist_ok=True)
    for name in release["assets"]:
        if fnmatch.fnmatch(name, pattern):
            (destination / name).write_text("stub\n", encoding="utf-8")
    raise SystemExit(0)
print("unexpected gh call", args, file=sys.stderr)
raise SystemExit(2)
"""


def _fixture(root: Path) -> tuple[Path, Path, Path]:
    releases = [
        {
            "tagName": "nightly-new",
            "createdAt": "2026-03-01T00:00:00Z",
            "isDraft": False,
            "assets": [
                "b-2.deb",
                "b-2.rpm",
                "c-2.deb",
            ],
        },
        {
            "tagName": "nightly-draft",
            "createdAt": "2026-04-01T00:00:00Z",
            "isDraft": True,
            "assets": [
                "d-1.deb",
                "d-1.rpm",
                "e-1.deb",
                "e-1.rpm",
            ],
        },
        {
            "tagName": "nightly-mid",
            "createdAt": "2026-02-01T00:00:00Z",
            "isDraft": False,
            "assets": [
                "c-1.deb",
                "c-1.x86_64.rpm",
                "rocm-nightly-gfx1151-strixd-rocm_1_amd64.deb",
                "rocm-nightly-gfx1151-strixd-rocm-1.x86_64.rpm",
            ],
        },
        {
            "tagName": "nightly-old",
            "createdAt": "2026-01-01T00:00:00Z",
            "isDraft": False,
            "assets": [
                "a-1.deb",
                "a-1.rpm",
                "b-1.deb",
                "b-1.rpm",
                "d-1.deb",
                "d-1.rpm",
            ],
        },
    ]
    releases_file = root / "releases.json"
    releases_file.write_text(json.dumps(releases), encoding="utf-8")
    manifest = root / "runners.json"
    manifest.write_text(
        json.dumps(
            {
                "schema": "strixd.runners.v1",
                "runners": [
                    {"id": "a"},
                    {"id": "b"},
                    {"id": "c"},
                    {"id": "d"},
                    {"id": "e"},
                ],
            }
        ),
        encoding="utf-8",
    )
    bin_dir = root / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(FAKE_GH, encoding="utf-8")
    gh.chmod(0o755)
    return releases_file, manifest, bin_dir


class SeedPagesPackagesTests(unittest.TestCase):
    def test_seeds_latest_complete_pair_per_target_skipping_matrix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            releases_file, manifest, bin_dir = _fixture(root)
            log = root / "gh.log"
            log.write_text("", encoding="utf-8")
            pkg_dir = root / "packages"
            env = {
                **os.environ,
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_RELEASES": str(releases_file),
                "FAKE_GH_LOG": str(log),
                "PKG_DIR": str(pkg_dir),
                "RUNNERS_JSON": str(manifest),
                "MATRIX_JSON": json.dumps([{"id": "b"}]),
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            result = subprocess.run(
                [sys.executable, str(SCRIPT)],
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                sorted(path.name for path in pkg_dir.iterdir()),
                [
                    "seed-a",
                    "seed-c",
                    "seed-d",
                    "seed-rocm-nightly-gfx1151",
                ],
            )
            self.assertEqual(
                sorted(path.name for path in (pkg_dir / "seed-a").iterdir()),
                ["a-1.deb", "a-1.rpm"],
            )
            self.assertEqual(
                sorted(path.name for path in (pkg_dir / "seed-c").iterdir()),
                ["c-1.deb", "c-1.x86_64.rpm"],
            )
            self.assertEqual(
                sorted(path.name for path in (pkg_dir / "seed-d").iterdir()),
                ["d-1.deb", "d-1.rpm"],
            )
            self.assertIn("seeded a package pair from nightly-old", result.stdout)
            self.assertIn("seeded c package pair from nightly-mid", result.stdout)
            self.assertIn("seeded d package pair from nightly-old", result.stdout)
            self.assertIn("seeded rocm-nightly-gfx1151", result.stdout)
            self.assertIn("no prior complete package pair found for e", result.stderr)
            calls = [json.loads(line) for line in log.read_text().splitlines()]
            self.assertTrue(any("--exclude-drafts" in call for call in calls))
            downloads = [call for call in calls if call[:2] == ["release", "download"]]
            self.assertTrue(
                all("nightly-draft" not in call for call in downloads),
                "draft releases must never be seeded",
            )
            self.assertFalse(
                any("nightly-new" in call for call in downloads),
                "c-2 (deb only) must not be selected",
            )

    def test_skips_gh_calls_when_every_target_is_in_matrix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, manifest, bin_dir = _fixture(root)
            releases_file = root / "releases.json"
            releases_file.write_text("[]", encoding="utf-8")
            log = root / "gh.log"
            log.write_text("", encoding="utf-8")
            pkg_dir = root / "packages"
            matrix = [
                {"id": "rocm-nightly-gfx1151"},
                {"id": "a"},
                {"id": "b"},
                {"id": "c"},
                {"id": "d"},
                {"id": "e"},
            ]
            result = subprocess.run(
                [sys.executable, str(SCRIPT)],
                env={
                    **os.environ,
                    "PATH": f"{bin_dir}:{os.environ['PATH']}",
                    "FAKE_RELEASES": str(releases_file),
                    "FAKE_GH_LOG": str(log),
                    "PKG_DIR": str(pkg_dir),
                    "RUNNERS_JSON": str(manifest),
                    "MATRIX_JSON": json.dumps(matrix),
                    "PYTHONDONTWRITEBYTECODE": "1",
                },
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("nothing to seed", result.stdout)
            self.assertEqual(log.read_text(), "")

    def test_missing_pkg_dir_fails(self) -> None:
        result = subprocess.run(
            [sys.executable, str(SCRIPT)],
            env={key: value for key, value in os.environ.items() if key != "PKG_DIR"},
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--pkg-dir", result.stderr)


if __name__ == "__main__":
    unittest.main()
