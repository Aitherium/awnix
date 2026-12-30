#!/bin/sh
# aither-spark-selfheal -- Periodic NIC / Wi-Fi keepalive / Headscale / Tailscale self-heal
# for awnix sovereign mesh coordinators (e.g., DGX Spark).
# Supports `--nic-only` (invoked by aitherd-broker selfheal.nic_tune).
# Installed at /usr/libexec/awnix/aither-spark-selfheal (0755).
set +e

NIC_ONLY=0
[ "${1:-}" = "--nic-only" ] && NIC_ONLY=1

# 1. Check-before-write NIC tuning:
#    - Keep Wi-Fi power_save off without poking already-off interfaces
#    - Keep Realtek EEE off ONLY if currently enabled (avoids repeated r8169 PHY resets)
#    - Disable r8169 TSO/GSO to prevent RTL8127A NETDEV WATCHDOG TX queue hangs
for netdev in /sys/class/net/*; do
    iface=$(basename "$netdev")
    case "$iface" in
        lo|tailscale*|aithernet*|wg*|docker*|podman*|cni*|virbr*|veth*|br-*) continue ;;
    esac
    if [ -d "$netdev/wireless" ]; then
        if command -v iw >/dev/null 2>&1; then
            ps_state=$(iw dev "$iface" get power_save 2>/dev/null | awk '{print $NF}')
            [ "$ps_state" = "off" ] || iw dev "$iface" set power_save off 2>/dev/null || true
        fi
    else
        if command -v ethtool >/dev/null 2>&1; then
            eee_state=$(ethtool --show-eee "$iface" 2>/dev/null | awk -F': *' '/EEE status:/{print $2; exit}')
            case "$eee_state" in
                enabled*) ethtool --set-eee "$iface" eee off 2>/dev/null || true ;;
            esac
            drv=$(ethtool -i "$iface" 2>/dev/null | awk '/^driver:/{print $2; exit}')
            if [ "$drv" = "r8169" ]; then
                if ethtool -k "$iface" 2>/dev/null | grep -Eq '^(tcp-segmentation-offload|generic-segmentation-offload): on'; then
                    ethtool -K "$iface" tso off gso off 2>/dev/null || true
                fi
            fi
        fi
    fi
done

# Keep PCIe ASPM sysfs toggles disabled on mt7925e / r8169 devices when exposed
for pci_link in /sys/bus/pci/devices/*/link; do
    [ -d "$pci_link" ] || continue
    drv_path=$(readlink -f "$(dirname "$pci_link")/driver" 2>/dev/null || true)
    case "$(basename "$drv_path")" in
        mt7925e|r8169)
            for p in l0s_aspm l1_aspm l1_1_aspm l1_2_aspm clkpm; do
                if [ -w "$pci_link/$p" ] && [ "$(cat "$pci_link/$p" 2>/dev/null || true)" = "1" ]; then
                    echo 0 > "$pci_link/$p" 2>/dev/null || true
                fi
            done
            ;;
    esac
done

[ "$NIC_ONLY" -eq 1 ] && exit 0

# 1b. Wi-Fi default-gateway keepalive, silent-AP-drop (Deauth Reason 7), and
#     mt7925e firmware-wedge recovery.
#     - Miss 3: non-destructive wpa_cli reassociate
#     - Miss 5: nmcli reconnect
#     - Miss 7 (or 4 ticks with NO default route): reload wedged mt7925e driver
MISS_FILE="${AWNIX_WIFI_MISS_FILE:-/run/aither-wifi-gw-misses}"
DEF_LINE=$(ip -4 route show default 2>/dev/null | head -n 1)
DEF_GW=$(printf '%s\n' "$DEF_LINE" | awk '{for(i=1;i<=NF;i++) if($i=="via") {print $(i+1); exit}}')
DEF_DEV=$(printf '%s\n' "$DEF_LINE" | awk '{for(i=1;i<=NF;i++) if($i=="dev") {print $(i+1); exit}}')

_reload_wifi_driver() {
    _wdev="$1"
    _drv=$(basename "$(readlink -f "/sys/class/net/${_wdev}/device/driver" 2>/dev/null || true)")
    case "$_drv" in
        mt7925e|mt7921e)
            logger -t aither-spark-selfheal "Reloading wedged Wi-Fi driver ${_drv} for ${_wdev}"
            modprobe -r "$_drv" 2>/dev/null || true
            sleep 2
            modprobe "$_drv" 2>/dev/null || true
            sleep 2
            command -v nmcli >/dev/null 2>&1 && nmcli dev connect "$_wdev" >/dev/null 2>&1 || true
            ;;
    esac
}

if [ -n "$DEF_GW" ] && [ -n "$DEF_DEV" ] && [ -d "/sys/class/net/${DEF_DEV}/wireless" ]; then
    if ping -c 1 -W 2 -I "$DEF_DEV" "$DEF_GW" >/dev/null 2>&1; then
        rm -f "$MISS_FILE"
    else
        misses=0
        [ -r "$MISS_FILE" ] && misses=$(cat "$MISS_FILE" 2>/dev/null || echo 0)
        misses=$((misses + 1))
        printf '%s\n' "$misses" > "$MISS_FILE" 2>/dev/null || true
        if [ "$misses" -eq 3 ]; then
            logger -t aither-spark-selfheal "Wi-Fi ${DEF_DEV} missed 3 gateway pings to ${DEF_GW}; running wpa_cli reassociate"
            command -v wpa_cli >/dev/null 2>&1 && wpa_cli -i "$DEF_DEV" reassociate >/dev/null 2>&1 || true
        elif [ "$misses" -eq 5 ]; then
            logger -t aither-spark-selfheal "Wi-Fi ${DEF_DEV} missed 5 gateway pings to ${DEF_GW}; bouncing NM connection"
            if command -v nmcli >/dev/null 2>&1; then
                con_uuid=$(nmcli -t -f UUID,DEVICE con show --active 2>/dev/null | awk -F: -v d="$DEF_DEV" '$2==d{print $1; exit}')
                if [ -n "$con_uuid" ]; then
                    nmcli con down uuid "$con_uuid" >/dev/null 2>&1 || true
                    sleep 1
                    nmcli con up uuid "$con_uuid" >/dev/null 2>&1 || true
                else
                    nmcli dev connect "$DEF_DEV" >/dev/null 2>&1 || true
                fi
            fi
        elif [ "$misses" -ge 7 ]; then
            rm -f "$MISS_FILE"
            _reload_wifi_driver "$DEF_DEV"
        fi
    fi
elif [ -z "$DEF_GW" ]; then
    # Default route vanished completely (e.g. disconnected Wi-Fi or failed con up):
    # never stay stranded — reconnect saved Wi-Fi or reload wedged mt7925e driver.
    wifi_dev=""
    for netdev in /sys/class/net/*; do
        if [ -d "$netdev/wireless" ]; then
            wifi_dev=$(basename "$netdev")
            break
        fi
    done
    if [ -n "$wifi_dev" ]; then
        misses=0
        [ -r "$MISS_FILE" ] && misses=$(cat "$MISS_FILE" 2>/dev/null || echo 0)
        misses=$((misses + 1))
        printf '%s\n' "$misses" > "$MISS_FILE" 2>/dev/null || true
        if [ "$misses" -ge 4 ]; then
            rm -f "$MISS_FILE"
            _reload_wifi_driver "$wifi_dev"
        else
            logger -t aither-spark-selfheal "No default route (miss ${misses}); reconnecting Wi-Fi ${wifi_dev}"
            command -v nmcli >/dev/null 2>&1 && nmcli dev connect "$wifi_dev" >/dev/null 2>&1 || true
        fi
    fi
fi

# 2. Self-heal Headscale + Caddy ingress if this host runs aither-headscale.service
CURL_BIN="${AWNIX_CURL_BIN:-curl}"
HS_HOST="${AWNIX_HS_HOST:-hs.aitherium.com}"
HS_URL="${AWNIX_HS_PROBE_URL:-https://${HS_HOST}/key?v=148}"

resolve_ca_bundle() {
    # Explicit override: fail closed if configured but unreadable.
    if [ -n "${AITHER_CA_BUNDLE:-}" ]; then
        if [ -r "$AITHER_CA_BUNDLE" ] && [ -s "$AITHER_CA_BUNDLE" ]; then
            printf '%s\n' "$AITHER_CA_BUNDLE"
            return 0
        fi
        return 1
    fi
    # Prefer combined public+internal CA bundles, then system CA stores (public ACME),
    # then internal-only CAs.
    for cand in \
        /etc/aither/tls/ca-bundle-with-fleet.pem \
        /etc/aither/tls/combined-ca-bundle.pem \
        /etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem \
        /etc/ssl/certs/ca-certificates.crt \
        /etc/ssl/cert.pem \
        /etc/aither/tls/ca-chain.pem \
        /etc/aither/tls/ca-bundle.pem \
        /etc/aither/tls/ca.crt; do
        if [ -r "$cand" ] && [ -s "$cand" ]; then
            printf '%s\n' "$cand"
            return 0
        fi
    done
    return 1
}

if systemctl is-enabled --quiet aither-headscale.service 2>/dev/null; then
    HS_IP=$(ip -4 -o addr show scope global 2>/dev/null | awk '$2 !~ /^(tailscale|podman|docker|cni|br-|veth)/ {split($4,a,"/"); print a[1]; exit}')
    if [ -n "$HS_IP" ]; then
        CA_BUNDLE=$(resolve_ca_bundle)
        if [ -z "$CA_BUNDLE" ]; then
            logger -t aither-spark-selfheal "Headscale TLS probe aborted on ${HS_IP}: no readable CA bundle (fail-closed)"
        else
            # Strict CA-verified TLS probe; certificate verification is never disabled.
            HS_CODE=$("$CURL_BIN" -sS --proto '=https' --cacert "$CA_BUNDLE" --max-time 4 --resolve "${HS_HOST}:443:${HS_IP}" -w "%{http_code}" "$HS_URL" -o /dev/null 2>/dev/null)
            if [ "$HS_CODE" != "200" ]; then
                logger -t aither-spark-selfheal "Headscale TLS probe failed on ${HS_IP} (HTTP=${HS_CODE}); restarting headscale + caddy"
                systemctl restart aither-headscale.service aither-headscale-caddy.service 2>/dev/null || true
            fi
        fi
    fi
fi

# 3. Self-heal tailscaled if enabled and not Running
if systemctl is-enabled --quiet tailscaled.service 2>/dev/null; then
    if ! tailscale status --peers=false --json 2>/dev/null | grep -q '"BackendState": *"Running"'; then
        logger -t aither-spark-selfheal "tailscaled not Running; restarting"
        systemctl restart tailscaled.service 2>/dev/null || true
    fi
fi
exit 0
