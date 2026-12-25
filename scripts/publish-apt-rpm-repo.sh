#!/usr/bin/env bash
# Generate APT and RPM repository metadata for a directory of
# .deb/.rpm packages (published to GitHub Pages by the nightly
# workflow; see docs/NOTES.md R6 for format decisions).
#
# Layout produced under OUT_DIR:
#   <out>/strixd-nightly.asc                 (GPG public key when signed)
#   <out>/apt/dists/nightly/InRelease        (GPG clearsigned Release
#                                             when APT_GPG_KEY_FILE is set;
#                                             unsigned fallback otherwise)
#   <out>/apt/dists/nightly/Release
#   <out>/apt/dists/nightly/Release.gpg      (detached signature when signed)
#   <out>/apt/dists/nightly/main/binary-amd64/Packages
#   <out>/apt/dists/nightly/main/binary-amd64/Packages.gz
#   <out>/apt/dists/nightly/main/binary-arm64/Packages[.gz]  (if any)
#   <out>/apt/pool/main/<id>/<filename>       (copies; per-target dirs
#                                             so same-basename packages
#                                             from distinct targets /
#                                             configurations survive)
#   <out>/rpm/repodata/repomd.xml
#   <out>/rpm/repodata/repomd.xml.asc        (detached signature when signed)
#   <out>/rpm/repodata/<hash>-primary.xml.gz
#   <out>/rpm/<id>/<filename>                (copies, per-target dirs)
# The <out> root also gets an index.html landing page.
#
# APT metadata: dpkg-scanpackages when available (dpkg-dev on
# ubuntu-24.04 CI); otherwise a python3-stdlib scanner that opens the
# ar archive and reads control.tar.* (works even without dpkg).
# Release file sums (SHA256 section) are computed with python3 stdlib
# so the file is consistent whichever scanner ran.
#
# RPM metadata: createrepo_c (or createrepo) when available — CI
# installs createrepo-c. Without it the script fails loudly with an
# install hint (a hand-rolled repomd/primary writer is a deep format
# to get wrong silently; see NOTES). This matches the "fail loudly"
# brief for the publisher.
#
# Usage: publish-apt-rpm-repo.sh [--pkg-dir <dir>] [--out-dir <dir>]
#                                [--help]
# Environment: PKG_DIR, OUT_DIR, APT_SUITE (default: nightly),
# APT_COMPONENT (default: main), REPO_DATE (default: now, UTC,
# RFC 2822 — override for reproducible local tests),
# APT_GPG_KEY_FILE (path to an ASCII-armored private signing key; when
# set, Release becomes a clearsigned InRelease + detached Release.gpg,
# repomd.xml gets repomd.xml.asc, and the public key is exported to
# <out>/strixd-nightly.asc), APT_GPG_PASSPHRASE_FILE (optional
# passphrase file for a protected key).
set -euo pipefail

PKG_DIR="${PKG_DIR:-}"
OUT_DIR="${OUT_DIR:-}"
APT_SUITE="${APT_SUITE:-nightly}"
APT_COMPONENT="${APT_COMPONENT:-main}"
REPO_DATE="${REPO_DATE:-}"
APT_GPG_KEY_FILE="${APT_GPG_KEY_FILE:-}"
APT_GPG_PASSPHRASE_FILE="${APT_GPG_PASSPHRASE_FILE:-}"
INSTALL_SCRIPT="${INSTALL_SCRIPT:-}"
INSTALL_VERSION="${INSTALL_VERSION:-local}"

usage() {
  cat <<'EOF'
Usage: publish-apt-rpm-repo.sh [--pkg-dir <dir>] [--out-dir <dir>] [--help]

Generates APT (Packages[.gz] + Release) and RPM (repodata) metadata
for all .deb/.rpm files under --pkg-dir into --out-dir.

Environment: PKG_DIR, OUT_DIR, APT_SUITE (default: nightly),
APT_COMPONENT (default: main), REPO_DATE (override Date header),
APT_GPG_KEY_FILE (private signing key; enables signed APT/RPM metadata),
APT_GPG_PASSPHRASE_FILE (optional passphrase file),
INSTALL_SCRIPT (optional install.sh copied to install.sh and
install-<INSTALL_VERSION>.sh and detached-signed as .asc; requires a
signing key), INSTALL_VERSION (default: local).
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
  --pkg-dir)
    [ "$#" -ge 2 ] || {
      echo "ERROR: --pkg-dir requires a value" >&2; exit 2
    }
    PKG_DIR="$2"
    shift 2
    ;;
  --out-dir)
    [ "$#" -ge 2 ] || {
      echo "ERROR: --out-dir requires a value" >&2; exit 2
    }
    OUT_DIR="$2"
    shift 2
    ;;
  -h | --help)
    usage
    exit 0
    ;;
  *)
    echo "ERROR: unknown argument: $1" >&2
    usage >&2
    exit 2
    ;;
  esac
done

die() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

command -v python3 >/dev/null 2>&1 || die "python3 is required but not found in PATH"
[ -n "$PKG_DIR" ] || die "--pkg-dir (or PKG_DIR) is required"
[ -n "$OUT_DIR" ] || die "--out-dir (or OUT_DIR) is required"
[ -d "$PKG_DIR" ] || die "package directory not found: $PKG_DIR"

PKG_DIR="$(cd -- "$PKG_DIR" && pwd)"

deb_count="$(find "$PKG_DIR" -type f -name '*.deb' | wc -l | tr -d ' ')"
rpm_count="$(find "$PKG_DIR" -type f -name '*.rpm' | wc -l | tr -d ' ')"
[ "$deb_count" -gt 0 ] || die "no .deb packages found under $PKG_DIR"
[ "$rpm_count" -gt 0 ] || die "no .rpm packages found under $PKG_DIR"

# --- RPM metadata (createrepo_c preferred; fail loudly without it) ---
# Resolve the tool BEFORE creating any output, so a missing tool
# leaves no partial tree behind.
createrepo_bin=""
if command -v createrepo_c >/dev/null 2>&1; then
  createrepo_bin="createrepo_c"
elif command -v createrepo >/dev/null 2>&1; then
  createrepo_bin="createrepo"
else
  die "neither createrepo_c nor createrepo found in PATH; install createrepo-c (e.g. 'sudo apt-get install -y createrepo-c') and re-run"
fi

if [[ -n "$INSTALL_SCRIPT" ]]; then
  [[ -f "$INSTALL_SCRIPT" ]] || die "INSTALL_SCRIPT not found: $INSTALL_SCRIPT"
  [[ -n "$APT_GPG_KEY_FILE" ]] || die "INSTALL_SCRIPT requires APT_GPG_KEY_FILE for signatures"
  case "$INSTALL_VERSION" in
    *[!A-Za-z0-9._-]* | "")
      die "INSTALL_VERSION must match [A-Za-z0-9._-]+: $INSTALL_VERSION"
      ;;
    *) ;;
  esac
fi

gpg_bin=""
gpg_home=""
gpg_fpr=""
if [[ -n "$APT_GPG_KEY_FILE" ]]; then
  [[ -f "$APT_GPG_KEY_FILE" ]] || die "APT_GPG_KEY_FILE not found: $APT_GPG_KEY_FILE"
  if [[ -n "$APT_GPG_PASSPHRASE_FILE" ]] && [[ ! -f "$APT_GPG_PASSPHRASE_FILE" ]]; then
    die "APT_GPG_PASSPHRASE_FILE not found: $APT_GPG_PASSPHRASE_FILE"
  fi
  command -v gpg >/dev/null 2>&1 || die "gpg is required when APT_GPG_KEY_FILE is set"
  gpg_bin="$(command -v gpg)"
  gpg_home="$(mktemp -d)"
  chmod 700 "$gpg_home"
  trap 'if [ -n "$gpg_home" ]; then rm -rf "$gpg_home"; fi' EXIT
  GNUPGHOME="$gpg_home" "$gpg_bin" --batch --quiet --import "$APT_GPG_KEY_FILE" \
    || die "failed to import signing key from $APT_GPG_KEY_FILE"
  gpg_fpr="$(GNUPGHOME="$gpg_home" "$gpg_bin" --batch --with-colons --list-secret-keys 2>/dev/null \
    | awk -F: '$1 == "fpr" { print $10; exit }')"
  [[ -n "$gpg_fpr" ]] || die "no secret signing key found in $APT_GPG_KEY_FILE"
fi

gpg_sign() {
  local -a args=(--batch --yes --no-tty --pinentry-mode loopback --local-user "$gpg_fpr" --digest-algo SHA256)
  if [ -n "$APT_GPG_PASSPHRASE_FILE" ]; then
    args+=(--passphrase-file "$APT_GPG_PASSPHRASE_FILE")
  fi
  GNUPGHOME="$gpg_home" "$gpg_bin" "${args[@]}" "$@"
}

mkdir -p "$OUT_DIR"
OUT_DIR="$(cd -- "$OUT_DIR" && pwd)"

# Stage packages per target directory (parent dir name of the file):
# distinct configurations of one Engine share nfpm name/version/arch
# (identical basenames), so a flat copy would silently overwrite.
# Deterministic order via sort -z.
stage_packages() {
  # $1 = extension (deb|rpm), $2 = destination root
  local ext="$1" dest_root="$2" pkg rel target
  while IFS= read -r -d '' pkg; do
    rel="${pkg#"$PKG_DIR"/}"
    target="$(dirname -- "$rel")"
    mkdir -p "$dest_root/$target"
    cp -- "$pkg" "$dest_root/$target/"
  done < <(find "$PKG_DIR" -type f -name "*.$ext" -print0 | sort -z)
}

RPM_OUT="$OUT_DIR/rpm"
mkdir -p "$RPM_OUT"
stage_packages rpm "$RPM_OUT"

"$createrepo_bin" --quiet "$RPM_OUT"
[ -f "$RPM_OUT/repodata/repomd.xml" ] || die "createrepo did not produce repodata/repomd.xml under $RPM_OUT"
if [ -n "$APT_GPG_KEY_FILE" ]; then
  gpg_sign --armor --detach-sign --output "$RPM_OUT/repodata/repomd.xml.asc" "$RPM_OUT/repodata/repomd.xml"
fi

# --- APT metadata ---
APT_OUT="$OUT_DIR/apt"
POOL="$APT_OUT/pool/$APT_COMPONENT"
mkdir -p "$POOL"
stage_packages deb "$POOL"

# Scan from the apt root over pool/ so Filename: paths come out as
# pool/<component>/<target>/<file> (relative to the apt root, which
# is what apt clients resolve against the repository URL).
scan_debs() {
  # $1 = architecture directory name (e.g. amd64, arm64)
  local arch="$1"
  if [ -z "$(find "$POOL" -type f -name "*_${arch}.deb" -print0 | head -c 1)" ]; then
    return 1
  fi
  if command -v dpkg-scanpackages >/dev/null 2>&1; then
    (cd "$APT_OUT" && dpkg-scanpackages --arch "$arch" --multiversion "pool/$APT_COMPONENT" 2>/dev/null)
  else
    python3 - "$APT_OUT" "$arch" <<'PYEOF'
import hashlib
import io
import os
import sys
import tarfile

apt_root, arch = sys.argv[1], sys.argv[2]
pool_root = os.path.join(apt_root, "pool")


def read_control(path):
    with open(path, "rb") as fh:
        data = fh.read()
    if data[:8] != b"!<arch>\n":
        raise ValueError("not an ar archive")
    off = 8
    control = None
    while off + 60 <= len(data):
        header = data[off : off + 60]
        name = header[0:16].decode("ascii", "replace").strip().rstrip("/")
        try:
            size = int(header[48:58].decode("ascii").strip())
        except ValueError:
            break
        body = data[off + 60 : off + 60 + size]
        if name.startswith("control.tar"):
            control = body
        off += 60 + size + (size % 2)
    if control is None:
        raise ValueError("no control.tar member")
    with tarfile.open(fileobj=io.BytesIO(control), mode="r:*") as tf:
        for member in tf.getmembers():
            if member.isfile() and member.name in ("./control", "control"):
                return tf.extractfile(member).read().decode("utf-8", "replace")
    raise ValueError("no control member in control.tar")


entries = []
for root, _dirs, files in os.walk(pool_root):
    for fname in sorted(files):
        if not fname.endswith(".deb"):
            continue
        path = os.path.join(root, fname)
        rel = os.path.relpath(path, apt_root)
        try:
            stanza = read_control(path)
        except Exception as exc:  # noqa: BLE001 - report and skip loudly
            print(f"WARN: cannot read control from {rel}: {exc}", file=sys.stderr)
            continue
        fields = {}
        for line in stanza.splitlines():
            if ": " in line and line[0] not in " \t":
                key, _, value = line.partition(": ")
                fields[key.strip().lower()] = value.strip()
        if fields.get("architecture") != arch:
            continue
        data = open(path, "rb").read()
        out = [f"{k.title()}: {v}" for k, v in fields.items()]
        out.append(f"Filename: {rel}")
        out.append(f"Size: {len(data)}")
        out.append(f"MD5sum: {hashlib.md5(data).hexdigest()}")
        out.append(f"SHA256: {hashlib.sha256(data).hexdigest()}")
        out.append("")
        entries.append("\n".join(out))
sys.stdout.write("\n".join(entries))
PYEOF
  fi
}

if [ -z "$REPO_DATE" ]; then
  REPO_DATE="$(date -u '+%a, %d %b %Y %H:%M:%S UTC')"
fi

DIST_DIR="$APT_OUT/dists/$APT_SUITE"
mkdir -p "$DIST_DIR"

arch_list=""
for arch in amd64 arm64; do
  if scan_debs "$arch" >"$DIST_DIR/.Packages.$arch.tmp" && [ -s "$DIST_DIR/.Packages.$arch.tmp" ]; then
    comp_dir="$DIST_DIR/$APT_COMPONENT/binary-$arch"
    mkdir -p "$comp_dir"
    mv "$DIST_DIR/.Packages.$arch.tmp" "$comp_dir/Packages"
    gzip -9n -c "$comp_dir/Packages" >"$comp_dir/Packages.gz"
    arch_list="${arch_list:+$arch_list }$arch"
  else
    rm -f "$DIST_DIR/.Packages.$arch.tmp"
  fi
done
[ -n "$arch_list" ] || die "no .deb packages could be scanned for any architecture"

# Release file with SHA256 section (python3 stdlib; deterministic
# ordering: paths sorted, fixed header order after Date).
RELEASE="$DIST_DIR/Release"
{
  printf 'Origin: Heretek-AI\n'
  printf 'Label: strixd-nightly\n'
  printf 'Suite: %s\n' "$APT_SUITE"
  printf 'Codename: %s\n' "$APT_SUITE"
  printf 'Date: %s\n' "$REPO_DATE"
  printf 'Architectures: %s\n' "$arch_list"
  printf 'Components: %s\n' "$APT_COMPONENT"
  printf 'Acquire-By-Hash: yes\n'
  printf 'Description: strixd nightly runners (apt repo generated by publish-apt-rpm-repo.sh)\n'
} >"$RELEASE"

python3 - "$DIST_DIR" >>"$RELEASE" <<'PYEOF'
import hashlib
import os
import sys

dist_dir = sys.argv[1]
paths = []
for root, _dirs, files in os.walk(dist_dir):
    for name in files:
        full = os.path.join(root, name)
        rel = os.path.relpath(full, dist_dir)
        if rel in ("Release", "InRelease"):
            continue
        paths.append(rel)
paths.sort()
print("SHA256:")
for rel in paths:
    full = os.path.join(dist_dir, rel)
    digest = hashlib.sha256()
    with open(full, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    print(f" {digest.hexdigest()} {os.path.getsize(full):>16} {rel}")
PYEOF

if [[ -n "$INSTALL_SCRIPT" ]]; then
  install -m 0644 "$INSTALL_SCRIPT" "$OUT_DIR/install.sh"
  gpg_sign --armor --detach-sign --output "$OUT_DIR/install.sh.asc" "$OUT_DIR/install.sh"
  versioned_install="$OUT_DIR/install-$INSTALL_VERSION.sh"
  install -m 0644 "$INSTALL_SCRIPT" "$versioned_install"
  gpg_sign --armor --detach-sign --output "$versioned_install.asc" "$versioned_install"
fi

if [ -n "$APT_GPG_KEY_FILE" ]; then
  # Signed repository: InRelease is the clearsigned Release (what
  # modern apt consumes), Release.gpg the detached signature for
  # older clients, and the public key is published at the repo root.
  gpg_sign --clearsign --output "$DIST_DIR/InRelease" "$RELEASE"
  gpg_sign --armor --detach-sign --output "$DIST_DIR/Release.gpg" "$RELEASE"
  GNUPGHOME="$gpg_home" "$gpg_bin" --batch --armor --export "$gpg_fpr" \
    > "$OUT_DIR/strixd-nightly.asc"
  chmod 0644 "$OUT_DIR/strixd-nightly.asc"
else
  # Unsigned fallback (local/tests without a signing key): InRelease is
  # the unsigned twin of Release. Plain apt REJECTS this ("not signed");
  # clients must opt in with [trusted=yes] until a key is configured.
  cp -f "$RELEASE" "$DIST_DIR/InRelease"
fi

# Landing page (deterministic; no timestamps beyond REPO_DATE).
if [ -n "$APT_GPG_KEY_FILE" ]; then
  cat >"$OUT_DIR/index.html" <<EOF
<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>strixd nightly repository</title></head>
<body>
<h1>strixd nightly repository</h1>
<p>Generated: $REPO_DATE</p>
<p>APT (GPG-signed; signing key fingerprint <code>$gpg_fpr</code>):</p>
<pre>
sudo install -d -m 0755 /etc/apt/keyrings
curl -fsSL https://heretek-ai.github.io/strixd-runners/strixd-nightly.asc | sudo gpg --dearmor -o /etc/apt/keyrings/strixd-nightly.gpg
echo "deb [signed-by=/etc/apt/keyrings/strixd-nightly.gpg] https://heretek-ai.github.io/strixd-runners/apt nightly main" | sudo tee /etc/apt/sources.list.d/strixd.list
</pre>
<p>Signed bootstrap (<a href="install.sh">install.sh</a>,
<a href="install.sh.asc">install.sh.asc</a>;
versioned copy <a href="install-$INSTALL_VERSION.sh">install-$INSTALL_VERSION.sh</a>):</p>
<pre>
curl -fsSL https://heretek-ai.github.io/strixd-runners/install.sh | sudo bash
</pre>
<p>Verify before executing: check the key fingerprint is <code>$gpg_fpr</code>,
verify <code>install.sh.asc</code> against <code>install.sh</code> with that key,
then run <code>sudo bash install.sh</code>.</p>
<p>RPM (signed repomd metadata at <code>repodata/repomd.xml.asc</code>):</p>
<pre>
[strixd-nightly]
name=strixd nightly
baseurl=https://heretek-ai.github.io/strixd-runners/rpm/
enabled=1
gpgcheck=0
repo_gpgcheck=1
gpgkey=https://heretek-ai.github.io/strixd-runners/strixd-nightly.asc
</pre>
</body>
</html>
EOF
else
  cat >"$OUT_DIR/index.html" <<EOF
<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>strixd nightly repository</title></head>
<body>
<h1>strixd nightly repository</h1>
<p>Generated: $REPO_DATE</p>
<p>APT (unsigned nightly repo; plain apt rejects it, opt in explicitly):
<code>deb [trusted=yes] https://heretek-ai.github.io/strixd-runners/apt nightly main</code></p>
<p>RPM: <code>https://heretek-ai.github.io/strixd-runners/rpm/</code></p>
</body>
</html>
EOF
fi

if [ -n "$APT_GPG_KEY_FILE" ]; then
  printf 'APT/RPM metadata signed with key %s\n' "$gpg_fpr"
else
  printf 'WARNING: APT_GPG_KEY_FILE not set; generated UNSIGNED APT/RPM metadata\n' >&2
fi
printf 'APT repo written to %s (suite=%s, arch=%s)\n' "$APT_OUT" "$APT_SUITE" "$arch_list"
printf 'RPM repo written to %s (createrepo: %s)\n' "$RPM_OUT" "$createrepo_bin"
