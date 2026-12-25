#!/bin/bash
# awnix required health check -- greenboot runs this on every boot.
#
# Exit non-zero and greenboot marks the boot FAILED. After GREENBOOT_MAX_BOOT_ATTEMPTS
# failed boots of a freshly updated deployment, the machine rolls back to the previous
# image by itself. That is the whole point: an update that breaks the box undoes itself
# instead of leaving the owner in emergency mode.
#
# WHAT THIS DELIBERATELY DOES NOT CHECK: the network. greenboot's stock
# 01_repository_dns_check fails on any box that boots without a network, which would
# roll back a laptop for being on a plane. awnix boots and works offline, so the check
# only asserts what an update can break and a location cannot.
#
# Usage:  awnix-health-check.sh            (what greenboot runs)
#         awnix-health-check.sh --self-test
set -u

fail=0
say() { echo "awnix-health: $*"; }
bad() { say "FAIL $*"; fail=1; }

check_var_writable() {
    local probe="${AWNIX_HEALTH_VAR:-/var}/.awnix-health-probe.$$"
    if ( : > "$probe" ) 2>/dev/null; then rm -f "$probe"; say "ok   /var is writable"
    else bad "/var is not writable"; fi
}

check_units() {
    # Only units this image ENABLES are held to the bar; a unit a user masked or a
    # layer never enabled is not a regression.
    local u
    for u in ${AWNIX_HEALTH_UNITS:-systemd-journald.service dbus-broker.service sshd.service NetworkManager.service aitherd-broker.socket aitherd-host.service}; do
        case "$(systemctl is-enabled "$u" 2>/dev/null)" in
            enabled|static|alias|indirect|generated) ;;
            *) say "skip $u (not enabled in this image)"; continue ;;
        esac
        if systemctl is-failed --quiet "$u"; then bad "$u failed"; else say "ok   $u"; fi
    done
}

_unit_is_enabled() {
    local u="$1"
    [ -n "$u" ] || return 1
    case "$(systemctl is-enabled "$u" 2>/dev/null)" in
        enabled|static|alias|indirect|generated) return 0 ;;
        *) return 1 ;;
    esac
}

check_aitherd_core() {
    # Strictly offline-safe local health check for aitherd-core when either
    # aitherd-core.service or aither-platform.target is enabled.
    local core_unit="${AWNIX_HEALTH_CORE_UNIT-aitherd-core.service}"
    local platform_target="${AWNIX_HEALTH_PLATFORM_TARGET-aither-platform.target}"
    local aitherd_bin="${AWNIX_HEALTH_AITHERD_BIN:-aitherd}"
    local label="${core_unit:-$platform_target}"
    local core_enabled=0 target_enabled=0
    [ -n "$label" ] || return 0
    _unit_is_enabled "$core_unit" && core_enabled=1
    _unit_is_enabled "$platform_target" && target_enabled=1
    if [ "$core_enabled" -eq 0 ] && [ "$target_enabled" -eq 0 ]; then
        say "skip $label (not enabled in this image)"
        return 0
    fi
    if [ "$target_enabled" -eq 1 ] && systemctl is-failed --quiet "$platform_target"; then
        bad "$platform_target failed"
        return
    fi
    if [ -n "$core_unit" ] && systemctl is-failed --quiet "$core_unit"; then
        bad "$core_unit failed"
        return
    fi
    if ! command -v "$aitherd_bin" >/dev/null 2>&1; then
        bad "$label is enabled but $aitherd_bin is not installed"
        return
    fi
    if "$aitherd_bin" core health --local-only >/dev/null 2>&1; then
        say "ok   $label (aitherd core health --local-only)"
    else
        bad "$label failed offline health check (aitherd core health --local-only)"
    fi
}

check_bootc() {
    [ "${AWNIX_HEALTH_SKIP_BOOTC:-0}" = "1" ] && { say "skip bootc (skipped by self-test)"; return; }
    command -v bootc >/dev/null 2>&1 || { say "skip bootc (not installed)"; return; }
    if bootc status --format=json >/dev/null 2>&1 || bootc status >/dev/null 2>&1; then
        say "ok   bootc status answers"
    else
        bad "bootc status does not answer -- the update plane itself is broken"
    fi
}

self_test() {
    local d sb rc skip_bootc=0
    [ "$(id -u)" -ne 0 ] && skip_bootc=1
    d=$(mktemp -d)
    sb=$(mktemp -d)
    AWNIX_HEALTH_VAR="$d" AWNIX_HEALTH_UNITS=" " AWNIX_HEALTH_CORE_UNIT="" AWNIX_HEALTH_PLATFORM_TARGET="" AWNIX_HEALTH_SKIP_BOOTC="$skip_bootc" bash "$0" >/dev/null; rc=$?
    [ "$rc" -eq 0 ] || { rm -rf "$d" "$sb"; echo "SELF-TEST FAILED: a healthy fixture reported $rc"; exit 1; }
    chmod 0500 "$d"
    if [ "$(id -u)" -ne 0 ]; then
        AWNIX_HEALTH_VAR="$d" AWNIX_HEALTH_UNITS=" " AWNIX_HEALTH_CORE_UNIT="" AWNIX_HEALTH_PLATFORM_TARGET="" AWNIX_HEALTH_SKIP_BOOTC="$skip_bootc" bash "$0" >/dev/null; rc=$?
        [ "$rc" -ne 0 ] || { chmod 0700 "$d"; rm -rf "$d" "$sb"; echo "SELF-TEST FAILED: an unwritable /var passed"; exit 1; }
    fi
    chmod 0700 "$d"
    # Verify offline-safe aitherd-core / aither-platform.target health-check parity
    cat > "$sb/systemctl" <<'EOF'
#!/bin/bash
if [ "$1" = "is-enabled" ]; then
    case "$2" in
        aitherd-core.service) echo "${STUB_CORE_STATE:-disabled}"; [ "${STUB_CORE_STATE:-disabled}" = "disabled" ] && exit 1; exit 0 ;;
        aither-platform.target) echo "${STUB_TARGET_STATE:-disabled}"; [ "${STUB_TARGET_STATE:-disabled}" = "disabled" ] && exit 1; exit 0 ;;
        *) echo disabled; exit 1 ;;
    esac
fi
if [ "$1" = "is-failed" ]; then
    [ "$3" = "${STUB_FAIL_UNIT:-}" ] && exit 0
    exit 1
fi
exit 0
EOF
    cat > "$sb/aitherd" <<'EOF'
#!/bin/bash
[ "$*" = "core health --local-only" ] && exit "${STUB_CORE_RC:-0}"
exit 2
EOF
    chmod 0755 "$sb/systemctl" "$sb/aitherd"
    # 1. Both disabled -> skips cleanly (never breaks offline boots without aitherd)
    PATH="$sb:/usr/bin:/bin" AWNIX_HEALTH_VAR="$d" AWNIX_HEALTH_UNITS=" " AWNIX_HEALTH_SKIP_BOOTC=1 bash "$0" >/dev/null; rc=$?
    [ "$rc" -eq 0 ] || { rm -rf "$d" "$sb"; echo "SELF-TEST FAILED: disabled core/target reported $rc"; exit 1; }
    # 2. aither-platform.target enabled + healthy local core -> passes
    PATH="$sb:/usr/bin:/bin" STUB_TARGET_STATE=enabled STUB_CORE_RC=0 AWNIX_HEALTH_VAR="$d" AWNIX_HEALTH_UNITS=" " AWNIX_HEALTH_SKIP_BOOTC=1 bash "$0" >/dev/null; rc=$?
    [ "$rc" -eq 0 ] || { rm -rf "$d" "$sb"; echo "SELF-TEST FAILED: enabled aither-platform.target healthy reported $rc"; exit 1; }
    # 3. aither-platform.target enabled + unhealthy local core -> fails
    PATH="$sb:/usr/bin:/bin" STUB_TARGET_STATE=enabled STUB_CORE_RC=1 AWNIX_HEALTH_VAR="$d" AWNIX_HEALTH_UNITS=" " AWNIX_HEALTH_SKIP_BOOTC=1 bash "$0" >/dev/null; rc=$?
    [ "$rc" -ne 0 ] || { rm -rf "$d" "$sb"; echo "SELF-TEST FAILED: enabled aither-platform.target unhealthy passed"; exit 1; }
    rm -rf "$d" "$sb"
    echo "SELF-TEST PASS"
    exit 0
}

[ "${1:-}" = "--self-test" ] && self_test

check_var_writable
check_units
check_aitherd_core
check_bootc
exit "$fail"
