#!/bin/bash
# awpack-sync -- periodic & boot-time awpack convergence runner for awnix endpoints.
#
# Installed at /usr/libexec/awnix/awpack-sync and driven by awpack-sync.timer.
# Reads /etc/aither/awpack.yaml (overlaid by ~/.config/aither/awpack.yaml) and executes
# the endpoint's auto_apply policy:
#   apply  -> repo sync + awpack upgrade (subscribed service/ui/toolpack) + awnix-update check
#   stage  -> repo sync + awpack check + awnix-update check (stages without reboot) + awnix-component sync
#   notify -> repo sync + awpack check --json -> writes pending-updates.json (e.g. GARG opt-in)
#   manual -> no-op (exit 0)
#
# Exit: 0 ok/notified/manual · 1 real failure · 2 offline / could not judge (non-fatal to systemd).
set -u
export PYTHONDONTWRITEBYTECODE=1

is_system_path() {
    local p="${1:-}"
    [ -n "$p" ] || return 1
    case "$p" in
        /*) ;;
        *) return 1 ;;
    esac
    case "$p" in
        */..|*/../*) return 1 ;;
    esac
    command -v readlink >/dev/null 2>&1 || return 1
    p=$(readlink -f -- "$p" 2>/dev/null) || return 1
    [ -n "$p" ] || return 1
    case "$p" in
        /usr/*|/opt/*|/var/usrlocal/*|/var/opt/*) return 0 ;;
        *) return 1 ;;
    esac
}

if [ -n "${AWNIX_AWPACK:-}" ]; then
    AWPACK_BIN="$AWNIX_AWPACK"
else
    AWPACK_BIN=""
    for cand in /usr/local/bin/awpack /usr/bin/awpack /opt/awpack/bin/awpack; do
        if [ -x "$cand" ] && is_system_path "$cand"; then AWPACK_BIN="$cand"; break; fi
    done
    if [ -z "$AWPACK_BIN" ]; then
        cand=$(command -v awpack 2>/dev/null || true)
        if [ -n "$cand" ] && [ -x "$cand" ] && is_system_path "$cand"; then
            AWPACK_BIN="$cand"
        fi
    fi
fi
AWPACK_PM_PY="${AWNIX_AWPACK_PM_PYTHON:-}"
AWNIX_UPDATE_BIN="${AWNIX_UPDATE_BIN:-/usr/libexec/awnix/awnix-update}"
AWNIX_COMPONENT_BIN="${AWNIX_COMPONENT_BIN:-/usr/libexec/awnix/awnix-component}"
AWPACK_CONF="${AWPACK_CONFIG:-/etc/aither/awpack.yaml}"
AWPACK_USER_CONF="${AWPACK_USER_CONFIG:-${XDG_CONFIG_HOME:-${HOME:-/root}/.config}/aither/awpack.yaml}"
STATE_DIR="${AWPACK_STATE_DIR:-/var/lib/aither/awpack}"
PENDING_JSON="${AWPACK_PENDING_JSON:-$STATE_DIR/pending-updates.json}"
DRY_RUN=0

say()  { printf 'awpack-sync: %s\n' "$*"; }
warn() { printf 'awpack-sync: %s\n' "$*" >&2; }

PY="${AWNIX_PYTHON:-}"
if [ -z "$PY" ]; then
    for c in /usr/bin/python3.11 /usr/local/bin/python3.11 /usr/bin/python3 /usr/local/bin/python3; do
        if [ -x "$c" ] && is_system_path "$c" && "$c" -s -B -c 'import json' >/dev/null 2>&1; then PY=$c; break; fi
    done
fi
if [ -z "$PY" ]; then
    for c in python3.11 python3 python; do
        cand=$(command -v "$c" 2>/dev/null || true)
        if [ -n "$cand" ] && [ -x "$cand" ] && is_system_path "$cand" && "$cand" -s -B -c 'import json' >/dev/null 2>&1; then PY=$cand; break; fi
    done
fi

read_policy_state() {
    [ -n "$PY" ] || { printf 'stage 0\n'; return 0; }
    "$PY" -s -B - "$AWPACK_CONF" "$AWPACK_USER_CONF" <<'PYEOF'
import json, os, re, sys

def load_doc(p):
    if not p or not os.path.isfile(p):
        return None
    raw = open(p, "r", encoding="utf-8").read()
    try:
        import yaml
        d = yaml.safe_load(raw)
        return d if isinstance(d, dict) else {}
    except Exception:
        pass
    try:
        d = json.loads(raw)
        return d if isinstance(d, dict) else {}
    except Exception:
        pass
    # Pure-stdlib fallback for simple awpack.yaml policy + overrides
    out = {}
    m = re.search(r"^\s*auto_apply\s*:\s*['\"]?([a-zA-Z0-9_-]+)", raw, re.M)
    if m:
        out["auto_apply"] = m.group(1)
    in_ov = False
    ov_indent = None
    has_ov_apply = False
    for line in raw.splitlines():
        s = line.split("#", 1)[0].rstrip()
        if not s.strip():
            continue
        ind = len(line) - len(line.lstrip(" "))
        if s.strip() == "overrides:":
            in_ov = True
            ov_indent = ind
            continue
        if in_ov:
            if ind <= ov_indent:
                in_ov = False
            elif re.match(r"^\s*auto_apply\s*:\s*['\"]?apply['\"]?\s*$", s):
                has_ov_apply = True
    if has_ov_apply:
        out["subscriptions"] = {"overrides": {"_fallback": {"auto_apply": "apply"}}}
    return out

cfg = {}
for p in sys.argv[1:3]:
    d = load_doc(p)
    if d is not None:
        if "subscriptions" in d and isinstance(d["subscriptions"], dict) and isinstance(cfg.get("subscriptions"), dict):
            merged_subs = dict(cfg["subscriptions"])
            merged_ov = dict(merged_subs.get("overrides") or {})
            merged_ov.update(d["subscriptions"].get("overrides") or {})
            merged_subs.update(d["subscriptions"])
            merged_subs["overrides"] = merged_ov
            cfg.update(d)
            cfg["subscriptions"] = merged_subs
        else:
            cfg.update(d)

policy = str(cfg.get("auto_apply") or "stage")
subs = cfg.get("subscriptions") or {}
overrides = subs.get("overrides") if isinstance(subs, dict) else {}
has_apply_override = 0
if isinstance(overrides, dict):
    for ov in overrides.values():
        if isinstance(ov, dict) and str(ov.get("auto_apply") or "").strip() == "apply":
            has_apply_override = 1
            break
print(f"{policy} {has_apply_override}")
PYEOF
}

resolve_pm_python() {
    AWPACK_RUNNER_PY=""
    if [ -n "$AWPACK_PM_PY" ]; then
        [ "$AWPACK_PM_PY" = "none" ] && return 1
        if [ -x "$AWPACK_PM_PY" ] && is_system_path "$AWPACK_PM_PY"; then
            AWPACK_RUNNER_PY="$AWPACK_PM_PY"
            return 0
        fi
        return 1
    fi
    local cand py first resolved d
    for cand in \
        "$PY" \
        /usr/bin/python3.11 \
        /usr/local/bin/python3.11 \
        /usr/bin/python3 \
        /usr/local/bin/python3 \
        /opt/*/bin/python3.11 \
        /opt/*/bin/python3; do
        [ -n "$cand" ] && [ -x "$cand" ] && is_system_path "$cand" || continue
        if "$cand" -s -B -c 'import adk.pack_manager_cli' >/dev/null 2>&1; then
            AWPACK_RUNNER_PY="$cand"
            return 0
        fi
    done
    # Check system-installed adk console scripts only (/usr, /usr/local, /opt).
    # Never traverse user directories or user site-packages when running as root.
    for cand in /usr/local/bin/adk /usr/bin/adk /opt/*/bin/adk; do
        [ -f "$cand" ] && is_system_path "$cand" || continue
        first=$(head -n 1 "$cand" 2>/dev/null || true)
        case "$first" in
            '#!'*)
                py=${first#\#!}
                py=${py# }
                case "$py" in
                    */env\ *) py=${py#*env } ;;
                esac
                py=${py%% *}
                if [ -n "$py" ]; then
                    case "$py" in
                        /*) resolved="$py" ;;
                        *)
                            resolved=""
                            for d in /usr/local/bin /usr/bin; do
                                if [ -x "$d/$py" ]; then resolved="$d/$py"; break; fi
                            done
                            ;;
                    esac
                    if [ -n "$resolved" ] && [ -x "$resolved" ] && is_system_path "$resolved"; then
                        if "$resolved" -s -B -c 'import adk.pack_manager_cli' >/dev/null 2>&1; then
                            AWPACK_RUNNER_PY="$resolved"
                            return 0
                        fi
                    fi
                fi
                ;;
        esac
    done
    return 1
}

AWPACK_RUNNER_MODE="none"
AWPACK_RUNNER_PY=""

detect_awpack_runner() {
    AWPACK_RUNNER_MODE="none"
    AWPACK_RUNNER_PY=""
    if [ -n "$AWPACK_BIN" ] && { command -v "$AWPACK_BIN" >/dev/null 2>&1 || [ -x "$AWPACK_BIN" ]; }; then
        local verbs
        if verbs=$("$AWPACK_BIN" --list-verbs 2>/dev/null); then
            if [ -z "$verbs" ] || printf '%s\n' "$verbs" | grep -qx 'repo'; then
                AWPACK_RUNNER_MODE="bin"
                return 0
            fi
        else
            # Binary has no --list-verbs flag (legacy/test mock that supports repo)
            AWPACK_RUNNER_MODE="bin"
            return 0
        fi
    fi
    if resolve_pm_python; then
        AWPACK_RUNNER_MODE="py"
        return 0
    fi
    return 1
}

run_awpack() {
    if [ "$AWPACK_RUNNER_MODE" = "bin" ] && [ -n "$AWPACK_BIN" ]; then
        "$AWPACK_BIN" --config "$AWPACK_CONF" --state-dir "$STATE_DIR" "$@" 2>/dev/null \
            || "$AWPACK_BIN" "$@"
        return $?
    elif [ "$AWPACK_RUNNER_MODE" = "py" ] && [ -n "$AWPACK_RUNNER_PY" ]; then
        "$AWPACK_RUNNER_PY" -s -B -m adk.pack_manager_cli --config "$AWPACK_CONF" --state-dir "$STATE_DIR" "$@"
        return $?
    fi
    return 127
}

cmd_sync() {
    local policy has_apply_override rc=0 check_out repo_mode=0
    read -r policy has_apply_override <<EOF
$(read_policy_state)
EOF
    case "$policy" in
        manual)
            if [ "$has_apply_override" != "1" ]; then
                say "policy=manual ($AWPACK_CONF) -- skipping automatic sync"
                return 0
            fi
            ;;
        notify|stage|apply) ;;
        *)
            warn "unknown auto_apply=$policy; defaulting to notify"
            policy=notify
            ;;
    esac

    mkdir -p "$STATE_DIR" 2>/dev/null || true

    if detect_awpack_runner; then
        repo_mode=1
        # 1. Refresh signed repository index (fail-closed on bad signature; offline -> exit 2)
        run_awpack repo sync >/dev/null 2>&1
        rc=$?
        if [ "$rc" -ne 0 ]; then
            warn "awpack repo sync exited $rc (offline, unconfigured, or signature rejected)"
            return 2
        fi

        # 2. Check available updates for subscribed packages
        check_out=$(run_awpack --json check 2>/dev/null || run_awpack check --json 2>/dev/null)
        rc=$?
        if [ "$rc" -eq 0 ] && [ -n "$check_out" ]; then
            printf '%s\n' "$check_out" > "$PENDING_JSON.tmp.$$" 2>/dev/null \
                && mv "$PENDING_JSON.tmp.$$" "$PENDING_JSON" 2>/dev/null || true
        fi
    elif [ -n "$AWPACK_BIN" ] && { command -v "$AWPACK_BIN" >/dev/null 2>&1 || [ -x "$AWPACK_BIN" ]; }; then
        say "shelf-only awpack detected (and no adk.pack_manager_cli found) -- delegating OS and component convergence to awnix-update & awnix-component"
    fi

    if [ "$DRY_RUN" = 1 ]; then
        say "policy=$policy (dry-run, apply_override=$has_apply_override) -- would run awpack upgrade --dry-run"
        [ "$repo_mode" = 1 ] && { run_awpack upgrade --dry-run >/dev/null 2>&1 || true; }
        return 0
    fi

    # 3. Apply subscribed packages with effective policy=apply (including per-kind overrides under stage/notify)
    local upg_out=""
    if [ "$repo_mode" = 1 ]; then
        if [ "$policy" = "apply" ]; then
            upg_out=$(run_awpack --json upgrade --execute --continue-on-error 2>&1) || rc=$?
        elif [ "$has_apply_override" = "1" ]; then
            upg_out=$(run_awpack --json upgrade --execute --continue-on-error --only-apply 2>&1) || rc=$?
        fi
        if [ -n "$upg_out" ] && [ -n "$PY" ]; then
            local summary
            summary=$("$PY" -s -B - "$upg_out" <<'PYEOF' 2>/dev/null || true
import json, sys
try:
    d = json.loads(sys.argv[1])
    rows = d.get("results") or []
    parts = [f"{r.get('name')}={r.get('outcome')}({r.get('target_version')})" for r in rows if r.get("outcome") in ("applied", "staged", "error")]
    if parts:
        print(", ".join(parts))
except Exception:
    pass
PYEOF
)
            [ -n "$summary" ] && say "upgrades: $summary"
        fi
    fi

    if [ "$policy" = "notify" ]; then
        say "policy=notify (apply_override=$has_apply_override) -- recorded available updates in $PENDING_JSON"
        return 0
    fi

    # 4. stage or apply OS/component convergence
    if [ -x "$AWNIX_UPDATE_BIN" ]; then
        "$AWNIX_UPDATE_BIN" check >/dev/null 2>&1 || true
    fi
    if [ -x "$AWNIX_COMPONENT_BIN" ]; then
        "$AWNIX_COMPONENT_BIN" sync --json >/dev/null 2>&1 || true
    fi
    say "policy=$policy sync complete (runner=$AWPACK_RUNNER_MODE apply_override=$has_apply_override)"
    return 0
}

self_test() {
    local tmp rc=0
    tmp=$(mktemp -d) || return 2
    AWPACK_CONF="$tmp/awpack.yaml"
    AWPACK_USER_CONF="$tmp/user.yaml"
    STATE_DIR="$tmp/state"
    PENDING_JSON="$STATE_DIR/pending-updates.json"
    AWPACK_BIN="$tmp/fake-awpack"
    AWPACK_PM_PY="none"
    AWNIX_UPDATE_BIN="$tmp/fake-update"
    AWNIX_COMPONENT_BIN="$tmp/fake-comp"
    cat > "$AWPACK_BIN" <<'EOF'
#!/bin/bash
if [ "${1:-}" = "--list-verbs" ]; then printf 'repo\ncheck\nupgrade\n'; exit 0; fi
# Skip --config/--state-dir/--json leading options
while [ $# -gt 0 ]; do
  case "$1" in
    --config|--state-dir) shift 2 ;;
    --json) shift ;;
    *) break ;;
  esac
done
case "${1:-}" in
  repo) echo "synced"; exit 0 ;;
  check) echo '{"updates":[{"name":"aitheros-ui","version":"1.0.1"}]}'; exit 0 ;;
  upgrade) printf '%s\n' "$*" > "$(dirname "$0")/upgraded"; exit 0 ;;
esac
exit 0
EOF
    cat > "$AWNIX_UPDATE_BIN" <<'EOF'
#!/bin/bash
touch "$(dirname "$0")/os-checked"
EOF
    cat > "$AWNIX_COMPONENT_BIN" <<'EOF'
#!/bin/bash
touch "$(dirname "$0")/comp-synced"
EOF
    chmod +x "$AWPACK_BIN" "$AWNIX_UPDATE_BIN" "$AWNIX_COMPONENT_BIN"

    # 1. manual -> no-op
    printf '{"schema_version":1,"auto_apply":"manual"}\n' > "$AWPACK_CONF"
    cmd_sync >/dev/null 2>&1 || rc=1
    [ ! -e "$PENDING_JSON" ] && [ ! -e "$tmp/upgraded" ] || rc=1

    # 2. notify (GARG profile, no overrides) -> writes pending-updates.json, never upgrades
    printf '{"schema_version":1,"profile":"garg","auto_apply":"notify"}\n' > "$AWPACK_CONF"
    cmd_sync >/dev/null 2>&1 || rc=1
    [ -s "$PENDING_JSON" ] && [ ! -e "$tmp/upgraded" ] && [ ! -e "$tmp/os-checked" ] || rc=1

    # 3. stage (Aitherium fleet, no overrides) -> stages OS + syncs components, no awpack upgrade
    printf '{"schema_version":1,"profile":"aitherium-fleet","auto_apply":"stage"}\n' > "$AWPACK_CONF"
    cmd_sync >/dev/null 2>&1 || rc=1
    [ -e "$tmp/os-checked" ] && [ -e "$tmp/comp-synced" ] && [ ! -e "$tmp/upgraded" ] || rc=1

    # 4. stage + kind:ui apply override -> runs awpack upgrade --execute --continue-on-error --only-apply
    rm -f "$tmp/os-checked" "$tmp/comp-synced" "$tmp/upgraded"
    printf '{"schema_version":1,"profile":"aitherium-fleet","auto_apply":"stage","subscriptions":{"overrides":{"kind:ui":{"auto_apply":"apply"}}}}\n' > "$AWPACK_CONF"
    cmd_sync >/dev/null 2>&1 || rc=1
    [ -e "$tmp/os-checked" ] && [ -e "$tmp/comp-synced" ] && [ -s "$tmp/upgraded" ] && grep -q -- '--execute' "$tmp/upgraded" && grep -q -- '--only-apply' "$tmp/upgraded" || rc=1

    # 5. notify (GARG) + kind:ui apply override -> runs awpack upgrade --execute --only-apply, never touches OS
    rm -f "$tmp/os-checked" "$tmp/comp-synced" "$tmp/upgraded"
    printf '{"schema_version":1,"profile":"garg","auto_apply":"notify","subscriptions":{"overrides":{"kind:ui":{"auto_apply":"apply"}}}}\n' > "$AWPACK_CONF"
    cmd_sync >/dev/null 2>&1 || rc=1
    [ -s "$tmp/upgraded" ] && grep -q -- '--only-apply' "$tmp/upgraded" && [ ! -e "$tmp/os-checked" ] || rc=1

    # 6. apply -> runs awpack upgrade --execute --continue-on-error
    rm -f "$tmp/upgraded"
    printf '{"schema_version":1,"profile":"aitherium-fleet","auto_apply":"apply"}\n' > "$AWPACK_CONF"
    cmd_sync >/dev/null 2>&1 || rc=1
    [ -s "$tmp/upgraded" ] && grep -q -- '--execute' "$tmp/upgraded" || rc=1

    # 7. shelf-only awpack 1.0.0 (no 'repo' verb and no adk fallback) -> still runs awnix-update & awnix-component
    rm -f "$tmp/os-checked" "$tmp/comp-synced" "$tmp/upgraded"
    cat > "$AWPACK_BIN" <<'EOF'
#!/bin/bash
if [ "${1:-}" = "--list-verbs" ]; then printf 'list\nsearch\nshow\ninstall\nverify\nremove\n'; exit 0; fi
exit 2
EOF
    chmod +x "$AWPACK_BIN"
    printf '{"schema_version":1,"profile":"aitherium-fleet","auto_apply":"stage"}\n' > "$AWPACK_CONF"
    cmd_sync >/dev/null 2>&1 || rc=1
    [ -e "$tmp/os-checked" ] && [ -e "$tmp/comp-synced" ] || rc=1

    rm -rf "$tmp"
    [ "$rc" = 0 ] && say "self-test OK (manual, notify, stage, overrides, apply, shelf-only policies verified)"
    return "$rc"
}

case "${1:-sync}" in
    sync)        shift; [ "${1:-}" = "--dry-run" ] && DRY_RUN=1; cmd_sync ;;
    --dry-run)   DRY_RUN=1; cmd_sync ;;
    --self-test) self_test ;;
    -h|--help)   sed -n '2,13p' "$0"; exit 0 ;;
    *)           warn "usage: awpack-sync [sync [--dry-run]|--self-test]"; exit 2 ;;
esac
