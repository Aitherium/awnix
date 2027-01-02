#!/usr/bin/env bash
# Turn an awnix bootc image into bootable media (ISO / qcow2 / raw).
#
# `build_awnix_images.py` builds the three CONTAINER layers. Nothing turned them into
# something a person can boot, which is the gap between "awnix builds" and "awnix is a
# thing you can download". This is that step.
#
#   ./build-awnix-iso.sh                          # ISO from localhost/awnix:latest
#   ./build-awnix-iso.sh --image localhost/awnix-runner-ai:latest
#   ./build-awnix-iso.sh --type qcow2 --out /var/tmp/awnix-iso
#   ./build-awnix-iso.sh --config iso/awnix-installer.toml   # the iso default, explicit
#   ./build-awnix-iso.sh --no-config                          # bare builder defaults (lab only)
#
# Run it on a Linux podman host as root -- in practice the hosted/self-hosted CI lane
# (build-awnix-iso.yml). Never on the fleet host: the builder fills the disk the fleet
# lives on (see the disk guard below).
#
# THE INSTALLER CONFIG (--config, default iso/awnix-installer.toml for --type iso). Without
# it bootc-image-builder's default Anaconda flow wipes the first disk without asking and
# creates no user. With it: a seed volume (AWNIX_SEED) makes the install unattended, and
# no seed means Anaconda ASKS for the disk and the admin. Disk images (qcow2/raw/ami/...)
# get no config: the builder applies installer kickstarts only to the ISO.
#
# WHY THE DISK GUARD IS NOT OPTIONAL. bootc-image-builder writes several GB of
# intermediate osbuild artifacts before it writes the ISO, into the SAME filesystem the
# whole podman fleet lives on. Filling that root has taken Postgres down on this host
# before -- the database does not degrade, it PANICs. So this refuses to start unless
# there is real headroom, and says how much it wanted. A build that kills the fleet to
# produce an ISO is not a successful build.
set -uo pipefail

IMAGE="localhost/awnix:latest"
TYPE="iso"
OUT="/var/tmp/awnix-iso"
MIN_FREE_GB=40
# Pinned 2026-10-30: `:latest` (pushed 10-26) failed run 41036737912 in org.osbuild.rpm --
# rpm-sequoia rejected CentOS key 05B555B38483C65D ("SHA1 is not considered secure").
# Same digest the arm64 lane pins. Override with AWNIX_BIB to try a newer builder.
BIB="${AWNIX_BIB:-quay.io/centos-bootc/bootc-image-builder@sha256:2b52843ea2bfda73b0a08d97e76b734393b1d3a804681b9fabb26723bd3a2f0b}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEFAULT_ISO_CONFIG="$HERE/iso/awnix-installer.toml"
CONFIG=""          # resolved below: explicit --config, else the iso default
NO_CONFIG=0
ISO_TAG=""
TARGET_REF=""      # canonical remote registry ref recorded in ISO & install.json (never localhost/*)

# The image types bootc-image-builder can emit that we support. ONE list: it was
# previously written twice -- in the self-test and in the runtime guard -- so the
# self-test could pass a type the real path refused.
#
# iso/qcow2/raw/vmdk are local media and VMs. ami/vhd/gce are AWS, Azure and Google
# Cloud, which is how the same chain that builds the installer builds cloud images.
#
# Space-separated, NOT a case pattern: `case $x in $VAR)` does not treat "a|b" from a
# variable as alternation (the | is parsed before expansion), so it would match only the
# literal string and refuse everything.
AWNIX_TYPES="iso qcow2 raw vmdk ami vhd gce"

valid_type() {
  local _t
  for _t in $AWNIX_TYPES; do
    [ "$1" = "$_t" ] && { echo yes; return 0; }
  done
  echo no
}

die() { echo "build-awnix-iso: $*" >&2; exit 1; }

# The config this build uses, or "" for none. ONE function, shared by the runtime and the
# self-test, so the self-test cannot pass an argv the real path would not produce.
#   resolve_config TYPE EXPLICIT NO_CONFIG DEFAULT  -> path | "" | "MISSING:<path>"
resolve_config() {
  local _type="$1" _explicit="$2" _none="$3" _default="$4" _cfg=""
  [ "$_none" = "1" ] && { echo ""; return; }
  if [ -n "$_explicit" ]; then _cfg="$_explicit"
  elif [ "$_type" = "iso" ]; then _cfg="$_default"
  else echo ""; return; fi
  # A RELATIVE --config is tried from the cwd, then from this script's dir: the ISO
  # workflow passes `iso/awnix-installer.toml` from the repo root (run 36496146031
  # refused its own shipped config as MISSING).
  if [ ! -f "$_cfg" ] && [ "${_cfg#/}" = "$_cfg" ] && [ -f "$HERE/$_cfg" ]; then
    _cfg="$HERE/$_cfg"
  fi
  if [ -f "$_cfg" ]; then echo "$_cfg"; else echo "MISSING:$_cfg"; fi
}

# Map a local build tag (localhost/awnix-*:latest) to the canonical remote GHCR update ref
# so installed boxes NEVER look for updates on localhost/. Already-qualified remote refs
# (ghcr.io/..., quay.io/..., or explicit registry:port/...) are returned unchanged.
canonical_image_ref() {  # canonical_image_ref IMAGE [CHANNEL] -> remote ref
  local _img="$1" _ch="${2:-stable}" _name=""
  case "$_img" in
    localhost/*)
      _name="${_img#localhost/}"
      _name="${_name%%@*}"
      _name="${_name%%:*}"
      case "$_name" in
        awnix-base|awnix)   _name="awnix" ;;
        awnix-runner-ai)    _name="awnix-ai" ;;
      esac
      printf 'ghcr.io/aitherium/%s:%s' "$_name" "$_ch"
      ;;
    *)
      printf '%s' "$_img"
      ;;
  esac
}

# Render the placeholders into a temp copy (the tracked file is never edited).
render_config() {  # render_config SRC IMAGE TAG OUTFILE
  sed -e "s|@@AWNIX_IMAGE_REF@@|$2|g" -e "s|@@AWNIX_ISO_TAG@@|$3|g" "$1" > "$4"
}

# User-visible OS name for ISO GRUB menus and Anaconda /.buildstamp.
iso_brand_for_image() {  # iso_brand_for_image IMAGE -> brand string
  case "${1:-}" in
    *homeos*|*hearthos*) printf 'Aither HearthOS (awnix)' ;;
    *)                   printf 'awnix' ;;
  esac
}

# Rewrite upstream distro labels (Fedora Linux 42 / CentOS Stream 9) in GRUB / isolinux
# boot menus to the awnix brand AND append inst.updates=hd:LABEL=<vol>:/images/updates.img
# so Anaconda's installer banner also says awnix / Aither HearthOS (awnix).
# Preserves hd:LABEL=... and `search -l ...` untouched so stage2/kickstart media mount stays exact.
rebrand_boot_cfg() {  # rebrand_boot_cfg INFILE OUTFILE BRAND
  python3 - "$1" "$2" "$3" <<'AWNIX_REBRAND_PY'
import pathlib, re, sys
src, dst, brand = sys.argv[1], sys.argv[2], sys.argv[3]
text = pathlib.Path(src).read_text(encoding="utf-8", errors="replace")

# 1. Rebrand visible menu titles / entries without touching LABEL= or search -l tokens.
text = re.sub(r"Install Fedora Linux [0-9]+", f"Install {brand}", text)
text = re.sub(r"Test this media & install Fedora Linux [0-9]+", f"Test this media & install {brand}", text)
text = re.sub(r"Install CentOS Stream [0-9]+", f"Install {brand}", text)
text = re.sub(r"Test this media & install CentOS Stream [0-9]+", f"Test this media & install {brand}", text)
text = re.sub(r"(?m)^(menu title )(?:Fedora Linux|CentOS Stream).*$", rf"\1{brand}", text)

# 2. Wire /images/updates.img (carries /.buildstamp -> Product=<brand>) on every kernel line
#    that already passes inst.ks=hd:LABEL=<vol>:... so Anaconda displays our Product name.
def add_updates(match):
    line = match.group(0)
    if "inst.updates=" in line:
        return line
    m_lbl = re.search(r"inst\.ks=hd:LABEL=([^:\s]+):", line)
    if not m_lbl:
        return line
    vol = m_lbl.group(1)
    return line + f" inst.updates=hd:LABEL={vol}:/images/updates.img"

text = re.sub(r"(?m)^[ \t]*(?:linux|linuxefi|append)\b.*$", add_updates, text)
pathlib.Path(dst).write_text(text, encoding="utf-8")
AWNIX_REBRAND_PY
}

# Rebrand an osbuild-produced ISO in place using xorriso -boot_image any replay
# (preserves 100% of UEFI/BIOS El Torito + hybrid GPT/MBR boot structures).
rebrand_iso_media() {  # rebrand_iso_media ISO_PATH IMAGE_NAME [VERSION]
  local _iso="$1" _img="$2" _ver="${3:-$(date -u +%Y.%m)}"
  local _brand _work _cfg _out _rel _updates _dst
  _brand="$(iso_brand_for_image "$_img")"
  command -v xorriso >/dev/null 2>&1 || die "xorriso is required to rebrand ISO boot menus (Install Fedora/CentOS -> Install ${_brand})"
  command -v cpio >/dev/null 2>&1 || die "cpio is required to build Anaconda updates.img (.buildstamp)"

  _work="$(mktemp -d)"
  mkdir -p "$_work/upd" "$_work/cfg"

  # Build /images/updates.img containing /.buildstamp so Anaconda announces awnix, not Fedora Linux.
  cat > "$_work/upd/.buildstamp" <<EOF
[Main]
Product=${_brand}
Version=${_ver}
BugURL=https://github.com/Aitherium/awnix/issues
IsFinal=True
EOF
  (cd "$_work/upd" && printf '%s\n' ".buildstamp" | cpio -o -H newc --quiet | gzip -9n > "$_work/updates.img")

  local -a _maps=("-map" "$_work/updates.img" "/images/updates.img")
  local _patched=0
  for _rel in boot/grub2/grub.cfg EFI/BOOT/grub.cfg isolinux/isolinux.cfg isolinux/grub.conf; do
    _dst="$_work/cfg/$(printf '%s' "$_rel" | tr '/' '_')"
    if xorriso -osirrox on -indev "$_iso" -extract "/$_rel" "$_dst.orig" >/dev/null 2>&1 && [ -s "$_dst.orig" ]; then
      rebrand_boot_cfg "$_dst.orig" "$_dst.new" "$_brand"
      _maps+=("-map" "$_dst.new" "/$_rel")
      _patched=$((_patched + 1))
    fi
  done
  if [ "$_patched" -eq 0 ]; then
    rm -rf "$_work"
    die "could not locate any boot/grub2/grub.cfg or isolinux.cfg inside $_iso to rebrand"
  fi

  _out="${_iso}.rebranded"
  rm -f "$_out"
  xorriso -indev "$_iso" -outdev "$_out" \
    -boot_image any replay \
    "${_maps[@]}" >/dev/null 2>&1 \
    || { rm -rf "$_work" "$_out"; die "xorriso ISO rebrand failed for $_iso"; }

  [ "$(iso_bootable "$_out")" = "ok" ] \
    || { rm -rf "$_work" "$_out"; die "rebranded ISO failed iso_bootable check"; }

  mv -f "$_out" "$_iso"
  rm -rf "$_work"
  echo "  brand    : ${_brand} (rebranded ${_patched} boot cfg(s) + /images/updates.img)"
}

# The builder argv after the builder image, one per line.
bib_args() {  # bib_args TYPE IMAGE CONFIG_IN_CONTAINER_OR_EMPTY
  printf '%s\n' --type "$1"
  if [ -n "$3" ]; then printf '%s\n' --config "$3"; fi
  printf '%s\n' --local "$2"
}

# Is this file actually a bootable ISO, or merely a file whose name ends in .iso?
#
# "An artifact exists" and "an artifact boots" are different claims, and only the second
# one matters for something people download. A truncated osbuild run, a 0-byte file, or a
# non-hybrid image all satisfy the first. Two structural facts settle it without mounting
# anything or trusting `file` to be installed:
#   * ISO 9660 writes the literal bytes CD001 at offset 0x8001 (sector 16 + 1).
#   * A bootable CD carries an El Torito boot record in sector 17.
# Echoes ok / notiso / noboot / empty -- never silence, because an unreadable image must
# not read the same as a good one.
iso_bootable() {
  _f="${1:-}"
  [ -s "$_f" ] || { echo empty; return; }
  # grep the PIPE rather than capturing into a variable. Command substitution on
  # binary makes bash warn about ignored NUL bytes on every single run, and a build
  # script that cries wolf on a good run trains people past the run that matters.
  # Escaping NULs for `tr` was tried first and is how this got quietly broken: the
  # sequence survived one hop and arrived as `tr -d ' '`, deleting SPACES -- which
  # the self-test happily passed, because CD001 contains no spaces. No substitution,
  # no escaping, nothing to mangle.
  if ! dd if="$_f" bs=1 skip=32769 count=5 2>/dev/null | grep -qa "CD001"; then echo notiso; return; fi
  if dd if="$_f" bs=2048 skip=17 count=1 2>/dev/null | grep -qa "EL TORITO"; then
    echo ok
  else
    echo noboot
  fi
}

while [ $# -gt 0 ]; do
  case "$1" in
    --image) IMAGE="${2:-}"; shift 2 ;;
    --type)  TYPE="${2:-}";  shift 2 ;;
    --out)   OUT="${2:-}";   shift 2 ;;
    --min-free-gb) MIN_FREE_GB="${2:-}"; shift 2 ;;
    --config) CONFIG="${2:-}"; shift 2 ;;
    --no-config) NO_CONFIG=1; shift ;;
    --iso-tag) ISO_TAG="${2:-}"; shift 2 ;;
    --target-ref) TARGET_REF="${2:-}"; shift 2 ;;
    --self-test) SELFTEST=1; shift ;;
    -h|--help) sed -n '2,29p' "$0"; exit 0 ;;
    *) die "unknown argument: $1" ;;
  esac
done

# --self-test proves the guards can refuse, without building anything. A build script
# whose refusals have never been seen to fire is a script that will happily fill the disk.
if [ "${SELFTEST:-0}" = "1" ]; then
  fail=0
  chk() { if [ "$1" = "$2" ]; then echo "  ok   $3"; else echo "  FAIL $3 (got '$1' want '$2')"; fail=1; fi; }

  # free_gb parses the number it is given, and a garbled df must not read as "plenty".
  free_gb_from() { awk 'NR==1 {print int($1/1024/1024)}' <<<"${1:-}"; }
  chk "$(free_gb_from 209715200)" "200" "parses kB into GB"

  enough() { [ -n "$1" ] && [ "$1" -ge "$2" ] 2>/dev/null && echo yes || echo no; }
  chk "$(enough 200 40)" "yes" "200GB clears a 40GB floor"
  chk "$(enough 12 40)"  "no"  "12GB is refused"
  chk "$(enough '' 40)"  "no"  "unknown free space is refused, not assumed"
  # The property that matters is not what the parser RETURNS for garbage, it is that
  # garbage ends in a refusal. The first version asserted the return value, and awk
  # answers '0' for empty input rather than '' -- so the test failed while the code was
  # correct. Assert the decision, not the intermediate.
  chk "$(enough "$(free_gb_from '')" 40)" "no" "a garbled df ends in a refusal"
  chk "$(enough "$(free_gb_from 1048576)" 40)" "no" "1GB free is refused"

  # The verdict rule, both directions. Born from a real false negative: rc=127 with a
  # 2.7GB bootable ISO on disk, reported as "nothing usable was produced".
  verdict() { if [ -n "$1" ]; then echo ok; else echo fail; fi; }
  chk "$(verdict /out/install.iso)" "ok"   "an artifact means success even when rc != 0"
  chk "$(verdict '')"               "fail" "no artifact is a failure even when rc == 0"

  # iso_bootable, against bytes built here -- an empty file, a file with no CD001, and a
  # synthetic ISO 9660 that carries no boot record. The last one is the case that a
  # name-and-size check cannot tell from a good image.
  _t="$(mktemp -d)"
  : > "$_t/empty.iso"
  chk "$(iso_bootable "$_t/empty.iso")" "empty" "an empty file is not a bootable ISO"
  head -c 40000 /dev/zero > "$_t/zeros.iso"
  chk "$(iso_bootable "$_t/zeros.iso")" "notiso" "40KB of zeros is not an ISO"
  head -c 40000 /dev/zero > "$_t/noboot.iso"
  printf 'CD001' | dd of="$_t/noboot.iso" bs=1 seek=32769 conv=notrunc 2>/dev/null
  chk "$(iso_bootable "$_t/noboot.iso")" "noboot" "ISO 9660 with no El Torito is refused"
  printf 'EL TORITO SPECIFICATION' | dd of="$_t/noboot.iso" bs=1 seek=34816 conv=notrunc 2>/dev/null
  chk "$(iso_bootable "$_t/noboot.iso")" "ok" "...and accepted once the boot record is there"
  chk "$(iso_bootable "$_t/nope.iso")" "empty" "a missing file is not a pass"
  rm -rf "$_t"

  # valid_type is defined ONCE at the top and shared with the runtime guard, so this
  # cannot pass a type the real path would refuse.
  chk "$(valid_type iso)"   "yes" "iso is a type"
  chk "$(valid_type qcow2)" "yes" "qcow2 is a type"
  chk "$(valid_type ami)"   "yes" "ami is a type (AWS)"
  chk "$(valid_type vhd)"   "yes" "vhd is a type (Azure)"
  chk "$(valid_type gce)"   "yes" "gce is a type (Google Cloud)"
  chk "$(valid_type sandwich)" "no" "an unknown type is refused"
  chk "$(valid_type "iso qcow2")" "no" "the whole list is not itself a valid type"

  # --config: the iso argv carries it, a disk image's does not, a missing one is refused.
  _t="$(mktemp -d)"; : > "$_t/cfg.toml"
  chk "$(resolve_config iso '' 0 "$_t/cfg.toml")" "$_t/cfg.toml" "iso defaults to the installer config"
  chk "$(resolve_config qcow2 '' 0 "$_t/cfg.toml")" "" "qcow2 gets no installer config"
  chk "$(resolve_config ami '' 0 "$_t/cfg.toml")" "" "ami gets no installer config"
  chk "$(resolve_config iso '' 1 "$_t/cfg.toml")" "" "--no-config means none"
  chk "$(resolve_config iso '' 0 "$_t/nope.toml")" "MISSING:$_t/nope.toml" "a missing iso config is refused, not skipped"
  chk "$(resolve_config iso "$_t/nope.toml" 0 "$_t/cfg.toml")" "MISSING:$_t/nope.toml" "a missing --config is refused"
  chk "$(cd /; resolve_config iso iso/awnix-installer.toml 0 x)" "$HERE/iso/awnix-installer.toml" "a relative --config resolves against the script dir"
  chk "$(cd /; resolve_config iso iso/no-such.toml 0 x)" "MISSING:iso/no-such.toml" "...and a relative one that exists nowhere is still refused"
  chk "$(bib_args iso IMG /config.toml | tr '\n' ' ')" "--type iso --config /config.toml --local IMG " "iso argv carries --config"
  chk "$(bib_args qcow2 IMG '' | tr '\n' ' ')" "--type qcow2 --local IMG " "qcow2 argv has no --config"
  printf 'ref=@@AWNIX_IMAGE_REF@@ tag=@@AWNIX_ISO_TAG@@\n' > "$_t/in.toml"
  render_config "$_t/in.toml" "ghcr.io/aitherium/awnix:stable" "awnix-iso-2026.09.27" "$_t/out.toml"
  chk "$(cat "$_t/out.toml")" "ref=ghcr.io/aitherium/awnix:stable tag=awnix-iso-2026.09.27" "placeholders render into a copy"
  chk "$(grep -c '@@AWNIX' "$_t/in.toml")" "1" "...and the source file is untouched"
  chk "$(canonical_image_ref localhost/awnix-homeos:latest)" "ghcr.io/aitherium/awnix-homeos:stable" "localhost/awnix-homeos maps to ghcr.io/aitherium/awnix-homeos:stable"
  chk "$(canonical_image_ref localhost/awnix-base:latest)" "ghcr.io/aitherium/awnix:stable" "localhost/awnix-base maps to ghcr.io/aitherium/awnix:stable"
  chk "$(canonical_image_ref localhost/awnix-runner-ai:latest)" "ghcr.io/aitherium/awnix-ai:stable" "localhost/awnix-runner-ai maps to ghcr.io/aitherium/awnix-ai:stable"
  chk "$(canonical_image_ref ghcr.io/aitherium/awnix:beta)" "ghcr.io/aitherium/awnix:beta" "remote ghcr.io ref passes through untouched"
  chk "$(iso_brand_for_image localhost/awnix-homeos:latest)" "Aither HearthOS (awnix)" "homeos ISO brands as Aither HearthOS (awnix)"
  chk "$(iso_brand_for_image localhost/awnix-hearthos:latest)" "Aither HearthOS (awnix)" "hearthos alias ISO brands as Aither HearthOS (awnix)"
  chk "$(iso_brand_for_image localhost/awnix-base:latest)" "awnix" "base ISO brands as awnix"
  cat > "$_t/grub.in" <<'GRUBEOF'
search --no-floppy --set=root -l 'Fedora-S-dvd-x86_64-42'
menuentry 'Install Fedora Linux 42' --class fedora {
	linux /images/pxeboot/vmlinuz inst.stage2=hd:LABEL=Fedora-S-dvd-x86_64-42 inst.ks=hd:LABEL=Fedora-S-dvd-x86_64-42:/osbuild.ks quiet
}
menuentry 'Test this media & install Fedora Linux 42' --class fedora {
	linux /images/pxeboot/vmlinuz inst.stage2=hd:LABEL=Fedora-S-dvd-x86_64-42 inst.ks=hd:LABEL=Fedora-S-dvd-x86_64-42:/osbuild.ks rd.live.check quiet
}
GRUBEOF
  rebrand_boot_cfg "$_t/grub.in" "$_t/grub.out" "Aither HearthOS (awnix)"
  chk "$(grep -c "Install Aither HearthOS (awnix)" "$_t/grub.out")" "1" "GRUB primary entry rebranded to Aither HearthOS (awnix)"
  chk "$(grep -c "Install Fedora Linux" "$_t/grub.out")" "0" "GRUB leaves zero Install Fedora Linux entries"
  chk "$(grep -c "hd:LABEL=Fedora-S-dvd-x86_64-42:/images/updates.img" "$_t/grub.out")" "2" "GRUB wires /images/updates.img preserving exact media label"
  chk "$([ -f "$DEFAULT_ISO_CONFIG" ] && echo present || echo absent)" "present" "the shipped iso/awnix-installer.toml exists"
  rm -rf "$_t"

  [ "$fail" = "0" ] && { echo "SELF-TEST PASS"; exit 0; } || { echo "SELF-TEST FAILED"; exit 1; }
fi

CFG="$(resolve_config "$TYPE" "$CONFIG" "$NO_CONFIG" "$DEFAULT_ISO_CONFIG")"
case "$CFG" in
  MISSING:*) die "installer config not found: ${CFG#MISSING:} -- refusing to build an ISO whose
  installer would wipe the first disk without asking (pass --no-config only for a lab build)" ;;
esac

[ "$(valid_type "$TYPE")" = "yes" ] || die "unsupported --type '$TYPE' (one of: $AWNIX_TYPES)"
command -v podman >/dev/null 2>&1 || die "podman not on PATH -- run this inside the podman host"
[ "$(id -u)" -eq 0 ] || die "must run as root (bootc-image-builder needs --privileged)"

podman image exists "$IMAGE" || die "image not in local storage: $IMAGE
  build it first:  python AitherOS/dev/tools/build_awnix_images.py"

mkdir -p "$OUT" || die "cannot create $OUT"

FREE_KB="$(df -Pk "$OUT" | awk 'NR==2 {print $4}')"
FREE_GB="$(awk -v k="${FREE_KB:-0}" 'BEGIN {print int(k/1024/1024)}')"
if [ -z "$FREE_KB" ] || [ "$FREE_GB" -lt "$MIN_FREE_GB" ]; then
  die "only ${FREE_GB}GB free on $OUT, need >= ${MIN_FREE_GB}GB.
  bootc-image-builder writes GBs of osbuild intermediates before the image appears, on the
  same filesystem the fleet runs on. Free space or pass --min-free-gb if you know better."
fi

BIB_IMAGE="${TARGET_REF:-$(canonical_image_ref "$IMAGE")}"
if [ "$BIB_IMAGE" != "$IMAGE" ]; then
  podman tag "$IMAGE" "$BIB_IMAGE" || die "cannot tag $IMAGE -> $BIB_IMAGE"
fi

echo "build-awnix-iso"
echo "  image : $IMAGE"
echo "  target: $BIB_IMAGE"
echo "  type  : $TYPE"
echo "  out   : $OUT  (${FREE_GB}GB free)"
echo "  config: ${CFG:-none}"
echo

CFG_MOUNT=()
CFG_IN=""
if [ -n "$CFG" ]; then
  RENDERED="$(mktemp /var/tmp/awnix-installer.XXXXXX.toml)" || die "cannot create a temp config"
  render_config "$CFG" "$BIB_IMAGE" "${ISO_TAG:-$(date -u +%Y.%m.%d)}" "$RENDERED" || die "cannot render $CFG"
  trap 'rm -f "$RENDERED"' EXIT
  CFG_MOUNT=(-v "$RENDERED":/config.toml:ro)
  CFG_IN=/config.toml
fi
mapfile -t BIB_ARGS < <(bib_args "$TYPE" "$BIB_IMAGE" "$CFG_IN")

START=$(date +%s)
# --network=host: bootc-image-builder DEPSOLVES against the CentOS mirrors, so the
# media step needs a working resolver just as much as the layer build does -- and
# for the same reason it does not have one by default. On the AWS builder this runs
# as ROOTFUL podman inside a container; a rootless build inherits the surrounding
# container's networking, a rootful one builds its own netns with no usable
# /etc/resolv.conf. Measured 2026-08-22 on run 32547979438: the image layer built
# clean (it already carries --network=host) and bib died 254s later with
#   Curl error (6): Could not resolve host: mirrors.centos.org
# which reads as a mirror outage rather than as this container having no DNS.
#
# The failure is expensive rather than loud: it arrives four minutes in, after the
# 20-minute layer build has already succeeded, and it names a hostname owned by
# somebody else.
podman run --rm --privileged \
  --network=host \
  --security-opt label=type:unconfined_t \
  -v /var/lib/containers/storage:/var/lib/containers/storage \
  -v "$OUT":/output \
  "${CFG_MOUNT[@]}" \
  "$BIB" \
  "${BIB_ARGS[@]}"
rc=$?
ELAPSED=$(( $(date +%s) - START ))

# THE EXIT CODE IS NOT THE VERDICT -- IN EITHER DIRECTION.
#
# The first version of this script failed the build on a non-zero rc before looking at
# the disk, and the very first real run proved that wrong: osbuild printed "Build
# complete!", wrote a 2.7GB bootable ISO, and bootc-image-builder still exited 127. The
# script reported "nothing usable was produced" about a finished, verified-bootable
# image (ISO 9660, CD001, El Torito, CentOS-Stream-9 boot sector).
#
# So the artifact decides, and the rc is reported alongside it:
#   artifact + rc 0    -> success
#   artifact + rc != 0 -> success WITH a warning naming the code, because something in
#                         the builder's teardown failed and that is worth knowing
#   no artifact        -> failure, whatever the rc said
# I had already written the "exit 0 having written nothing" half of this rule and only
# applied it in one direction.
ART="$(find "$OUT" -type f \( -name '*.iso' -o -name '*.qcow2' -o -name '*.raw' -o -name '*.vmdk' \) -newermt "-${ELAPSED} seconds" 2>/dev/null | head -1)"
[ -n "$ART" ] || ART="$(find "$OUT" -type f \( -name '*.iso' -o -name '*.qcow2' -o -name '*.raw' \) | head -1)"
if [ -z "$ART" ]; then
  die "no image file under $OUT after ${ELAPSED}s (builder exit ${rc}) -- FAILED build"
fi

SIZE="$(du -h "$ART" | cut -f1)"
echo
echo "  artifact : $ART"
echo "  size     : $SIZE"
echo "  built in : ${ELAPSED}s"

# Only an ISO can be checked this way; a qcow2/raw is a different shape and is reported
# as unverified rather than silently blessed.
if [ "$TYPE" = "iso" ]; then
  rebrand_iso_media "$ART" "$IMAGE" "${ISO_TAG#awnix-iso-}"
  case "$(iso_bootable "$ART")" in
    ok)     echo "  boot     : ISO 9660 + El Torito present -- structurally bootable" ;;
    empty)  die "the produced file is EMPTY -- FAILED build" ;;
    notiso) die "no CD001 magic at 0x8001 -- this is not an ISO 9660 image, FAILED build" ;;
    noboot) die "ISO 9660 but NO El Torito boot record -- it would not boot, FAILED build" ;;
    *)      die "could not judge the image structure -- refusing to call this a success" ;;
  esac
else
  echo "  boot     : not checked (structural check is ISO-only)"
fi
if [ "$rc" -ne 0 ]; then
  echo
  echo "  NOTE: the builder exited ${rc} but produced a usable image. Something in its"
  echo "        teardown failed; the artifact above is real. Verify it before shipping:"
  echo "        file \"$ART\"   # expect: ISO 9660 ... (bootable)"
fi
exit 0
