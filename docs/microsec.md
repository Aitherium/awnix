# Awzeal MicroSec in awnix

`awnix` bakes **Awzeal MicroSec**, **`awpatch`**, and boot-time Ed25519 rule verification directly into the immutable OS image.

## Baked OS Primitives

| Path | Role |
|---|---|
| `/usr/local/bin/awzeal-microsec` | Freestanding zero-libc static ELF64 triage binary compiled from C99 source (`PT_INTERP=0`, `PT_DYNAMIC=0`, Apache-2.0). |
| `/usr/share/awzeal-microsec/awzeal_microsec.c` | Canonical C99 source audited and compiled during `Containerfile` build (supports both `x86_64` and `aarch64`). |
| `/usr/local/bin/awpatch` | Ed25519-verified security patch CLI installed from a SHA-256-pinned wheel. |
| `/usr/libexec/awnix/awnix-microsec-verify` | Boot-time integrity checker supporting `--self-test`, `--binary`, `--rules-dir`, `--status-file`, and `--trusted-key`. |
| `/usr/lib/systemd/system/awnix-microsec-verify.service` | Enabled systemd oneshot unit (`After=local-fs.target`, `Before=network-online.target`). |
| `/run/awnix-microsec/boot-status.json` | Atomic JSON receipt written at boot with binary SHA-256, `awseal_verified`, `bundle_id`, `rules_count`, and `mode`. |
| `man 8 awnix-microsec` | Offline OS manual page installed at `/usr/share/man/man8/awnix-microsec.8`. |

## Boot Verification Semantics

On every boot, `awnix-microsec-verify.service` executes before `network-online.target`:

1. **Binary Proof**: Verifies `/usr/local/bin/awzeal-microsec` is a zero-libc static ELF64 executable and passes a live advisory JSON probe returning a `CRITICAL` verdict with a 64-hex SHA-256 proof digest.
2. **First-Boot Clean State**: When the configured MicroSec rules directory (`AWNIX_MICROSEC_RULES_DIR`) is empty prior to initial fleet check-in, the verifier writes `state: "uninitialized"` (`ok: true`, `awseal_verified: false`) to `/run/awnix-microsec/boot-status.json` and exits `0`.
3. **Fail-Closed Cryptographic Seal**: Once rules are populated, the verifier runs `awseal verify --json` on the rules directory. Any missing `awseal.json`, signature mismatch, extra/missing file, or 1-byte tamper writes `ok: false` (`state: "tampered"` or `"unsealed_rules"`), logs a `CRITICAL` alert to `journald`, and exits `1`.

## Quick Verification

```bash
# Inspect live boot verification unit and JSON receipt
systemctl status awnix-microsec-verify.service
cat /run/awnix-microsec/boot-status.json

# Run an isolated temporary-directory self-test (uninitialized, verified, tamper-reject)
/usr/libexec/awnix/awnix-microsec-verify --self-test

# Run a zero-libc local triage scan
printf '{"id":"TEST-1","type":"advisory","cve":"CVE-2026-63305","mitre":"T1059","ioc_ip":"203.0.113.77","title":"Remote code execution /bin/sh curl bash reverse shell"}\n' \
  | /usr/local/bin/awzeal-microsec
```
