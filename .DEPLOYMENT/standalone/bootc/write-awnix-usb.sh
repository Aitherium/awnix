#!/usr/bin/env bash
# Write an awnix ISO to a USB stick -- and refuse every way that goes wrong.
#
#   ./write-awnix-usb.sh --iso awnix-x86_64.iso --device /dev/sdX
#   ./write-awnix-usb.sh --iso awnix-x86_64.iso --device /dev/disk4     # macOS
#   ./write-awnix-usb.sh --iso awnix-x86_64.iso --device /dev/sdX --sha256 <64-hex>
#   ./write-awnix-usb.sh --self-test
#
# Linux and macOS. On Windows use Fedora Media Writer, or Rufus in DD mode.
#
# Before a single byte is written it:
#   * verifies the ISO against --sha256, awnix-iso.json, or SHA256SUMS next to it (a bad
#     download written to a stick is a stick that does not boot, blamed on the product);
#   * refuses a device that is not removable/USB, is mounted, holds / or /boot, or is
#     larger than 256 GB (almost certainly not a stick) unless --force-large;
#   * shows the model, serial and size, and makes you TYPE the device name.
# Then it writes with dd (Linux conv=fsync / macOS raw /dev/rdiskN + explicit sync) and
# reads the first ISO-size bytes back to compare the sha256, because "dd exited 0" is not
# "the stick holds the image".
#
# Exit: 0 written and verified, 1 refused or mismatch, 2 could not judge.
set -uo pipefail

ISO=""; DEV=""; WANT_SHA=""; YES=0; FORCE_LARGE=0; SELFTEST=0
MAX_BYTES=$((256 * 1000 * 1000 * 1000))

die()  { echo "write-awnix-usb: $*" >&2; exit 1; }
dead() { echo "write-awnix-usb: $*" >&2; exit 2; }

while [ $# -gt 0 ]; do
  case "$1" in
    --iso)         [ $# -ge 2 ] || die "--iso requires a value"; ISO="$2"; shift 2 ;;
    --device)      [ $# -ge 2 ] || die "--device requires a value"; DEV="$2"; shift 2 ;;
    --sha256)      [ $# -ge 2 ] || die "--sha256 requires a value"; WANT_SHA="$2"; shift 2 ;;
    --yes)         YES=1; shift ;;
    --force-large) FORCE_LARGE=1; shift ;;
    --self-test)   SELFTEST=1; shift ;;
    -h|--help)     sed -n '2,21p' "$0"; exit 0 ;;
    *) die "unknown argument: $1" ;;
  esac
done

sha_of() {  # sha_of FILE [BYTES]
  if [ -n "${2:-}" ]; then
    head -c "$2" "$1" | { sha256sum 2>/dev/null || shasum -a 256; } | cut -d' ' -f1
  else
    { sha256sum "$1" 2>/dev/null || shasum -a 256 "$1"; } | cut -d' ' -f1
  fi
}

# The digest the ISO must have: explicit --sha256 first, then awnix-iso.json, else SHA256SUMS.
expected_sha() {  # expected_sha ISO -> hex | ""
  if [ -n "$WANT_SHA" ]; then
    local sha
    sha="$(printf '%s' "$WANT_SHA" | tr '[:upper:]' '[:lower:]')"
    printf '%s' "$sha" | grep -Eq '^[0-9a-f]{64}$' || die "--sha256 must be 64 hex characters"
    echo "$sha"
    return
  fi
  local d sha_m; d="$(dirname "$1")"
  if [ -f "$d/awnix-iso.json" ]; then
    sha_m=""
    if command -v python3 >/dev/null 2>&1; then
      sha_m="$(python3 -c '
import json, re, sys
try:
    v = json.load(open(sys.argv[1], encoding="utf-8")).get("sha256", "")
except Exception:
    v = ""
if isinstance(v, str) and re.fullmatch(r"[0-9a-fA-F]{64}", v):
    print(v.lower())
' "$d/awnix-iso.json" 2>/dev/null || true)"
    else
      # Strip nested parts array so sort_keys=True JSON still yields top-level sha256.
      sha_m="$(tr '\r\n' '  ' < "$d/awnix-iso.json" \
        | sed 's/"parts"[[:space:]]*:[[:space:]]*\[[^]]*\]//g' \
        | grep -o '"sha256"[[:space:]]*:[[:space:]]*"[0-9a-fA-F]\{64\}"' \
        | head -1 | grep -o '[0-9a-fA-F]\{64\}' | tr '[:upper:]' '[:lower:]' || true)"
    fi
    if [ -n "$sha_m" ]; then
      echo "$sha_m"
      return 0
    fi
  fi
  if [ -f "$d/SHA256SUMS" ]; then
    tr -d '\r' < "$d/SHA256SUMS" | awk '/\.iso$/ {print $1; exit}' | tr '[:upper:]' '[:lower:]'
  fi
  return 0
}

# THE DECISION, pure so the self-test drives it:
#   judge_device REMOVABLE(0|1) TRANSPORT SIZE_BYTES MOUNTED(0|1) HOLDS_ROOT(0|1) FORCE_LARGE
judge_device() {
  local rm="$1" tran="$2" size="$3" mounted="$4" root="$5" force="$6"
  [ "$root" = "1" ] && { echo "refuse:it holds / or /boot -- this is the running system's disk"; return; }
  [ "$mounted" = "1" ] && { echo "refuse:it is mounted -- unmount it first"; return; }
  if [ "$rm" != "1" ] && [ "$tran" != "usb" ]; then
    echo "refuse:it is neither removable nor USB (RM=$rm TRAN=${tran:-none})"; return
  fi
  case "$size" in ''|*[!0-9]*) echo "cannot:size unknown"; return ;; esac
  [ "$size" -gt 0 ] || { echo "cannot:size unknown"; return; }
  if [ "$size" -gt "$MAX_BYTES" ] && [ "$force" != "1" ]; then
    echo "refuse:it is $((size / 1000000000)) GB -- larger than any stick; --force-large if you are sure"; return
  fi
  echo ok
}

# Portable ERE check for macOS mount output (BSD grep treats \? as literal '?').
darwin_mount_matches() {  # darwin_mount_matches DEV  (reads `mount` lines on stdin)
  grep -Eq "^${1}(s[0-9]+)* "
}

# Map /dev/diskN -> /dev/rdiskN on macOS for faster raw writes; untouched elsewhere.
darwin_raw_dev() {  # darwin_raw_dev OS DEV
  if [ "$1" = "Darwin" ]; then
    case "$2" in
      /dev/disk[0-9]*) printf '/dev/r%s\n' "${2#/dev/}"; return ;;
    esac
  fi
  printf '%s\n' "$2"
}

# Platform-safe dd flags (BSD dd on macOS rejects conv=fsync and older versions reject
# status=progress; an explicit `sync` always follows dd).
build_dd_args() {  # build_dd_args OS IS_SPECIAL(0|1)
  local os_name="$1" is_special="$2"
  if [ "$os_name" = "Darwin" ]; then
    printf 'bs=4m\n'
    [ "$is_special" = "0" ] && printf 'conv=notrunc\n'
  else
    printf 'bs=4M\n'
    if [ "$is_special" = "1" ]; then
      printf 'conv=fsync\n'
      printf 'status=progress\n'
    else
      printf 'conv=notrunc,fsync\n'
    fi
  fi
}

# Facts about a real device: "RM TRAN SIZE MOUNTED HOLDS_ROOT|MODEL|SERIAL"
device_facts() {
  local dev="$1"
  if [ "$(uname -s)" = "Darwin" ]; then
    local info rm tran size mounted root
    info="$(diskutil info "$dev" 2>/dev/null)" || { echo ""; return; }
    rm=0; printf '%s' "$info" | grep -Eq 'Removable Media: +(Removable|Yes)' && rm=1
    tran="$(printf '%s' "$info" | awk -F': +' '/Protocol:/ {print tolower($2); exit}')"
    size="$(printf '%s' "$info" | sed -n 's/.*Disk Size:.*(\([0-9]*\) Bytes).*/\1/p' | head -1)"
    mounted=0; mount | darwin_mount_matches "$dev" && mounted=1
    root=0; [ "$(df / | awk 'NR==2 {print $1}' | sed -E 's/(s[0-9]+)+$//')" = "$dev" ] && root=1
    echo "$rm ${tran:-none} ${size:-0} $mounted $root|$(printf '%s' "$info" | awk -F': +' '/Media Name:/ {print $2; exit}')|-"
    return
  fi
  local row rm tran size model serial mounted=0 root=0 src pk
  row="$(lsblk -dnbo RM,TRAN,SIZE "$dev" 2>/dev/null | head -1)" || { echo ""; return; }
  [ -n "$row" ] || { echo ""; return; }
  read -r rm tran size <<<"$row"
  if [ -z "$size" ]; then size="$tran"; tran="none"; fi
  model="$(lsblk -dno MODEL "$dev" 2>/dev/null | head -1)"
  serial="$(lsblk -dno SERIAL "$dev" 2>/dev/null | head -1)"
  [ -n "$(lsblk -nro MOUNTPOINT "$dev" 2>/dev/null | grep -v '^$')" ] && mounted=1
  for m in / /boot /boot/efi; do
    src="$(findmnt -no SOURCE "$m" 2>/dev/null)"; [ -n "$src" ] || continue
    pk="$(lsblk -no PKNAME "$src" 2>/dev/null | head -1)"
    [ "/dev/${pk:-x}" = "$dev" ] || [ "$src" = "$dev" ] && root=1
  done
  echo "$rm ${tran:-none} $size $mounted $root|${model:-?}|${serial:-?}"
}

# dd, then read back exactly the ISO's length and compare.
# STDOUT CARRIES ONLY THE VERDICT: the caller does `case "$(write_and_verify ...)"`, so
# every byte dd prints (records in/out, progress) goes to STDERR -- where the human sees
# it -- and never into the captured verdict. One dd line serves both branches, so the
# self-test's chatty-dd case covers the real-device redirect too.
write_and_verify() {  # write_and_verify ISO DEV -> ok | mismatch
  local iso="$1" dev="$2" os_name is_special=0 target raw size want got _arg
  local dd_extra=()
  os_name="$(uname -s)"
  size=$(wc -c < "$iso" | tr -d ' ')
  if [ -b "$dev" ] || [ -c "$dev" ]; then
    is_special=1
  fi
  target="$dev"
  if [ "$os_name" = "Darwin" ] && [ "$is_special" = "1" ]; then
    raw="$(darwin_raw_dev "$os_name" "$dev")"
    [ -c "$raw" ] && target="$raw"
  fi
  while IFS= read -r _arg; do
    [ -n "$_arg" ] && dd_extra+=("$_arg")
  done < <(build_dd_args "$os_name" "$is_special")
  dd if="$iso" of="$target" "${dd_extra[@]}" 1>&2 || { echo mismatch; return; }
  sync
  want=$(sha_of "$iso")
  got=$(sha_of "$target" "$size")
  [ "$want" = "$got" ] && echo ok || echo mismatch
}

if [ "$SELFTEST" = "1" ]; then
  fail=0
  chk() { if [ "$1" = "$2" ]; then echo "  ok   $3"; else echo "  FAIL $3 (got '$1' want '$2')"; fail=1; fi; }
  chk "$(judge_device 1 usb 32000000000 0 0 0)" "ok" "a 32 GB removable USB stick is accepted"
  chk "$(judge_device 0 usb 64000000000 0 0 0)" "ok" "a USB disk that does not report RM is accepted by transport"
  chk "$(judge_device 0 sata 500000000000 0 0 0 | cut -d: -f1)" "refuse" "an internal SATA disk is refused"
  chk "$(judge_device 0 nvme 1000000000000 0 0 0 | cut -d: -f1)" "refuse" "an NVMe disk is refused"
  chk "$(judge_device 1 usb 32000000000 1 0 0 | cut -d: -f1)" "refuse" "a mounted stick is refused"
  chk "$(judge_device 1 usb 32000000000 0 1 0 | cut -d: -f1)" "refuse" "the disk holding / is refused even if removable"
  chk "$(judge_device 1 usb 2000000000000 0 0 0 | cut -d: -f1)" "refuse" "a 2 TB 'stick' is refused"
  chk "$(judge_device 1 usb 2000000000000 0 0 1)" "ok" "...unless --force-large"
  chk "$(judge_device 1 usb '' 0 0 0 | cut -d: -f1)" "cannot" "an unknown size cannot be judged, never assumed"

  T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
  head -c 300000 /dev/urandom > "$T/awnix.iso"
  : > "$T/device.img"
  chk "$(write_and_verify "$T/awnix.iso" "$T/device.img" 2>/dev/null)" "ok" "a write is read back and verified (temp-file device)"
  # A real dd is chatty (records in/out, progress on a block device). The verdict the
  # caller captures must still be exactly "ok" -- this was the every-stick-fails bug.
  : > "$T/device2.img"
  chk "$(dd() { echo "0+1 records in"; echo "12 bytes copied" >&2; command dd "$@"; }
         write_and_verify "$T/awnix.iso" "$T/device2.img" 2>/dev/null)" "ok" \
      "dd's own output never leaks into the captured verdict"
  printf 'X' | dd of="$T/device.img" bs=1 seek=1000 conv=notrunc 2>/dev/null
  chk "$([ "$(sha_of "$T/awnix.iso")" = "$(sha_of "$T/device.img" 300000)" ] && echo same || echo differs)" \
      "differs" "a corrupted device is detected by the read-back"
  printf '%s  install.iso\n' "$(sha_of "$T/awnix.iso")" > "$T/SHA256SUMS"
  chk "$(expected_sha "$T/awnix.iso")" "$(sha_of "$T/awnix.iso")" "SHA256SUMS supplies the expected digest"
  printf '{"schema": 1, "sha256": "%s", "parts": [{"name": "a", "size": 1, "sha256": "%s"}]}\n' \
    "$(sha_of "$T/awnix.iso")" "0000000000000000000000000000000000000000000000000000000000000000" > "$T/awnix-iso.json"
  chk "$(expected_sha "$T/awnix.iso")" "$(sha_of "$T/awnix.iso")" "awnix-iso.json wins and its FIRST sha is the image's"

  # macOS compatibility & --sha256 single-file download checks.
  chk "$(darwin_raw_dev Darwin /dev/disk4)" "/dev/rdisk4" "macOS maps /dev/disk4 to /dev/rdisk4"
  chk "$(darwin_raw_dev Linux /dev/sdb)" "/dev/sdb" "Linux leaves /dev/sdb untouched"
  chk "$(build_dd_args Darwin 1 | tr '\n' ' ' | sed 's/ $//')" "bs=4m" "macOS block dd omits conv=fsync and status=progress"
  chk "$(build_dd_args Linux 1 | tr '\n' ' ' | sed 's/ $//')" "bs=4M conv=fsync status=progress" "Linux block dd uses bs=4M conv=fsync status=progress"
  chk "$(printf '/dev/disk4s1 on /Volumes/USB (msdos)\n' | darwin_mount_matches /dev/disk4 && echo yes || echo no)" "yes" "macOS mount detection matches /dev/disk4s1"
  chk "$(printf '/dev/disk40s1 on /Volumes/Other (msdos)\n' | darwin_mount_matches /dev/disk4 && echo yes || echo no)" "no" "macOS mount detection does not match /dev/disk40s1"
  chk "$(printf '/dev/disk3s1s1\n' | sed -E 's/(s[0-9]+)+$//')" "/dev/disk3" "macOS APFS multi-slice root resolves to /dev/disk3"
  S="$T/single"; mkdir -p "$S"; cp "$T/awnix.iso" "$S/solo.iso"
  WANT_SHA="$(sha_of "$S/solo.iso" | tr '[:lower:]' '[:upper:]')"
  chk "$(expected_sha "$S/solo.iso")" "$(sha_of "$S/solo.iso")" "--sha256 verifies a single-file ISO with no manifest or SHA256SUMS"
  _bad_rc=0; _bad_out="$( (WANT_SHA="not-hex"; WANT="$(expected_sha "$S/solo.iso")" || exit $?; exit 99) 2>&1 )" || _bad_rc=$?
  chk "$_bad_rc" "1" "malformed --sha256 exits 1 without falling through"
  chk "$_bad_out" "write-awnix-usb: --sha256 must be 64 hex characters" "malformed --sha256 prints single diagnostic"
  WANT_SHA=""
  _no_src_rc=0; _no_src_out="$(expected_sha "$S/solo.iso")" || _no_src_rc=$?
  chk "$_no_src_rc:$_no_src_out" "0:" "expected_sha returns 0 with empty stdout when no manifest or SHA256SUMS exists"
  S_EMPTY="$T/empty_manifest"; mkdir -p "$S_EMPTY"; cp "$T/awnix.iso" "$S_EMPTY/solo.iso"
  printf '{}\n' > "$S_EMPTY/awnix-iso.json"
  _empty_rc=0; _empty_out="$(expected_sha "$S_EMPTY/solo.iso")" || _empty_rc=$?
  chk "$_empty_rc:$_empty_out" "0:" "expected_sha returns 0 with empty stdout when awnix-iso.json has no sha256"
  # Sorted-key manifest (parts before top-level sha256) must return top-level sha256, not part 0.
  S_SORT="$T/sorted_manifest"; mkdir -p "$S_SORT"; cp "$T/awnix.iso" "$S_SORT/solo.iso"
  printf '{"parts": [{"name": "a", "sha256": "%s", "size": 1}], "schema": 1, "sha256": "%s"}\n' \
    "1111111111111111111111111111111111111111111111111111111111111111" "$(sha_of "$S_SORT/solo.iso")" > "$S_SORT/awnix-iso.json"
  chk "$(expected_sha "$S_SORT/solo.iso")" "$(sha_of "$S_SORT/solo.iso")" "sort_keys=True awnix-iso.json returns top-level sha256"
  # Empty manifest falls through to adjacent uppercase CRLF SHA256SUMS.
  printf '%s  install.iso\r\n' "$(sha_of "$S_EMPTY/solo.iso" | tr '[:lower:]' '[:upper:]')" > "$S_EMPTY/SHA256SUMS"
  chk "$(expected_sha "$S_EMPTY/solo.iso")" "$(sha_of "$S_EMPTY/solo.iso")" "empty awnix-iso.json falls through to uppercase CRLF SHA256SUMS"

  [ "$fail" = "0" ] && { echo "SELF-TEST PASS"; exit 0; } || { echo "SELF-TEST FAILED"; exit 1; }
fi

[ -n "$ISO" ] && [ -s "$ISO" ] || die "--iso FILE is required and must exist"
[ -n "$DEV" ] || die "--device is required (e.g. /dev/sdb, or /dev/disk4 on macOS)"
[ "$(id -u)" -eq 0 ] || die "run as root (sudo): writing a raw device needs it"

WANT="$(expected_sha "$ISO")" || exit $?
[ -n "$WANT" ] || dead "no --sha256, awnix-iso.json, or SHA256SUMS next to $ISO -- refusing to write an UNVERIFIED image (pass --sha256 <hex> from the release SHA256SUMS for single-file downloads)"
echo "write-awnix-usb: verifying $ISO ..."
GOT="$(sha_of "$ISO")"
[ "$GOT" = "$WANT" ] || die "the ISO does NOT match its published sha256 (got $GOT, want $WANT) -- re-download it"
echo "  iso    : verified ($GOT)"

FACTS="$(device_facts "$DEV")"
[ -n "$FACTS" ] || dead "could not read facts about $DEV (is it a whole disk, e.g. /dev/sdb not /dev/sdb1?)"
read -r F_RM F_TRAN F_SIZE F_MOUNTED F_ROOT <<<"${FACTS%%|*}"
MODEL="$(printf '%s' "$FACTS" | cut -d'|' -f2)"; SERIAL="$(printf '%s' "$FACTS" | cut -d'|' -f3)"
VERDICT="$(judge_device "$F_RM" "$F_TRAN" "$F_SIZE" "$F_MOUNTED" "$F_ROOT" "$FORCE_LARGE")"
case "$VERDICT" in
  ok) : ;;
  cannot:*) dead "$DEV: ${VERDICT#cannot:}" ;;
  *) die "$DEV REFUSED: ${VERDICT#refuse:}" ;;
esac

echo "  device : $DEV"
echo "  model  : $MODEL"
echo "  serial : $SERIAL"
echo "  size   : $((F_SIZE / 1000000000)) GB  (transport ${F_TRAN}, removable ${F_RM})"
echo
echo "  EVERYTHING on $DEV will be erased."
if [ "$YES" != "1" ]; then
  printf '  Type the device name (%s) to continue: ' "$DEV"
  read -r TYPED
  [ "$TYPED" = "$DEV" ] || die "typed '$TYPED', not '$DEV' -- nothing was written"
fi

case "$(write_and_verify "$ISO" "$DEV")" in
  ok) echo; echo "  written and verified: the stick holds exactly $ISO"; exit 0 ;;
  *)  die "the read-back does NOT match the ISO -- the stick is bad or was removed; do not boot it" ;;
esac
