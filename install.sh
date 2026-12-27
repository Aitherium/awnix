#!/bin/sh
# awnix install -- write a verified awnix base image to a named disk.
#
#   # x86_64 (writes a bootable Anaconda installer ISO to a USB stick or VM disk):
#   curl -fsSL https://raw.githubusercontent.com/Aitherium/awnix/main/install.sh \
#     | sudo sh -s -- --disk /dev/sdX --yes
#
#   # aarch64 (writes a bootable raw OS disk image directly to an SSD/NVMe):
#   curl -fsSL https://raw.githubusercontent.com/Aitherium/awnix/main/install.sh \
#     | sudo sh -s -- --disk /dev/sdX --yes
#
#   ... --token <enrollment-token>     echo this token in the post-boot mesh join command
#   ... --dry-run                      show every step, touch nothing
#   ... --sha256 <hex>                 expect THIS digest (for an image other than the pinned one)
#   ... --allow-nonremovable-iso       override the removable/USB guard for x86_64 installer ISOs
#   ... --self-test                    run offline internal checks and exit (touches no disk)
#
# WHAT IT DOES, in order and with nothing hidden:
#   1. reads this machine's architecture (aarch64 or x86_64) and refuses anything else
#   2. downloads the image for that architecture from its release:
#      - aarch64: bootable raw OS disk image (awnix-aarch64.raw.gz)
#      - x86_64:  bootable Anaconda installer ISO (awnix-x86_64.iso) for a removable USB stick
#   3. verifies the gzip integrity (arm64) AND the sha256 against the digest this script carries,
#      after checking that digest against the one the release publishes (when reachable)
#   4. writes it to the disk you NAME with dd, and syncs
#   5. prints the next steps: boot the USB installer (x86_64) or reboot into the disk (arm64),
#      then optionally run `awnix mesh join <token>`
#
# WHAT IT REFUSES, deliberately:
#   - no --disk, or a disk that is the running root, or a whole-disk name that does not
#     look like a block device: it stops. It never guesses a target.
#   - writing the x86_64 Anaconda installer ISO to an internal non-removable SSD unless
#     --allow-nonremovable-iso is passed: it stops.
#   - no --yes: it stops after step 3 having written nothing.
#   - a sha256 that does not match: it stops with the bytes discarded.
#   - a release whose published digest disagrees with the one pinned here: it stops.
#
# This ERASES the named disk. Every gate below exists on purpose.
set -eu

REL_BASE="${AWNIX_ARM64_BASE:-https://github.com/Aitherium/awnix/releases/download/awnix-arm64-2026.11.18}"
X86_BASE="${AWNIX_X86_BASE:-https://github.com/Aitherium/awnix/releases/download/awnix-iso-2026.12.25}"
# Default x86_64 pulls verified split parts directly from GitHub Release awnix-iso-2026.12.25
# (artifact.aitherium.com single-file mirror can lag releases). For a single-file mirror
# serving awnix-x86_64.iso, set AWNIX_X86_BASE=<url> AWNIX_X86_PARTS="".
X86_PARTS="${AWNIX_X86_PARTS-awnix-x86_64.iso.00.part awnix-x86_64.iso.01.part awnix-x86_64.iso.02.part}"
X86_SUMS="${AWNIX_X86_SUMS:-https://github.com/Aitherium/awnix/releases/download/awnix-iso-2026.12.25/SHA256SUMS}"
# Pinned SHA-256 digests matching the authoritative GitHub Releases above:
# - awnix-arm64-2026.11.18 (awnix-aarch64.raw.gz)
# - awnix-iso-2026.12.25   (assembled install.iso / awnix-x86_64.iso)
ARM64_SHA256="4acdf336945018a32e82c8bbd179a4737970e2898bd484dda09fe096e5ed4e15"
X86_SHA256="c1bee46aacc9d7f9e88612797ac7e366518af56006dba8c05cce7dde36ccf51b"
DISK=""; YES=0; DRY=0; TOKEN=""; WANT_SHA=""; ALLOW_NONREMOVABLE_ISO=0; SELF_TEST=0

say() { printf '%s\n' "awnix-install: $*" >&2; }
die() { printf '%s\n' "awnix-install: REFUSED: $*" >&2; exit 1; }

usage() {
  cat <<'EOF'
awnix install -- write a verified awnix base image to a named disk.

USAGE
  # x86_64 (writes a bootable Anaconda installer ISO to a removable USB stick or VM disk):
  curl -fsSL https://raw.githubusercontent.com/Aitherium/awnix/main/install.sh \
    | sudo sh -s -- --disk /dev/sdX --dry-run

  # aarch64 (writes a bootable raw OS disk image directly onto a target SSD):
  curl -fsSL https://raw.githubusercontent.com/Aitherium/awnix/main/install.sh \
    | sudo sh -s -- --disk /dev/nvme0n1 --dry-run

FLAGS
  --disk <path>              whole block device to erase and write (e.g. /dev/sdX,
                             /dev/nvme0n1, /dev/vda, /dev/xvda, /dev/disk/by-id/...)
  --yes                      actually write to --disk after verification (default: verify only)
  --dry-run                  show every step without downloading or writing
  --token <token>            include your enrollment token in the post-boot mesh join hint
  --sha256 <hex>             expect this 64-char lowercase SHA-256 instead of the pinned digest
  --allow-nonremovable-iso   allow flashing the x86_64 installer ISO to a non-removable disk
  --self-test                run offline internal checks (no network, no disk access)
  -h, --help                 show this help and exit

ARCHITECTURE DIFFERENCE
  - x86_64  downloads the bootable Anaconda installer ISO (awnix-iso-2026.12.25).
            Write it to a removable USB stick (refuses internal non-removable SSDs
            unless --allow-nonremovable-iso is passed), then boot that media to
            install awnix onto the machine's internal drive.
  - aarch64 downloads the gzipped raw OS disk image (awnix-arm64-2026.11.18).
            Write it directly onto the target OS SSD/NVMe and boot from it.

REFUSAL GATES
  - Missing --disk, non-block device, partition path, or the running root disk.
  - Non-removable disk for x86_64 installer ISO unless --allow-nonremovable-iso is set.
  - Missing --yes stops after verification with nothing written.
  - SHA-256 mismatch or disagreement with the release SHA256SUMS stops cleanly.

MIRROR OVERRIDES
  AWNIX_ARM64_BASE, AWNIX_X86_BASE, AWNIX_X86_PARTS (set to "" for single-file
  mirrors serving awnix-x86_64.iso), AWNIX_X86_SUMS.
EOF
}

is_whole_disk() {
  d="$1"
  case "$d" in
    /dev/disk/by-id/.|/dev/disk/by-id/..)
      return 1
      ;;
    /dev/disk/by-id/*)
      printf '%s' "$d" | grep -Eq '^/dev/disk/by-id/[^/]+$' || return 1
      printf '%s' "$d" | grep -Eq -- '-part[0-9]+$' && return 1
      # If the symlink resolves on this host, verify its target is also a whole disk.
      if [ -L "$d" ] || [ -e "$d" ]; then
        resolved="$(readlink -f "$d" 2>/dev/null || printf '%s' "$d")"
        [ "$resolved" = "$d" ] || is_whole_disk "$resolved" || return 1
      fi
      return 0
      ;;
    *)
      printf '%s' "$d" | grep -Eq '^/dev/((sd|vd|xvd)[a-z]{1,2}|nvme[0-9]+n[0-9]+|mmcblk[0-9]+)$'
      ;;
  esac
}

iso_target_ok() {
  _img="$1"; _rm="$2"; _tran="$3"; _allow="$4"
  if [ "${_img##*.}" = iso ] && [ "$_allow" != 1 ] && [ "$_rm" != 1 ] && [ "$_tran" != usb ]; then
    return 1
  fi
  return 0
}

parse_x86_sums() {
  awk '$2 !~ /(\.part[0-9]*$|\.[0-9]+\.part$)/ && $1 ~ /^[0-9a-f]{64}$/ { print $1; exit }'
}

write_cmd_preview() {
  img="$1"
  disk="$2"
  if [ "${img##*.}" = gz ]; then
    printf 'gunzip -c %s | dd of=%s bs=16M conv=fsync status=none' "$img" "$disk"
  else
    printf 'dd if=%s of=%s bs=16M conv=fsync status=none' "$img" "$disk"
  fi
}

self_test() {
  checks=0
  pass() { checks=$((checks + 1)); }
  fail() { printf '%s\n' "awnix-install: self-test FAIL: $*" >&2; exit 1; }

  for good in /dev/sda /dev/sdaa /dev/vda /dev/xvda /dev/xvdf /dev/nvme0n1 /dev/nvme10n1 /dev/nvme12n12 /dev/mmcblk0 /dev/mmcblk10 /dev/disk/by-id/usb-SanDisk_Ultra-0:0; do
    is_whole_disk "$good" && pass || fail "expected whole disk accepted: $good"
  done

  for bad in /dev/sda1 /dev/vda2 /dev/xvda1 /dev/nvme0n1p1 /dev/nvme10n1p2 /dev/mmcblk0p1 /dev/disk/by-id/nvme-Foo-part1 /dev/disk/by-id/foo/bar /dev/disk/by-id/. /dev/disk/by-id/.. /dev/loop0 /tmp/disk ""; do
    if is_whole_disk "$bad"; then
      fail "expected non-whole-disk rejected: $bad"
    else
      pass
    fi
  done

  # Verify iso_target_ok guards internal non-removable drives for x86_64 .iso.
  if iso_target_ok "awnix-x86_64.iso" 0 nvme 0; then
    fail "iso_target_ok accepted internal non-removable NVMe for .iso"
  else
    pass
  fi
  iso_target_ok "awnix-x86_64.iso" 1 usb 0 && pass || fail "iso_target_ok rejected removable USB for .iso"
  iso_target_ok "awnix-x86_64.iso" 0 usb 0 && pass || fail "iso_target_ok rejected USB transport for .iso"
  iso_target_ok "awnix-x86_64.iso" 0 nvme 1 && pass || fail "iso_target_ok rejected --allow-nonremovable-iso override"
  iso_target_ok "awnix-aarch64.raw.gz" 0 nvme 0 && pass || fail "iso_target_ok rejected internal NVMe for .raw.gz"

  # Verify parse_x86_sums skips .00.part and .part0 and selects the whole ISO digest.
  got="$(printf '%s\n' \
    'f0b5c122cdad41a79166c55f6d680e86d0dacb118c051c09b58205408db5781f  awnix-x86_64.iso.00.part' \
    '50ef38cbdbb4fb77a901d905605b3c54d82902e45d683c52d718d498233fb9bd  awnix-x86_64.iso.part0' \
    'c1bee46aacc9d7f9e88612797ac7e366518af56006dba8c05cce7dde36ccf51b  install.iso' \
    | parse_x86_sums)"
  [ "$got" = "$X86_SHA256" ] && pass || fail "parse_x86_sums returned '$got', expected '$X86_SHA256'"

  # Verify write_cmd_preview distinguishes .iso vs .raw.gz.
  iso_cmd="$(write_cmd_preview "awnix-x86_64.iso" "/dev/sdb")"
  case "$iso_cmd" in
    "dd if=awnix-x86_64.iso of=/dev/sdb"*) pass ;;
    *) fail "unexpected .iso dry-run preview: $iso_cmd" ;;
  esac
  case "$iso_cmd" in
    *gunzip*) fail ".iso dry-run preview must not include gunzip: $iso_cmd" ;;
    *) pass ;;
  esac

  gz_cmd="$(write_cmd_preview "awnix-aarch64.raw.gz" "/dev/nvme0n1")"
  case "$gz_cmd" in
    "gunzip -c awnix-aarch64.raw.gz | dd of=/dev/nvme0n1"*) pass ;;
    *) fail "unexpected .raw.gz dry-run preview: $gz_cmd" ;;
  esac

  printf '%s\n' "awnix-install: self-test OK ($checks checks)"
}

while [ $# -gt 0 ]; do
  case "$1" in
    --disk)
      [ $# -ge 2 ] && [ -n "$2" ] || die "--disk requires a device path (e.g. --disk /dev/sdX)"
      DISK="$2"; shift 2 ;;
    --token)
      [ $# -ge 2 ] && [ -n "$2" ] || die "--token requires an enrollment token"
      case "$2" in
        -*) die "--token requires an enrollment token (got flag '$2')" ;;
      esac
      TOKEN="$2"; shift 2 ;;
    --yes)                    YES=1; shift ;;
    --dry-run)                DRY=1; shift ;;
    --allow-nonremovable-iso) ALLOW_NONREMOVABLE_ISO=1; shift ;;
    --sha256)
      [ $# -ge 2 ] && [ -n "$2" ] || die "--sha256 requires a 64-character lowercase hex digest"
      WANT_SHA="$2"; shift 2 ;;
    --self-test)              SELF_TEST=1; shift ;;
    -h|--help)                usage; exit 0 ;;
    *) die "unknown argument '$1' (try --help)" ;;
  esac
done

if [ "$SELF_TEST" = 1 ]; then
  self_test
  exit 0
fi

# ── 1. architecture ────────────────────────────────────────────────────────────────
ARCH="$(uname -m)"
case "$ARCH" in
  aarch64|arm64) ARCH=arm64;  IMAGE="awnix-aarch64.raw.gz"; PARTS="disk.raw.gz.part0 disk.raw.gz.part1"; BASE="$REL_BASE"; PINNED="$ARM64_SHA256" ;;
  x86_64|amd64)  ARCH=x86_64; IMAGE="awnix-x86_64.iso";     PARTS="$X86_PARTS"; BASE="$X86_BASE"; PINNED="$X86_SHA256" ;;
  *) die "unsupported architecture '$ARCH' -- awnix ships aarch64 and x86_64" ;;
esac
say "architecture: $ARCH"
if [ -n "$WANT_SHA" ]; then
  printf '%s' "$WANT_SHA" | grep -Eq '^[0-9a-f]{64}$' || die "--sha256 must be 64 lowercase hex characters"
  EXPECT="$WANT_SHA"
else
  EXPECT="$PINNED"
fi
command -v sha256sum >/dev/null 2>&1 || die "sha256sum is not installed -- refusing to write an image it cannot verify"

# The digest the release itself publishes: the arm64 manifest's top-level sha256, the
# x86 SHA256SUMS line. Empty when it cannot be fetched (the pinned digest still holds).
published_sha() {
  case "$ARCH" in
    arm64)  curl -fsSL --max-time 30 "$BASE/$IMAGE.manifest.json" 2>/dev/null \
              | sed -n 's/^  "sha256": "\([0-9a-f]\{64\}\)".*/\1/p' | head -n 1 ;;
    x86_64) curl -fsSL --max-time 30 "$X86_SUMS" 2>/dev/null | parse_x86_sums ;;
  esac
}

# ── 2. the disk, named by you and never guessed ───────────────────────────────────
[ -n "$DISK" ] || die "no --disk given. Nothing was written. See --help."
is_whole_disk "$DISK" || die "'$DISK' does not look like a whole disk (e.g. /dev/sdX, /dev/nvme0n1, /dev/vda, /dev/xvda, /dev/disk/by-id/...). Partitions like /dev/nvme0n1p1 are refused on purpose"
[ -b "$DISK" ] || die "'$DISK' is not a block device"
ROOTDEV="$(findmnt -no SOURCE / 2>/dev/null || true)"
REAL_DISK="$(readlink -f "$DISK" 2>/dev/null || printf '%s' "$DISK")"
ROOT_REAL="$(readlink -f "$ROOTDEV" 2>/dev/null || printf '%s' "$ROOTDEV")"
ROOT_PK="$(lsblk -no PKNAME "$ROOTDEV" 2>/dev/null | head -n 1 || true)"
case "$ROOTDEV" in
  "$DISK"*) die "'$DISK' carries the running ROOT filesystem ($ROOTDEV) -- refusing to erase the machine I am running on" ;;
esac
case "$ROOT_REAL" in
  "$REAL_DISK"*) die "'$DISK' (resolved $REAL_DISK) carries the running ROOT filesystem ($ROOTDEV) -- refusing to erase the machine I am running on" ;;
esac
if [ -n "$ROOT_PK" ] && [ "$REAL_DISK" = "/dev/$ROOT_PK" ]; then
  die "'$DISK' (parent disk /dev/$ROOT_PK) carries the running ROOT filesystem ($ROOTDEV) -- refusing to erase the machine I am running on"
fi
if [ "${IMAGE##*.}" = iso ]; then
  RM="$(lsblk -dnro RM "$DISK" 2>/dev/null | head -n 1 | tr -d '[:space:]')"
  TRAN="$(lsblk -dnro TRAN "$DISK" 2>/dev/null | head -n 1 | tr -d '[:space:]')"
  if ! iso_target_ok "$IMAGE" "${RM:-0}" "${TRAN:-none}" "$ALLOW_NONREMOVABLE_ISO"; then
    die "'$DISK' is not removable/USB (RM=${RM:-0}, TRAN=${TRAN:-none}). $IMAGE is an interactive Anaconda installer ISO, not a raw OS disk image -- flashing it onto an internal SSD boots the installer instead of an installed OS (and Anaconda cannot install onto the disk it booted from). Use a removable USB stick (e.g. --disk /dev/sdX) or write-awnix-usb.sh, then boot from USB to install onto your SSD (pass --allow-nonremovable-iso to override)."
  fi
fi
SIZE_GB="$(lsblk -bdno SIZE "$DISK" 2>/dev/null | awk '{printf "%d", $1/1000/1000/1000}')"
[ "${SIZE_GB:-0}" -ge 12 ] || die "'$DISK' is ${SIZE_GB:-?} GB; awnix needs at least 12 GB"
say "target disk: $DISK (${SIZE_GB} GB) -- EVERYTHING ON IT WILL BE ERASED"
if [ "$ARCH" = x86_64 ]; then
  say "note: x86_64 image is a bootable Anaconda installer ISO (for a USB stick or VM), not a pre-installed root SSD image"
else
  say "note: aarch64 image is a bootable raw OS disk image (written directly to the target OS drive)"
fi

# ── 3. fetch + verify ─────────────────────────────────────────────────────────────
WORK="$(mktemp -d "${TMPDIR:-/tmp}/awnix-install.XXXXXX")" || die "failed to create temp workspace"
chmod 700 "$WORK"
trap 'rm -rf "$WORK"' EXIT
trap 'rm -rf "$WORK"; exit 130' INT
trap 'rm -rf "$WORK"; exit 143' TERM
if [ -n "$PARTS" ]; then
  : > "$WORK/$IMAGE"
  for p in $PARTS; do
    say "downloading $p"
    if [ "$DRY" = 1 ]; then say "(dry run) would fetch $BASE/$p"; continue; fi
    curl -fL --retry 3 -o "$WORK/$p" "$BASE/$p" || die "download failed: $BASE/$p"
    cat "$WORK/$p" >> "$WORK/$IMAGE"; rm -f "$WORK/$p"
  done
else
  say "downloading $IMAGE"
  [ "$DRY" = 1 ] && say "(dry run) would fetch $BASE/$IMAGE"
  [ "$DRY" = 1 ] || { curl -fL --retry 3 -o "$WORK/$IMAGE" "$BASE/$IMAGE" || die "download failed: $BASE/$IMAGE"; }
fi

if [ -z "$WANT_SHA" ]; then
  PUB="$(published_sha || true)"
  if [ -n "$PUB" ] && [ "$PUB" != "$EXPECT" ]; then
    die "the release now publishes sha256 $PUB but this script pins $EXPECT -- refusing until they agree"
  fi
  [ -n "$PUB" ] && say "release digest agrees with the pinned one" \
    || say "release digest not reachable; verifying against the pinned digest only"
fi
if [ "$DRY" = 0 ]; then
  if [ "${IMAGE##*.}" = gz ]; then
    gzip -t "$WORK/$IMAGE" || die "gzip integrity check FAILED -- bytes discarded"
    say "gzip integrity: OK"
  fi
  # From stdin: with a file NAME, sha256sum escapes a backslash in the path and prefixes
  # the line with one, and the digest no longer compares equal.
  SUM="$(sha256sum < "$WORK/$IMAGE" | cut -d' ' -f1)"
  [ "$SUM" = "$EXPECT" ] || die "sha256 MISMATCH: got $SUM, expected $EXPECT -- bytes discarded, nothing written"
  say "sha256: $SUM (matches)"
else
  say "(dry run) would require sha256 = $EXPECT"
fi

# ── 4. write ──────────────────────────────────────────────────────────────────────
if [ "$YES" != 1 ]; then
  say "nothing was written. Re-run with --yes to erase $DISK and install."
  exit 0
fi
if [ "$DRY" = 1 ]; then
  say "(dry run) would now run: $(write_cmd_preview "$IMAGE" "$DISK")"
  exit 0
fi
say "writing $IMAGE to $DISK -- this is the irreversible step"
if [ "${IMAGE##*.}" = gz ]; then
  gunzip -c "$WORK/$IMAGE" | dd of="$DISK" bs=16M conv=fsync status=none
else
  dd if="$WORK/$IMAGE" of="$DISK" bs=16M conv=fsync status=none
fi
sync
say "written and synced"

# ── 5. what is left for you ───────────────────────────────────────────────────────
say ""
say "done. Next, in this order:"
if [ "${IMAGE##*.}" = iso ]; then
  say "  1. boot the target machine from the USB stick you just wrote and let the installer write awnix to its internal disk"
  say "  2. once the installed box boots and first-boot setup completes, optionally join it to your mesh:"
else
  say "  1. reboot into the disk you just wrote"
  say "  2. once it boots, optionally join it to your mesh:"
fi
if [ -n "$TOKEN" ]; then
  say "       awnix mesh join $TOKEN"
  say "     (note: --token was not written into the verified image; run this command on first boot)"
else
  say "       awnix mesh join <enrollment-token>     (portal -> Connect a device)"
fi
say "  3. the node appears in the fabric with its GPU, CPU and arch recorded"
