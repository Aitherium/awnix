#!/usr/bin/env bash
# awnix-boot-proof.sh -- does an awnix desktop image actually BOOT to its greeter?
#
# The image lane (build_awnix_images.py) proves an image builds and that its files and
# enabled units are present. Neither says the machine starts. This does:
#
#   1. derive localhost/awnix-boot-proof from the image under test: + one probe unit and
#      a serial console (Containerfile.boot-proof) -- nothing else changes
#   2. `bootc install to-disk --via-loopback` it onto a raw disk
#   3. boot that disk under qemu+KVM with UEFI (OVMF) firmware and a serial log
#   4. wait for the probe's AWNIX-BOOT-PROOF line, take a screenshot of the VGA console
#   5. boot_proof_verdict.py turns the serial log into verdict.json
#
# Usage (root, Linux, podman + qemu-system-x86_64 + OVMF + python3, usable /dev/kvm):
#   awnix-boot-proof.sh --image localhost/awnix-hypr:latest [--work DIR]
#                       [--timeout SECONDS] [--firmware uefi|bios] [--strict]
#
# Exit: 0 BOOTS (or BOOTS-DEGRADED without --strict) · 1 DOES-NOT-BOOT · 2 UNJUDGED
# (no KVM, a tool missing, the install failed before anything booted). The last stdout
# line is `AWNIX-BOOT-VERDICT: <V>`.
#
# What it cannot prove: a headless VM has no GPU, so nobody logs in and the Wayland
# session (Hyprland, waybar, the theme) is never started. It proves the machine reaches
# graphical.target with greetd running its greeter, and names every failed unit.
#
# Never run on a workstation that matters: it installs an OS image to a 20G disk file
# and boots a VM. It is meant for .github/workflows/awnix-boot-proof.yml (hosted ubuntu
# runner with /dev/kvm). Nothing is pushed, signed or published.
set -uo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
IMAGE=""
WORK=/var/tmp/awnix-boot-proof
BOOT_TIMEOUT=900
FIRMWARE=uefi
STRICT=""
PROOF_TAG=localhost/awnix-boot-proof:latest

die2() { echo "boot-proof: $*"; echo "AWNIX-BOOT-VERDICT: UNJUDGED"; exit 2; }
usage() { sed -n '2,29p' "$0"; }

while [ $# -gt 0 ]; do
    case "$1" in
        --image) IMAGE="$2"; shift 2 ;;
        --work) WORK="$2"; shift 2 ;;
        --timeout) BOOT_TIMEOUT="$2"; shift 2 ;;
        --firmware) FIRMWARE="$2"; shift 2 ;;
        --strict) STRICT="--strict"; shift ;;
        -h|--help) usage; exit 0 ;;
        *) usage; die2 "unknown argument: $1" ;;
    esac
done

[ -n "$IMAGE" ] || die2 "--image is required"
case "$FIRMWARE" in uefi|bios) ;; *) die2 "--firmware must be uefi or bios" ;; esac
case "$BOOT_TIMEOUT" in ''|*[!0-9]*) die2 "--timeout must be a number of seconds" ;; esac
[ "$(id -u)" -eq 0 ] || die2 "run as root (bootc install and loop devices need it)"
for t in podman python3 qemu-system-x86_64; do
    command -v "$t" >/dev/null 2>&1 || die2 "missing tool: $t"
done
[ -e /dev/kvm ] && [ -r /dev/kvm ] && [ -w /dev/kvm ] \
    || die2 "/dev/kvm is not usable here -- a TCG boot of a desktop image proves nothing in a CI budget"
podman image exists "$IMAGE" || die2 "image $IMAGE is not in local storage -- build it first"

OVMF_CODE=""; OVMF_VARS=""
if [ "$FIRMWARE" = uefi ]; then
    for d in /usr/share/OVMF /usr/share/edk2/ovmf; do
        for pair in "OVMF_CODE_4M.fd OVMF_VARS_4M.fd" "OVMF_CODE.fd OVMF_VARS.fd"; do
            # shellcheck disable=SC2086
            set -- $pair
            if [ -z "$OVMF_CODE" ] && [ -f "$d/$1" ] && [ -f "$d/$2" ]; then
                OVMF_CODE="$d/$1"; OVMF_VARS="$d/$2"
            fi
        done
    done
    [ -n "$OVMF_CODE" ] || die2 "no OVMF firmware found (install the ovmf package)"
fi

mkdir -p "$WORK"
SERIAL="$WORK/serial.log"
DISK="$WORK/disk.raw"
QMP="$WORK/qmp.sock"
: > "$WORK/harness.log"
log() { echo "$*" | tee -a "$WORK/harness.log"; }
STARTED=$(date -u +%FT%TZ)
QPID=""
cleanup() { [ -n "$QPID" ] && kill "$QPID" 2>/dev/null; rm -f "$QMP"; }
trap cleanup EXIT

# ── 1. the probe image ────────────────────────────────────────────────────────────
log "== derive $PROOF_TAG from $IMAGE"
podman build --pull=never -f "$HERE/Containerfile.boot-proof" --build-arg BASE="$IMAGE" \
    -t "$PROOF_TAG" "$HERE" > "$WORK/build.log" 2>&1 \
    || { tail -20 "$WORK/build.log"; die2 "the probe image did not build"; }
IMAGE_ID=$(podman image inspect --format '{{.Id}}' "$IMAGE" 2>/dev/null)
log "   image under test: $IMAGE ($IMAGE_ID)"

# ── 2. install to a raw disk ──────────────────────────────────────────────────────
rm -f "$DISK"; truncate -s 20G "$DISK"
FSARG=""
podman run --rm "$PROOF_TAG" sh -c 'cat /usr/lib/bootc/install/*.toml 2>/dev/null' \
    | grep -qE '^[[:space:]]*type[[:space:]]*=' || FSARG="--filesystem xfs"
log "== bootc install to-disk $FSARG"
# shellcheck disable=SC2086
podman run --rm --privileged --pid=host --security-opt label=type:unconfined_t \
    -v /var/lib/containers:/var/lib/containers -v /dev:/dev -v "$WORK":/output \
    "$PROOF_TAG" \
    bootc install to-disk --via-loopback --generic-image --skip-fetch-check $FSARG \
        --target-imgref "$PROOF_TAG" /output/disk.raw \
    > "$WORK/install.log" 2>&1 \
    || { tail -30 "$WORK/install.log"; die2 "bootc install to-disk failed"; }

# ── 3. boot it ────────────────────────────────────────────────────────────────────
: > "$SERIAL"
FW=()
if [ "$FIRMWARE" = uefi ]; then
    cp "$OVMF_VARS" "$WORK/ovmf-vars.fd"
    FW=(-drive "if=pflash,format=raw,unit=0,readonly=on,file=$OVMF_CODE"
        -drive "if=pflash,format=raw,unit=1,file=$WORK/ovmf-vars.fd")
fi
log "== boot ($FIRMWARE, kvm, up to ${BOOT_TIMEOUT}s)"
qemu-system-x86_64 -name awnix-boot-proof \
    -machine q35,accel=kvm -cpu host -smp 2 -m 4096 \
    "${FW[@]}" \
    -drive file="$DISK",format=raw,if=virtio,cache=unsafe \
    -netdev user,id=n0 -device virtio-net-pci,netdev=n0 \
    -chardev file,id=s0,path="$SERIAL" -serial chardev:s0 \
    -qmp "unix:$QMP,server=on,wait=off" \
    -display none -no-reboot >> "$WORK/qemu.log" 2>&1 &
QPID=$!

# ── 4. wait for the probe ─────────────────────────────────────────────────────────
deadline=$(( $(date +%s) + BOOT_TIMEOUT ))
seen=false
while [ "$(date +%s)" -lt "$deadline" ]; do
    if grep -aq 'AWNIX-BOOT-PROOF:' "$SERIAL" 2>/dev/null; then seen=true; break; fi
    kill -0 "$QPID" 2>/dev/null || { log "   qemu exited before the probe reported"; break; }
    sleep 5
done
if [ "$seen" = true ]; then
    for _ in $(seq 1 12); do grep -aq 'AWNIX-BOOT-END' "$SERIAL" && break; sleep 5; done
    log "   probe reported after $(( $(date +%s) - deadline + BOOT_TIMEOUT ))s"
else
    log "   NO probe line; serial tail:"
    tail -c 3000 "$SERIAL" | tr -d '\r' | tail -40 | tee -a "$WORK/harness.log"
fi

# The VGA console as the machine left it (the greeter on tty1). Evidence, not a gate.
if kill -0 "$QPID" 2>/dev/null; then
    python3 - "$QMP" "$WORK/screen.png" <<'PY' >> "$WORK/harness.log" 2>&1 || true
import json, socket, sys
s = socket.socket(socket.AF_UNIX); s.settimeout(30); s.connect(sys.argv[1])
f = s.makefile("rw")
f.readline()
for cmd in ({"execute": "qmp_capabilities"},
            {"execute": "screendump", "arguments": {"filename": sys.argv[2], "format": "png"}}):
    f.write(json.dumps(cmd) + "\n"); f.flush()
    while True:
        r = json.loads(f.readline())
        if "return" in r or "error" in r:
            print("qmp", cmd["execute"], "->", r)
            break
PY
fi
kill "$QPID" 2>/dev/null; wait "$QPID" 2>/dev/null; QPID=""

# ── 5. verdict ────────────────────────────────────────────────────────────────────
log "== verdict"
python3 "$HERE/boot_proof_verdict.py" --serial "$SERIAL" --out "$WORK/verdict.json" $STRICT \
    --meta "image=$IMAGE" --meta "image_id=$IMAGE_ID" --meta "firmware=$FIRMWARE" \
    --meta "runner=${RUNNER_NAME:-$(hostname)} (${RUNNER_ENVIRONMENT:-local})" \
    --meta "gh_run_id=${GITHUB_RUN_ID:-}" --meta "git_sha=${GITHUB_SHA:-}" \
    --meta "started_at=$STARTED" --meta "ended_at=$(date -u +%FT%TZ)"
exit $?
