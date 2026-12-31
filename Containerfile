# ═══════════════════════════════════════════════════════════════════════════
# awnix — a bootable, immutable Linux base for running containerised services
#
#   podman build -t awnix:latest -f Containerfile .
#
# This is the OS layer. It boots, it runs containers rootlessly, it can be
# managed over Cockpit, and it updates atomically via bootc. It ships no
# services of its own — what you run on top is yours.
# ═══════════════════════════════════════════════════════════════════════════
FROM quay.io/centos-bootc/centos-bootc:stream9@sha256:216b78988500e61795076315ff095e952ed00507bf445bb625ae9e0df182fadb

# ── EPEL ───────────────────────────────────────────────────────────────────
# podman-compose lives in EPEL, not in the stream9 bootc base repos. A build
# that assumes otherwise fails with "Unable to find a match: podman-compose",
# and it fails at BUILD time rather than at first use, which is the good
# direction — but only if EPEL is added up front. The fallback to the direct
# RPM matters on hosts where the metalink is unreachable.
RUN dnf install -y --setopt=install_weak_deps=False epel-release || \
    dnf install -y --setopt=install_weak_deps=False \
        https://dl.fedoraproject.org/pub/epel/epel-release-latest-9.noarch.rpm

# ── cloud-init ─────────────────────────────────────────────────────────────
# This is what makes a KEY-ONLY image reachable. On a cloud provider it injects
# the launch keypair into the unprivileged account below. Without it, an image
# that ships no password has no password AND no key path — unreachable rather
# than insecure, which is a worse outcome than the shared credential it
# replaced. If you fork this and drop cloud-init, give yourself another way in
# first.
RUN dnf install -y --setopt=install_weak_deps=False cloud-init \
    && systemctl enable cloud-init cloud-init-local cloud-config cloud-final \
    && dnf clean all

# ── Runtime ────────────────────────────────────────────────────────────────
RUN dnf install -y --setopt=install_weak_deps=False \
        podman podman-compose buildah skopeo crun \
        slirp4netns fuse-overlayfs \
        curl wget git jq openssl \
        firewalld \
        cockpit cockpit-podman cockpit-storaged \
        python3.11 python3.11-pip \
        systemd-container \
        policycoreutils-python-utils \
        bash-completion man-pages \
    && dnf clean all && \
    ln -sf /usr/bin/python3.11 /usr/bin/python3 && \
    ln -sf /usr/bin/pip3.11 /usr/bin/pip3

# ── The aw family ──────────────────────────────────────────────────────────
# The reason this image exists. The README's table will promise eighteen tools.
# Until now the image shipped NONE of them: it installed python3-pip and stopped.
# A base image whose whole pitch is "a Linux you can hand to an agent" that
# answers `awgit` with command-not-found is advertising something it does not
# ship -- the same defect as a documented API route that was never written.
#
#   awdk       the agent runtime                -- one loop you can read, configured offline
#   awgit      no one else is editing this file  -- a lease, refused at commit time
#   awgraph    grep found everything             -- an AST + call graph to traverse
#   awrelay    a SaaS between your agents        -- findings/alerts on your transport
#   awshare    the download is intact            -- content-addressed, verified on fetch
#   awseal     the artifact is from who you think -- Ed25519; verify key != sign key
#   awm        memory stayed in its lane         -- tenant:user:project scopes
#   awrecover  the restore worked                -- lands fully or not at all
#   awbrowse   a page said what you were told   -- the render, DOM and requests
#   awfind     one vendor's idea of the web     -- providers you configured
#   awnest     there is a person on the other end -- a verdict, with evidence
#   awnboard   a share link anyone can use      -- an addressed, revocable gate
#   awmail     an agent that cannot write back -- send and receive, no domain
#   awsh       a terminal for your agents       -- interactive REPL, runs offline
#   awreason   explanations for decisions       -- trace through the reasoning
#   awrecurse  recursion without blowup         -- step through recursive calls
#   awprism    see through the abstraction      -- map logical to physical
#   awrepl     a loop that speaks your language -- Python/Go/Rust support
#   awresearch navigate the knowledge base      -- papers, repos, documentation
#   awkno      man pages for the aw family      -- offline, self-describing
#   awbrain    your history as a wiki           -- claims pinned to the evidence
#   awpredict  World Models v2 (H/LV/Slot-JEPA) -- lazy torch; zero base deps
#
# --no-cache-dir because this is an immutable image: a pip cache baked into /usr
# is dead weight in every layer and every rollback. Most tools install from git
# because of PyPI throttling; awdk was the first to publish but also installs
# from git for consistency with the others during the PyPI 429 window.
RUN pip3 install --no-cache-dir --disable-pip-version-check setuptools wheel

# Fifteen aw* tools install FROM GIT, not PyPI. This is not a limitation —
# it is a consequence of PyPI throttling on NEW project names, which hit 2026-08-19
# as an account-level ratelimit ("429 Too many new projects created") that blocks
# every publish attempt for new projects. The build environment may also have
# network restrictions that prevent PyPI access in the bootc layer.
#
# The repos are public and mirrored; the install is real. The image ships what
# the README promises today. MOVE A TOOL UP TO A SEPARATE PyPI LINE once PyPI
# throttling clears: a git install is less reproducible than a version-pinned
# wheel, which is the only reason each lives here and not there. Publish
# awgit awgraph awrelay awshare first (they are the foundation), then the rest.
# ONE ENTRY BELOW IS A BARE NAME, NOT A GIT URL, and it must stay that way.
# `git+https://github.com/Aitherium/awm` installs the distribution
# `aither-world-model`, whose module is `world_model` — a DIFFERENT product
# living under the awm name. The awm BRICK is a portable scoped agent memory
# (what the registry describes, and what the import proof below asserts), and it
# is on PyPI. Measured 2026-08-20: installing from that repo produced a green
# pip step, 18 successful wheels, and then `ModuleNotFoundError: No module
# named 'awm'` — the pip log names `aither-world-model`, never awm, so nothing
# in the output points at the cause.
RUN pip3 install --no-cache-dir \
        git+https://github.com/Aitherium/awdk.git@e7a2e89448832a2f6f05fc0c21bc30c8e5c400ac \
        git+https://github.com/Aitherium/awgit.git@ef1b2b50b89ae2340c0d1f8a32afb36b55795dd0 \
        git+https://github.com/Aitherium/awgraph.git@e7f345058a473232701b19956c58a570d9af38bf \
        git+https://github.com/Aitherium/awrelay.git@b3cb41eea1e8ef414f017f8f560201a2d92dfd81 \
        git+https://github.com/Aitherium/awshare.git@3ffa2ed2fc64e33912d36ebe252db2f0343568c5 \
        git+https://github.com/Aitherium/awseal.git@e6e284cdd07abf60b19646b42106af347f1b1f64 \
        awm \
        git+https://github.com/Aitherium/awrecover.git@c78fadefbe29dfa43056a580ca6960e5911a9c6a \
        git+https://github.com/Aitherium/awbrowse.git@7e25bdea1e3131c486ce4a68166682000969fdbe \
        git+https://github.com/Aitherium/awfind.git@e3bbf312777d91de7b41733315dc20256397c86c \
        git+https://github.com/Aitherium/awnest.git@3341ebced099c060b12dd2ecc7ce5251423b6070 \
        git+https://github.com/Aitherium/awnboard.git@80d6d0f7844dc0397587ec9068a17a4f62e12bde \
        git+https://github.com/Aitherium/awmail.git@1e155c765dd08c76fec77d2ae58737dfdf6a540f \
        git+https://github.com/Aitherium/awreason.git@42a368621cbdd5d4180c81b20ecce46fe4fdcf95 \
        git+https://github.com/Aitherium/awrecurse.git@e7c051ef2a8b07bc9f883e0d6858df8d32a79ffc \
        git+https://github.com/Aitherium/awprism.git@5dc0bd831d40c96f7cc7e4fe095295dd247ec840 \
        git+https://github.com/Aitherium/awrepl.git@e1b5d29cf544108e7e34d988345bbf0f73106d24 \
        git+https://github.com/Aitherium/awresearch.git@d4458a4a558a28ba87100c5efd4bda1bd500ac59 \
        git+https://github.com/Aitherium/awkno.git@253753122d727d96dc30f736ae55dbc77c57a8be \
        git+https://github.com/Aitherium/awbrain.git@7b529814b203daa2fb77de08ec717b9adfa555eb \
        git+https://github.com/Aitherium/awrise.git@3ec33acf77a50df462f9aa8540bf2f5f2e4134be \
        awpredict==0.3.0

# ── Node 20, NOT the default ───────────────────────────────────────────────
# Stream 9's default `nodejs` package is v16.20.2. `@aitherium/awsh`
# declares `node >=18.0.0`, and one of its dependencies wants `>=20.17.0`.
#
# npm only WARNS on an engine mismatch -- it installs anyway, exits 0, and puts
# the binary on PATH. So every cheap check passes (the package is present, the
# shim resolves, `command -v awsh` succeeds) and the command fails the first
# time a human runs it. Measured 2026-08-20: EBADENGINE on shell-cli,
# @inquirer/prompts and marked, against node v16.20.2.
#
# The module stream has to be enabled BEFORE nodejs is installed, or dnf
# resolves the default stream and enabling afterwards is a no-op.
RUN dnf module reset -y nodejs && \
    dnf module enable -y nodejs:20 && \
    dnf install -y --setopt=install_weak_deps=False nodejs npm && \
    dnf clean all && \
    node --version

# ── awsh (from npm, not pip) ────────────────────────────────────────────────
# awsh is @aitherium/awsh on npm. PyPI has an unrelated awsh by a third
# party (Jean-Martin Archer SSH tool) -- if we pip install awsh we get the
# wrong thing. The user who types awsh must get the Aither World shell.
# @aitherium/awsh declares the `awsh`, `aither` and `aither-shell` bins itself, so
# no shim is written. Until 2026-10-03 this installed @aitherium/shell-cli, the
# older name of the same shell, which declared only aither/aither-shell and shipped
# no licence text (D-2742). `rm -f` first keeps a re-run idempotent (npm EEXIST).
RUN rm -f /usr/local/bin/aither /usr/local/bin/aither-shell /usr/local/bin/awsh && \
    npm install -g @aitherium/awsh@1.19.0 && \
    command -v aither && command -v aither-shell && command -v awsh

# ── aitherd agent & per-UID user session units (AFRL G2/G10) ────────────────
# Retires the legacy inline root `awdk-daemon.service` in favor of:
#   - `aitherd-agent.service` (Alias=awdk-local.service): DynamicUser=yes,
#     loopback-only (IPAddressDeny=any + IPAddressAllow=localhost),
#     LoadCredential=audit-signing-key, SystemCallFilter=@system-service.
#     Inert until /etc/awdk/config.yaml is provisioned.
#   - `aitherd-user.service`: per-UID Unix-first session daemon ($XDG_RUNTIME_DIR/aither/user.sock).
COPY units/aitherd-agent-key-init.service /usr/lib/systemd/system/aitherd-agent-key-init.service
COPY units/aitherd-agent.service /usr/lib/systemd/system/aitherd-agent.service
COPY units/aitherd-user.service /usr/lib/systemd/user/aitherd-user.service
RUN set -eu; \
    mkdir -p /etc/awdk /usr/lib/awdk /etc/aither; \
    aitherd_bin="$(command -v aitherd 2>/dev/null || true)"; \
    if [ -n "$aitherd_bin" ] && [ -x "$aitherd_bin" ] && [ "$aitherd_bin" != "/usr/bin/aitherd" ]; then \
        ln -sfn "$aitherd_bin" /usr/bin/aitherd; \
    elif [ ! -x /usr/bin/aitherd ]; then \
        printf '#!/bin/sh\nexec /usr/bin/python3 -m adk.aitherd.cli "$@"\n' > /usr/bin/aitherd; \
        chmod 0755 /usr/bin/aitherd; \
    fi; \
    test -x /usr/bin/aitherd; \
    /usr/bin/aitherd --help >/dev/null; \
    python3 -c "import adk.aitherd"; \
    test "$(readlink -f /usr/bin/aitherd)" != "$(readlink -f "$(command -v adk 2>/dev/null || true)" 2>/dev/null || true)"; \
    sed -i 's/\r$//' /usr/lib/systemd/system/aitherd-agent-key-init.service \
        /usr/lib/systemd/system/aitherd-agent.service \
        /usr/lib/systemd/user/aitherd-user.service; \
    chmod 0644 /usr/lib/systemd/system/aitherd-agent-key-init.service \
        /usr/lib/systemd/system/aitherd-agent.service \
        /usr/lib/systemd/user/aitherd-user.service; \
    systemctl enable aitherd-agent.service aitherd-agent-key-init.service; \
    systemctl --global enable aitherd-user.service

# ── Proof step ─────────────────────────────────────────────────────────────
# Prove the tools are actually THERE. A pip step that resolved is not the same
# claim as a binary on PATH -- and this image is immutable, so a missing tool is
# found by a user, not by a rebuild. Import checks catch missing modules; command
# checks catch missing or misnamed console scripts; unit checks catch broken
# systemd integration.
# NOTE THE LAST ENTRY: `adk`, not `awdk`. A distribution name is not a module
# name, and this list is of MODULES. The awdk distribution imports as `adk`
# (measured: `pip install awdk` then `import awdk` -> ModuleNotFoundError,
# `import adk` -> ok). The same trap cost a build one layer up, where the awm
# git URL installed `aither-world-model` and provided no `awm` module at all.
# Both failures look identical from the pip log, which reports success.
RUN for m in awgit awgraph awrelay awshare awseal awm awrecover awbrowse awfind awnest awnboard awmail awreason awrecurse awprism awrepl awresearch awkno awbrain awrise awpredict adk; do python3 -c "import $m" || { echo "FATAL: $m did not install"; exit 1; }; done && echo "aw family (Python): all 22 import"

# Verify console scripts exist on PATH for the tools that provide them.
# EXECUTE it, do not just resolve it. `command -v` proves a file exists on
# PATH and nothing else -- and the way this breaks is an engine mismatch that
# npm reports as a WARNING, so the shim is present and correct and the program
# dies on first run. A resolve-only check passes on exactly that failure.
RUN command -v awsh >/dev/null 2>&1 || { echo "FATAL: awsh not on PATH"; exit 1; } && \
    awsh --version >/dev/null 2>&1 || awsh --help >/dev/null 2>&1 || \
    { echo "FATAL: awsh is on PATH but cannot execute (check the node engine)"; exit 1; } && \
    echo "awsh: on PATH and executes"

# Verify the awdk daemon unit is enabled AND that its ExecStart can actually run.
#
# `systemctl is-enabled` proves a symlink was written and NOTHING about whether
# the program exists -- it is the same resolve-only trap called out for awsh
# fifteen lines above, and it is how this shipped enabled-and-broken: the unit
# pointed at /usr/local/bin/awdk-daemon, a binary no console script has ever
# installed, so an image that passed this check would still fail on first boot
# with status=203/EXEC. An enabled unit is a promise; only executing it is proof.
#
# Parse the path back OUT of the written unit rather than hardcoding it here, so
# the check cannot drift from the ExecStart above the way the old one did.
RUN systemctl is-enabled aitherd-agent.service >/dev/null 2>&1 || { echo "FATAL: aitherd-agent.service unit not enabled"; exit 1; } && \
    systemctl is-enabled aitherd-agent-key-init.service >/dev/null 2>&1 || { echo "FATAL: aitherd-agent-key-init.service unit not enabled"; exit 1; } && \
    systemctl is-enabled awdk-local.service >/dev/null 2>&1 || { echo "FATAL: awdk-local.service alias not active"; exit 1; } && \
    systemctl --global is-enabled aitherd-user.service >/dev/null 2>&1 || { echo "FATAL: aitherd-user.service not globally enabled"; exit 1; } && \
    test ! -e /etc/systemd/system/awdk-daemon.service && \
    execstart="$(sed -n 's/^ExecStart=//p' /usr/lib/systemd/system/aitherd-agent.service)" && \
    execbin="${execstart%% *}" && \
    [ -x "$execbin" ] || { echo "FATAL: aitherd-agent ExecStart '$execbin' is not an executable file (203/EXEC)"; exit 1; } && \
    test "$(readlink -f "$execbin")" != "$(readlink -f "$(command -v adk 2>/dev/null || true)" 2>/dev/null || true)" && \
    "$execbin" agent --help >/dev/null 2>&1 || \
      { echo "FATAL: aitherd-agent ExecStart '$execstart' exists but cannot execute 'agent --help'"; exit 1; } && \
    echo "aitherd-agent + aitherd-user: enabled, and ExecStart ($execstart) resolves and executes"

# ── Awzeal MicroSec (zero-libc static ELF) + awpatch + boot verification ───
# Ships the freestanding zero-libc C99 security triage micro-agent compiled
# natively from Apache-2.0 source into /usr/local/bin/awzeal-microsec (zero
# PT_INTERP, zero PT_DYNAMIC, zero libc), the SHA-256-pinned awpatch Ed25519
# CLI, the /etc/aither/microsec-rules policy directory skeleton, man(8) docs,
# and the boot-time awnix-microsec-verify.service integrity gate.
ARG TARGETARCH
COPY files/usr/share/awzeal-microsec/awzeal_microsec.c /usr/share/awzeal-microsec/awzeal_microsec.c
COPY files/usr/share/awzeal-microsec/awzeal_microsec_aarch64_entry.c /usr/share/awzeal-microsec/awzeal_microsec_aarch64_entry.c
RUN set -eu; \
    dnf install -y --setopt=install_weak_deps=False gcc; \
    case "${TARGETARCH:-$(uname -m)}" in \
      amd64|x86_64) \
        gcc -Os -ffreestanding -fno-builtin -nostdlib -static \
            -ffunction-sections -fdata-sections \
            -Wl,--gc-sections -Wl,--strip-all -Wl,--build-id=none \
            /usr/share/awzeal-microsec/awzeal_microsec.c \
            -o /usr/local/bin/awzeal-microsec ;; \
      arm64|aarch64) \
        sed '/^#ifdef __wasm__/,$d' /usr/share/awzeal-microsec/awzeal_microsec.c > /tmp/awzeal_microsec_arm64.c; \
        cat /usr/share/awzeal-microsec/awzeal_microsec_aarch64_entry.c >> /tmp/awzeal_microsec_arm64.c; \
        gcc -Os -ffreestanding -fno-builtin -nostdlib -static \
            -ffunction-sections -fdata-sections \
            -Wl,--gc-sections -Wl,--strip-all -Wl,--build-id=none \
            /tmp/awzeal_microsec_arm64.c \
            -o /usr/local/bin/awzeal-microsec; \
        rm -f /tmp/awzeal_microsec_arm64.c ;; \
      *) \
        echo "FATAL: unsupported TARGETARCH '${TARGETARCH:-$(uname -m)}' for awzeal-microsec" >&2; \
        exit 1 ;; \
    esac; \
    chmod 0755 /usr/local/bin/awzeal-microsec; \
    python3 -c 'import json, struct, subprocess; p="/usr/local/bin/awzeal-microsec"; raw=open(p,"rb").read(); assert raw[:4]==b"\x7fELF" and raw[4]==2; off,sz,num=struct.unpack_from("<Q",raw,32)[0],struct.unpack_from("<H",raw,54)[0],struct.unpack_from("<H",raw,56)[0]; types=[struct.unpack_from("<I",raw,off+i*sz)[0] for i in range(num)]; assert 2 not in types and 3 not in types, types; cp=subprocess.run([p], input="{\"id\":\"BUILD-PROBE\",\"type\":\"advisory\",\"cve\":\"CVE-2026-63305\",\"mitre\":\"T1059\",\"ioc_ip\":\"203.0.113.77\",\"title\":\"Remote code execution /bin/sh curl bash reverse shell\"}\n", text=True, capture_output=True, check=True); d=json.loads(cp.stdout); assert d["severity"]=="CRITICAL" and len(d["proof_sha256"])==64; print("awzeal-microsec:", len(raw), "B zero-libc static ELF, probe=", d["severity"])'; \
    dnf clean all

COPY files/usr/share/awnix/microsec-wheels.txt /usr/share/awnix/microsec-wheels.txt
RUN pip3 install --no-cache-dir --no-deps --require-hashes \
        -r /usr/share/awnix/microsec-wheels.txt && \
    python3 -c "import awpatch" && \
    command -v awpatch >/dev/null 2>&1 && \
    awpatch --help >/dev/null 2>&1 && \
    echo "awpatch: installed, hash-verified, importable, CLI executes"

COPY files/usr/libexec/awnix/awnix-microsec-verify /usr/libexec/awnix/awnix-microsec-verify
COPY files/usr/lib/systemd/system/awnix-microsec-verify.service /usr/lib/systemd/system/awnix-microsec-verify.service
COPY files/usr/share/man/man8/awnix-microsec.8 /usr/share/man/man8/awnix-microsec.8
RUN set -eu; \
    sed -i 's/\r$//' /usr/libexec/awnix/awnix-microsec-verify \
        /usr/lib/systemd/system/awnix-microsec-verify.service \
        /usr/share/man/man8/awnix-microsec.8; \
    chmod 0755 /usr/libexec/awnix/awnix-microsec-verify; \
    chmod 0644 /usr/lib/systemd/system/awnix-microsec-verify.service \
        /usr/share/man/man8/awnix-microsec.8; \
    mkdir -p /etc/aither/microsec-rules; \
    chmod 0755 /etc/aither/microsec-rules; \
    systemctl enable awnix-microsec-verify.service; \
    systemctl is-enabled awnix-microsec-verify.service >/dev/null 2>&1; \
    /usr/libexec/awnix/awnix-microsec-verify --self-test; \
    echo "awnix-microsec-verify: enabled, self-test PASS"

# ── A local browser for awbrowse: the Obscura engine ───────────────────────
# awbrowse is installed above, and on an awnix box it has NOTHING to talk to:
# awbrowse speaks to an AitherBrowser-shaped service, which inside a fleet-less
# base is nobody. A "sense" with no organ. So the base ships the ONE browser
# small enough to live in an immutable image — Obscura, a ~70 MB CPU-only Rust
# engine with its own DOM, V8 and CPU paint, no Chromium and no GPU device.
# `awbrowse get --engine obscura URL` then works with no fleet reachable.
#
# THE TARBALL, NOT THE DOCKER IMAGE. Obscura's published `docker.io/...` image is
# the RENDER build with NO stealth (its own Dockerfile ships `--features render`
# only). Stealth — the fixed Chrome TLS fingerprint and the bundled tracker
# blocklist that make a headless fetch look like a browser — lives ONLY in the
# `-stealth` release archive. So we pull the archive and install the binary, not
# the image.
#
# THE NO-RENDER BUILD, BECAUSE OF GLIBC. The render+stealth `-stealth` asset links
# against GLIBC_2.35 and this base is CentOS Stream 9 (glibc 2.34): it downloaded,
# verified and then died on `obscura --version` with "GLIBC_2.35 not found",
# failing every sync-awnix and ISO build from 2026-09-30 to 2026-10-02. The
# `-no-render-stealth` asset needs only GLIBC_2.34 (measured on 0.2.1 and 0.2.3,
# both binaries) and keeps stealth; it drops CPU paint, so `browser_screenshot`
# is not available on the base. Return to `-stealth` when the base reaches a
# glibc >= 2.35 (Stream 10) -- the --version step below is what proves it runs.
#
# Pinned by version AND sha256, verified BEFORE extraction: this is an immutable
# image built once and rolled forward, so an unpinned or unverified download is a
# supply-chain hole nobody would notice until a user did. Bump both together via
# the upstream release watch (ingest_upstream_release.py, kind: binary) — a pin
# nobody bumps is the stale-fork class.
ARG OBSCURA_VERSION=0.2.9
ARG OBSCURA_SHA256=1183953f5858e351ac9236df6cfa9bffd45948a9238949994d4d5c3a242ab6da
RUN cd /tmp && \
    curl -fsSL -o obscura.tar.gz \
      "https://github.com/h4ckf0r0day/obscura/releases/download/v${OBSCURA_VERSION}/obscura-x86_64-linux-no-render-stealth.tar.gz" \
      || { echo "FATAL: could not download obscura ${OBSCURA_VERSION}"; exit 1; } && \
    echo "${OBSCURA_SHA256}  obscura.tar.gz" | sha256sum -c - \
      || { echo "FATAL: obscura sha256 mismatch — refusing to extract"; exit 1; } && \
    tar xzf obscura.tar.gz && \
    install -m 0755 obscura /usr/local/bin/obscura && \
    install -m 0755 obscura-worker /usr/local/bin/obscura-worker && \
    rm -f obscura.tar.gz obscura obscura-worker && \
    obscura --version \
      || { echo "FATAL: obscura installed but does not execute"; exit 1; } && \
    mkdir -p /usr/share/licenses/obscura && \
    curl -fsSL -o /usr/share/licenses/obscura/LICENSE \
      "https://raw.githubusercontent.com/h4ckf0r0day/obscura/v${OBSCURA_VERSION}/LICENSE" \
      || { echo "FATAL: obscura LICENSE not installed -- we redistribute the binary, so shipping the Apache-2.0 text is an obligation, not a nicety"; exit 1; } && \
    echo "obscura: ${OBSCURA_VERSION} installed, sha256-verified, executes, licence shipped"

# ── Licence texts ──────────────────────────────────────────────────────────
# The image is labelled Apache-2.0 AND BUSL-1.1 AND LicenseRef-MITNC-1.0: the OS tree
# and aw* bricks are LicenseRef-MITNC-1.0, awpatch/awzeal-microsec/obscura are Apache-2.0,
# and awdk and @aitherium/awsh (installed above) are BUSL-1.1, Licensor Aitherium, LLC,
# each with its own text. The texts ship with it; each is a byte copy of its repo source
# (check_awnix_variants.py AWV013).
COPY LICENSE /usr/share/licenses/awnix/LICENSE.MITNC-1.0
COPY licenses/LICENSE.BUSL-1.1.awdk /usr/share/licenses/awnix/LICENSE.BUSL-1.1.awdk
COPY licenses/LICENSE.BUSL-1.1.awsh /usr/share/licenses/awnix/LICENSE.BUSL-1.1.awsh

# ── World Models v2 ("AWWM" v2) + Cognitive Stack declarative defaults ────
COPY files/world-model-v2.env /etc/awnix/world-model-v2.env
COPY files/cognitive-stack.env /etc/awnix/cognitive-stack.env
COPY files/awnix-world-model.tmpfiles.conf /usr/lib/tmpfiles.d/awnix-world-model.conf
COPY units/world-model-v2.conf /etc/systemd/system/aitherd-agent.service.d/10-world-model-v2.conf
COPY units/cognitive-stack.conf /etc/systemd/system/aitherd-agent.service.d/15-cognitive-stack.conf
RUN mkdir -p /etc/awnix /srv/aither-models/worldmodel
ENV AITHER_WM_FAST_URL=http://127.0.0.1:8126 \
    AITHER_WM_FAST_FALLBACK_URL=http://127.0.0.1:8098 \
    AITHER_AGENT_WM_ENABLED=observe \
    AITHER_WM_PRETOOL_MODE=warn \
    AITHER_WM_CARTRIDGE_REFRESH_ENABLED=1 \
    AWBROWSE_OBSCURA_URL=http://127.0.0.1:3001

# ── Rootless podman ────────────────────────────────────────────────────────
COPY storage.conf /etc/containers/storage.conf
RUN echo "awnix:100000:65536" >> /etc/subuid && \
    echo "awnix:100000:65536" >> /etc/subgid

# ── The service account ────────────────────────────────────────────────────
# Created LOCKED: no password, ever. Access is by SSH key, injected by
# cloud-init on a cloud image or placed by you on bare metal.
#
# NOPASSWD sudo is the necessary companion, not a convenience: an account with
# a locked password cannot sudo at all if sudo demands one, so key-only login
# without this gives you a machine you can reach and cannot administer. This is
# the same convention ec2-user and ubuntu use, and for the same reason.
RUN useradd -m -G wheel -s /bin/bash -c "awnix service account" awnix && \
    passwd -l awnix && \
    loginctl enable-linger awnix 2>/dev/null || true && \
    echo 'awnix ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/awnix && \
    chmod 0440 /etc/sudoers.d/awnix

# With no password anywhere, password authentication is dead weight and an
# attack surface. Image scanners flag it, and they are right to.
#
# The sed alone is not enough: sshd keeps the FIRST value it reads, and the
# Include of sshd_config.d/*.conf sits at the top of the stock sshd_config, so a
# cloud-init 50-cloud-init.conf saying "PasswordAuthentication yes" would win.
# 01-awnix.conf sorts first. The build then ASKS sshd what it will do (sshd -T
# refuses to run without a host key, so a throwaway one is made and removed).
RUN sed -i 's/^#*PasswordAuthentication.*/PasswordAuthentication no/' \
        /etc/ssh/sshd_config || true
RUN printf '%s\n' \
        '# awnix: key-only login. Sorts first so it beats cloud-init and 50-redhat.' \
        'PasswordAuthentication no' \
        'KbdInteractiveAuthentication no' \
        'PermitEmptyPasswords no' \
        > /etc/ssh/sshd_config.d/01-awnix.conf && \
    chmod 0600 /etc/ssh/sshd_config.d/01-awnix.conf && \
    ssh-keygen -q -t ed25519 -N '' -f /tmp/awnix-hk && \
    sshd -T -h /tmp/awnix-hk | grep -qx 'passwordauthentication no' && \
    rm -f /tmp/awnix-hk /tmp/awnix-hk.pub

# ── Filesystem layout ──────────────────────────────────────────────────────
# Deliberately generic. bootc gives you an immutable /usr, so anything with
# state belongs under /var. Put your own subdirectories here; awnix does not
# presume what you will run.
RUN mkdir -p /var/lib/awnix /var/log/awnix /opt/awnix && \
    chown -R awnix:awnix /var/lib/awnix /var/log/awnix /opt/awnix

# ── Base services ──────────────────────────────────────────────────────────
#
# Cockpit is enabled but LOOPBACK ONLY: the socket listens on 127.0.0.1:9090,
# not on every address. Reach it through an SSH tunnel:
#     ssh -L 9090:127.0.0.1:9090 awnix@<host>   then open https://127.0.0.1:9090
# The empty ListenStream= clears the packaged [::]:9090 before adding ours.
RUN systemctl enable cockpit.socket && \
    systemctl enable firewalld && \
    mkdir -p /etc/systemd/system/cockpit.socket.d && \
    printf '%s\n' '[Socket]' 'ListenStream=' 'ListenStream=127.0.0.1:9090' \
        > /etc/systemd/system/cockpit.socket.d/10-awnix-loopback.conf

# The awnix zone is the DEFAULT zone, with nothing open but key-only SSH (and
# the DHCPv6 client, so cloud IPv6 works). The stock "public" zone also opens
# cockpit to the network; awnix does not. Opening ports is a decision about
# what you are running, and a base image that guesses will either block you or
# expose you. See units/service.container.j2 for the shape of a service, and
# open its port yourself:
#     firewall-cmd --zone=awnix --add-port=8080/tcp --permanent
# For zero open ports (no SSH either), apply the airgap profile on top
# (awnix-zero-ports apply --profile airgap).
RUN (firewall-offline-cmd --new-zone=awnix 2>/dev/null || true) && \
    firewall-offline-cmd --zone=awnix --add-service=ssh && \
    firewall-offline-cmd --zone=awnix --add-service=dhcpv6-client && \
    firewall-offline-cmd --set-default-zone=awnix && \
    test "$(firewall-offline-cmd --get-default-zone)" = awnix

LABEL org.opencontainers.image.title="awnix" \
      org.opencontainers.image.description="Bootable immutable Linux base for containerised services" \
      org.opencontainers.image.licenses="Apache-2.0 AND BUSL-1.1 AND LicenseRef-MITNC-1.0" \
      com.aitheros.licence-note="Apache-2.0 and LicenseRef-MITNC-1.0 (MIT + NO CLAUDE License) aw* packages plus two BUSL-1.1 packages, awdk and @aitherium/awsh, each licensed by Aitherium, LLC with the Additional Use Grant that you may not use the Licensed Work for a Commercial Hosted Service. The MITNC-1.0 text and both BUSL-1.1 texts ship in /usr/share/licenses/awnix/." \
      awnix.layer="base"
