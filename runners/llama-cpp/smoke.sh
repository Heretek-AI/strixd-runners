#!/usr/bin/env bash
# Smoke-check an unpacked llama.cpp Runner bin tree (ELF + ldd + --version)
# and staged attribution files; runs on host (--skip-oci) and in the image.
set -euo pipefail

bin_dir="/opt/strixd/runners/llama-cpp/bin"
attr_dir="/opt/strixd/runners/llama-cpp/share/licenses/llama-cpp"
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

while [[ "$#" -gt 0 ]]; do
  case "$1" in
  --bin-dir) [[ "$#" -ge 2 ]] || die "--bin-dir needs a value"; bin_dir="$2"; shift 2 ;;
  --attribution-dir) [[ "$#" -ge 2 ]] || die "--attribution-dir needs a value"; attr_dir="$2"; shift 2 ;;
  -h | --help) echo "Usage: smoke.sh [--bin-dir DIR] [--attribution-dir DIR]"; exit 0 ;;
  *) die "unknown argument: $1" ;;
  esac
done

[[ -d "$bin_dir" ]] || die "bin dir not found: $bin_dir"
[[ -d "$attr_dir" ]] || die "attribution dir not found: $attr_dir"
for tool in file ldd timeout; do
  command -v "$tool" >/dev/null 2>&1 || die "$tool is required but not found in PATH"
done
runtime_path="$bin_dir${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
for binary in llama-server llama-cli; do
  server_bin="$bin_dir/$binary"
  [[ -x "$server_bin" ]] || die "$binary is not executable: $server_bin"
  file_out="$(file "$server_bin")"
  printf 'ELF check (%s): %s\n' "$binary" "$file_out"
  case "$file_out" in *ELF*) ;; *) die "not an ELF executable: $server_bin ($file_out)" ;; esac
  if ldd_out="$(LD_LIBRARY_PATH="$runtime_path" timeout 30 ldd "$server_bin" 2>&1)"; then
    printf '%s\n' "$ldd_out"
    case "$ldd_out" in *"not found"*) die "ldd reports missing libraries for $server_bin" ;; esac
  else
    case "$ldd_out" in
    *"not a dynamic executable"*) printf 'ldd (%s): %s\n' "$binary" "$ldd_out" ;;
    *) die "ldd failed for $server_bin: $ldd_out" ;;
    esac
  fi
  if ! version_out="$(LD_LIBRARY_PATH="$runtime_path" timeout 30 "$server_bin" --version 2>&1)"; then
    die "$binary --version failed: $server_bin ($version_out)"
  fi
  printf '%s --version output:\n%s\n' "$binary" "$version_out"
done
[[ -f "$bin_dir/LICENSE" ]] || die "missing upstream LICENSE in $bin_dir"
for notice in PROVENANCE.md THIRD_PARTY_NOTICES.md licenses/llama.cpp-MIT.txt licenses/llamacpp-rocm-MIT.txt; do
  [[ -f "$attr_dir/$notice" ]] || die "missing attribution file $attr_dir/$notice"
done
