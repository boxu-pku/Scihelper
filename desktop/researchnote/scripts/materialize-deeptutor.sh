#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
vendor_root="$project_root/backend/vendor/deeptutor_upstream"
upstream_url="https://github.com/HKUDS/DeepTutor.git"
expected_commit="b728354863540466f5410bec3530eb55a9fe0edc"
expected_backend_tree="d2e029bb2fc9c7f2494a648b6b6fde81452fe800"
expected_cli_tree="9c131116346827d6726e59369c31de6e58e43632"

if [[ -e "$vendor_root/deeptutor" || -e "$vendor_root/deeptutor_cli" ]]; then
  printf '%s\n' "DeepTutor source is already materialized; move it aside before repeating this audit operation." >&2
  exit 2
fi

checkout_dir="$(mktemp -d "${TMPDIR:-/tmp}/researchapp-deeptutor.XXXXXX")"
cleanup() {
  rm -rf "$checkout_dir"
}
trap cleanup EXIT

git clone --quiet --filter=blob:none --no-checkout "$upstream_url" "$checkout_dir"
git -C "$checkout_dir" fetch --quiet --depth 1 origin "$expected_commit"
actual_commit="$(git -C "$checkout_dir" rev-parse FETCH_HEAD^{commit})"
backend_tree="$(git -C "$checkout_dir" rev-parse "$actual_commit:deeptutor")"
cli_tree="$(git -C "$checkout_dir" rev-parse "$actual_commit:deeptutor_cli")"

if [[ "$actual_commit" != "$expected_commit" || "$backend_tree" != "$expected_backend_tree" || "$cli_tree" != "$expected_cli_tree" ]]; then
  printf '%s\n' "DeepTutor provenance verification failed; no source was extracted." >&2
  exit 3
fi

mkdir -p "$vendor_root"
git -C "$checkout_dir" archive "$actual_commit" deeptutor deeptutor_cli | tar -x -C "$vendor_root"
printf '{"commit":"%s","deeptutor_tree":"%s","deeptutor_cli_tree":"%s"}\n' \
  "$actual_commit" "$backend_tree" "$cli_tree" > "$vendor_root/.materialized.json"

printf '%s\n' "DeepTutor $actual_commit materialized and verified in $vendor_root"
