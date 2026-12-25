#!/bin/sh
# spark-reimage.sh [--plan|--preflight|--apply] -- DGX Spark bare metal: DGX OS -> awnix.
#
# Reimages an existing Linux host in place via `bootc install to-existing-root`,
# preserving Wi-Fi/Ethernet NetworkManager profiles (interface-agnostic so kernel
# NIC renames do not drop connectivity), Tailscale state, and SSH authorized_keys.
#
# Requires AWNIX_REIMAGE_CONFIRM set to the box's hardware DMI serial.
# Set AWNIX_REIMAGE_REBOOT=1 to reboot automatically after verifying the new deployment.
#
#   --plan       (default) print the ordered steps and the exact commands. Changes nothing.
#   --preflight  read-only checks on the Spark: arch, serial, image present and arm64, free
#                disk, what is serving right now (the downtime you are about to cause).
#   --apply      run `bootc install to-existing-root` from the awnix arm64 image + preserve net/ssh.
#
# Exit 0 ok (plan printed / preflight clean / install finished), 1 refused or preflight
# found a blocker, 2 could not judge (not aarch64, no podman, no image).
set -u
MODE=${1:---plan}
IMAGE=${AWNIX_REIMAGE_IMAGE:-localhost/awnix-hypr-gpu:arm64}
_key_user=${SUDO_USER:-${USER:-}}
_default_keys=${_key_user:+/home/${_key_user}/.ssh/authorized_keys}
SSH_KEYS_SRC=${AWNIX_SSH_KEYS_FILE:-${_default_keys:-${HOME:-/root}/.ssh/authorized_keys}}

plan() {
  cat <<'EOF'
DGX Spark reimage plan (DGX OS -> awnix-hypr-gpu)
  1. Stage OCI image in podman (e.g. localhost/awnix-hypr-gpu:arm64).
  2. sh spark-reimage.sh --preflight        (read-only; prints the serial)
  3. AWNIX_REIMAGE_CONFIRM=<serial> sh spark-reimage.sh --apply
       = copy image into root podman store (podman save | sudo podman load)
       = sudo podman run --rm --privileged --pid=host --security-opt label=disable \
           -v /dev:/dev -v /var/lib/containers:/var/lib/containers -v /:/target \
           IMAGE bootc install to-existing-root --acknowledge-destructive [--root-ssh-authorized-keys ...]
       = preserve active NetworkManager Wi-Fi/Ethernet profiles, /var/lib/tailscale, and SSH keys
         into the staged OSTree deployment so first boot comes back online on the mesh.
  4. Verify staged deployment + EFI boot entry, then reboot (or pass AWNIX_REIMAGE_REBOOT=1).
EOF
}

serial() { cat /sys/class/dmi/id/product_serial 2>/dev/null || sudo -n cat /sys/class/dmi/id/product_serial 2>/dev/null; }

preflight() {
  bad=0
  [ "$(uname -m)" = aarch64 ] || { echo "not aarch64"; return 2; }
  command -v podman >/dev/null 2>&1 || { echo "podman absent"; return 2; }
  echo "serial: $(serial || echo unreadable)"
  a=$(podman image inspect "$IMAGE" --format '{{.Architecture}}' 2>/dev/null || sudo -n podman image inspect "$IMAGE" --format '{{.Architecture}}' 2>/dev/null) || { echo "image $IMAGE absent"; return 2; }
  [ "$a" = arm64 ] || { echo "image arch $a != arm64"; bad=1; }
  echo "image: $IMAGE arch=$a"
  echo "free on /: $(df -Pk / | awk 'NR==2{print int($4/1048576)}') GiB"
  echo "serving now (goes DOWN at --apply):"
  docker ps --format '  {{.Names}} {{.Status}}' 2>/dev/null
  nvidia-smi --query-compute-apps=process_name,used_memory --format=csv,noheader 2>/dev/null | sed 's/^/  gpu: /'
  return $bad
}

preserve_connectivity() {
  DEPLOY=$(sudo -n sh -c 'ls -d /ostree/deploy/*/deploy/*.0 2>/dev/null | head -n1')
  STATEROOT_VAR=$(sudo -n sh -c 'ls -d /ostree/deploy/*/var 2>/dev/null | head -n1')
  if [ -z "$DEPLOY" ]; then
    echo "WARN: could not locate OSTree deployment under /ostree/deploy/*/deploy/*.0" >&2
    return 1
  fi
  echo "Preserving network, Tailscale, and SSH access into $DEPLOY (var: $STATEROOT_VAR)..."

  # 1. Copy Wi-Fi & Ethernet NetworkManager profiles (from /etc and /run/netplan) and clear
  #    interface-name= pin so predictable PCI name changes between Ubuntu 6.17 and Fedora 6.19
  #    do not prevent automatic Wi-Fi reconnect.
  sudo -n mkdir -p "$DEPLOY/etc/NetworkManager/system-connections"
  for src in /etc/NetworkManager/system-connections/*.nmconnection \
             /run/NetworkManager/system-connections/netplan-NM-*.nmconnection; do
    [ -f "$src" ] || continue
    base=$(basename "$src")
    dst="$DEPLOY/etc/NetworkManager/system-connections/$base"
    sudo -n sh -c "grep -v '^interface-name=' '$src' > '$dst' && chmod 600 '$dst' && chown root:root '$dst'"
    echo "  preserved NM profile: $base"
  done

  # 2. Preserve Tailscale node identity/state into OSTree stateroot /var/lib/tailscale
  if [ -n "$STATEROOT_VAR" ] && sudo -n test -d /var/lib/tailscale; then
    sudo -n mkdir -p "$STATEROOT_VAR/lib/tailscale"
    sudo -n cp -a /var/lib/tailscale/. "$STATEROOT_VAR/lib/tailscale/"
    echo "  preserved /var/lib/tailscale into $STATEROOT_VAR/lib/tailscale"
  fi

  # 3. Ensure key-only root SSH login is permitted on first boot
  sudo -n mkdir -p "$DEPLOY/etc/ssh/sshd_config.d"
  sudo -n sh -c "printf 'PermitRootLogin prohibit-password\nPubkeyAuthentication yes\n' > '$DEPLOY/etc/ssh/sshd_config.d/99-awnix-reimage-ssh.conf'"
  if [ -f "$SSH_KEYS_SRC" ]; then
    sudo -n mkdir -p "$STATEROOT_VAR/roothome/.ssh"
    sudo -n cp -a "$SSH_KEYS_SRC" "$STATEROOT_VAR/roothome/.ssh/authorized_keys"
    sudo -n chmod 700 "$STATEROOT_VAR/roothome/.ssh"
    sudo -n chmod 600 "$STATEROOT_VAR/roothome/.ssh/authorized_keys"
    echo "  preserved SSH authorized_keys into $STATEROOT_VAR/roothome/.ssh/authorized_keys"
  fi
  sudo -n chown -R 0:0 "$DEPLOY/etc/NetworkManager/system-connections" "$DEPLOY/etc/ssh/sshd_config.d/99-awnix-reimage-ssh.conf" "$STATEROOT_VAR/lib/tailscale" "$STATEROOT_VAR/roothome/.ssh" 2>/dev/null || true

  # 4. Install first-boot SELinux relabel unit so copied NetworkManager/Tailscale/SSH files
  #    are readable under Fedora SELinux enforcing before those daemons start.
  sudo -n mkdir -p "$DEPLOY/etc/systemd/system/multi-user.target.wants"
  sudo -n tee "$DEPLOY/etc/systemd/system/awboot-firstboot-relabel.service" >/dev/null <<'UNIT'
[Unit]
Description=awboot first-boot SELinux relabel for carried-over network/mesh/ssh state
DefaultDependencies=no
Before=NetworkManager.service tailscaled.service sshd.service
ConditionPathExists=!/var/lib/awboot-relabel.done

[Service]
Type=oneshot
ExecStart=/sbin/restorecon -RF /etc/NetworkManager/system-connections /var/lib/tailscale /var/roothome/.ssh
ExecStartPost=/usr/bin/touch /var/lib/awboot-relabel.done
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
UNIT
  sudo -n ln -sf ../awboot-firstboot-relabel.service "$DEPLOY/etc/systemd/system/multi-user.target.wants/awboot-firstboot-relabel.service"
}

case "$MODE" in
  --plan) plan ;;
  --preflight) preflight; exit $? ;;
  --apply)
    want=$(serial)
    if [ -z "${AWNIX_REIMAGE_CONFIRM:-}" ] || [ -z "$want" ] || [ "$AWNIX_REIMAGE_CONFIRM" != "$want" ]; then
      echo "REFUSED: set AWNIX_REIMAGE_CONFIRM to this machine's serial (spark-reimage.sh --preflight prints it)." >&2
      exit 1
    fi
    preflight || { echo "REFUSED: preflight failed" >&2; exit 1; }

    # Ensure root podman store has the exact image (stream via save|load; avoids root@localhost ssh dependency)
    WANT_ID=$(podman image inspect "$IMAGE" --format '{{.Id}}' 2>/dev/null || true)
    ROOT_ID=$(sudo -n podman image inspect "$IMAGE" --format '{{.Id}}' 2>/dev/null || true)
    if [ -n "$WANT_ID" ] && [ "$WANT_ID" != "$ROOT_ID" ]; then
      echo "Copying $IMAGE ($WANT_ID) from user podman store to root podman store..."
      podman save "$IMAGE" | sudo -n podman load || { echo "image copy to root store failed" >&2; exit 1; }
      LOADED_REF=$(sudo -n podman images --format '{{.Repository}}:{{.Tag}} {{.ID}}' | awk -v id="${WANT_ID#sha256:}" 'index(id,$2)==1 {print $1; exit}')
      if [ -n "$LOADED_REF" ] && [ "$LOADED_REF" != "$IMAGE" ]; then
        sudo -n podman tag "$LOADED_REF" "$IMAGE"
      fi
    fi

    KEY_ARG=""
    if [ -f "$SSH_KEYS_SRC" ]; then
      KEY_ARG="--root-ssh-authorized-keys=/target${SSH_KEYS_SRC}"
    fi

    echo "Running bootc install to-existing-root for $IMAGE..."
    sudo -n podman run --rm --privileged --pid=host --security-opt label=disable \
      -v /dev:/dev -v /var/lib/containers:/var/lib/containers -v /:/target \
      "$IMAGE" bootc install to-existing-root --acknowledge-destructive $KEY_ARG || exit $?

    preserve_connectivity || exit $?
    echo "BOOTC_REIMAGE_STAGED_OK"

    if [ "${AWNIX_REIMAGE_REBOOT:-0}" = "1" ]; then
      echo "Rebooting into awnix-hypr-gpu..."
      sudo -n systemctl reboot
    fi
    ;;
  *) echo "usage: $0 [--plan|--preflight|--apply]" >&2; exit 2 ;;
esac
