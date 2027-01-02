#!/bin/sh
# awnix install -- put awnix (or Aither HearthOS) on THIS machine, verified, in one command.
#
#   curl -fsSL https://raw.githubusercontent.com/Aitherium/awnix/main/install.sh -o awnix-install.sh
#   sudo sh awnix-install.sh --disk /dev/sdX --yes
#
#   ... --edition base|hearthos|homeos select x86_64 ISO edition (default: base; hearthos/homeos = Aither HearthOS)
#   ... --token <enrollment-token>     echo this token in the post-boot mesh join command
#   ... --dry-run                      show every step, touch nothing
#   ... --sha256 <hex>                 expect THIS digest (for an image other than the pinned one)
#   ... --allow-nonremovable-iso       override the removable/USB guard for x86_64 installer ISOs
#   ... --self-test                    run pure self-checks without touching any disk
#
# WHAT IT DOES, in order and with nothing hidden:
#   1. reads this machine's architecture (aarch64 or x86_64) and refuses anything else
#   2. downloads the image for that architecture from its release:
#      - aarch64: bootable raw OS disk image (awnix-aarch64.raw.gz)
#      - x86_64:  bootable Anaconda installer ISO (awnix-x86_64.iso or awnix-homeos-x86_64.iso)
#                 for a removable USB stick
#   3. verifies the gzip integrity (arm64) AND the sha256 against the digest this script carries,
#      after checking that digest against the one the release publishes (when reachable)
#   4. writes it to the disk you NAME with dd, and syncs
#   5. prints the next steps: boot the USB installer (x86_64) or reboot into the disk (arm64),
#      then run `awnix mesh join <token>`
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
# Download locations are overridable for a mirror: AWNIX_ARM64_BASE, AWNIX_X86_BASE,
# AWNIX_X86_SUMS, AWNIX_HOMEOS_X86_SUMS. The pinned digests are not: a mirror must serve
# the same bytes.
#
# This ERASES the named disk. That is the point, and it is why every gate above exists.
set -eu

REL_BASE="${AWNIX_ARM64_BASE:-https://github.com/Aitherium/awnix/releases/download/awnix-arm64-2026.11.18}"
X86_BASE="${AWNIX_X86_BASE:-https://artifact.aitherium.com}"
X86_SUMS="${AWNIX_X86_SUMS:-https://github.com/Aitherium/awnix/releases/download/awnix-iso-2027.01.01/SHA256SUMS}"
HOMEOS_X86_SUMS="${AWNIX_HOMEOS_X86_SUMS:-https://github.com/Aitherium/awnix/releases/download/awnix-iso-homeos-2027.01.01/SHA256SUMS}"
# The assembled image each release published (manifest / SHA256SUMS of those tags).
# The base ISO served at artifact.aitherium.com/awnix-x86_64.iso is PROXIED live from
# this release's parts, so this pin must move WITH the awrtifact spec pin
# (.DEPLOYMENT/workers/awrtifact/awrtifact.yaml, id awnix-iso-base). AW011 fails when
# either lags the newest awnix-iso-<date> release; a mismatch here makes this script
# refuse ("the release now publishes X but this script pins Y") -- loudly, by design.
ARM64_SHA256="4acdf336945018a32e82c8bbd179a4737970e2898bd484dda09fe096e5ed4e15"
X86_SHA256="407c0cda59b190c7e1cd174bf7ea9cf40f681c520ee110df5e9e0ac3dd9d9322"
HOMEOS_X86_SHA256="f2bd9f30799ae16026c3d0c79fac7406ad4e4a21ed1d391da3ac48a890f71a28"
DISK=""; EDITION="base"; YES=0; DRY=0; TOKEN=""; WANT_SHA=""; ALLOW_NONREMOVABLE_ISO=0; SELF_TEST=0

say() { printf '%s\n' "awnix-install: $*" >&2; }
die() { printf '%s\n' "awnix-install: REFUSED: $*" >&2; exit 1; }

usage() {
  cat <<'USAGE'
awnix install -- flash a verified awnix or Aither HearthOS image to a target disk or USB stick.

  curl -fsSL https://raw.githubusercontent.com/Aitherium/awnix/main/install.sh -o awnix-install.sh
  sudo sh awnix-install.sh --disk /dev/sdX --yes

Options:
  --disk DEV                       target whole-disk block device (never guessed)
  --variant VAR                    x86_64 variant: base|hearthos|homeos|ai|full|ai-full (alias for --edition)
  --edition base|hearthos|homeos   x86_64 ISO edition: base (awnix-x86_64.iso, default)
                                   or hearthos/homeos (awnix-homeos-x86_64.iso, Aither HearthOS)
  --yes                      confirm erasing DEV (without --yes, stops after verify)
  --dry-run                  show every step, touch nothing
  --sha256 HEX               expect THIS 64-char sha256 (for an image other than the pin)
  --token TOKEN              echo TOKEN in the post-boot `awnix mesh join` reminder
                             (not written into the verified image)
  --allow-nonremovable-iso   allow flashing the x86_64 installer ISO to a non-removable disk
  --self-test                run pure unit checks of safety guards and exit
  -h, --help                 show this help text

Image behavior by architecture:
  aarch64 / arm64  writes the bootable raw OS disk image (awnix-aarch64.raw.gz)
  x86_64 / amd64   writes the bootable Anaconda installer ISO (awnix-x86_64.iso
                   or awnix-homeos-x86_64.iso) to a removable USB stick; refuses
                   internal non-removable SSDs unless --allow-nonremovable-iso is passed.
USAGE
}

whole_disk_ok() {
  printf '%s' "$1" | grep -Eq '^/dev/(sd[a-z]+|vd[a-z]+|xvd[a-z]+|nvme[0-9]+n[0-9]+|mmcblk[0-9]+)$'
}

iso_target_ok() {
  _img="$1"; _rm="$2"; _tran="$3"; _allow="$4"
  if [ "${_img##*.}" = iso ] && [ "$_allow" != 1 ] && [ "$_rm" != 1 ] && [ "$_tran" != usb ]; then
    return 1
  fi
  return 0
}

is_resumable_curl_rc() {
  case "$1" in
    18|28|56) return 0 ;;
    *) return 1 ;;
  esac
}

# Run a resumable download up to _max attempts using _fetch_fn(url, dest).
# Captures the real non-zero exit code via `cmd || _rc=$?` (in POSIX sh, `$?`
# after `if cmd; then ... fi` is always 0, which would falsely abort resume).
download_with_resume() {
  _fetch_fn="$1"; _url="$2"; _dest="$3"; _max="${4:-6}"; _delay="${5:-2}"
  _attempt=1
  while [ "$_attempt" -le "$_max" ]; do
    _rc=0
    "$_fetch_fn" "$_url" "$_dest" || _rc=$?
    if [ "$_rc" -eq 0 ]; then
      return 0
    fi
    is_resumable_curl_rc "$_rc" || return "$_rc"
    if [ "$_attempt" -ge "$_max" ]; then
      return "$_rc"
    fi
    say "transfer interrupted (curl $_rc), resuming (attempt $((_attempt + 1))/$_max)..."
    _attempt=$((_attempt + 1))
    [ "$_delay" -gt 0 ] && sleep "$_delay"
  done
  return 1
}

_curl_range_fetch() {
  curl -fL -C - --retry 3 -o "$2" "$1"
}

resolve_x86_edition() {
  case "$1" in
    base)
      IMAGE="awnix-x86_64.iso"
      ACTIVE_X86_SUMS="$X86_SUMS"
      PINNED="$X86_SHA256"
      ;;
    homeos|hearthos)
      IMAGE="awnix-homeos-x86_64.iso"
      ACTIVE_X86_SUMS="$HOMEOS_X86_SUMS"
      PINNED="$HOMEOS_X86_SHA256"
      ;;
    *)
      return 1
      ;;
  esac
}

dry_run_write_cmd() {
  _img="$1"; _disk="$2"
  if [ "${_img##*.}" = gz ]; then
    printf 'gunzip -c %s | dd of=%s bs=16M conv=fsync status=none\n' "$_img" "$_disk"
  else
    printf 'dd if=%s of=%s bs=16M conv=fsync status=none\n' "$_img" "$_disk"
  fi
}

self_test() {
  _checks=0
  for _d in /dev/sda /dev/sdaa /dev/vda /dev/xvda /dev/nvme0n1 /dev/nvme10n12 /dev/mmcblk0 /dev/mmcblk10; do
    whole_disk_ok "$_d" || die "self-test: whole_disk_ok rejected valid whole disk $_d"
    _checks=$((_checks + 1))
  done
  for _d in /dev/sda1 /dev/nvme0n1p1 /dev/xvda1 /dev/mmcblk0p1 /dev/loop0 /tmp/fake; do
    if whole_disk_ok "$_d"; then
      die "self-test: whole_disk_ok accepted non-whole-disk $_d"
    fi
    _checks=$((_checks + 1))
  done
  if iso_target_ok "awnix-x86_64.iso" 0 nvme 0; then
    die "self-test: iso_target_ok accepted internal non-removable NVMe for .iso"
  fi
  _checks=$((_checks + 1))
  iso_target_ok "awnix-x86_64.iso" 1 usb 0 || die "self-test: iso_target_ok rejected removable USB for .iso"
  _checks=$((_checks + 1))
  iso_target_ok "awnix-x86_64.iso" 0 usb 0 || die "self-test: iso_target_ok rejected USB transport for .iso"
  _checks=$((_checks + 1))
  iso_target_ok "awnix-x86_64.iso" 0 nvme 1 || die "self-test: iso_target_ok rejected --allow-nonremovable-iso override"
  _checks=$((_checks + 1))
  iso_target_ok "awnix-aarch64.raw.gz" 0 nvme 0 || die "self-test: iso_target_ok rejected internal NVMe for .raw.gz"
  _checks=$((_checks + 1))
  _iso_cmd="$(dry_run_write_cmd "awnix-x86_64.iso" "/dev/sdb")"
  case "$_iso_cmd" in
    *gunzip*) die "self-test: dry_run_write_cmd used gunzip for .iso: $_iso_cmd" ;;
    "dd if=awnix-x86_64.iso of=/dev/sdb "*) _checks=$((_checks + 1)) ;;
    *) die "self-test: unexpected dry_run_write_cmd for .iso: $_iso_cmd" ;;
  esac
  _gz_cmd="$(dry_run_write_cmd "awnix-aarch64.raw.gz" "/dev/nvme0n1")"
  case "$_gz_cmd" in
    "gunzip -c awnix-aarch64.raw.gz | dd of=/dev/nvme0n1 "*) _checks=$((_checks + 1)) ;;
    *) die "self-test: unexpected dry_run_write_cmd for .raw.gz: $_gz_cmd" ;;
  esac
  for _rc_ok in 18 28 56; do
    is_resumable_curl_rc "$_rc_ok" || die "self-test: is_resumable_curl_rc rejected $_rc_ok"
    _checks=$((_checks + 1))
  done
  for _rc_bad in 0 6 7 22; do
    if is_resumable_curl_rc "$_rc_bad"; then
      die "self-test: is_resumable_curl_rc accepted non-resumable $_rc_bad"
    fi
    _checks=$((_checks + 1))
  done
  _st_n=0
  _st_resume_fn() {
    _st_n=$((_st_n + 1))
    [ "$_st_n" -lt 3 ] && return 18
    return 0
  }
  download_with_resume _st_resume_fn "selftest://awnix-resume-fixture" "/dev/null" 6 0 2>/dev/null \
    || die "self-test: download_with_resume did not recover from exit 18"
  [ "$_st_n" -eq 3 ] || die "self-test: expected 3 attempts on exit 18 resume, got $_st_n"
  _checks=$((_checks + 1))
  _st_fatal_fn() { return 22; }
  _st_fatal_rc=0
  download_with_resume _st_fatal_fn "selftest://awnix-resume-fixture" "/dev/null" 6 0 2>/dev/null || _st_fatal_rc=$?
  [ "$_st_fatal_rc" -eq 22 ] || die "self-test: expected fatal rc 22, got $_st_fatal_rc"
  _checks=$((_checks + 1))
  resolve_x86_edition homeos || die "self-test: resolve_x86_edition rejected homeos"
  [ "$IMAGE" = "awnix-homeos-x86_64.iso" ] && [ "$PINNED" = "$HOMEOS_X86_SHA256" ] \
    || die "self-test: unexpected homeos image/pin ($IMAGE / $PINNED)"
  _checks=$((_checks + 1))
  resolve_x86_edition hearthos || die "self-test: resolve_x86_edition rejected hearthos"
  [ "$IMAGE" = "awnix-homeos-x86_64.iso" ] && [ "$PINNED" = "$HOMEOS_X86_SHA256" ] \
    || die "self-test: unexpected hearthos image/pin ($IMAGE / $PINNED)"
  _checks=$((_checks + 1))
  if resolve_x86_edition bogus; then
    die "self-test: resolve_x86_edition accepted bogus edition"
  fi
  _checks=$((_checks + 1))
  printf 'awnix-install: self-test OK (%d checks)\n' "$_checks"
}

while [ $# -gt 0 ]; do
  case "$1" in
    --disk)    [ $# -ge 2 ] || die "--disk requires a value"; DISK="$2"; shift 2 ;;
    --edition) [ $# -ge 2 ] || die "--edition requires a value"; EDITION="$2"; shift 2 ;;
    --variant)
      [ $# -ge 2 ] || die "--variant requires a value"
      case "$2" in
        homeos|hearthos) EDITION="homeos" ;;
        base|ai|full|ai-full) EDITION="base" ;;
        *) die "unknown --variant $2 (expected base|hearthos|homeos|ai|full|ai-full)" ;;
      esac
      shift 2 ;;
    --token)   [ $# -ge 2 ] || die "--token requires a value"; TOKEN="$2"; shift 2 ;;
    --sha256)  [ $# -ge 2 ] || die "--sha256 requires a value"; WANT_SHA="$2"; shift 2 ;;
    --yes)     YES=1; shift ;;
    --dry-run) DRY=1; shift ;;
    --allow-nonremovable-iso) ALLOW_NONREMOVABLE_ISO=1; shift ;;
    --self-test) SELF_TEST=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown argument '$1' (try --help)" ;;
  esac
done

if [ "$SELF_TEST" = 1 ]; then
  self_test
  exit 0
fi

# ── 1. architecture ────────────────────────────────────────────────────────────────
ARCH="$(uname -m)"
ACTIVE_X86_SUMS="$X86_SUMS"
case "$ARCH" in
  aarch64|arm64)
    [ "$EDITION" = base ] || die "--edition $EDITION is x86_64-only; aarch64 ships the base raw disk image"
    ARCH=arm64; IMAGE="awnix-aarch64.raw.gz"; PARTS="disk.raw.gz.part0 disk.raw.gz.part1"; BASE="$REL_BASE"; PINNED="$ARM64_SHA256"
    ;;
  x86_64|amd64)
    ARCH=x86_64; PARTS=""; BASE="$X86_BASE"
    resolve_x86_edition "$EDITION" || die "unknown --edition '$EDITION' (expected base, hearthos, or homeos)"
    ;;
  *) die "unsupported architecture '$ARCH' -- awnix ships aarch64 and x86_64" ;;
esac
say "architecture: $ARCH (edition: $EDITION)"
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
    x86_64) curl -fsSL --max-time 30 "$ACTIVE_X86_SUMS" 2>/dev/null \
              | awk '$2 !~ /\.part([0-9]+)?$/ { print $1; exit }' ;;
  esac
}

# ── 2. the disk, named by you and never guessed ───────────────────────────────────
if [ "$DRY" = 1 ] && [ -z "$DISK" ]; then
  say "dry-run: image=$IMAGE base=$BASE sha256=$EXPECT sums=$ACTIVE_X86_SUMS"
  say "dry-run: pass --disk /dev/sdX --yes to flash (nothing touched)."
  exit 0
fi
[ -n "$DISK" ] || die "no --disk given. Nothing was written. See --help."
[ -b "$DISK" ] || die "'$DISK' is not a block device"
ROOTDEV="$(findmnt -no SOURCE / 2>/dev/null || true)"
case "$ROOTDEV" in
  "$DISK"*) die "'$DISK' carries the running ROOT filesystem ($ROOTDEV) -- refusing to erase the machine I am running on" ;;
esac
whole_disk_ok "$DISK" || die "'$DISK' does not look like a whole disk (e.g. /dev/sdb, /dev/nvme0n1). Partitions like /dev/nvme0n1p1 are refused on purpose"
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

# ── 3. fetch + verify ─────────────────────────────────────────────────────────────
WORK="$(mktemp -d "${TMPDIR:-/tmp}/awnix-install.XXXXXX")"
chmod 700 "$WORK"
trap 'rm -rf "$WORK"' EXIT
trap 'rm -rf "$WORK"; exit 130' INT
trap 'rm -rf "$WORK"; exit 143' TERM
if [ "$ARCH" = arm64 ]; then
  : > "$WORK/$IMAGE"
  for p in $PARTS; do
    say "downloading $p"
    if [ "$DRY" = 1 ]; then say "(dry run) would fetch $BASE/$p"; continue; fi
    curl -fL --retry 3 -o "$WORK/$p" "$BASE/$p" || die "download failed: $BASE/$p"
    cat "$WORK/$p" >> "$WORK/$IMAGE"; rm -f "$WORK/$p"
  done
else
  say "downloading $IMAGE"
  if [ "$DRY" = 1 ]; then
    say "(dry run) would fetch $BASE/$IMAGE"
  else
    # Resume with HTTP Range (-C -) across retries: Cloudflare Workers stream proxies
    # cap single long transfers around ~100s on slower links (curl exit 18), and
    # artifact.aitherium.com serves Range cleanly across chunk boundaries.
    _dl_rc=0
    download_with_resume _curl_range_fetch "$BASE/$IMAGE" "$WORK/$IMAGE" 6 2 || _dl_rc=$?
    [ "$_dl_rc" -eq 0 ] || die "download failed (curl $_dl_rc): $BASE/$IMAGE"
  fi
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
  say "(dry run) would now run: $(dry_run_write_cmd "$IMAGE" "$DISK")"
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
  say "  1. boot the target machine from this USB installer stick and install awnix onto its internal disk"
  say "  2. once the installed system boots, join it to your mesh:"
else
  say "  1. reboot into the disk you just wrote"
  say "  2. once it boots, join it to your mesh:"
fi
if [ -n "$TOKEN" ]; then
  say "       awnix mesh join $TOKEN"
  say "     (note: --token was not written into the verified image; run this command on first boot)"
else
  say "       awnix mesh join <enrollment-token>     (portal -> Connect a device)"
fi
say "  3. the node appears in the fabric with its GPU, CPU and arch recorded"
