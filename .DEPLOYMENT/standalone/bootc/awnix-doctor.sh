#!/bin/sh
# awnix doctor -- one table of every plane's own health verdict (installed as
# /usr/libexec/awnix/awnix-doctor, run as `awnix doctor`).
#
# It judges NOTHING itself: each row is the owning CLI's doctor/status verb and its
# exit code (0 ok, 1 failed, 2 could not judge, 3 not entitled). A plane whose CLI is
# not installed is `absent`, which counts as could-not-judge, never as fine.
#
#   awnix doctor [--json]
#   awnix doctor --bundle     also write a REDACTED support tarball to /var/tmp
#   awnix doctor --self-test | --list-verbs
#
# Exit: 1 if any plane failed; else 2 if any could not be judged; else 0.
set -u

AWNIX="${AWNIX_DOCTOR_AWNIX:-/usr/bin/awnix}"
AITHEROS="${AWNIX_DOCTOR_AITHEROS:-/usr/bin/aitheros}"
BUNDLE_DIR="${AWNIX_DOCTOR_BUNDLE_DIR:-/var/tmp}"
TIMEOUT="${AWNIX_DOCTOR_TIMEOUT:-60}"

# name|argv (space-separated, no user input ever reaches these)
CHECKS='license|AITHEROS license doctor
updates|AWNIX update doctor
components|AWNIX component list --json
endpoints|AWNIX endpoints probe --json
console|AWNIX console status --json
setup|AWNIX setup --status --json
renewal|AWNIX renewal status --json
offline|AWNIX offline-update status --json
security|AWNIX security doctor --json
ops|AWNIX ops-doctor --json'

# Strip anything shaped like a credential before it leaves the box.
redact() {
    sed -e 's/AITHER1\.[A-Za-z0-9_=-]*\.[A-Za-z0-9_=-]*/AITHER1.<redacted>/g' \
        -e 's/gh[pousr]_[A-Za-z0-9]\{20,\}/<redacted-token>/g' \
        -e 's/x-access-token:[^"[:space:]]*/x-access-token:<redacted>/g' \
        -e 's/\(PROTON_PASS_[A-Z_]*TOKEN\)=[^"[:space:]]*/\1=<redacted>/g' \
        -e 's/"\(auth\|token\|password\|secret\)"[[:space:]]*:[[:space:]]*"[^"]*"/"\1": "<redacted>"/g'
}

have_timeout() { command -v timeout >/dev/null 2>&1; }

# run_check NAME ARGV... -> sets RC and OUT
run_check() {
    name=$1
    shift
    bin=$1
    case "$bin" in
        AWNIX) bin=$AWNIX ;;
        AITHEROS) bin=$AITHEROS ;;
    esac
    shift
    if [ ! -x "$bin" ]; then
        RC=absent
        OUT="$bin not installed"
        return
    fi
    # `awnix <verb>` with the verb missing exits 2 from the dispatcher: absent too.
    if [ "$bin" = "$AWNIX" ] && ! "$AWNIX" --list-verbs 2>/dev/null | grep -qx "$1"; then
        RC=absent
        OUT="awnix $1 not installed"
        return
    fi
    if have_timeout; then
        OUT=$(timeout "$TIMEOUT" "$bin" "$@" 2>&1)
    else
        OUT=$("$bin" "$@" 2>&1)
    fi
    RC=$?
    [ "$RC" = 124 ] && OUT="timed out after ${TIMEOUT}s"
}

verdict_of() {
    case "$1" in
        0) echo ok ;;
        1) echo FAILED ;;
        2) echo could-not-judge ;;
        3) echo not-entitled ;;
        absent) echo absent ;;
        124) echo timeout ;;
        *) echo "error($1)" ;;
    esac
}

json_str() {
    # minimal JSON string escaper for one line of text
    printf '"%s"' "$(printf '%s' "$1" | tr '\n\r\t' '   ' | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g')"
}

# Non-blocking Proton Sovereign Vault & Escrow diagnostic check.
# Inspects CLI readiness, GPG-backed pass store + PROTON_DRIVE_CREDENTIALS_STORE=pass,
# and Mirror vs Breakglass vault separation. Never reads or prints secret values.
check_proton_vault() {
    pcli="${AWNIX_DOCTOR_PASS_CLI:-$(command -v pass-cli 2>/dev/null || true)}"
    pdrv="${AWNIX_DOCTOR_PROTON_DRIVE:-$(command -v proton-drive 2>/dev/null || true)}"
    pbin="${AWNIX_DOCTOR_PASS:-$(command -v pass 2>/dev/null || true)}"
    pstore_dir="${AWNIX_DOCTOR_PASSWORD_STORE_DIR:-${PASSWORD_STORE_DIR:-${HOME:-/nonexistent}/.password-store}}"
    ptimeo="${AWNIX_DOCTOR_PROTON_TIMEOUT:-5}"
    PROTON_MIRROR_VAULT="${PROTON_PASS_MIRROR_VAULT:-AitherSecrets-Mirror}"
    PROTON_BREAKGLASS_VAULT="${PROTON_PASS_BREAKGLASS_VAULT:-Aither-Breakglass}"

    # 1. pass-cli installed & session active (status only; discard stdout/stderr)
    if [ -n "$pcli" ] && [ -x "$pcli" ]; then
        if have_timeout; then
            timeout "$ptimeo" "$pcli" info >/dev/null 2>&1
        else
            "$pcli" info >/dev/null 2>&1
        fi
        prc=$?
        if [ "$prc" = 0 ]; then
            PROTON_PASS_CLI_STATE="active"
        elif [ "$prc" = 124 ]; then
            PROTON_PASS_CLI_STATE="timeout"
        else
            PROTON_PASS_CLI_STATE="inactive"
        fi
    else
        PROTON_PASS_CLI_STATE="absent"
    fi

    # 2. proton-drive installed
    if [ -n "$pdrv" ] && [ -x "$pdrv" ]; then
        PROTON_DRIVE_STATE="installed"
    else
        PROTON_DRIVE_STATE="absent"
    fi

    # 3. pass store + PROTON_DRIVE_CREDENTIALS_STORE=pass
    if [ -z "$pbin" ] || [ ! -x "$pbin" ]; then
        PROTON_PASS_STORE_STATE="pass-absent"
    elif [ -f "${pstore_dir%/}/.gpg-id" ]; then
        PROTON_PASS_STORE_STATE="ready"
    else
        PROTON_PASS_STORE_STATE="uninitialized"
    fi

    PROTON_CREDS_STORE="${PROTON_DRIVE_CREDENTIALS_STORE:-}"
    if [ -z "$PROTON_CREDS_STORE" ] && [ "${AWNIX_DOCTOR_PROTON_IGNORE_CONFIG:-0}" != "1" ]; then
        for cfg in \
            "${XDG_CONFIG_HOME:-${HOME:-/nonexistent}/.config}/environment.d/65-proton-cli.conf" \
            /etc/environment.d/65-proton-cli.conf \
            /etc/profile.d/65-proton-cli.sh; do
            if [ -r "$cfg" ] && grep -Eq 'PROTON_DRIVE_CREDENTIALS_STORE=.*pass' "$cfg" 2>/dev/null; then
                PROTON_CREDS_STORE="pass(config)"
                break
            fi
        done
    fi
    [ -z "$PROTON_CREDS_STORE" ] && PROTON_CREDS_STORE="unset"

    # 4. Vault separation (AitherSecrets-Mirror vs Aither-Breakglass SoD invariant)
    m_lc=$(printf '%s' "$PROTON_MIRROR_VAULT" | tr '[:upper:]' '[:lower:]')
    b_lc=$(printf '%s' "$PROTON_BREAKGLASS_VAULT" | tr '[:upper:]' '[:lower:]')
    if [ -z "$m_lc" ] || [ -z "$b_lc" ] || [ "$m_lc" = "$b_lc" ]; then
        PROTON_SOD_STATE="collision"
    else
        PROTON_SOD_STATE="ok"
        if [ "$PROTON_PASS_CLI_STATE" = "active" ]; then
            if have_timeout; then
                vlist=$(timeout "$ptimeo" "$pcli" vault list 2>/dev/null || true)
            else
                vlist=$("$pcli" vault list 2>/dev/null || true)
            fi
            if [ -n "$vlist" ]; then
                if printf '%s\n' "$vlist" | grep -Fq "$PROTON_MIRROR_VAULT" \
                    && printf '%s\n' "$vlist" | grep -Fq "$PROTON_BREAKGLASS_VAULT"; then
                    PROTON_SOD_STATE="ok(vaults-verified)"
                else
                    PROTON_SOD_STATE="ok(vaults-incomplete)"
                fi
            fi
        fi
    fi

    # Advisory verdict (strictly non-blocking; never bumps doctor's $worst)
    if [ "$PROTON_SOD_STATE" = "collision" ]; then
        PROTON_VERDICT="sod-collision"
    elif [ "$PROTON_PASS_CLI_STATE" = "absent" ] && [ "$PROTON_DRIVE_STATE" = "absent" ]; then
        PROTON_VERDICT="absent"
    elif [ "$PROTON_PASS_CLI_STATE" = "active" ] \
        && [ "$PROTON_DRIVE_STATE" = "installed" ] \
        && [ "$PROTON_PASS_STORE_STATE" = "ready" ] \
        && { [ "$PROTON_CREDS_STORE" = "pass" ] || [ "$PROTON_CREDS_STORE" = "pass(config)" ]; } \
        && { [ "$PROTON_SOD_STATE" = "ok" ] || [ "$PROTON_SOD_STATE" = "ok(vaults-verified)" ]; }; then
        PROTON_VERDICT="ok"
    else
        PROTON_VERDICT="warn"
    fi

    PROTON_DETAIL=$(printf 'pass-cli=%s proton-drive=%s pass=%s store=%s sod=%s (non-blocking)' \
        "$PROTON_PASS_CLI_STATE" "$PROTON_DRIVE_STATE" "$PROTON_PASS_STORE_STATE" \
        "$PROTON_CREDS_STORE" "$PROTON_SOD_STATE" | redact | cut -c1-120)
}

doctor() {
    as_json=$1
    bundle=$2
    worst=0
    work=""
    if [ "$bundle" = 1 ]; then
        work=$(mktemp -d "${BUNDLE_DIR%/}/awnix-support.XXXXXX") || { echo "awnix doctor: cannot create a bundle dir in $BUNDLE_DIR" >&2; return 2; }
    fi
    [ "$as_json" = 1 ] || printf '%-12s %-16s %s\n' PLANE VERDICT DETAIL
    first=1
    [ "$as_json" = 1 ] && printf '{"checks": ['
    old_ifs=$IFS
    IFS='
'
    for line in $CHECKS; do
        IFS=$old_ifs
        name=${line%%|*}
        # shellcheck disable=SC2086 # the argv is a fixed literal from CHECKS
        run_check "$name" ${line#*|}
        v=$(verdict_of "$RC")
        detail=$(printf '%s' "$OUT" | redact | tail -n 1 | cut -c1-100)
        case "$RC" in
            0|3) ;;
            1|124) worst=1 ;;
            *) [ "$worst" = 1 ] || worst=2 ;;
        esac
        if [ "$as_json" = 1 ]; then
            [ "$first" = 1 ] || printf ', '
            first=0
            printf '{"plane": "%s", "exit": %s, "verdict": "%s", "detail": %s}' \
                "$name" "$( [ "$RC" = absent ] && echo null || echo "$RC")" "$v" "$(json_str "$detail")"
        else
            printf '%-12s %-16s %s\n' "$name" "$v" "$detail"
        fi
        if [ -n "$work" ]; then
            printf '%s\n' "$OUT" | redact > "$work/$name.txt"
        fi
        IFS='
'
    done
    IFS=$old_ifs
    check_proton_vault
    if [ "$as_json" = 1 ]; then
        printf '], "proton": {"blocking": false, "verdict": %s, "pass_cli": %s, "proton_drive": %s, "pass_store": %s, "credentials_store": %s, "vault_separation": %s, "mirror_vault": %s, "breakglass_vault": %s, "detail": %s}, "exit": %s}\n' \
            "$(json_str "$PROTON_VERDICT")" \
            "$(json_str "$PROTON_PASS_CLI_STATE")" \
            "$(json_str "$PROTON_DRIVE_STATE")" \
            "$(json_str "$PROTON_PASS_STORE_STATE")" \
            "$(json_str "$PROTON_CREDS_STORE")" \
            "$(json_str "$PROTON_SOD_STATE")" \
            "$(json_str "$PROTON_MIRROR_VAULT")" \
            "$(json_str "$PROTON_BREAKGLASS_VAULT")" \
            "$(json_str "$PROTON_DETAIL")" \
            "$worst"
    else
        printf '%-12s %-16s %s\n' "proton" "$PROTON_VERDICT" "$PROTON_DETAIL"
    fi
    if [ -n "$work" ]; then
        printf 'verdict=%s\npass_cli=%s\nproton_drive=%s\npass_store=%s\ncredentials_store=%s\nvault_separation=%s\nmirror_vault=%s\nbreakglass_vault=%s\n' \
            "$PROTON_VERDICT" "$PROTON_PASS_CLI_STATE" "$PROTON_DRIVE_STATE" \
            "$PROTON_PASS_STORE_STATE" "$PROTON_CREDS_STORE" "$PROTON_SOD_STATE" \
            "$PROTON_MIRROR_VAULT" "$PROTON_BREAKGLASS_VAULT" | redact > "$work/proton.txt"
    fi
    if [ -n "$work" ]; then
        {
            cat /etc/os-release 2>/dev/null
            cat /usr/lib/awnix/release.env 2>/dev/null
        } | redact > "$work/release.txt"
        if command -v bootc >/dev/null 2>&1; then
            bootc status 2>&1 | redact > "$work/bootc-status.txt"
        fi
        if command -v journalctl >/dev/null 2>&1; then
            journalctl -b --no-pager -n 2000 -u 'awnix-*' -u 'aither-license*' \
                -u 'aither-firstboot*' -u 'garg-firstboot*' 2>&1 | redact > "$work/journal.txt"
        fi
        host=$(hostname 2>/dev/null | tr -cd 'A-Za-z0-9.-')
        out="${BUNDLE_DIR%/}/awnix-support-${host:-box}-$(date -u +%Y%m%dT%H%M%SZ).tar.gz"
        if tar -czf "$out" -C "$work" . 2>/dev/null; then
            chmod 0600 "$out" 2>/dev/null
            echo "support bundle (redacted): $out" >&2
        else
            echo "awnix doctor: could not write $out" >&2
            worst=2
        fi
        rm -rf "$work"
    fi
    return "$worst"
}

self_test() {
    tmp=$(mktemp -d 2>/dev/null || mktemp -d -t awnixdoc)
    trap 'rm -rf "$tmp"' EXIT
    cat > "$tmp/awnix" <<'STUB'
#!/bin/sh
case "$1" in
  --list-verbs) printf 'update\ncomponent\nconsole\nsetup\n' ;;
  update) echo "update fine"; exit 0 ;;
  component) echo '{"ok": true}'; exit 0 ;;
  console) echo 'console AITHER1.abc.def gh'"p_"'abcdefghijklmnopqrstuvwxyz0123'; exit 1 ;;
  setup) echo "setup cannot judge"; exit 2 ;;
  *) exit 2 ;;
esac
STUB
    chmod +x "$tmp/awnix"
    fails=0
    t() {
        if [ "$2" = "$3" ]; then echo "  ok   $1"; else echo "  FAIL $1 (want '$2' got '$3')"; fails=$((fails + 1)); fi
    }
    self="$0"
    env_run() {
        AWNIX_DOCTOR_AWNIX="$tmp/awnix" AWNIX_DOCTOR_AITHEROS="$tmp/no-aitheros" \
            AWNIX_DOCTOR_BUNDLE_DIR="$tmp" \
            AWNIX_DOCTOR_PASS_CLI="$tmp/no-pass-cli" AWNIX_DOCTOR_PROTON_DRIVE="$tmp/no-proton-drive" \
            AWNIX_DOCTOR_PASS="$tmp/no-pass" AWNIX_DOCTOR_PROTON_IGNORE_CONFIG=1 \
            sh "$self" "$@"
    }
    out=$(env_run); rc=$?
    t "a FAILED plane makes the exit 1" 1 "$rc"
    t "absent license CLI is 'absent'" 1 "$(printf '%s\n' "$out" | grep -c '^license *absent')"
    t "endpoints verb missing from the dispatcher is 'absent'" 1 \
        "$(printf '%s\n' "$out" | grep -c '^endpoints *absent')"
    t "proton row is present and non-blocking" 1 "$(printf '%s\n' "$out" | grep -c '^proton *absent.*non-blocking')"
    t "table redacts envelopes and tokens" 0 "$(printf '%s\n' "$out" | grep -c 'AITHER1\.abc\|ghp_abc')"
    json=$(env_run --json)
    t "--json is one document with exit 1" 1 "$(printf '%s' "$json" | grep -c '"exit": 1}$')"
    if command -v python3 >/dev/null 2>&1 && python3 -c pass >/dev/null 2>&1; then
        printf '%s' "$json" | python3 -c 'import json,sys; json.load(sys.stdin)' 2>/dev/null
        t "--json parses" 0 "$?"
    fi
    env_run --bundle >/dev/null 2>&1
    n=$(find "$tmp" -maxdepth 1 -name 'awnix-support-*.tar.gz' | wc -l | tr -d ' ')
    t "--bundle writes one tarball" 1 "$n"
    b=$(find "$tmp" -maxdepth 1 -name 'awnix-support-*.tar.gz' | head -n 1)
    if [ -n "$b" ]; then
        leaked=$(tar -xzOf "$b" 2>/dev/null | grep -c 'AITHER1\.abc\|ghp_abc')
        t "bundle is redacted" 0 "$leaked"
    fi
    t "journalctl filter includes aither-firstboot*" 1 "$(grep -c -- "-u 'aither-firstboot\*'" "$self")"
    t "journalctl filter retains legacy garg-firstboot*" 1 "$(grep -c -- "-u 'garg-firstboot\*'" "$self")"
    if [ "$fails" -eq 0 ]; then echo "awnix doctor self-test: PASS"; return 0; fi
    echo "awnix doctor self-test: FAIL ($fails)"
    return 1
}

as_json=0
bundle=0
for a in "$@"; do
    case "$a" in
        --json) as_json=1 ;;
        --bundle) bundle=1 ;;
        --self-test) self_test; exit $? ;;
        --list-verbs) echo doctor; exit 0 ;;
        -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
        *) echo "awnix doctor: unknown argument '$a'" >&2; exit 2 ;;
    esac
done
doctor "$as_json" "$bundle"
exit $?
