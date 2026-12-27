# 50-awsh-native.sh — Make awsh, awdk (adk), awnode, and the aw* stack native peers of bash.
# Sourced automatically by ~/.bashrc in both login and non-login interactive shells (foot, SSH, tmux).

case ":$PATH:" in
    *":$HOME/.local/bin:"*) ;;
    *) export PATH="$HOME/.local/bin:$PATH" ;;
esac

# Load per-user daemon ports (AWNIX_AGENT_PORT, AWNIX_HARNESS_PORT, AWNIX_HUB_PORT, AWNIX_MODEL_PORT)
# even in interactive non-login shells launched by Wayland terminals (foot).
if [ -z "${AWNIX_AGENT_PORT:-}" ] && [ -x /usr/lib/systemd/user-environment-generators/60-awnix-ports ]; then
    for _aw_kv in $(/usr/lib/systemd/user-environment-generators/60-awnix-ports 2>/dev/null); do
        case "$_aw_kv" in
            *=*) export "$_aw_kv" ;;
        esac
    done
    unset _aw_kv
fi

# Unified `aw` shell entry: `aw` launches awsh; `aw <brick> [args]` dispatches aw<brick> or adk <brick>.
aw() {
    if [ $# -eq 0 ]; then
        command awsh
        return $?
    fi
    local sub="$1"
    shift
    if command -v "aw${sub}" >/dev/null 2>&1; then
        "aw${sub}" "$@"
    elif command -v "${sub}" >/dev/null 2>&1 && [[ "${sub}" == aw* ]]; then
        "${sub}" "$@"
    else
        command adk "${sub}" "$@"
    fi
}

# Native bash tab-completion for aw, awsh, adk, awnode, awdesk, awnix, and awnix-calm
if [ -n "${BASH_VERSION:-}" ]; then
    complete -W "sh dk node desk m git rise find focus decide prism voice vision predict router storage settings pack seal run dive kno graph relay share toll tunnel brain browse delphi embed flow mine reason recurse repl research screen wall beam cast ask doctor status" aw
    complete -W "doctor status login logout version --help --base-url --model --offline" awsh
    complete -W "run chat shell harness agent agents pack skills tools mcp bricks doctor status mesh node models voice vision memory graph decide login link setup onboard start" adk
    complete -W "start status connect login setup mcp sandbox mcp-config hub ext deploy service presence doctor" awnode
    complete -W "status health open show app overlay decisions cards fleet speak start --background --help" awdesk
    complete -W "status update component awsh doctor calm security" awnix
    complete -W "status daemon toggle on off pause resume --waybar --json --self-test" awnix-calm
fi
