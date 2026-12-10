#!/bin/sh
# aither-spark-selfheal -- Periodic NIC / Headscale / Tailscale self-heal probe
# for awnix sovereign mesh coordinators (e.g., DGX Spark).
# Installed at /usr/libexec/awnix/aither-spark-selfheal (0755).
set +e

# 1. Keep Realtek EEE off on all wired NICs and Wi-Fi power-save off on wireless NICs
for netdev in /sys/class/net/*; do
    iface=$(basename "$netdev")
    case "$iface" in
        lo|tailscale*|aithernet*|wg*|docker*|podman*|cni*|virbr*|veth*|br-*) continue ;;
    esac
    if [ -d "$netdev/wireless" ]; then
        command -v iw >/dev/null 2>&1 && iw dev "$iface" set power_save off 2>/dev/null || true
    else
        command -v ethtool >/dev/null 2>&1 && ethtool --set-eee "$iface" eee off 2>/dev/null || true
    fi
done

# 2. Self-heal Headscale + Caddy ingress if this host runs aither-headscale.service
if systemctl is-enabled --quiet aither-headscale.service 2>/dev/null; then
    HS_IP=$(ip -4 -o addr show scope global 2>/dev/null | awk '$2 !~ /^(tailscale|podman|docker|cni|br-|veth)/ {split($4,a,"/"); print a[1]; exit}')
    if [ -n "$HS_IP" ]; then
        HS_CODE=$(curl -sk --max-time 4 --resolve "hs.aitherium.com:443:${HS_IP}" -w "%{http_code}" https://hs.aitherium.com/key?v=148 -o /dev/null 2>/dev/null)
        if [ "$HS_CODE" != "200" ]; then
            logger -t aither-spark-selfheal "Headscale TLS probe failed on ${HS_IP} (HTTP=${HS_CODE}); restarting headscale + caddy"
            systemctl restart aither-headscale.service aither-headscale-caddy.service 2>/dev/null || true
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
