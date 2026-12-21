#!/usr/bin/env bash
# Resolve the latest TheRock ROCm core tarball for a target GPU architecture
# from https://nightly.repo.amd.com/rocm/core/tarball/ (excluding -tests- archives).
set -euo pipefail

TARGET_ARCH="${1:-gfx1151}"
INDEX_URL="${ROCM_TARBALL_INDEX_URL:-https://nightly.repo.amd.com/rocm/core/tarball/}"

html="$(curl --proto '=https' --proto-redir '=https' --max-time 30 -fsSL "$INDEX_URL")"

# Extract the embedded JS `const files = [...]` array and select the newest
# non-test tarball matching therock-dist-linux-<arch>-<version>.tar.gz.
python3 -c '
import json
import re
import sys

arch = sys.argv[1]
index_url = sys.argv[2].rstrip("/") + "/"
html = sys.stdin.read()

match = re.search(r"const\s+files\s*=\s*(\[.*?\]);", html, re.S)
if not match:
    sys.stderr.write("ERROR: could not locate const files = [...] in AMD tarball index\n")
    sys.exit(1)

files = json.loads(match.group(1))
pattern = re.compile(rf"^therock-dist-linux-{re.escape(arch)}-(\d+\.\d+\.\d+[^/]*)\.tar\.gz$")

candidates = []
for entry in files:
    name = entry.get("name", "")
    if "-tests-" in name:
        continue
    m = pattern.match(name)
    if m:
        candidates.append((float(entry.get("mtime", 0.0)), name, m.group(1)))

if not candidates:
    sys.stderr.write(f"ERROR: no tarball found for arch={arch} at {index_url}\n")
    sys.exit(1)

candidates.sort(key=lambda item: (item[0], item[1]))
mtime, filename, version = candidates[-1]
print(json.dumps({
    "arch": arch,
    "version": version,
    "filename": filename,
    "url": f"{index_url}{filename}",
    "mtime": mtime,
}, indent=2))
' "$TARGET_ARCH" "$INDEX_URL" <<<"$html"
