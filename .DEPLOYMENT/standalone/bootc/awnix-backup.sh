#!/bin/sh
# awnix-backup.sh — Client-side encrypted backup, recovery-key minting & restore drill (#058).
# Uses AES-256-CBC + PBKDF2 + SHA-256 manifest verification via standard OpenSSL + tar.
set -eu

mint_recovery_key() {
  key_file="${1:-/etc/aither/backup-recovery.key}"
  mkdir -p "$(dirname "$key_file")"
  umask 077
  openssl rand -base64 48 >"$key_file"
  chmod 600 "$key_file"
  echo "OK: minted recovery key at $key_file"
}

run_backup() {
  src_dir="$1"
  out_file="$2"
  key_file="$3"
  [ -d "$src_dir" ] || { echo "ERROR: source dir missing: $src_dir" >&2; return 1; }
  [ -r "$key_file" ] || { echo "ERROR: recovery key missing: $key_file" >&2; return 1; }
  mkdir -p "$(dirname "$out_file")"
  umask 077
  tar -czf - -C "$src_dir" . \
    | openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt -pass "file:${key_file}" -out "$out_file"
  sha256sum "$out_file" >"${out_file}.sha256"
  echo "OK: encrypted backup written to $out_file"
}

run_restore_drill() {
  enc_file="$1"
  key_file="$2"
  [ -f "$enc_file" ] || { echo "ERROR: archive missing: $enc_file" >&2; return 1; }
  [ -f "${enc_file}.sha256" ] && sha256sum -c "${enc_file}.sha256" >/dev/null
  drill_dir="$(mktemp -d)"
  trap 'rm -rf "$drill_dir"' EXIT
  openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -pass "file:${key_file}" -in "$enc_file" \
    | tar -xzf - -C "$drill_dir"
  count="$(find "$drill_dir" -type f | wc -l | tr -d ' ')"
  [ "$count" -gt 0 ] || { echo "ERROR: restore drill extracted 0 files" >&2; return 1; }
  echo "OK: restore drill verified (${count} files restored)"
}

self_test() {
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  mkdir -p "$tmp/data"
  echo "sovereign-backup-proof" >"$tmp/data/state.txt"
  mint_recovery_key "$tmp/recovery.key" >/dev/null
  run_backup "$tmp/data" "$tmp/snap.tar.gz.enc" "$tmp/recovery.key" >/dev/null
  run_restore_drill "$tmp/snap.tar.gz.enc" "$tmp/recovery.key" >/dev/null
  echo "SELF-TEST PASS: awnix-backup.sh"
}

case "${1:-}" in
  --self-test) self_test ;;
  --mint-key) mint_recovery_key "${2:-/etc/aither/backup-recovery.key}" ;;
  --backup) run_backup "$2" "$3" "$4" ;;
  --restore-drill) run_restore_drill "$2" "$3" ;;
  *)
    echo "Usage: $0 --self-test | --mint-key [KEY] | --backup SRC OUT KEY | --restore-drill ARCHIVE KEY" >&2
    exit 2
    ;;
esac
