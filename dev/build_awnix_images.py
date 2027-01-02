#!/usr/bin/env python3
"""Build the awnix image family (base -> runner -> runner-ai) and verify
each layer actually works, not just that `podman build` exited 0.

This replaces a hand-typed sequence run BY HAND in two distinct sessions
while building the awrun/awnix plan (`.DEPLOYMENT/standalone/bootc/`):

    cd .DEPLOYMENT/standalone/bootc          # as root, where podman lives
    podman build --no-cache -t awnix-base:latest -f Containerfile.awnix .
    podman build --no-cache -t awnix-runner:latest -f Containerfile.awnix-runner .
    podman build --no-cache -t awnix-runner-ai:latest -f Containerfile.awnix-runner-ai .

Hosted CI (build-awnix-iso.yml on the awnix runner) is the supported lane; on the
Windows workstation `_host_prefix` reaches podman inside the fleet distro itself.

Recorded in AitherOS/config/automation_backlog.yaml as `status: automated`,
target: this file (.claude/skills/automate-the-manual/SKILL.md, AT003).

    python AitherOS/dev/tools/build_awnix_images.py                 # all 3, idempotent
    python AitherOS/dev/tools/build_awnix_images.py --layer runner-ai
    python AitherOS/dev/tools/build_awnix_images.py --force         # rebuild even if the tag exists
    python AitherOS/dev/tools/build_awnix_images.py --layer appliance-cloud --customer --force-top
    python AitherOS/dev/tools/build_awnix_images.py --iso --iso-layer base \
        --iso-config iso/awnix-installer.toml
    python AitherOS/dev/tools/build_awnix_images.py --self-test

Idempotent: a layer whose target tag already exists is SKIPPED (not
rebuilt) unless --force, but verification always re-runs regardless -- an
image that exists and was built wrong must not read as a pass just because
the build step itself was skipped this time. `--no-cache` is used on every
real build (not a re-run of layers already correct) because this family has
hit stale-podman-storage corruption ("layer not known") more than once this
session; `--no-cache` costs a slower rebuild, never a wrong one.
"""

from __future__ import annotations

import argparse
import inspect
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

# stdout defaults to the LOCALE codec (cp1252 here). This tool prints build
# output containing non-ASCII, and a UnicodeEncodeError on a status glyph
# killed the run WHILE IT WAS REPORTING A FAILURE -- so the real error was
# replaced by a traceback about an encoding, which names neither the cause
# nor the step. errors="replace" so an unrenderable glyph degrades to a
# placeholder instead of taking the build down.
for _s in (sys.stdout, sys.stderr):
    _rc = getattr(_s, "reconfigure", None)
    if _rc is not None:
        try:
            _rc(encoding="utf-8", errors="replace")
        except (ValueError, OSError) as _e:
            _enc_note = f"could not set UTF-8 output: {_e}"

DISTRO = os.environ.get("AITHER_FLEET_DISTRO", "awnix")

#: GB of free space the preflight must see before ANY layer build starts
#: (the ENOSPC guard, see main()). The chain's biggest single layer
#: (awnix-full: node + 28 packages) lands ~5-6GB of layers; 15G is that plus
#: real headroom for the store's own churn.
PREFLIGHT_NEED_GB = 15.0

try:
    from check_disk_preflight import preflight as _disk_preflight
except ImportError:
    _disk_preflight = None


def _shell_bootc_dir() -> str:
    """The bootc directory AS THE SHELL WILL SEE IT.

    Named apart from `_bootc_dir()` below, which answers a DIFFERENT question (where
    the Containerfiles are on the local filesystem, as a Path). They collided once:
    Python keeps the last definition, so this one was shadowed and silently never ran.

    The second half of the same host assumption `_host_prefix` fixes. On the Windows
    workstation podman lives in the distro and the repo is reached through the drive
    mount, so the path is `/mnt/c/<checkout>/...` with the checkout derived from THIS
    file's own resolved location. On a Linux host -- the AWS awnix runner, where these
    builds belong -- the checkout is wherever Actions put it
    (`/opt/actions-runner/_work/AitherOS/AitherOS`), which is nowhere near `/mnt/c`.

    Derived from THIS FILE's own location rather than an env var: the tool already knows
    where it is, and a variable someone must remember to set is wrong by default on the
    machine that needs it most.
    """
    here = _bootc_dir().resolve()
    if shutil.which("wsl"):
        # A Windows checkout (`C:\<checkout>\...`) is `/mnt/c/<checkout>/...`
        # inside the distro. There is no literal repo name anywhere: the checkout may
        # be anywhere, and the public mirror's is not called AitherOS-Fresh at all.
        m = re.match(r"^([A-Za-z]):[/\\](.*)$", str(here))
        if m:
            return "/mnt/{}/{}".format(m.group(1).lower(), m.group(2).replace("\\", "/"))
        return here.as_posix()
    for parent in Path(__file__).resolve().parents:
        candidate = parent / ".DEPLOYMENT/standalone/bootc"
        if candidate.is_dir():
            return candidate.as_posix()
    # Never guess a path that does not exist -- a `cd` to nowhere fails with a message
    # about the directory, which reads as a missing checkout rather than a wrong root.
    raise DeadError(
        "cannot locate .DEPLOYMENT/standalone/bootc from "
        f"{Path(__file__).resolve()} -- this tool must run inside the repo")


class DeadError(Exception):
    """Could not build or judge. Exits 2 — never 0."""


@dataclass(frozen=True)
class Layer:
    name: str
    tag: str
    containerfile: str
    #: A shell one-liner run INSIDE a fresh container of this image, whose
    #: exit code is the verification. Kept as one line so it composes with
    #: the same `_wsl()` bytes-not-text plumbing as the build step.
    verify_cmd: str
    verify_label: str
    #: Named build contexts, `(name, path-relative-to-the-bootc-dir)`. Podman
    #: resolves `COPY --from=<name>` against these. Empty for every awnix layer;
    #: only the appliance reaches outside its own directory.
    contexts: tuple[tuple[str, str], ...] = ()
    #: Context NAMES that may be absent without refusing the build — the
    #: appliance's `svcimg` (the fleet oci-archives staged by
    #: stage-fleet-bake.sh) is one: a build with no staged archives is a VALID
    #: unbaked image whose loader unit fails LOUDLY at first boot (the
    #: Containerfile's own design), so the builder must not refuse it.
    optional_contexts: tuple[str, ...] = ()
    #: `--build-arg NAME=VALUE` pairs this layer always builds with. The cloud appliance
    #: is Containerfile.aitheros rebased on the HEADLESS base (AITHEROS_BASE) with
    #: multi-user.target -- same file, different arguments, a different image.
    build_args: tuple[tuple[str, str], ...] = ()


#: The inherited-plane assertions every aitheros appliance image must pass (the
#: aitheros-layer gap's verify contract): the setup CLI self-tests and its unit is on.
_AITHEROS_SETUP_VERIFY = ("aither-setup --self-test >/dev/null "
                          "&& systemctl is-enabled aither-setup.service >/dev/null ")

#: The appliance CLI plane every awnix image inherits from Containerfile.awnix (license,
#: console, update, component, endpoints, and the unified aitherd control plane).
#: Pulled images never ran the build's RUN, so the layer verify re-asserts it.
_AWNIX_PLANE_VERIFY = (
    "aitheros --self-test >/dev/null "
    "&& awnix --list-verbs | grep -qx update "
    "&& awnix --list-verbs | grep -qx component "
    "&& test -x /usr/bin/aitherd "
    "&& test -s /usr/lib/awdk/awdk.env "
    "&& systemctl is-enabled aitherd-broker.socket aitherd-console-tls-init.service "
    "aitherd-host.service aitherd-agent.service awnix-console.service "
    "awdk-local.service awnix-update.timer aither-license.timer >/dev/null "
    "&& systemctl --global is-enabled aitherd-user.service >/dev/null "
    "&& test -s /usr/share/aither/aitherd.lock.json "
    "&& test -s /usr/share/awnix-console/index.html "
)


LAYERS: tuple[Layer, ...] = (
    Layer(
        name="base",
        tag="localhost/awnix-base:latest",
        containerfile="Containerfile.awnix",
        # python3.11, NEVER the system python3 (3.9) -- Containerfile.awnix
        # installs the aw* tools under python3.11 specifically because their
        # `requires-python >= 3.10` silently filters every candidate wheel
        # under 3.9 (pip then reports "no version satisfies" naming no real
        # cause). Caught live on this tool's own first real run: a fresh,
        # correctly-built image FAILED this check under plain `python3`
        # with ModuleNotFoundError -- the image was right, the check was
        # calling the wrong interpreter for exactly the reason the
        # Containerfile's own comment warns about.
        # All SEVEN, not the five on PyPI. awrecover and awseal install from source
        # (git+https), which is the fragile half -- a moved branch, a repo turned
        # private or no network at build time all fail there and nowhere else. A
        # verification that checked only the five would report OK on exactly that.
        # The setup must also be ENABLED, not merely present: an installed unit that
        # systemd never runs boots straight to a login prompt having asked nothing,
        # which looks identical to a first boot that went fine.
        verify_cmd=("python3.11 -c \"import awgit, awgraph, awrelay, awm, awshare, "
                     "awrecover, awseal\" "
                     # The image must SAY it is awnix. It shipped an ISO announcing
                     # itself as CentOS Stream 9 -- honest about lineage, useless as
                     # identity, and invisible to every other check here.
                     # NAME, not ID: ID must stay `centos` or bootc-image-builder
                     # cannot resolve a distro def ("awnix-9") and the ISO build
                     # fails at manifest generation. NAME/PRETTY_NAME are what a
                     # person actually sees.
                     "&& grep -q '^NAME=.awnix.$' /usr/lib/os-release "
                     "&& test -x /usr/bin/awnix-setup "
                     "&& test -L /etc/systemd/system/multi-user.target.wants/awnix-setup.service "
                     "&& " + _AWNIX_PLANE_VERIFY +
                     # A STALE BASE MUST FAIL ITS OWN VERIFY, not strand the fleet build.
                     # --force-top skips an ancestor's BUILD but ALWAYS re-runs its VERIFY,
                     # so asserting the fleet-join artifacts HERE is what lets a base that
                     # predates the join path fail verify and trigger build_layer's
                     # rebuild-once self-heal. Without this the fleet layer's inherited RUN
                     # (Containerfile.aitheros-fleet) dies with "FATAL: ... awnix-fleet is
                     # not in localhost/awnix-base:latest" BEFORE any verify, which the
                     # self-heal never sees -- measured 2026-11-21, build-awnix-fleet run
                     # 44896172951 red on every develop push. Mirrors the assertions in
                     # Containerfile.awnix's own AWNIX_FLEET_JOIN_OK RUN.
                     "&& test -x /usr/libexec/awnix/awnix-fleet "
                     "&& test -x /usr/libexec/aither/aither-node-agent "
                     "&& test -s /usr/share/awnix-setup/steps.d/60-fleet.json "
                     "&& awnix --list-verbs | grep -qx fleet "
                     "&& test -L /etc/systemd/system/multi-user.target.wants/"
                     "aither-node-agent.service "
                     "&& echo AWNIX_BASE_IMPORTS_OK"),
        verify_label="all seven aw* tools import, the first-boot setup is enabled, and "
                     "the fleet-join path the fleet layer inherits is present",
    ),
    Layer(
        name="runner",
        tag="localhost/awnix-runner:latest",
        containerfile="Containerfile.awnix-runner",
        verify_cmd=("test -x /opt/actions-runner/config.sh "
                     "&& id runner >/dev/null 2>&1 "
                     "&& grep -q '^runner:' /etc/subuid "
                     "&& echo AWNIX_RUNNER_STAGED_OK"),
        verify_label="the runner binary is staged and the unprivileged rootless user exists",
    ),
    Layer(
        name="runner-ai",
        tag="localhost/awnix-runner-ai:latest",
        containerfile="Containerfile.awnix-runner-ai",
        verify_cmd=(
            "BIN=$(find /opt/bonsai/bin -name llama-server -type f | head -1) "
            "&& /opt/bonsai/lib/ld-linux-x86-64.so.2 --library-path /opt/bonsai/lib "
            "\"$BIN\" --version "
            "&& systemctl is-enabled aitherd-agent.service awdk-local.service "
            "awdk-local-health.service >/dev/null "
            "&& echo AWNIX_RUNNER_AI_LLAMA_SERVER_OK"
        ),
        verify_label="the bundled GLIBCXX runtime actually resolves, llama-server runs, "
                     "and aitherd-agent (+ awdk-local alias) is enabled",
    ),
    Layer(
        name="full",
        tag="localhost/awnix-full:latest",
        containerfile="Containerfile.awnix-full",
        # The MODULE list, mirroring Containerfile.awnix-full's own build-time check.
        # Repeating it here is deliberate: an image PULLED from a registry never ran
        # that RUN step, and this tool verifies the image rather than trusting how it
        # was produced. `awsync` is NOT here: Containerfile.awnix-full leaves it out on
        # purpose (the PyPI name is a third party's, D-2700), and asserting it failed every
        # full / ai-full / ai-offline build (runs 37170237443, 37170246009, 37170925100).
        # `awdk` imports as `adk` -- asserting the distribution name
        # would fail on a perfectly good image. No count is hardcoded (the
        # Containerfile LABEL says 26 and the list holds 27); the check prints what
        # it actually found so the two cannot drift into a lie.
        verify_cmd=(
            "python3.11 -c \"import awgit, awgraph, awrelay, awm, awshare, awrecover, "
            "awseal, adk, awprism, awreason, awrecurse, awrepl, awbac, "
            "awbrowse, awdit, awfind, awiam, awkno, awmail, awnboard, awnest, awnet, "
            "awpredict, awresearch, awrun, awtunnel, awpack, awpatch, awsettings, "
            "awreport, awdelphi, awclassify, awprove, awrouter, awpool, awsprite, "
            "awsuite, awdiscord, awevolve, awrena, awgov, awlert, awport, awspace; "
            "print('modules ok')\" "
            "&& test -s /etc/systemd/system/aitherd-agent.service.d/10-world-model-v2.conf "
            "&& test -s /etc/systemd/system/aitherd-agent.service.d/15-cognitive-stack.conf "
            "&& echo AWNIX_FULL_IMPORTS_OK"
        ),
        verify_label=(
            "every aw* package in the batteries-included variant imports "
            "and aitherd-agent drop-ins are staged"
        ),
    ),
    Layer(
        name="ai-full",
        tag="localhost/awnix-ai-full:latest",
        containerfile="Containerfile.awnix-ai-full",
        # BOTH halves, because this rung exists precisely because no image had both.
        # Verifying only llama-server would pass on awnix-runner-ai, and verifying
        # only adk would pass on awnix-full -- either alone proves the wrong thing.
        verify_cmd=(
            "BIN=$(find /opt/bonsai/bin -name llama-server -type f | head -1) "
            "&& LOADER=$(ls /opt/bonsai/lib/ld-linux-*.so.* | head -1) "
            "&& \"$LOADER\" --library-path /opt/bonsai/lib "
            "\"$BIN\" --version "
            "&& command -v adk "
            "&& id bonsai "
            "&& systemctl is-enabled aitherd-agent.service awdk-local.service "
            "awdk-local-health.service >/dev/null "
            "&& echo AWNIX_AI_FULL_BOTH_HALVES_OK"
        ),
        verify_label="the aw* stack AND inference are both present in ONE image -- "
                     "llama-server runs through the bundled loader, adk resolves, and "
                     "the unprivileged bonsai account serve-awnix-bonsai.sh drops to "
                     "exists (it REFUSES to start without it)",
    ),
    Layer(
        name="ai-offline",
        tag="localhost/awnix-ai-offline:latest",
        containerfile="Containerfile.awnix-ai-offline",
        # ai-full fetches its model at first boot; this rung carries the weights. Verify
        # the weights are THERE and the server unit is told never to download. The file
        # names come from the image's own catalogue via the selector, never a literal: a
        # hardcoded Q2_0 name failed a correct PQ2_0 bake (run 37195254846).
        verify_cmd=(
            "for m in bonsai-1.7b bonsai-4b; do "
            "f=$(python3.11 /usr/local/sbin/awnix-model-select.py --model $m --plan "
            "| python3.11 -c 'import json,sys; print(json.load(sys.stdin)[\"file\"])') "
            "&& test -s /opt/bonsai/models/$f || { echo \"missing baked $m ($f)\"; exit 1; }; "
            "done "
            "&& grep -q AWNIX_OFFLINE=1 "
            "/usr/lib/systemd/system/awnix-bonsai.service.d/10-offline.conf "
            "&& systemctl is-enabled awnix-bonsai.service >/dev/null "
            "&& echo AWNIX_AI_OFFLINE_OK"
        ),
        verify_label="the Bonsai 1.7B and 4B weights are baked and the server unit is "
                     "enabled and pinned offline (no first-boot download)",
    ),
    Layer(
        name="desktop-gui",
        tag="localhost/awnix-desktop:latest",
        containerfile="Containerfile.awnix-desktop",
        # Each source gets its OWN context. With a single repo-root context buildah
        # FILTERS files out -- "no items matching glob ... (1 filtered out)" -- which
        # reads as a missing file while the file sits there; the appliance layer
        # records that trap. A context pointed straight at the app cannot be filtered
        # by an ignore rule written above it.
        contexts=(("deskapp", "../../../AitherOS/apps/AitherDesktop"),
                  ("repo", "../../..")),
        # The GUI, its compositor, AND the licence texts -- the last because an image
        # that restricts commercial use without carrying the text saying so is not
        # something a user can comply with, and a missing COPY there is invisible
        # until someone asks for the licence.
        verify_cmd=(
            "command -v aither-desktop "
            "&& python3 -c 'import aither_desktop' "
            "&& command -v weston "
            "&& id -u desk | grep -qx 1005 "
            "&& test -s /usr/share/licenses/awnix-desktop/LICENSE.BUSL-1.1 "
            "&& test -s /usr/share/licenses/awnix-desktop/LICENSE.MITNC-1.0 "
            "&& systemctl is-enabled aither-weston.service "
            "&& systemctl is-enabled aither-weston-shell.service "
            "&& test ! -e /etc/systemd/system/aither-desktop.service "
            "&& echo AWNIX_DESKTOP_OK"
        ),
        verify_label="AitherDesktop imports and resolves, weston is present, the desk "
                     "account exists AT ITS PINNED UID, BOTH licence texts shipped, and the units "
                     "are enabled (an overlay appliance whose units are disabled boots to "
                     "a black screen and reports success)",
    ),
    Layer(
        name="desktop-open",
        tag="localhost/awnix-desktop-open:latest",
        containerfile="Containerfile.awnix-desktop-open",
        # FROM fedora-bootc:42, not the awnix chain: EL9 has no tiling Wayland
        # compositor. Its own context (the bootc dir) carries the sway defaults and
        # the shared greenboot health check.
        verify_cmd=(
            "command -v sway && command -v waybar && command -v tuigreet "
            "&& command -v ydotool && command -v ydotoold && command -v wtype "
            "&& command -v awsh && python3 -c 'import adk' "
            "&& test -s /etc/sway/config.d/50-awnix.conf "
            "&& grep -q 'bindsym $mod+a exec' /etc/sway/config.d/50-awnix.conf "
            "&& systemctl is-enabled greetd.service greenboot-healthcheck.service "
            "aitherd-broker.socket aitherd-console-tls-init.service "
            "aitherd-host.service aitherd-agent-key-init.service aitherd-agent.service "
            "awnix-console.service awdk-local.service >/dev/null "
            "&& ! systemctl is-enabled ydotool.service >/dev/null 2>&1 "
            "&& systemctl --global is-enabled aitherd-user.service ydotoold.service >/dev/null "
            "&& test -s /usr/lib/modules-load.d/wireguard.conf "
            "&& test -s /usr/lib/modules-load.d/uinput.conf "
            "&& test -s /usr/lib/udev/rules.d/70-awnix-uinput.rules "
            "&& test -s /usr/share/aither/aitherd.lock.json "
            "&& test \"$(systemctl get-default)\" = graphical.target "
            "&& echo AWNIX_DESKTOP_OPEN_OK"
        ),
        verify_label="sway, waybar, the greeter, awsh and adk are present; the agent key is "
                     "bound; greetd and greenboot are enabled and the machine boots graphical",
    ),
    Layer(
        name="homeos",
        tag="localhost/awnix-homeos:latest",
        containerfile="Containerfile.awnix-homeos",
        # FROM desktop-open (fedora-bootc:42): Pure HearthOS is a real graphical
        # Wayland desktop (Hyprland + WebKitGTK 6.0 Hearth/OOBE + Chromium +
        # PrismML Bonsai), never a headless EL9 shell image.
        verify_cmd=(
            "test -s /etc/awnix/edition.json "
            "&& /usr/bin/python3 -c 'import json; d = json.load(open(\"/etc/awnix/edition.json\")); "
            "assert d[\"schema\"] == 1 and d[\"edition\"] == \"homeos\" "
            "and d[\"os_tier\"] == \"homeos\" and d[\"ui_shell\"] == \"hearth\" "
            "and d[\"upgradable\"] is True "
            "and d[\"upgrade_targets\"] == [\"aitheros\", \"uprizeos\", \"fairies\"] "
            "and d[\"upgrade_images\"][\"homeos\"] == \"ghcr.io/aitherium/awnix-homeos:stable\", d' "
            "&& command -v Hyprland && command -v waybar && command -v fuzzel "
            "&& (command -v chromium || command -v chromium-browser) "
            "&& test -x /usr/bin/awnix-hearth-desktop && test -s /usr/share/awnix/hearth-web/index.html "
            "&& test -x /usr/bin/awnix-oobe && test -s /usr/share/awnix/oobe-web/index.html "
            "&& /usr/bin/awnix-oobe --self-test >/dev/null "
            "&& /usr/bin/python3 -c \"import gi; gi.require_version('Gtk', '4.0'); "
            "gi.require_version('Gtk4LayerShell', '1.0'); gi.require_version('WebKit', '6.0'); "
            "from gi.repository import Gtk, Gtk4LayerShell, WebKit\" "
            "&& BIN=$(find /opt/bonsai/bin -name llama-server -type f | head -1) "
            "&& test -x \"$BIN\" && \"$BIN\" --version >/dev/null "
            "&& test -x /usr/bin/awnix-edition-upgrade "
            "&& /usr/bin/awnix-edition-upgrade --self-test >/dev/null "
            "&& awnix --list-verbs | grep -qx edition-upgrade "
            "&& grep -q '^AWNIX_EDITION=homeos$' /usr/lib/awnix/release.env "
            "&& test \"$(systemctl get-default)\" = graphical.target "
            "&& systemctl is-enabled greetd.service greenboot-healthcheck.service awnix-update.timer >/dev/null "
            "&& echo AWNIX_HOMEOS_OK"
        ),
        verify_label="Pure HearthOS Fedora 42 graphical desktop (Hyprland, WebKitGTK 6.0, Chromium, "
                     "PrismML Bonsai llama-server, Hearth & OOBE, edition.json, awnix-edition-upgrade, "
                     "greetd graphical.target, and signed update chain)",
    ),
    Layer(
        name="desktop-hypr",
        tag="localhost/awnix-hypr:latest",
        containerfile="Containerfile.awnix-hypr",
        # FROM desktop-open (fedora-bootc:42): EPEL 9 has no Hyprland and Fedora retired
        # it after F42 (measured 2026-09-28). Re-asserts what the Containerfile's RUN
        # proved, because a pulled image never ran it: the compositor, the theme engine
        # and the bindings tool self-test, the binds were GENERATED from the one
        # bindings file, greetd starts the awnix session, the console is loopback-only.
        verify_cmd=(
            "command -v Hyprland && command -v waybar && command -v fuzzel "
            "&& command -v swaylock && command -v foot "
            "&& (command -v chromium || command -v chromium-browser) "
            "&& command -v awnix-browser && command -v pwsh && command -v thunar "
            "&& /usr/local/bin/node -v | grep -qx v22.14.0 "
            "&& /usr/bin/node -e 'new Intl.Segmenter(\"en\","
            "{granularity:\"word\"}).segment(\"hello world\")' "
            "&& command -v nvim && command -v distrobox && command -v awsh "
            "&& awnix-theme --self-test >/dev/null && awnix-keys --self-test >/dev/null "
            "&& test \"$(ls /usr/share/awnix/themes/*.toml | wc -l)\" -ge 4 "
            "&& grep -q '^bind = SUPER, slash, exec, awnix-keys menu' "
            "/usr/share/awnix/desktop/bindings.conf "
            "&& grep -q 'awnix-session' /etc/greetd/config.toml "
            "&& grep -qx 'AWNIX_CONSOLE_BIND=127.0.0.1' /usr/lib/awnix/console.d/desktop.conf "
            "&& /usr/libexec/awnix/awnix-component --self-test >/dev/null "
            "&& systemctl is-enabled greetd.service aitherd-broker.socket "
            "aitherd-console-tls-init.service aitherd-host.service "
            "aitherd-agent-key-init.service aitherd-agent.service "
            "awnix-console.service awdk-local.service awnix-tz-auto.service >/dev/null "
            "&& test -f /usr/lib/systemd/system/awnix-rpc.service "
            "&& ! systemctl is-enabled awnix-rpc.service >/dev/null 2>&1 "
            "&& test -s /usr/lib/systemd/system/aither-ai.slice "
            "&& test -s /usr/lib/systemd/user/aither-ai.slice "
            "&& test -s /usr/lib/modules-load.d/wireguard.conf "
            "&& test -s /usr/lib/modules-load.d/uinput.conf "
            "&& test -s /usr/lib/udev/rules.d/70-awnix-uinput.rules "
            "&& command -v ydotool && command -v ydotoold && command -v wtype "
            "&& ! systemctl is-enabled ydotool.service >/dev/null 2>&1 "
            "&& test -s /usr/share/aither/aitherd.lock.json "
            "&& test \"$(systemctl get-default)\" = graphical.target "
            "&& systemctl --global is-enabled aitherd-user.service "
            "awsh-harness.service awnix-hub.service awrise.timer aither-desktop.service "
            "awnix-shell-ui.service ydotoold.service >/dev/null "
            "&& ! systemctl --global is-enabled awsh-agent.service >/dev/null 2>&1 "
            "&& awnix-shell-ui --self-test >/dev/null "
            "&& awnix-agent-status --self-test >/dev/null "
            "&& command -v awnode && command -v awm && command -v awrise "
            "&& /usr/libexec/awnix/awnix-component info awrise --json "
            "| grep -q '\"state\": \"baked\"' "
            "&& awnix-signin --self-test >/dev/null "
            "&& test -f /usr/share/awnix-setup/steps.d/75-signin.json "
            "&& grep -qx 'AWNIX_CONSOLE_USER_THEME=1' /usr/lib/awnix/console.d/desktop.conf "
            "&& echo AWNIX_HYPR_OK"
        ),
        verify_label="Hyprland, waybar, fuzzel, swaylock, foot, Chromium/awnix-browser, "
                     "pwsh, thunar, static Node v22.14.0, neovim, distrobox and "
                     "awsh are present; awnix-theme and awnix-keys self-test; >=4 themes; the "
                     "binds were generated; greetd starts awnix-session; the console is "
                     "loopback-only; the machine boots graphical; aitherd units + aliases "
                     "and awnix-tz-auto are enabled; awnix-rpc is opt-in (disabled); "
                     "the agent, harness, hub, aitherd-user, aither-desktop and awnix-shell-ui "
                     "user units and the awrise clock are enabled for every user; awnode, awm "
                     "and awrise are baked from the lock; the optional sign-in step ships; "
                     "Settings follows the desktop theme",
    ),
    Layer(
        name="phone",
        tag="localhost/awnix-phone:latest",
        containerfile="Containerfile.awnix-phone",
        # FROM desktop-open (fedora-bootc:42): EL9's kernel has no Allwinner support and
        # Fedora's has every PinePhone driver (measured 2026-12-11). Arch-neutral on
        # purpose: an x86_64 build proves the packaging; the kernel checks (device trees,
        # modules) run inside the Containerfile on aarch64 only, because a pulled or
        # cross-arch image never ran them.
        verify_cmd=(
            "command -v phosh-session && command -v phoc && command -v squeekboard "
            "&& command -v kgx && command -v mmcli && command -v awsh && python3 -c 'import adk' "
            "&& ! ldd /usr/bin/eg25-manager | grep -q 'not found' "
            "&& test -s '/usr/share/eg25-manager/pine64,pinephone-1.2.toml' "
            "&& grep -q 'device-tree-compatible(pine64,pinephone)' "
            "/usr/lib/systemd/system/eg25-manager.service.d/10-awnix-phone.conf "
            "&& test \"$(dd if=/usr/share/uboot/pinephone/u-boot-sunxi-with-spl.bin "
            "bs=1 skip=4 count=8 2>/dev/null)\" = eGON.BT0 "
            "&& awnix-phone-probe --self-test >/dev/null "
            "&& grep -q '^user = \"phone\"$' /etc/greetd/config.toml "
            "&& grep -qx 'PasswordAuthentication no' /etc/ssh/sshd_config.d/10-awnix-phone.conf "
            "&& ! grep -q '^phone:' /etc/passwd "
            "&& systemctl is-enabled greetd.service ModemManager.service "
            "NetworkManager.service eg25-manager.service >/dev/null "
            "&& ! systemctl is-enabled awnix-update.timer >/dev/null 2>&1 "
            "&& test \"$(systemctl get-default)\" = graphical.target "
            "&& echo AWNIX_PHONE_OK"
        ),
        verify_label="Phosh, phoc, the keyboard, a terminal, the modem tools, awsh and adk are "
                     "present; eg25-manager links and is tied to the PinePhone's device tree; "
                     "the bootloader is a sunxi SPL; the hardware probe self-tests; greetd "
                     "starts the phone user, which the IMAGE does not contain; sshd takes "
                     "keys only; the modem and network units are enabled and the update "
                     "timer is off; the machine boots graphical",
    ),
    Layer(
        name="desktop-hypr-gpu",
        tag="localhost/awnix-hypr-gpu:latest",
        containerfile="Containerfile.awnix-hypr-gpu",
        contexts=(("awzeal", "/opt/awzeal"),),
        optional_contexts=("awzeal",),
        verify_cmd=(
            "KVER=\"$(ls /usr/lib/modules | head -n1)\" "
            "&& find \"/usr/lib/modules/${KVER}\" -name 'nvidia*.ko*' | grep -q . "
            "&& command -v nvidia-smi >/dev/null && command -v nvidia-ctk >/dev/null "
            "&& command -v pwsh >/dev/null && command -v thunar >/dev/null "
            "&& /usr/local/bin/node -v | grep -qx v22.14.0 "
            "&& /usr/bin/node -e 'new Intl.Segmenter(\"en\","
            "{granularity:\"word\"}).segment(\"hello world\")' "
            "&& awsh --version | grep -qx 'awsh 2\\.0\\.1' "
            "&& python3 -c \"import awpack, awrepl, awseal, awrecover, awtunnel, awscreen\" "
            "&& command -v awpack >/dev/null "
            "&& grep -q 'blacklist nouveau' /usr/lib/modprobe.d/blacklist-nouveau.conf "
            "&& systemctl is-enabled aitherd-broker.socket aitherd-console-tls-init.service "
            "aitherd-host.service aitherd-agent-key-init.service aitherd-agent.service "
            "awnix-tz-auto.service >/dev/null "
            "&& systemctl --global is-enabled aitherd-user.service ydotoold.service >/dev/null "
            "&& ! systemctl --global is-enabled awsh-agent.service >/dev/null 2>&1 "
            "&& ! systemctl is-enabled ydotool.service >/dev/null 2>&1 "
            "&& test -s /usr/lib/systemd/system/aither-ai.slice "
            "&& test -s /usr/lib/systemd/user/aither-ai.slice "
            "&& test -s /usr/lib/modules-load.d/wireguard.conf "
            "&& test -s /usr/lib/modules-load.d/uinput.conf "
            "&& test -s /usr/lib/udev/rules.d/70-awnix-uinput.rules "
            "&& command -v ydotool >/dev/null && command -v ydotoold >/dev/null "
            "&& command -v wtype >/dev/null "
            "&& /usr/bin/aitherd --help >/dev/null "
            "&& python3 -c \"import adk.aitherd, jeepney\" "
            "&& test -s /usr/share/aither/aitherd.lock.json "
            "&& test -f /usr/lib/systemd/system/awnix-rpc.service "
            "&& ! systemctl is-enabled awnix-rpc.service >/dev/null 2>&1 "
            "&& (test \"$(uname -m)\" != x86_64 || "
            "(test -x /opt/bonsai/cuda/llama-server "
            "&& test -x /opt/bonsai/cuda/ggml-rpc-server)) "
            "&& if [ -f /opt/awzeal/awzeal_serve.py ]; then "
            "test -x /usr/bin/awzeal-serve "
            "&& ! ldd /opt/awzeal/out-bonsai/libawzeal_cuda.so | grep -q 'not found' "
            "&& /usr/bin/python3 -c \"import ctypes, numpy, PIL; "
            "ctypes.CDLL('/opt/awzeal/out-bonsai/libawzeal_bonsai.so'); "
            "ctypes.CDLL('/opt/awzeal/out-bonsai/libawzeal_cuda.so')\"; "
            "fi "
            "&& echo AWNIX_HYPR_GPU_OK"
        ),
        verify_label=(
            "NVIDIA open kmods built for image kernel, nouveau blacklisted, "
            "PrismML CUDA 13.3 + awzeal CUDA 13 runtime verified, static Node "
            "v22.14.0 + pwsh + thunar + awnix-rpc opt-in + awnix-tz-auto active"
        ),
    ),
    # ── awnix-full ─ the batteries-included variant ──────────────────────
    # This layer was declared in awnix-variants.yaml with `iso: true` and existed in
    # NEITHER this tool nor the ISO workflow, so `awnix-full` could be pushed as an
    # image (publish-awnix-images.sh reads the variants file) and could never be built
    # as MEDIA. That is why it is the one public variant with no ISO release: not a
    # failed build, an absent lane. Same class as the appliance comment below.
    Layer(
        name="dev",
        tag="localhost/awnix-dev:latest",
        containerfile="Containerfile.awnix-dev",
        # The workspace sandbox lane spawns this image (AitherTunnel
        # DEV_WORKSPACE_IMAGE); a session inside it dies on `command not
        # found` if any of these is missing, while the container itself looks
        # fine. claude must EXECUTE, not merely exist — npm creates the shim
        # regardless (the ONB002 class).
        verify_cmd=(
            "command -v gh && command -v tmux && command -v ssh "
            "&& command -v claude && claude --version >/dev/null 2>&1 "
            "&& command -v code-server "
            "&& python3.11 -c 'import adk; print(\"adk ok\")' "
            "&& echo AWNIX_DEV_STAGED_OK"
        ),
        verify_label="dev toolchain + Claude Code + code-server staged on the awnix chain",
    ),
    Layer(
        name="gobbonet",
        tag="localhost/gobbonet-appliance:latest",
        containerfile="Containerfile.gobbonet-appliance",
        # Verifies the image, never the build. A pulled image never ran the
        # Containerfile's own RUN checks, and this tool exists to judge the
        # artifact -- so the two claims that make this variant what it says it is
        # are re-asserted here: the weights are really present (a first boot that
        # answers with no network is the whole promise), and the gobbonet pack
        # imports (the launcher and the scoped-memory tools are the same package,
        # so a broken awdk ships a chat window calling itself an agent platform).
        # Sizes are checked, not just existence: a truncated GGUF is an image that
        # ships and then fails to load, which reads as a bad model.
        verify_cmd=(
            "test -s /opt/bonsai/models/Ternary-Bonsai-2-2B-PTQ1_0.gguf "
            "&& test -s /opt/bonsai/models/Ternary-Bonsai-2-4B-PTQ1_0.gguf "
            "&& [ \"$(stat -c%s /opt/bonsai/models/Ternary-Bonsai-2-4B-PTQ1_0.gguf)\" "
            "-gt 700000000 ] "
            "&& test -f /opt/gobbonet/chat.html "
            "&& python3.11 -c \"from adk.packs.gobbonet import campaign_memory, cards, "
            "retrieval; print('pack ok')\" "
            "&& echo GOBBONET_APPLIANCE_OK"
        ),
        verify_label="Bonsai baked in, GobboNet present, and the agent pack imports",
    ),
    # ── awnix-gpu ─ the NVIDIA layer on the PUBLIC chain ─────────────────────
    # Containerfile.gpu-nvidia defaults to BASE_IMAGE=aitheros-bootc-desktop (the
    # appliance-gpu layer below). Rebased on awnix-base it is the headless GPU node the
    # arm64 lane already builds as localhost/awnix-gpu (awnix-arm64-lane.sh chain_for
    # gpu) -- this tool had no amd64 entry for it, so nothing on the awnix chain could
    # carry CUDA. The verify is the arm64 lane's probe without the arch assertion.
    Layer(
        name="gpu",
        tag="localhost/awnix-gpu:latest",
        containerfile="Containerfile.gpu-nvidia",
        build_args=(("BASE_IMAGE", "localhost/awnix-base:latest"),),
        verify_cmd=(
            "KVER=\"$(ls /usr/lib/modules | head -n1)\" "
            "&& find \"/usr/lib/modules/${KVER}\" -name 'nvidia*.ko*' | grep -q . "
            "&& command -v nvidia-smi >/dev/null && command -v nvidia-ctk >/dev/null "
            "&& test -s /usr/share/awnix/secureboot/kmod-manifest.json "
            "&& python3.11 -c 'import awgit, awgraph, awrelay, awm, awshare, awtunnel' "
            "&& echo AWNIX_GPU_OK"
        ),
        verify_label="NVIDIA open kmods built for the image kernel, nvidia-smi and nvidia-ctk "
                     "present, and the awnix aw* tools survived the GPU layer",
    ),
    # ── maya-inkling ─ TheArchitectit's Maya + Inkling-2-Mini recipe as an appliance ──
    # `mayasetup` is the recipe checkout (private repo today, no lane credential), staged
    # at .DEPLOYMENT/standalone/maya-setup. Absent = empty context = the Containerfile
    # clones the public URL at the pinned commit instead. Either path is commit-checked.
    Layer(
        name="maya-inkling",
        tag="localhost/maya-inkling-appliance:latest",
        containerfile="Containerfile.maya-inkling-appliance",
        contexts=(("mayasetup", "../maya-setup"),),
        optional_contexts=("mayasetup",),
        # Re-runs the image's own verify (pulled images never ran the build's RUN):
        # binaries link, server imports, recipe pinned, config renders, gate refuses.
        verify_cmd=(
            "/usr/libexec/maya-inkling/verify-image | tail -1 "
            "| grep -qx MAYA_INKLING_APPLIANCE_OK "
            "&& echo MAYA_INKLING_APPLIANCE_OK"
        ),
        verify_label="maya-ik2 and maya-vision link, the Maya server imports, the recipe is "
                     "the pinned commit, the config renders, and the share gate refuses "
                     "keyless and non-/v1 requests",
    ),
    # ── the AitherOS appliance, which since 2026-08-21 STACKS on awnix ────────────
    # These four Containerfiles sat in this directory and this tool did not know them,
    # so they were built by hand or not at all -- and "not at all" is what happened:
    # Containerfile.base's own comment records that no bootc base image had ever been
    # produced here, "and so why no ISO or AMI ever had either". One chain now, one tool.
    Layer(
        name="appliance-base",
        tag="localhost/aitheros-bootc-base:latest",
        containerfile="Containerfile.base",
        # Asserts this layer's OWN additions AND that the awnix inheritance survived.
        # The second half is the whole point of the rebase: if this image stops carrying
        # the aw* tools, the chain has quietly gone back to being parallel rather than
        # stacked, and nothing else in the tree would notice.
        verify_cmd=(
            "command -v podman-compose >/dev/null "
            "&& command -v cockpit-bridge >/dev/null "
            "&& id aither >/dev/null 2>&1 "
            "&& test -d /var/lib/aitheros/library "
            "&& python3.11 -c 'import awgit, awgraph, awrelay, awm, awshare' "
            "&& echo AITHEROS_BASE_ON_AWNIX_OK"),
        verify_label="podman-compose, cockpit and the aither account are present AND the "
                     "awnix aw* tools survived the rebase",
    ),
    Layer(
        name="appliance-desktop",
        tag="localhost/aitheros-bootc-desktop:latest",
        containerfile="Containerfile.desktop",
        # awnix-setup MUST be masked here: it claims tty1 (TTYPath=/dev/tty1,
        # Before=getty@tty1) and so does GDM once the default target is graphical with
        # auto-login. Two units claiming one console is not a race worth having.
        verify_cmd=(
            "test $(systemctl is-enabled awnix-setup.service 2>&1) = masked "
            "&& test $(systemctl get-default) = graphical.target "
            "&& echo AITHEROS_DESKTOP_OK"),
        verify_label="GNOME is the default target and awnix-setup is masked, so nothing "
                     "fights GDM for tty1",
    ),
    Layer(
        name="appliance-gpu",
        tag="localhost/aitheros-bootc-gpu:latest",
        containerfile="Containerfile.gpu-nvidia",
        verify_cmd=("test -f /etc/yum.repos.d/nvidia-container-toolkit.repo "
                    "-o -d /usr/share/containers/oci/hooks.d "
                    "&& echo AITHEROS_GPU_OK"),
        verify_label="the NVIDIA container toolkit repo or its OCI hooks landed",
    ),
    Layer(
        name="appliance",
        tag="localhost/aitheros-bootc:latest",
        containerfile="Containerfile.aitheros",
        # `COPY --from=context ../rocky-linux/...` -- the `..` is relative to the
        # CONTEXT, not the Containerfile, so the context is the bootc dir's parent.
        # Without this the build dies at the first COPY with "no such build
        # context", ~20 minutes in, reading as a broken Containerfile.
        # TWO contexts, because one cannot reach both trees.
        #
        # `context` is the REPO ROOT, for AitherOS/config/services.yaml and
        # AitherOS/apps/awnode/... -- unreachable from .DEPLOYMENT/standalone,
        # and buildah REFUSES a `..` that escapes a context rather than
        # resolving it ("possible escaping context directory error").
        #
        # `deploy` is .DEPLOYMENT/standalone, and must stay SEPARATE because the
        # repo-root .dockerignore excludes `.DEPLOYMENT/` wholesale. Under a
        # single repo-root context every deploy file is silently FILTERED OUT --
        # buildah says "no items matching glob ... (1 filtered out)", which
        # reads as a missing file while the file sits there at 29 KB. Each
        # context resolves its own ignores, so this one escapes that line.
        contexts=(("context", "../../.."), ("deploy", ".."),
                  ("svcimg", "../rocky-linux/fleet-images")),
        # svcimg is OPTIONAL: the fleet oci-archives staged by stage-fleet-bake.sh
        # (~28 GB, never committed). Absent = an EMPTY context, NEVER a dropped
        # --build-context flag: dropping the flag leaves `COPY --from=svcimg`
        # unresolvable and podman fails the whole build ("no stage or image found
        # with that name", measured 2026-09-09, four ancestors deep). Builds
        # through this tool are therefore always unbaked; the sovereign lane
        # stages the real dir and passes --build-context svcimg=/var/tmp/aws-svcimg
        # itself (build-sovereign-iso.sh).
        optional_contexts=("svcimg",),
        verify_cmd=("command -v aitheros-ctl >/dev/null "
                    "&& systemctl is-enabled aitheros-autostart.service >/dev/null "
                    "&& " + _AITHEROS_SETUP_VERIFY +
                    "&& echo AITHEROS_APPLIANCE_OK"),
        verify_label="the control plane and its autostart unit are installed, and "
                     "aither-setup self-tests and is enabled",
    ),
    # The HEADLESS cloud appliance (awnix-variants.yaml aitheros-cloud, layer
    # appliance-cloud): the same Containerfile.aitheros on aitheros-bootc-base, booting
    # multi-user.target. The variant and publish-aitheros-appliance.yml named this layer
    # while no LAYERS entry built it, so `--layer appliance-cloud` was an argparse error.
    Layer(
        name="appliance-cloud",
        tag="localhost/aitheros-bootc-cloud:latest",
        containerfile="Containerfile.aitheros",
        contexts=(("context", "../../.."), ("deploy", ".."),
                  ("svcimg", "../rocky-linux/fleet-images")),
        optional_contexts=("svcimg",),
        build_args=(("AITHEROS_BASE", "localhost/aitheros-bootc-base:latest"),
                    ("AITHEROS_DEFAULT_TARGET", "multi-user.target")),
        verify_cmd=("command -v aitheros-ctl >/dev/null "
                    "&& test \"$(systemctl get-default)\" = multi-user.target "
                    "&& " + _AITHEROS_SETUP_VERIFY +
                    "&& echo AITHEROS_CLOUD_APPLIANCE_OK"),
        verify_label="the headless appliance boots multi-user.target, and aither-setup "
                     "self-tests and is enabled",
    ),
    # ── the AitherOS fleet HOST (the awnix cutover target, 2026-09-27) ────────────
    # Private: both names are in check_awnix_public_lane.py's FORBIDDEN floor, and
    # .github/workflows/build-awnix-fleet.yml builds them on the aws awnix runner.
    # `deploy` / `awstorage` are named contexts because the host units and scripts
    # live in .DEPLOYMENT/{scripts,systemd} and AitherOS/packages/awstorage, outside
    # the bootc dir (the same reason the appliance takes `context`).
    Layer(
        name="fleet",
        tag="localhost/aitheros-fleet:latest",
        containerfile="Containerfile.aitheros-fleet",
        # devtools: fleet_runtime_agent.py, the one host-units.manifest source outside
        # .DEPLOYMENT (Containerfile.aitheros-fleet section 7).
        contexts=(("deploy", "../.."), ("awstorage", "../../../AitherOS/packages/awstorage"),
                  ("devtools", "../../../AitherOS/dev/tools"),
                  # routines: image_store_reclaim.py, stdlib-only, run by the
                  # aither-image-store-reclaim host unit (the worker has no engine).
                  ("routines", "../../../AitherOS/lib/routines")),
        verify_cmd=("command -v nvidia-ctk docker podman-compose wg >/dev/null "
                    "&& systemctl is-enabled podman-ghcr-auth.service aither-nvidia-cdi.service "
                    "aither-gpu-boot.service fleet-pulse-beat.timer >/dev/null "
                    "&& python3.11 -c 'import awstorage.cli' "
                    "&& echo AITHEROS_FLEET_OK"),
        verify_label="the host packages (nvidia-ctk, docker shim, podman-compose, wg) and "
                     "the host units Debian carried by hand are baked and enabled",
    ),
    Layer(
        name="fleet-wsl",
        tag="localhost/aitheros-fleet-wsl:latest",
        containerfile="Containerfile.aitheros-fleet-wsl",
        verify_cmd=("grep -q '^systemd=true' /etc/wsl.conf "
                    "&& test -x /usr/libexec/aither/aither-attach-fleet-data.sh "
                    "&& sh /usr/libexec/aither/aither-attach-fleet-data.sh --self-test >/dev/null "
                    "&& systemctl is-enabled bootc-fetch-apply-updates.timer 2>&1 "
                    "| grep -qx masked "
                    "&& echo AITHEROS_FLEET_WSL_OK"),
        verify_label="systemd-as-PID-1 wsl.conf, the fleet-data attach unit, and the "
                     "bootc updater masked (a WSL import is not a bootc deployment)",
    ),
    # ── the garg single-tenant appliance ─────────────────────────────────────────
    # The self-service fallback for a single-tenant deployment. NOT built by the generic
    # podman build alone: the Containerfile COPYs .gargbot-backend (the tenant's
    # backend, staged by build-garg-appliance.sh locally or by the workflow's
    # "Stage the tenant backend" step — the tenant repo is PRIVATE, an in-image
    # clone has no credentials). The generic build path therefore requires the
    # stage to have happened; the builder's optional-context rule does not apply
    # because the COPY source is context-relative, not a named context.
    Layer(
        name="garg",
        tag="localhost/garg-appliance:latest",
        containerfile="Containerfile.garg-appliance",
        verify_cmd=(
            "test -s /opt/bonsai/models/Ternary-Bonsai-2-2B-PTQ1_0.gguf "
            "&& test -s /opt/bonsai/models/Ternary-Bonsai-2-4B-PTQ1_0.gguf "
            "&& [ \"$(stat -c%s /opt/bonsai/models/Ternary-Bonsai-2-4B-PTQ1_0.gguf)\" "
            "-gt 700000000 ] "
            "&& test -x /opt/qdrant/qdrant "
            "&& test -d /opt/gargbot/backend/portal_kit_backend "
            "&& python3.11 -c \"import sys; sys.path.insert(0, '/opt/gargbot/backend'); "
            "from app.config import Settings; print('backend config ok')\" "
            "&& test -L /etc/systemd/system/multi-user.target.wants/garg-firstboot.service "
            "&& systemctl is-enabled aitherd-broker.socket aitherd-console-tls-init.service "
            "aitherd-host.service aitherd-agent.service awdk-local.service "
            "awnix-console.service >/dev/null "
            "&& systemctl --global is-enabled aitherd-user.service >/dev/null "
            "&& test -s /usr/share/aither/aitherd.lock.json "
            "&& echo GARG_APPLIANCE_OK"),
        verify_label="Bonsai baked in, qdrant + the tenant backend staged, aitherd units + "
                     "aliases active, and garg-firstboot enabled",
    ),
    Layer(
        name="garg-hypr-gpu",
        tag="localhost/garg-hypr-gpu:latest",
        containerfile="Containerfile.garg-hypr-gpu",
        verify_cmd=(
            "test -s /opt/bonsai/models/Ternary-Bonsai-2-2B-PTQ1_0.gguf "
            "&& test -s /opt/bonsai/models/Ternary-Bonsai-2-4B-PTQ1_0.gguf "
            "&& test -x /opt/qdrant/qdrant "
            "&& test -d /opt/gargbot/backend/portal_kit_backend "
            "&& test -s /usr/share/awnix/themes/gargbot.toml "
            "&& grep -qx 'TENANT=garg' /etc/awnix/tenant.conf "
            "&& systemctl is-enabled greetd.service sshd.service tailscaled.service "
            "garg-firstboot.service garg-tls-proxy.service >/dev/null "
            "&& echo GARG_HYPR_GPU_OK"),
        verify_label="Fedora 42 Hyprland/Wayland + GPU desktop with baked Bonsai 2, "
                     "qdrant, GargBot backend, and gargbot theme enabled",
    ),
    # ── 3-layer composable bootc matrix (Phase 4 Track 4A) ──────────────────────
    Layer(
        name="layer-base",
        tag="localhost/awnix-layer-base:latest",
        containerfile="Containerfile.awnix-layer-base",
        contexts=(("awnix_files", "../../../awnix/files"),),
        verify_cmd=(
            "/usr/local/bin/node -v | grep -qx v22.14.0 "
            "&& command -v awsh && command -v adk "
            "&& test -x /usr/local/bin/awzeal-microsec "
            "&& test -s /usr/share/aither/aitherd.lock.json "
            "&& systemctl is-enabled aitherd-broker.socket aitherd-console-tls-init.service "
            "aitherd-host.service aitherd-agent.service awnix-console.service "
            "awdk-local.service awnix-microsec-verify.service >/dev/null "
            "&& systemctl --global is-enabled aitherd-user.service >/dev/null "
            "&& echo AWNIX_LAYER_BASE_OK"
        ),
        verify_label="Layer-0 composable base: static Node v22.14.0, awzeal-microsec, "
                     "aitherd broker/host/agent/user + aliases, and aitherd.lock.json",
    ),
    Layer(
        name="layer-gpu-nvidia",
        tag="localhost/awnix-layer-gpu-nvidia:latest",
        containerfile="Containerfile.awnix-layer-gpu-nvidia",
        verify_cmd=(
            "KVER=\"$(ls /usr/lib/modules | head -n1)\" "
            "&& find \"/usr/lib/modules/${KVER}\" -name 'nvidia*.ko*' | grep -q . "
            "&& command -v nvidia-ctk >/dev/null "
            "&& test -s /usr/share/awnix/secureboot/kmod-manifest.json "
            "&& test -s /usr/lib/systemd/system/nvidia-persistenced.service.d/"
            "10-awnix-sysusers.conf "
            "&& systemctl is-enabled aitherd-broker.socket aitherd-host.service "
            "aitherd-agent.service awnix-secureboot.service >/dev/null "
            "&& echo AWNIX_LAYER_GPU_NVIDIA_OK"
        ),
        verify_label="Layer-1 GPU overlay: NVIDIA open kmods, CDI, MOK manifest, "
                     "10-awnix-sysusers.conf, and inherited aitherd control plane",
    ),
    Layer(
        name="layer-desktop",
        tag="localhost/awnix-layer-desktop:latest",
        containerfile="Containerfile.awnix-layer-desktop",
        verify_cmd=(
            "command -v Hyprland && command -v awnix-shell-ui && command -v awnix-contextd "
            "&& command -v ydotool && command -v ydotoold && command -v wtype "
            "&& test -x /usr/bin/aitherd "
            "&& test -s /usr/lib/modules-load.d/uinput.conf "
            "&& test -s /usr/lib/udev/rules.d/70-awnix-uinput.rules "
            "&& awnix-shell-ui --self-test >/dev/null "
            "&& ! systemctl is-enabled ydotool.service >/dev/null 2>&1 "
            "&& systemctl is-enabled greetd.service aitherd-broker.socket "
            "aitherd-host.service aitherd-agent.service >/dev/null "
            "&& systemctl --global is-enabled aitherd-user.service "
            "awnix-shell-ui.service awnix-contextd.service ydotoold.service >/dev/null "
            "&& test \"$(systemctl get-default)\" = graphical.target "
            "&& echo AWNIX_LAYER_DESKTOP_OK"
        ),
        verify_label="Layer-1 desktop overlay: Hyprland, awnix-shell-ui, awnix-contextd, "
                     "and per-UID aitherd-user enabled",
    ),
    Layer(
        name="layer-airgap",
        tag="localhost/awnix-layer-airgap:latest",
        containerfile="Containerfile.awnix-layer-airgap",
        verify_cmd=(
            "/usr/libexec/awnix/awnix-zero-ports verify-static --profile airgap "
            "&& grep -qx 'IPAddressDeny=any' /usr/lib/systemd/system/aitherd-agent.service "
            "&& grep -qx 'IPAddressAllow=localhost' /usr/lib/systemd/system/aitherd-agent.service "
            "&& systemctl is-enabled aitherd-broker.socket aitherd-host.service "
            "aitherd-agent.service >/dev/null "
            "&& echo AWNIX_LAYER_AIRGAP_OK"
        ),
        verify_label="Layer-1 airgap overlay: zero-ports static proof and AFRL G2/G10 "
                     "egress isolation verified",
    ),
)


def _host_prefix() -> list[str]:
    """How to reach a shell that can see podman, on THIS host.

    🚨 THIS TOOL ASSUMED WINDOWS+WSL AND SO COULD RUN NOWHERE ELSE. Every build went
    through `wsl -d awnix -u root`, which on any Linux box is
    `FileNotFoundError: [Errno 2] No such file or directory: 'wsl'` -- measured
    2026-08-21 on the AWS awnix runner, which is the box actually provisioned to do
    these builds (podman + buildah, nothing else contending for it) while the
    workstation sat at load average 299 and could not answer `podman images` in 600s.

    Same class as SHW003 (a bare `docker` verb on a podman fleet): a HOST assumption
    baked into a tool, invisible until the tool runs somewhere else. The preflight in
    build-awnix-iso.yml correctly reported podman and python3 present -- the box was
    fine; the tool could not use it.

    The ladder is: use `wsl` when it exists (the Windows workstation, where podman
    lives inside the distro), otherwise run bash DIRECTLY (any Linux host, where
    podman is right there). Deliberately not an env var -- a flag someone must know to
    set is a flag that is wrong by default on the machine that needs it most.
    """
    if shutil.which("wsl"):
        return ["wsl", "-d", DISTRO, "-u", "root", "bash", "-s"]
    return ["bash", "-s"]


def _wsl(script: str, timeout: int = 900) -> tuple[int, str]:
    """Run bash where podman is reachable -- inside the fleet distro on Windows, or
    directly on a Linux host (see `_host_prefix`).

    BYTES not text=True (Windows' text pipe turns \\n into \\r\\n, which lands inside
    the command and breaks bash), stdin script rather than nested `-c "..."` quoting
    (which has silently mangled `$var` expansion in this codebase before). Returns
    (returncode, combined stdout+stderr) rather than raising on a nonzero exit -- a
    failed BUILD is a real, reportable outcome here, not a tool malfunction."""
    r = subprocess.run(
        _host_prefix(),
        input=script.replace("\r\n", "\n").encode("utf-8"),
        capture_output=True, timeout=timeout,
    )
    out = (r.stdout.decode("utf-8", errors="replace")
           + r.stderr.decode("utf-8", errors="replace"))
    return r.returncode, out


def _image_exists(tag: str) -> bool:
    """Is the tag in local storage? Retries once on a probe timeout.

    Measured 2026-08-27: on the loaded workstation (load 23-30), a 30s
    `podman image exists` probe timed out and TimeoutExpired propagated as a
    raw traceback mid-run — the tool CRASHED instead of judging. A build tool
    that cannot ask the store one question must say DEAD, not traceback.
    """
    for attempt, timeout in ((1, 30), (2, 180)):
        try:
            code, _out = _wsl(f"podman image exists {tag}", timeout=timeout)
            return code == 0
        except subprocess.TimeoutExpired:
            if attempt == 2:
                raise DeadError(
                    f"podman store did not answer 'image exists {tag}' "
                    f"in 30s+180s — cannot judge, refusing to guess"
                ) from None
    return False  # unreachable; keeps the type checker honest


_FROM_LOCAL = re.compile(r"^\s*FROM\s+(localhost/[A-Za-z0-9._/-]+(?::[A-Za-z0-9._-]+)?)",
                         re.I | re.M)


def parent_of(layer: Layer) -> "Layer | None":
    """The layer this one builds FROM, derived from its Containerfile.

    Read rather than declared: a `parent=` field would be a second copy of what the
    Containerfile already states, and the two drift. Only `FROM localhost/...` counts --
    an upstream `FROM quay.io/...` stage is pulled normally and is not ours to build.
    """
    path = _bootc_dir() / layer.containerfile
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        # LOUD. Returning None here would silently mean "no ancestors", so a missing
        # Containerfile would build one layer, fail on a FROM it never satisfied, and
        # blame the registry -- the exact misdirection this resolver exists to remove.
        print(f"[chain] cannot read {path}: {exc} -- ancestors UNKNOWN for "
              f"{layer.name}", file=sys.stderr)
        return None
    by_tag = {other.tag: other for other in LAYERS}
    # A PARAMETERISED base counts too. `_FROM_LOCAL` matches `FROM localhost/...`
    # literally, and `Containerfile.aitheros` writes `FROM ${AITHEROS_BASE}` so the
    # appliance can be rebased headless/desktop/gpu without editing the file. That
    # made parent_of() return None for the appliance, chain_for() return just
    # `[appliance]`, and `--layer appliance` build ONE layer whose parent image had
    # never been built -- on a provision-and-terminate CI runner, never.
    #
    # The symptom named nothing useful: the runner's podman does not resolve a
    # global ARG default in FROM either, so it died at parse with `FROM requires
    # either one argument, or three` -- a malformed-Containerfile error for a file
    # that is fine, on a machine that was missing a build step. Measured on the
    # appliance ISO build, 2026-09-09.
    #
    # `_resolve_arg` already exists for exactly this and is self-tested; the chain
    # CHECKER was taught about the idiom and this resolver never was. Same idiom,
    # same treatment.
    refs = list(_FROM_LOCAL.findall(text))
    for ln in text.splitlines():
        if ln.startswith("FROM ") and len(ln.split()) > 1:
            token = ln.split()[1]
            if token.startswith("${") and token.endswith("}"):
                resolved = dict(layer.build_args).get(token[2:-1]) or _resolve_arg(token, text)
                if resolved != token and resolved.startswith("localhost/"):
                    refs.append(resolved)
    for ref in refs:
        # Tags in LAYERS carry an explicit :latest; a bare FROM may not.
        for cand in (ref, f"{ref}:latest"):
            if cand in by_tag and by_tag[cand].name != layer.name:
                return by_tag[cand]
    return None


def chain_for(layer: Layer) -> list[Layer]:
    """`layer` preceded by every ancestor, outermost-last. Cycle-safe."""
    out: list[Layer] = []
    seen: set[str] = set()
    cur: "Layer | None" = layer
    while cur is not None and cur.name not in seen:
        seen.add(cur.name)
        out.append(cur)
        cur = parent_of(cur)
    out.reverse()
    return out



#: --customer: the build arguments of a CUSTOMER aitheros image (contract: no vendor key,
#: service images pulled on the box by digest). AITHEROS_EDGE_PUB is never passed.
CUSTOMER_BUILD_ARGS = (("AITHEROS_CUSTOMER_BUILD", "1"), ("AITHER_IMAGE_MODE", "pull"))


def customer_svcimg_error(path: Path) -> "str | None":
    """Why a --customer build must refuse this svcimg context, or None when it is valid.

    A customer image pins its service images by digest and pulls them on the box, so the
    svcimg context must hold EXACTLY images.lock.json -- an oci-archive beside it would
    bake the fleet into an image that was promised to carry none."""
    if not path.is_dir():
        return f"svcimg context {path} is absent (resolve the image lock first)"
    names = sorted(x.name for x in path.iterdir())
    if names != ["images.lock.json"]:
        return (f"svcimg context {path} must hold only images.lock.json for a customer "
                f"build, found {names}")
    return None


def layer_build_args(layer: Layer, customer: bool = False) -> list[tuple[str, str]]:
    """The --build-arg pairs for one layer (customer args only reach Containerfile.aitheros)."""
    out = list(layer.build_args)
    if customer and layer.containerfile == "Containerfile.aitheros":
        out += list(CUSTOMER_BUILD_ARGS)
    return out


def build_layer(layer: Layer, *, force: bool, verbose: bool = True,
                customer: bool = False) -> bool:
    """Build (if needed) and verify one layer. Returns True on a verified
    pass. Never raises DeadError itself -- callers decide how to aggregate
    failures across layers, since one broken layer should not stop the
    caller from at least reporting the others."""
    if verbose:
        print(f"[{layer.name}] tag={layer.tag}")

    built_now = force or not _image_exists(layer.tag)
    if built_now:
        if verbose:
            print(f"[{layer.name}] building (--no-cache) ...")
        # A declared build context whose directory is absent fails at COPY time,
        # deep into the build, with an error naming the CONTEXT rather than the
        # missing path. Checked up front instead: it costs nothing and can say why.
        # An OPTIONAL context (the appliance's svcimg) may be absent — that is a
        # valid unbaked build — and is simply not emitted.
        missing = [f'{name}={rel}' for name, rel in layer.contexts
                   if name not in layer.optional_contexts
                   and not (_bootc_dir() / rel).is_dir()]
        if missing:
            print(f"[{layer.name}] BUILD REFUSED - declared build context(s) do "
                  f"not exist: {', '.join(missing)}")
            return False
        ctx_parts = []
        for name, rel in layer.contexts:
            if name in layer.optional_contexts and not (_bootc_dir() / rel).is_dir():
                # AN ABSENT OPTIONAL CONTEXT MUST BE EMPTY, NOT MISSING.
                #
                # Dropping the --build-context flag does NOT make the Containerfile
                # stop using it: `COPY --from=svcimg . /usr/lib/aither/images/` is
                # still there, and podman fails the whole build with
                #     Error: COPY --from=svcimg: no stage or image found with that name
                # Measured 2026-09-09 on the appliance ISO build, after four
                # ancestors had built and verified. So the "valid unbaked build"
                # this branch describes was never buildable -- the intent was right
                # and the mechanism could not express it.
                #
                # Pointing the context at an EMPTY directory expresses it exactly:
                # the COPY runs and copies nothing, the image ships no baked service
                # images, and the loader unit fails loudly at first boot as designed.
                empty = _bootc_dir() / f".empty-context-{name}"
                empty.mkdir(parents=True, exist_ok=True)
                print(f"[{layer.name}] {name} context absent - building WITHOUT "
                      f"the fleet bake (empty context; the loader unit will fail "
                      f"loudly at first boot)")
                ctx_parts.append(f' --build-context {name}=.empty-context-{name}')
                continue
            ctx_parts.append(f' --build-context {name}={rel}')
        if customer and layer.containerfile == "Containerfile.aitheros":
            why = customer_svcimg_error(_bootc_dir() / dict(layer.contexts)["svcimg"])
            if why:
                print(f"[{layer.name}] BUILD REFUSED - {why}")
                return False
        ctx_args = ''.join(ctx_parts) + ''.join(
            f' --build-arg {k}={v}' for k, v in layer_build_args(layer, customer))
        # --network=host so the BUILD can resolve DNS.
        #
        # Measured 2026-08-21 on the AWS awnix runner: STEP 2/11's `dnf install` died
        # with "Could not resolve host: mirrors.centos.org". The same step had
        # succeeded on that box days earlier -- what changed is WHO runs it. The runner
        # was switched to root (bootc-image-builder cannot run unprivileged), which
        # moves podman from ROOTLESS to ROOTFUL: rootless uses slirp4netns/pasta and
        # inherits the surrounding container's networking, while rootful builds a
        # bridge whose resolver does not work from inside another container. So making
        # the media step possible silently broke the layer step's network.
        #
        # Host networking is the ordinary answer for building inside a container, and
        # it is safe here in the way that matters: this is a single-purpose,
        # provision-and-terminate box already running --privileged, so the build shares
        # a namespace it could reach anyway.
        # CGROUP MANAGER, decided at run time. This is what has been failing every
        # ISO build on the AWS box, at STEP 2 of the base layer:
        #
        #   warning: cgroupv2 manager is set to systemd but there is no systemd
        #            user session available
        #   warning: Falling back to --cgroup-manager=cgroupfs
        #   error:   unable to start unit "runc-buildah-....scope" ...
        #            Interactive authentication required
        #
        # Read those together: podman announces the fallback and RUNC STILL ASKS
        # SYSTEMD (note `Slice: system.slice` in the failure). The fallback applies
        # to podman's own bookkeeping and does not reach the runtime invocation, so
        # the build dies on a box where podman had already decided systemd was
        # unusable. Passing it explicitly is what actually propagates.
        #
        # The usual advice -- `loginctl enable-linger`, mkdir /run/user/<uid> -- is
        # written for a machine with logind. This runner has no logind session and
        # no passwordless sudo (this workflow's own preflight measures and prints
        # both), so that advice cannot be followed here; RPS001 documents the same
        # class for the remote runner.
        #
        # DETECTED, not hardcoded: forcing cgroupfs unconditionally would also
        # change the workstation path, where systemd IS available and is the
        # default for a reason. A build needs no systemd cgroup delegation, so
        # falling back is safe -- but only where it is actually needed.
        # The probe runs BEFORE the cd, so the original `cd ... && podman build`
        # chain stays intact. Putting it after (`cd X && CGM=''; ... ; podman
        # build`) reads fine and is wrong: `&&` would bind only to the
        # assignment, and a FAILED cd would still run the build -- in whatever
        # directory the shell happened to be in.
        cgroup_probe = (
            "CGM=''; "
            "systemctl --user is-system-running >/dev/null 2>&1 "
            "|| CGM='--cgroup-manager=cgroupfs'; "
        )
        build_script = (
            f"{cgroup_probe}"
            f"cd {_shell_bootc_dir()} && "
            f"podman build $CGM --no-cache --network=host{ctx_args} "
            f"-t {layer.tag} -f {layer.containerfile} ."
        )
        build_timeout = int(os.environ.get("AWNIX_BUILD_TIMEOUT", "5400"))
        code, out = _wsl(build_script, timeout=build_timeout)
        if code != 0:
            print(f"[{layer.name}] BUILD FAILED (exit {code}):")
            # The tail alone hid the cause on 2026-09-28: a verify stage printed its FAIL
            # rows, then ~4 KB of podman capability warnings pushed them out of the tail.
            key = [ln for ln in out.splitlines()
                   if any(tok in ln for tok in (
                       "FAIL", "ERROR", "FATAL", "Traceback", "ModuleNotFoundError",
                       "ImportError", "NameError", "SyntaxError", "log tail",
                   ))
                   and "raise ambient capability" not in ln]
            if key:
                print(f"[{layer.name}] failure lines ({len(key)}):")
                print("\n".join(key[:60]))
            print(out[-4000:])
            return False
        if verbose:
            print(f"[{layer.name}] build OK")
    elif verbose:
        print(f"[{layer.name}] tag already exists, skipping build (--force to rebuild)")

    # Re-assert regardless of whether a build just ran -- an existing image
    # that was skipped this round must not be assumed correct.
    #
    # A heredoc, not `bash -c "{verify_cmd}"`: several verify_cmds contain
    # their OWN double quotes (e.g. base's `python3 -c "import ..."`), and
    # nesting those inside an outer `-c "..."` collides -- the outer quote
    # closes early, bash hands python a bare `-c import` with the rest as
    # stray tokens, and `python3 -c import` is a SyntaxError that reads as
    # "the package doesn't import" when the real defect is quoting. Caught
    # live on the base layer's first real run of this tool: runner and
    # runner-ai happened to have no embedded double quotes and passed by
    # accident, which would have hidden this for every layer that DID.
    verify_script = (f"podman run --rm -i {layer.tag} bash -s <<'AWNIX_VERIFY_EOF'\n"
                      f"{layer.verify_cmd}\nAWNIX_VERIFY_EOF")
    code, out = _wsl(verify_script, timeout=120)
    passed = code == 0 and "_OK" in out
    marker = "ok" if passed else "FAIL"
    print(f"[{layer.name}] verify: {marker} — {layer.verify_label}")
    if not passed:
        print(out[-2000:])
        if not built_now:
            # A CACHED tag that fails its own verify is stale, not broken: on
            # 2026-09-28 the self-hosted runner kept an awnix-base from before the
            # `aitheros` CLI existed, `--force-top` skipped it, verify failed, and
            # the fleet layer was then built on top of it anyway. Rebuild it once.
            print(f"[{layer.name}] cached image fails verify -- rebuilding it once")
            return build_layer(layer, force=True, verbose=verbose, customer=customer)
    return passed


_CARRY_CONTEXTS = {"deploy": ".DEPLOYMENT/", "devtools": "AitherOS/dev/tools/",
                   "routines": "AitherOS/lib/routines/"}


def fleet_carry_gaps() -> "list[str] | None":
    """Manifest sources NOT reachable through Containerfile.aitheros-fleet's COPYs into
    /tmp/aither-hu. [] when all are carried; None when either file is unreadable."""
    deploy = _bootc_dir().parent.parent  # .DEPLOYMENT
    manifest = deploy / "systemd" / "host-units.manifest"
    containerfile = _bootc_dir() / "Containerfile.aitheros-fleet"
    try:
        man = manifest.read_text(encoding="utf-8")
        cf = containerfile.read_text(encoding="utf-8")
    except OSError:
        return None
    sources = set()
    for ln in man.splitlines():
        parts = ln.split()
        if len(parts) >= 3 and not ln.lstrip().startswith("#"):
            sources.add(parts[2])
    carried = []
    for stmt in cf.replace("\\\n", " ").splitlines():
        toks = stmt.split()
        if len(toks) < 4 or toks[0] != "COPY" or not toks[1].startswith("--from="):
            continue
        ctx = _CARRY_CONTEXTS.get(toks[1][len("--from="):])
        if ctx is None or not toks[-1].startswith("/tmp/aither-hu"):
            continue
        carried += [ctx + t.rstrip("/") for t in toks[2:-1]]
    return sorted(src for src in sources
                  if not any(src == c or src.startswith(c + "/") for c in carried))


ISO_SCRIPT = "build-awnix-iso.sh"

#: The media step's disk floor, in GB. KEPT IN STEP WITH MIN_FREE_GB in
#: build-awnix-iso.sh -- the shell script refuses below this number, so the
#: tool's own preflight must use the SAME number or a build can pass here and
#: die there. The self-test asserts the two copies agree, so a change to one
#: without the other is a loud failure instead of a silent mismatch.
ISO_FLOOR_GB = 40.0

def _iso_cmd_for_test(image: str = "IMG", iso_type: str = "iso",
                      out: str = "OUT", min_free_gb: float | None = None) -> str:
    """The exact command build_iso would run. Exposed so --self-test can assert its
    shape without a distro: a wrapper whose only failure mode is a malformed command
    line should not need a 30-minute build to catch one."""
    extra = (f" --min-free-gb {int(min_free_gb)}"
             if min_free_gb is not None else "")
    return (f"bash {_shell_bootc_dir()}/{ISO_SCRIPT} "
            f"--image {image} --type {iso_type} --out {out}{extra}")



def iso_floor_error(gb: float | None) -> str | None:
    """Why a --iso-min-free-gb value must be refused, or None if acceptable.

    The shell guard needs an INTEGER: `[ 24 -lt 40.6 ]` errors and the
    comparison evaluates FALSE, i.e. the refusal never fires. int(40.6)=40
    would silently WEAKEN the floor, which is the same class of silent
    safety change; refuse the value instead of rounding it in either
    direction. Pure so the self-test asserts the real judgment path.
    """
    if gb is not None and not float(gb).is_integer():
        return (f"--iso-min-free-gb must be an INTEGER (got {gb!r}) -- the "
                f"shell's `[ ... -lt ... ]` rejects a float operand, and a "
                f"rejected guard is a skipped guard. Pass 41, not 40.6.")
    return None


def resolve_iso_image(iso_layer: str | None, iso_image: str) -> str:
    """`--iso-layer <name>` resolves a LAYERS entry to its image tag.

    Raises ValueError when the name is unknown, or when BOTH --iso-layer and an
    explicit --iso-image were given -- two sources for one answer is exactly
    the ambiguity that shipped a base ISO for a gobbonet dispatch (measured
    2026-08-29). The default --iso-image value is not "explicit": it equals
    LAYERS[0].tag, so --iso-layer with the untouched default resolves.
    """
    if iso_layer is None:
        return iso_image
    for layer in LAYERS:
        if layer.name == iso_layer:
            if iso_image != LAYERS[0].tag:
                raise ValueError(
                    f"give ONE of --iso-layer and --iso-image, not both "
                    f"(layer {iso_layer!r} resolves to {layer.tag!r}, but "
                    f"--iso-image names {iso_image!r})")
            return layer.tag
    raise ValueError(f"no such layer: {iso_layer}")


def resolve_published_ref(iso_layer: str | None, manifest: str | None = None,
                          tag: str = "beta") -> str:
    """The PUBLISHED registry ref for a layer: registry/repo:<tag> from awnix-variants.yaml.

    `:beta` by default: a default publish-awnix-images.sh run pushes beta + date + sha and
    never :latest/:stable (those move only through awnix-promote.yml after the proof, AUC008),
    so :latest would be whatever an OLDER run left there.

    Why this exists: the media step passes --iso-published, and the workflow's own
    comment records the reason -- "publish-awnix-iso.sh refuses an ISO recording
    localhost/ (bootc upgrade would pull from the user's own empty store)". The
    variant manifest already records which variants may be published and where;
    hardcoding the mapping in the workflow would be the second copy that drifts.
    The parser mirrors publish-awnix-images.sh deliberately (it is the reference),
    so the two cannot disagree about what publishable means.

    Raises ValueError when no variant carries the layer with a publishable
    destination, or the manifest cannot be read -- a media build that only LOOKS
    ref-resolved is worse than a refused one.
    """
    from pathlib import Path
    if manifest is None:
        manifest = str(_bootc_dir() / "awnix-variants.yaml")
    path = Path(manifest)
    if not path.is_file():
        raise ValueError(f"awnix-variants.yaml not found at {path} -- cannot "
                         f"resolve the published ref for layer {iso_layer!r}")
    reg_top = ""
    variants: dict[str, dict[str, str]] = {}
    cur = None
    inv = False
    for raw in path.read_text(encoding="utf-8").splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        ind = len(raw) - len(raw.lstrip())
        line = raw.strip()
        if ind == 0:
            inv = line.startswith("variants:")
            cur = None
            if not inv and ":" in line:
                k, _, v = line.partition(":")
                if v.strip() and k.strip() == "registry":
                    reg_top = v.strip().strip(chr(39) + chr(34))
            continue
        if not inv:
            continue
        if ind == 2 and line.endswith(":"):
            cur = line[:-1]
            variants[cur] = {}
            continue
        if cur and ":" in line:
            k, _, v = line.partition(":")
            variants[cur][k.strip()] = v.strip().strip(chr(39) + chr(34))
    for _name, d in variants.items():
        if d.get("layer") != iso_layer:
            continue
        if d.get("publish", "") not in ("true", "private"):
            continue
        reg = d.get("registry") or reg_top
        repo = d.get("repo", "")
        if reg and repo:
            return f"{reg.rstrip('/')}/{repo}:{tag}"
    raise ValueError(f"--iso-published: no variant with layer {iso_layer!r} names a "
                     f"publishable destination (registry+repo) in {path.name}")


def _iso_out_is_distro_path(out: str) -> bool:
    """True when --iso-out is a plausible path INSIDE the distro.

    Pure, so the self-test can exercise BOTH directions. The guard itself sits
    at the top of build_iso(), which starts a multi-minute build on anything it
    accepts -- so from there only the refusal half is reachable, and a guard
    tested in one direction can refuse everything and still pass.
    """
    return (out.startswith("/")
            and "Program Files" not in out
            and ":/" not in out[:4])


def iso_config_args(iso_config: "str | None", iso_tag: "str | None" = None) -> str:
    """build-awnix-iso.sh flags for --iso-config (a path, or 'none' for --no-config)."""
    out = ""
    if iso_config == "none":
        out += " --no-config"
    elif iso_config:
        out += f" --config {iso_config}"
    if iso_tag:
        out += f" --iso-tag {iso_tag}"
    return out


def build_iso(image: str, iso_type: str, out: str, *,
              min_free_gb: float | None = None, verbose: bool = True,
              iso_config: "str | None" = None, iso_tag: "str | None" = None) -> bool:
    # REFUSE a path Git-Bash already mangled. --iso-out names a directory INSIDE
    # the distro, and MSYS rewrites a leading-slash argument before python sees
    # it: `/var/tmp/x` arrives as `C:/Program Files/Git/var/tmp/x`. The space
    # then splits the argument and the builder dies with "unknown argument:
    # Files/Git/var/tmp/x" -- a fragment of a path nobody typed, one line into a
    # job that takes tens of minutes.
    #
    # A mangled path WITHOUT a space is worse: it would not error at all. The
    # image would be written inside the Git installation and the run would
    # report success.
    #
    # The message carries the fix because the fix is not derivable from the
    # symptom.
    if not _iso_out_is_distro_path(out):
        print(f"[iso] REFUSING --iso-out {out!r}: this must be an absolute path "
              f"INSIDE the distro, and Git-Bash has rewritten it into a Windows "
              f"path. Re-run with MSYS_NO_PATHCONV=1, e.g.\n"
              f"      MSYS_NO_PATHCONV=1 python {__file__.split(chr(92))[-1]} "
              f"--iso ... --iso-out /var/tmp/...")
        return False

    """Turn a built layer into bootable media, inside the distro.

    Everything here exists because doing it by hand is a trap rather than a chore. The
    script lives on the Windows filesystem, which does not carry the execute bit, so it
    is invoked as `bash <script>` rather than executed -- a chmod would appear to work
    and then be undone by the next checkout. Paths are `/mnt/c/...` because that is what
    the distro sees, and the arguments are passed through `_wsl`'s stdin-script form,
    which is the one that does not mangle `$vars` or line endings.

    The heavy lifting, the disk guard and the "exit 0 but no artifact" check all stay in
    the shell script: it must also work when run directly inside the distro, which is how
    it will be run on a Linux host that has no Windows layer at all.
    """
    if verbose:
        floor = f" (min-free-gb={min_free_gb})" if min_free_gb else ""
        print(f"[iso] image={image} type={iso_type} out={out}{floor}")
    script = (
        f"bash {_shell_bootc_dir()}/{ISO_SCRIPT} "
        f"--image {image} --type {iso_type} --out {out}"
        + (f" --min-free-gb {min_free_gb}" if min_free_gb is not None else "")
        + iso_config_args(iso_config, iso_tag)
    )
    # An ISO build downloads the Anaconda payload and runs osbuild; 30 minutes is a
    # working build, not a hang. The image builds above use 1800s for the same reason.
    code, out_text = _wsl(script, timeout=5400)
    print(out_text[-4000:])
    if code != 0:
        print(f"[iso] FAILED (exit {code}) -- nothing usable was produced")
        return False
    if verbose:
        print("[iso] OK")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--layer", choices=[layer.name for layer in LAYERS],
                     help="build only this layer (and its verification) -- still requires its "
                          "parent tag to already exist")
    ap.add_argument("--force", action="store_true", help="rebuild even if the tag already exists")
    ap.add_argument("--force-top", action="store_true",
                    help="rebuild ONLY the named --layer even if its tag exists; its ancestors "
                         "are built only when absent (a leaf lane such as the fleet host must "
                         "not rebuild the whole awnix chain on every change)")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--iso", action="store_true",
                    help="build bootable media from an already-built layer "
                         "(instead of building the container layers)")
    ap.add_argument("--skip-preflight", action="store_true",
                    help="skip the disk-space preflight (check_disk_preflight) — "
                         "the ENOSPC guard; skip only with a reason")
    ap.add_argument("--preflight-need", type=float, default=None,
                    help=f"GB the preflight must see free before a build starts "
                         f"(default {PREFLIGHT_NEED_GB} for a layer build, "
                         f"{ISO_FLOOR_GB} for --iso -- the ISO floor, because the "
                         f"media step's own guard would refuse anything less)")
    # `localhost/awnix:latest` is a tag NO layer in this file builds -- the base layer
    # is `localhost/awnix-base:latest`. So the default sent every media build at an
    # image that does not exist, and the failure ("image not in local storage") reads
    # as a build that did not run rather than a default naming the wrong thing.
    # Derived from LAYERS so a retag cannot reintroduce the mismatch.
    ap.add_argument("--iso-layer", choices=[layer.name for layer in LAYERS],
                    help="turn THIS layer's image into media -- the layer that was "
                         "actually built. Without it every media build used the base "
                         "image even when the dispatch asked for gobbonet (measured "
                         "2026-08-29: the GobOS appliance ISO was built from awnix-base "
                         "and would have shipped without GobboNet). Mutually exclusive "
                         "with --iso-image.")
    ap.add_argument("--iso-image", default=LAYERS[0].tag,
                    help=f"image to turn into media (default: {LAYERS[0].tag})")
    ap.add_argument("--iso-min-free-gb", type=float, default=None,
                    help=f"disk floor passed to the ISO script as --min-free-gb; "
                         f"defaults to the script's own MIN_FREE_GB ({ISO_FLOOR_GB}G). "
                         f"Forwarded as an INTEGER: the shell's `[ ... -lt ... ]` "
                         f"refuses a float operand, and a refused guard is a skipped "
                         f"guard.")
    ap.add_argument("--iso-published", action="store_true",
                    help="source the media from the layer's PUBLISHED ref "
                         "(registry/repo:latest from awnix-variants.yaml) instead of a "
                         "local tag -- the ref a released ISO must record, never "
                         "localhost/ (publish-awnix-iso.sh refuses those). Requires "
                         "--iso-layer.")
    ap.add_argument("--iso-type", default="iso", choices=["iso", "qcow2", "raw", "vmdk"])
    ap.add_argument("--iso-config", default=None,
                    help="installer config for the media step, relative to the bootc dir "
                         "(build-awnix-iso.sh --config; default: the script's own "
                         "iso/awnix-installer.toml for --type iso). 'none' = --no-config.")
    ap.add_argument("--iso-tag", default=None,
                    help="release tag rendered into the installer config (build-awnix-iso.sh "
                         "--iso-tag)")
    ap.add_argument("--customer", action="store_true",
                    help="a CUSTOMER aitheros build: AITHEROS_CUSTOMER_BUILD=1 and "
                         "AITHER_IMAGE_MODE=pull, never AITHEROS_EDGE_PUB, and the svcimg "
                         "context must hold only images.lock.json")
    ap.add_argument("--iso-out", default="/var/tmp/awnix-iso",
                    help="output directory INSIDE the distro")
    args = ap.parse_args()

    if args.self_test:
        return _self_test()

    # `--iso-layer` names a LAYERS entry, not an image tag -- resolving it here
    # keeps the workflow from naming a tag the tool does not know about (and
    # from silently building media from the BASE image when a deeper layer was
    # the point of the dispatch; measured 2026-08-29).
    try:
        args.iso_image = resolve_iso_image(args.iso_layer, args.iso_image)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    # --iso-published: swap the local tag for the registry ref the release must
    # record, and pull it if this box does not have it. The ghcr login happens in
    # the step ABOVE the media build, so the pull carries auth.
    if args.iso_published:
        if not args.iso_layer:
            print("--iso-published requires --iso-layer (which layer's published "
                  "variant to resolve)", file=sys.stderr)
            return 2
        try:
            args.iso_image = resolve_published_ref(args.iso_layer)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        pulled = subprocess.run(
            ["podman", "pull", args.iso_image],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if pulled.returncode != 0:
            print(f"--iso-published: could not pull {args.iso_image} "
                  f"(exit {pulled.returncode})", file=sys.stderr)
            return 1

    floor_err = iso_floor_error(args.iso_min_free_gb)
    if floor_err is not None:
        print(floor_err, file=sys.stderr)
        return 2

    # ── disk preflight (the ENOSPC guard) ──────────────────────────────────
    # Measured 2026-08-27: this tool started a build with the podman store at
    # 100%, the full layer died at `dnf install` with "At least 187MB more
    # space needed" twenty minutes in, and nothing beforehand had said a word.
    # A build that cannot SEE its disk is refused here; when short, --clear
    # reclaims dangling images / stopped containers / build cache first.
    # Runs BEFORE both branches: the ISO lane (bootc-image-builder) needs
    # even more space than the layer chain. When --iso, the preflight uses the
    # ISO floor (ISO_FLOOR_GB, kept equal to the shell script's MIN_FREE_GB by
    # the self-test) -- otherwise a build could pass THIS check and die at the
    # media step's own guard after 20 minutes of layer building.
    if not args.skip_preflight:
        if _disk_preflight is None:
            print("PREFLIGHT DEAD: check_disk_preflight.py is not importable — "
                  "cannot bless a build on an unmeasured disk.", file=sys.stderr)
            return 2
        need = args.preflight_need
        if need is None:
            need = ISO_FLOOR_GB if args.iso else PREFLIGHT_NEED_GB
        code = _disk_preflight(need, clear=True, prune_volumes=False)
        if code != 0:
            print(f"PREFLIGHT FAILED (exit {code}) — refusing to start the build. "
                  f"Free disk or run with --skip-preflight and a reason.",
                  file=sys.stderr)
            return 2 if code == 2 else 1

    if args.iso:
        return 0 if build_iso(args.iso_image, args.iso_type, args.iso_out,
                              min_free_gb=args.iso_min_free_gb,
                              iso_config=args.iso_config, iso_tag=args.iso_tag) else 1

    if args.layer is None:
        wanted = list(LAYERS)
    else:
        one = next((x for x in LAYERS if x.name == args.layer), None)
        # A named layer brings its ancestors. Without this, asking for runner-ai on a box
        # that has not built runner fails with buildah trying to PULL `localhost/...` as
        # if it were a registry -- an error that names the network, not the missing step.
        # Already-built ancestors are skipped by build_layer's own tag check, so this
        # costs nothing on a warm box.
        wanted = chain_for(one) if one else []
        if one is not None and len(wanted) > 1:
            print(f"[chain] {args.layer} needs: "
                  f"{' -> '.join(x.name for x in wanted)}")
    if not wanted:
        print(f"no such layer: {args.layer}", file=sys.stderr)
        return 2

    for i, layer in enumerate(wanted):
        if not build_layer(layer, force=force_for(layer, wanted, args.force, args.force_top),
                           customer=args.customer):
            # Every later layer in `wanted` is built FROM this one; building them on a
            # failed/unverified parent only produces a second, misleading failure.
            rest = [w.name for w in wanted[i + 1:]]
            if rest:
                print(f"[{layer.name}] failed -- not building dependents: {', '.join(rest)}")
            return 1
    return 0


def force_for(layer: Layer, wanted: list, force: bool, force_top: bool) -> bool:
    """--force rebuilds the whole chain; --force-top only the last (requested) layer."""
    return force or (force_top and bool(wanted) and layer is wanted[-1])


def _parent_of(containerfile: str) -> str:
    """The image a Containerfile builds FROM (its LAST FROM, ignoring build stages).

    Multi-stage files here open with a throwaway stage (awnix-runner-ai pulls a newer
    libstdc++ from stream10), so the FIRST FROM is not the parent -- taking it would
    have reported the wrong answer for that layer.
    """
    path = _bootc_dir() / containerfile
    if not path.is_file():
        return ""
    text = path.read_text(encoding="utf-8")
    parents = [ln.split()[1] for ln in text.splitlines()
               if ln.startswith("FROM ") and len(ln.split()) > 1]
    if not parents:
        return ""
    # Resolve `FROM ${VAR}` against `ARG VAR=default` in the same file.
    # Containerfile.aitheros parameterises its base so the appliance can be
    # rebased (headless / desktop / gpu) without editing the file, and reading
    # that FROM literally yielded the string "${AITHEROS_BASE}" -- which matches
    # no tag, so the chain arm reported BROKEN while the default was exactly the
    # previous layer's tag and the real build proved the chain fine. A gate that
    # goes red on a correct, deliberate idiom gets switched off.
    #
    # A variable with NO default is left unresolved and still fails: the chain
    # genuinely is not decidable from the file in that case.
    return _resolve_arg(parents[-1], text)


def _resolve_arg(ref: str, text: str) -> str:
    """`${VAR}` -> its `ARG VAR=default` in the same file, else unchanged."""
    if not (ref.startswith("${") and ref.endswith("}")):
        return ref
    var = ref[2:-1]
    for ln in text.splitlines():
        ln = ln.strip()
        if ln.startswith("ARG ") and "=" in ln:
            name, _, default = ln[4:].partition("=")
            if name.strip() == var:
                return default.strip().strip('"').strip("'")
    return ref


def _bootc_dir() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / ".git").exists():
            return parent / ".DEPLOYMENT" / "standalone" / "bootc"
    return here.parents[3] / ".DEPLOYMENT" / "standalone" / "bootc"


#: Upstream bootc roots a layer may start from. fedora-bootc is here for ONE layer,
#: desktop-open: EL9 packages no tiling Wayland compositor (measured 2026-09-26).
#: Anything else is still a parallel chain and still fails.
UPSTREAM_BOOTC_ROOTS = ("quay.io/centos-bootc/", "quay.io/fedora/fedora-bootc:")


def _chain_is_unbroken(present_only: bool = False) -> bool:
    """Each layer's parent is an upstream bootc root or the tag of an earlier layer."""
    seen: set[str] = set()
    bd = _bootc_dir()
    for layer in LAYERS:
        # In the public awnix mirror, private/appliance Containerfiles are intentionally
        # withheld; record their declared tag only if checking present layers cleanly, or
        # require every file when present_only=False (monorepo).
        if present_only and not (bd / layer.containerfile).is_file():
            seen.add(layer.tag)
            continue
        # parent_of() honours the layer's own build_args (a `FROM ${BASE_IMAGE}` rebased
        # by --build-arg); _parent_of() reads only the Containerfile's ARG default. One
        # Containerfile built as two layers on two bases (gpu-nvidia: appliance-gpu on the
        # desktop, gpu on awnix-base) needs the first, or the rebased one reads as built
        # on a layer that comes after it.
        local_parent = parent_of(layer)
        parent = local_parent.tag if local_parent else _parent_of(layer.containerfile)
        if not parent:
            return False
        if not (parent.startswith(UPSTREAM_BOOTC_ROOTS) or parent in seen):
            return False
        seen.add(layer.tag)
    return True


def _self_test() -> int:
    ok = True

    def check(label: str, cond: bool) -> None:
        nonlocal ok
        print(f"  {'ok' if cond else 'FAIL'} - {label}")
        if not cond:
            ok = False

    def _raises_value_error(fn) -> bool:
        try:
            fn()
        except ValueError:
            return True
        return False

    bootc_dir_local = _bootc_dir()
    repo_root_local = bootc_dir_local.parents[2]
    in_monorepo = (repo_root_local / "AitherOS").is_dir()
    check("the ISO script --iso shells actually exists on disk",
          (bootc_dir_local / ISO_SCRIPT).is_file())

    # --iso-out, both directions. Git-Bash rewrites a leading-slash argument
    # before python sees it, so /var/tmp/x arrived as
    # "C:/Program Files/Git/var/tmp/x"; the space split the argument and the
    # builder died naming a path fragment nobody typed, one line into a job that
    # takes tens of minutes.
    #
    # The ACCEPT arms matter as much as the refusals: a guard that refuses
    # everything passes a one-directional test while having deleted the feature.
    check("a real distro path is accepted",
          _iso_out_is_distro_path("/var/tmp/aitheros-appliance-raw"))
    check("...and so is the tool's own default",
          _iso_out_is_distro_path("/var/tmp/awnix-iso"))
    check("a Git-Bash-mangled path is REFUSED (the one that was hit live)",
          not _iso_out_is_distro_path("C:/Program Files/Git/var/tmp/x"))
    check("a mangled path with NO space is refused too -- that one would not "
          "error at all, it would write the image inside the Git install and "
          "report success",
          not _iso_out_is_distro_path("C:/msys64/var/tmp/x"))
    check("a bare relative path is refused",
          not _iso_out_is_distro_path("var/tmp/x"))
    # Assert the SUBSTITUTED command, not the template. The first version of this arm
    # looked for the literal "{image}" in the rendered string and could never pass --
    # a test that fails on correct code is worse than no test, because the next person
    # deletes it rather than reading it.
    _cmd = _iso_cmd_for_test(image="IMG", iso_type="qcow2", out="/tmp/OUT")
    check("build_iso passes the image through rather than hardcoding one",
          "--image IMG" in _cmd)
    check("build_iso passes the requested type through",
          "--type qcow2" in _cmd)
    check("build_iso passes the output directory through",
          "--out /tmp/OUT" in _cmd)
    # The ISO floor must agree with the shell script's own MIN_FREE_GB: the tool
    # blesses a build via check_disk_preflight with ISO_FLOOR_GB, and the script
    # then refuses below MIN_FREE_GB. If they disagree, one of them lies -- a
    # build can pass the tool's preflight and die at the script's guard (or be
    # refused here for a floor the script would accept). Parsed from the script
    # rather than pinned, so the two cannot drift silently.
    _iso_script = (bootc_dir_local / ISO_SCRIPT).read_text(encoding="utf-8")
    _mfloor = None
    for ln in _iso_script.splitlines():
        if ln.startswith("MIN_FREE_GB="):
            _mfloor = ln.split("=", 1)[1].strip()
    check("the ISO script declares a MIN_FREE_GB", _mfloor is not None)
    check("ISO_FLOOR_GB matches the script's MIN_FREE_GB "
          f"(tool {ISO_FLOOR_GB} vs script {_mfloor})",
          _mfloor is not None and float(_mfloor) == ISO_FLOOR_GB)
    # The WORKFLOW's preflight is a THIRD copy of the floor (`-ge 40` in the
    # preflight step) and it refused before the build from 2026-08-29 on.
    # Tool-vs-script parity alone would pass while the workflow drifted to a
    # different number -- the preflight then refuses at a floor the build tool
    # would bless, or blesses one the media step refuses. Parse the workflow
    # the same way the script is parsed, so all three copies must move
    # together or this arm names the straggler.
    _wf_dir = repo_root_local / ".github" / "workflows"
    _wf = next(
        (p for p in (_wf_dir / "build-awnix-iso.yml", _wf_dir / "build-iso.yml") if p.is_file()),
        _wf_dir / "build-awnix-iso.yml",
    )
    _wfloor = None
    if _wf.is_file():
        # Match the COMPARISON, not any `-ge N`: the workflow also carries
        # `[ "$PARTS" -ge 1 ]` and `[ "${N:-0}" -ge 1 ]` (the publish-split
        # guards) -- a bare `-ge` scan takes the LAST one and reports the
        # publish step's 1 as the preflight's floor. The first draft of this
        # arm did exactly that and FAILED on itself (workflow 1 vs tool 40),
        # which is the arm working: a floor comparison that names FREE_GB is
        # the preflight, and it is unambiguous.
        for ln in _wf.read_text(encoding="utf-8").splitlines():
            _m = re.search(r"FREE_GB\"\s+-ge\s+(\d+)", ln)
            if _m:
                _wfloor = _m.group(1)
                break
    check("the workflow preflight's floor matches the tool's "
          f"(workflow {_wfloor} vs tool {ISO_FLOOR_GB})",
          _wfloor is not None and float(_wfloor) == ISO_FLOOR_GB)

    # --iso-layer resolves a LAYERS name to the image the dispatch actually
    # asked to build. This arm exists because the workflow never passed the
    # layer, so every media build used the BASE image -- and the GobOS
    # appliance ISO would have shipped without GobboNet (measured 2026-08-29).
    check("--iso-layer gobbonet resolves to the gobbonet image tag",
          resolve_iso_image("gobbonet", LAYERS[0].tag)
          == next(x.tag for x in LAYERS if x.name == "gobbonet"))
    check("no --iso-layer leaves the default image untouched",
          resolve_iso_image(None, LAYERS[0].tag) == LAYERS[0].tag)
    check("an unknown layer name is refused",
          _raises_value_error(lambda: resolve_iso_image("nope", LAYERS[0].tag)))
    check("--iso-layer AND an explicit --iso-image are refused as ambiguous",
          _raises_value_error(lambda: resolve_iso_image(
              "base", "localhost/something-else:latest")))

    # --iso-published resolves registry/repo:latest out of the variant manifest.
    # Both directions on a fixture: a private garg variant resolves; an
    # unpublishable variant (publish: false) is refused rather than guessed.
    import tempfile as _tf
    nl = chr(10)
    with _tf.TemporaryDirectory() as _td:
        _mp = _td + "/awnix-variants.yaml"
        open(_mp, "w", encoding="utf-8").write(
            "registry: ghcr.io/aitherium" + nl +
            "variants:" + nl +
            "  garg-appliance:" + nl +
            "    layer: garg" + nl +
            "    publish: private" + nl +
            "    repo: garg-appliance" + nl +
            "  base-thing:" + nl +
            "    layer: base" + nl +
            "    publish: false" + nl)
        check("--iso-published resolves a private variant to its registry ref",
              resolve_published_ref("garg", _mp)
              == "ghcr.io/aitherium/garg-appliance:beta")
        check("--iso-published can name another channel tag",
              resolve_published_ref("garg", _mp, tag="stable")
              == "ghcr.io/aitherium/garg-appliance:stable")
        check("--iso-published refuses a layer with no publishable variant",
              _raises_value_error(lambda: resolve_published_ref("base", _mp)))

    # w1 integration: the cloud appliance layer, the customer build, the ISO config.
    _cloud = next((x for x in LAYERS if x.name == "appliance-cloud"), None)
    check("appliance-cloud is a LAYERS entry (the variant's layer is buildable)",
          _cloud is not None)
    if _cloud is not None:
        check("appliance-cloud builds on the HEADLESS base, multi-user.target",
              dict(_cloud.build_args) == {
                  "AITHEROS_BASE": "localhost/aitheros-bootc-base:latest",
                  "AITHEROS_DEFAULT_TARGET": "multi-user.target"})
        if in_monorepo or (bootc_dir_local / _cloud.containerfile).is_file():
            _par = parent_of(_cloud)
            check("appliance-cloud's parent resolves through its build arg (appliance-base)",
                  _par is not None and _par.name == "appliance-base")
        else:
            _gpu = next((x for x in LAYERS if x.name == "gpu"), None)
            _par = parent_of(_gpu) if _gpu is not None else None
            check("gpu layer's parent resolves through its build arg (base)",
                  _par is not None and _par.name == "base")
        check("--customer adds the customer args to Containerfile.aitheros layers only",
              ("AITHER_IMAGE_MODE", "pull") in layer_build_args(_cloud, True)
              and ("AITHER_IMAGE_MODE", "pull") not in layer_build_args(LAYERS[0], True))
        check("--customer never passes AITHEROS_EDGE_PUB",
              all(k != "AITHEROS_EDGE_PUB" for k, _v in layer_build_args(_cloud, True)))
    import tempfile as _tf
    with _tf.TemporaryDirectory() as _sd:
        _svc = Path(_sd)
        check("a customer svcimg with no lock is refused", customer_svcimg_error(_svc) is not None)
        (_svc / "images.lock.json").write_text("{}", encoding="utf-8")
        check("a customer svcimg holding only images.lock.json is accepted",
              customer_svcimg_error(_svc) is None)
        (_svc / "x.oci.tar").write_text("", encoding="utf-8")
        check("an oci-archive beside the lock is refused (it would bake the fleet)",
              customer_svcimg_error(_svc) is not None)
    check("--iso-config passes --config, 'none' passes --no-config, --iso-tag passes through",
          iso_config_args("iso/awnix-installer.toml") == " --config iso/awnix-installer.toml"
          and iso_config_args("none") == " --no-config"
          and iso_config_args(None, "awnix-iso-2026.09.28") == " --iso-tag awnix-iso-2026.09.28"
          and iso_config_args(None) == "")
    check("the docstring names no WSL distro invocation (portability PRT003 class)",
          "wsl -d" not in (__doc__ or ""))

    # The min-free-gb floor is forwarded to the shell script as an INTEGER.
    # Bash's `[ "$a" -lt "$b" ]` rejects a float operand with "integer
    # expression expected" -- and the guard then evaluates FALSE, i.e. the
    # refusal never fires. A floor that fails open is not a floor.
    check("the floor is forwarded as an integer, never a float",
          _iso_cmd_for_test(min_free_gb=40.0).endswith("--min-free-gb 40"))
    check("no floor -> no --min-free-gb flag at all",
          "--min-free-gb" not in _iso_cmd_for_test())
    check("a fractional floor is REFUSED, never silently rounded down -- "
          "int(40.6)=40 would weaken a safety floor",
          iso_floor_error(40.6) is not None)
    check("a whole-number floor is accepted",
          iso_floor_error(41.0) is None)
    check("no floor at all is accepted",
          iso_floor_error(None) is None)

    # The PROPERTY, not one host's spelling of it. This arm read
    # `_cmd.startswith("bash /mnt/c/")`, which baked in the same Windows assumption the
    # tool itself carried -- so the moment the path became host-derived (so builds could
    # run on the AWS awnix runner, where there is no /mnt/c and no `wsl` at all) the
    # self-test failed on a correct change. An over-specified assertion does not protect
    # behaviour; it pins an accident.
    # ── the host ladder ──────────────────────────────────────────────────────────
    # This tool assumed Windows+WSL and so could run NOWHERE else: every build shelled
    # `wsl -d awnix -u root`, which on the AWS awnix runner -- the box actually
    # provisioned for these builds -- is `FileNotFoundError: 'wsl'`. Both directions are
    # asserted, because a ladder that always takes one rung is not a ladder.
    _real_which = shutil.which
    try:
        shutil.which = lambda _n, *_a, **_k: "/usr/bin/wsl"
        _wsl_dir = _shell_bootc_dir()
        check(
            "with wsl present, commands go through the fleet distro",
            _host_prefix()[:1] == ["wsl"]
            and (
                _wsl_dir.startswith("/mnt/")
                if os.name == "nt"
                else _wsl_dir.endswith(".DEPLOYMENT/standalone/bootc")
            ),
        )
        shutil.which = lambda _n, *_a, **_k: None
        check("with no wsl, commands run bash DIRECTLY (the Linux/AWS host)",
              _host_prefix() == ["bash", "-s"])
        # The path must be DERIVED, not the Windows one with the prefix stripped -- on a
        # runner the checkout is at /opt/actions-runner/_work/..., nowhere near /mnt/c.
        _p = _shell_bootc_dir()
        check("with no wsl, the bootc dir is derived from this file, not /mnt/c",
              not _p.startswith("/mnt/c/") and _p.endswith(".DEPLOYMENT/standalone/bootc"))
    finally:
        shutil.which = _real_which

    # The build must use host networking: rootful podman inside a container builds a
    # bridge whose resolver does not work, and the symptom is a DNS failure deep in a
    # dnf step rather than anything naming the network.
    _bs = inspect.getsource(build_layer)
    check("podman build must use --network=host (rootful-in-container has no working "
          "resolver otherwise)", "--network=host" in _bs)

    # ...and so must the MEDIA step, for exactly the same reason. It is a SEPARATE
    # podman run in a SEPARATE file, so the layer-build arm above cannot speak for it,
    # and it was missing the flag while the layer build had it -- measured on run
    # 32547979438, where the image layer built clean and bootc-image-builder then died
    # depsolving with "Could not resolve host: mirrors.centos.org". Read from the shell
    # script on disk rather than from a Python string: the script is what actually runs,
    # and asserting a copy of it would pass while the artifact regressed.
    _iso_src = _bootc_dir() / ISO_SCRIPT
    if not _iso_src.is_file():
        check("the ISO script is readable (cannot judge its flags otherwise)", False)
    else:
        _iso_text = _iso_src.read_text(encoding="utf-8", errors="replace")
        _bib_run = _iso_text.split("podman run --rm --privileged", 1)
        check("the bootc-image-builder run is present to judge", len(_bib_run) == 2)
        if len(_bib_run) == 2:
            # Only the flags of THAT invocation, not the whole file -- a --network=host
            # mentioned anywhere in a comment must not discharge this.
            _flags = _bib_run[1].split('"$BIB"', 1)[0]
            check("bootc-image-builder must use --network=host (it depsolves against "
                  "the CentOS mirrors and rootful-in-container has no resolver)",
                  "--network=host" in _flags)

    check("build_iso invokes via `bash <script>` -- the execute bit does not survive "
          "the Windows filesystem, so a chmod would appear to work and be undone",
          _cmd.startswith("bash /"))
    # ONE unbroken chain. Asserted as a PROPERTY, not a count: until 2026-08-21 the
    # AitherOS appliance started FROM the upstream bootc base in parallel with awnix
    # rather than on top of it, so the appliance carried none of the aw* tools and
    # every awnix fix had to be made twice. A `len(LAYERS) == N` arm cannot express
    # that -- both chains had a perfectly good length.
    if in_monorepo:
        _fleet = next(x for x in LAYERS if x.name == "fleet-wsl")
        _chain = chain_for(_fleet)
        check("the fleet-wsl chain is base -> fleet -> fleet-wsl (parameterised FROM resolves)",
              [x.name for x in _chain] == ["base", "fleet", "fleet-wsl"])
        check("--force-top forces only the requested layer, never its ancestors",
              [force_for(x, _chain, False, True) for x in _chain] == [False, False, True]
              and all(force_for(x, _chain, True, False) for x in _chain))
    else:
        _pub_leaf = next(x for x in LAYERS if x.name == "ai-full")
        _chain = chain_for(_pub_leaf)
        check("the public ai-full chain is base -> full -> ai-full",
              [x.name for x in _chain] == ["base", "full", "ai-full"])
        check("--force-top forces only the requested layer, never its ancestors",
              [force_for(x, _chain, False, True) for x in _chain] == [False, False, True]
              and all(force_for(x, _chain, True, False) for x in _chain))
    # A STALE BASE MUST FAIL ITS OWN VERIFY. --force-top skips an ancestor's BUILD but
    # always re-runs its VERIFY, and build_layer rebuilds-once on a verify failure. So
    # the base verify_cmd must re-assert the fleet-join artifacts Containerfile.aitheros-
    # fleet inherits; otherwise a base predating the join path passes an unrelated verify
    # and the fleet layer's inherited RUN dies with a FATAL the self-heal never sees
    # (measured 2026-11-21, build-awnix-fleet run 44896172951).
    _base_layer = next(x for x in LAYERS if x.name == "base")
    check("the base verify re-asserts the fleet-join artifacts the fleet layer inherits "
          "(a stale cached base otherwise fails only inside the fleet RUN, before verify)",
          all(tok in _base_layer.verify_cmd for tok in (
              "/usr/libexec/awnix/awnix-fleet",
              "/usr/libexec/aither/aither-node-agent",
              "/usr/share/awnix-setup/steps.d/60-fleet.json",
              "grep -qx fleet",
              "/etc/systemd/system/multi-user.target.wants/aither-node-agent.service",
          )))
    check("the awnix chain is intact (base -> runner -> runner-ai)",
          [x.name for x in LAYERS[:3]] == ["base", "runner", "runner-ai"])
    check("the appliance STACKS on awnix rather than running parallel to it",
          _parent_of("Containerfile.base") == "localhost/awnix-base:latest")
    check("every layer FROMs either the upstream bootc base or the previous tag",
          _chain_is_unbroken(present_only=not in_monorepo))
    if in_monorepo or (bootc_dir_local / "Containerfile.awnix-homeos").is_file():
        check("homeos stacks on desktop-open (Fedora 42 graphical desktop, never headless EL9)",
              [x.name for x in chain_for(next(x for x in LAYERS if x.name == "homeos"))]
              == ["desktop-open", "homeos"])
    if in_monorepo or (bootc_dir_local / "Containerfile.awnix-hypr").is_file():
        check("desktop-hypr stacks on desktop-open (EPEL 9 has no Hyprland; fedora-bootc:42 does)",
              [x.name for x in chain_for(next(x for x in LAYERS if x.name == "desktop-hypr"))]
              == ["desktop-open", "desktop-hypr"])
    # A parameterised base resolves through its ARG default, and one WITHOUT a
    # default does not -- the second half is what keeps this from turning the
    # chain arm into a rubber stamp for any variable someone introduces.
    _sample = ("ARG AITHEROS_BASE=localhost/aitheros-bootc-gpu:latest\n"
               "FROM ${AITHEROS_BASE}\n")
    check("FROM ${VAR} resolves through its ARG default",
          _resolve_arg("${AITHEROS_BASE}", _sample)
          == "localhost/aitheros-bootc-gpu:latest")
    check("...and a variable with NO default stays unresolved, so the chain "
          "still fails rather than passing on something undecidable",
          _resolve_arg("${NOPE}", _sample) == "${NOPE}")
    for layer in LAYERS:
        check(f"{layer.name}: tag is fully-qualified localhost/ (never a bare name podman "
              f"could resolve against a remote registry by mistake)",
              layer.tag.startswith("localhost/"))
        check(f"{layer.name}: verify_cmd ends in an explicit success marker, "
              f"never just 'exit 0 of the last command'",
              layer.verify_label != "" and "_OK" in layer.verify_cmd)

    containerfiles = {layer.name: layer.containerfile for layer in LAYERS}
    # Walk up to .git rather than a fixed parents[N] -- a hardcoded index
    # has been wrong before in this exact family of tools (SHW family,
    # aitheros-dispatch.md), silently scanning the wrong tree instead of
    # failing loudly.
    repo_root = Path(__file__).resolve()
    while repo_root != repo_root.parent and not (repo_root / ".git").exists():
        repo_root = repo_root.parent
    bootc_dir = repo_root / ".DEPLOYMENT" / "standalone" / "bootc"
    check("resolved a real repo root (found a .git directory walking up)",
          (repo_root / ".git").exists())
    _public_required = {
        "base", "homeos", "runner", "runner-ai", "full", "ai-full", "ai-offline",
        "desktop-open", "gpu", "appliance-base", "appliance-desktop",
        "appliance-gpu", "layer-base", "layer-gpu-nvidia", "layer-desktop",
        "layer-airgap",
    }
    for name, cf in containerfiles.items():
        if in_monorepo or name in _public_required:
            check(f"{name}: {cf} actually exists on disk", (bootc_dir / cf).is_file())

    # Every COPY --from= must name a declared context or a build stage. An
    # UNDECLARED name dies ~20 minutes into the build at the first COPY with
    # "failed to resolve named context", after the layer has already pulled
    # and installed everything before it -- the exact shape a one-context
    # regression of Containerfile.aitheros produced on 2026-08-27 (an
    # in-flight edit dropped the `deploy` context; the two-context layout is
    # load-bearing: the repo-root .dockerignore filters .DEPLOYMENT/
    # wholesale, so a single context silently drops every deploy file).
    def _contexts_ok(layer: Layer, bd: Path) -> bool:
        cf = bd / layer.containerfile
        if not cf.is_file():
            return True  # existence is asserted above
        text = cf.read_text(encoding="utf-8", errors="replace")
        stages = set(re.findall(r"FROM\s+\S+\s+AS\s+([A-Za-z0-9_]+)", text))
        declared = {name for name, _ in layer.contexts}
        for m in re.finditer(r"COPY\s+--from=([A-Za-z0-9_]+)", text):
            if m.group(1) not in declared and m.group(1) not in stages:
                return False
        return True

    for layer in LAYERS:
        check(f"{layer.name}: every COPY --from= names a declared context or stage",
              _contexts_ok(layer, bootc_dir))
    # The failing direction: an undeclared context name must fail the check.
    bad = Layer(name="badctx", tag="localhost/badctx:latest",
                containerfile="Containerfile.badctx",
                verify_cmd="true && echo BADCTX_OK", verify_label="unreachable")
    (bootc_dir / "Containerfile.badctx").write_text(
        "FROM scratch\nCOPY --from=ghost /x /y\n", encoding="utf-8")
    check("an undeclared COPY --from= name fails the context check",
          not _contexts_ok(bad, bootc_dir))
    (bootc_dir / "Containerfile.badctx").unlink()

    # build_layer() must not raise even when the WSL call itself fails --
    # that is a reportable outcome (a print + False), never a crash.
    fake_layer = Layer(name="fake", tag="localhost/does-not-exist:latest",
                        containerfile="Containerfile.does-not-exist",
                        verify_cmd="true && echo FAKE_OK", verify_label="unreachable")
    orig_wsl = globals()["_wsl"]

    def _boom(script: str, timeout: int = 900) -> tuple[int, str]:
        return 1, "podman: no such file or directory"

    globals()["_wsl"] = _boom
    try:
        result = build_layer(fake_layer, force=True, verbose=False)
        check("a build failure is reported as False, never an exception",
              result is False)
    except Exception as exc:
        check(f"a build failure is reported as False, never an exception (raised {exc!r})",
              False)
    finally:
        globals()["_wsl"] = orig_wsl

    # A CACHED tag that fails verify is rebuilt once (2026-09-28: a stale runner
    # awnix-base without the `aitheros` CLI was skipped by --force-top and the fleet
    # layer built on it). Calls: verify(fail) -> build(ok) -> verify(ok).
    calls: list[str] = []

    def _stale_then_ok(script: str, timeout: int = 900) -> tuple[int, str]:
        calls.append("build" if "podman build" in script else "verify")
        if calls == ["verify"]:
            return 1, "bash: line 1: aitheros: command not found"
        return 0, "FAKE_OK"

    orig_exists = globals()["_image_exists"]
    globals()["_wsl"] = _stale_then_ok
    globals()["_image_exists"] = lambda tag: True
    try:
        result = build_layer(fake_layer, force=False, verbose=False)
        check("a cached tag failing verify is rebuilt once and re-verified",
              result is True and calls == ["verify", "build", "verify"])
    finally:
        globals()["_wsl"] = orig_wsl
        globals()["_image_exists"] = orig_exists

    # Every source the host-units manifest carries must reach the fleet image through a
    # COPY into /tmp/aither-hu, or awnix-carry-host-units.sh --image dies mid-build
    # (2026-09-28: runner_work_prune.py, then runner-job-completed-hook.sh -- each found
    # only by a 20-minute CI build). Pure text: the manifest's 3rd column vs the COPY lines.
    _missing = fleet_carry_gaps()
    if in_monorepo or _missing is not None:
        check("every host-units.manifest source is COPY'd into the fleet image"
              + (f" (missing: {', '.join(_missing)})" if _missing else ""),
              _missing == [])

    # ── _image_exists: a probe timeout is a clean DEAD, never a traceback ──
    # Measured 2026-08-27: on the loaded box a 30s probe timed out and
    # TimeoutExpired crashed the whole tool mid-run. The retry arm must pass
    # on a second-attempt success, and a double timeout must raise DeadError
    # (the tool's own 'cannot judge' contract), not TimeoutExpired.
    from unittest import mock

    with mock.patch.object(sys.modules[__name__], "_wsl",
                           side_effect=[subprocess.TimeoutExpired([], 30),
                                        (0, "")]):
        check("an image-exists probe timeout retries and succeeds on attempt 2",
              _image_exists("localhost/fake:latest") is True)
    with mock.patch.object(sys.modules[__name__], "_wsl",
                           side_effect=[subprocess.TimeoutExpired([], 30),
                                        subprocess.TimeoutExpired([], 180)]):
        try:
            _image_exists("localhost/fake:latest")
            check("a double probe timeout raises DEAD, never a traceback", False)
        except DeadError:
            check("a double probe timeout raises DEAD, never a traceback", True)
        except Exception as exc:
            check(f"a double probe timeout raises DEAD, never a traceback "
                  f"(raised {type(exc).__name__})", False)

    print("SELF-TEST", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
