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
