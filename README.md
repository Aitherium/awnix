# awnix

<!-- aither-header:start GENERATED from the ecosystem registry. Edits here are overwritten; change the registry instead. -->

**[Docs](https://aitherium.github.io/awnix/)**  ·  [Source](https://github.com/Aitherium/awnix)  ·  `podman build -t awnix:latest -f Containerfile .`  ·  [The Aither World](https://aitherium.github.io/)

> **The Aither World** is an operating system for agents — a Linux you can hand to one, the runtimes it works in, and the tools it works with. **awnix** is one of its 75 bricks — each installs on its own, runs offline, and needs no account. 22 more are in development and 4 are planned.
>
> **Start here:** Boot one throwaway box and try to make a change you cannot reproduce.

<!-- aither-header:end -->

**A Linux you can hand to an agent.**

Not a distro with an AI assistant bolted on. A bootable, immutable base built for
machines where software writes software — and where you still need to know what
happened, undo it, and prove it.

```bash
sudo podman build -t awnix:latest -f Containerfile .
```

That builds it from source into root's `/var/lib/containers/storage` so `bootc-image-builder --local` below can read `awnix:latest` directly (rootless `podman build` still works if you push to a registry instead). The OS is a container image: you build it, you sign it,
you roll it back.

There are two images, and they are not the same box:

| | built from | what it is |
|---|---|---|
| **the minimal source build** | `awnix/Containerfile` (the command above) | the reference base: 20 `aw` tools, a locked `awnix` service account, loopback-only Cockpit, and a firewall that opens only key-only SSH and DHCPv6-client |
| **the released server ISOs** | the bootc Containerfiles in `.DEPLOYMENT/standalone/bootc/` (base: `Containerfile.awnix`) | its own build, carrying the administrator plane: first-boot setup, an admin account **you** name, `man awnix`, the `:9443` web console, `awnix update` / `awnix component`, and greenboot auto-rollback |

Claims below say which image they are about. A sentence that is true of one is not
silently a promise about the other.

## Download and install

### Published releases

Every x86_64 build is a bootable ISO, and the base ARM64 (`aarch64`) build is a dd-able
gzipped raw disk image. Pick one, download it in one piece, check it, boot it.

| Variant | Arch | What you get | Download |
|---|---|---|---|
| **awnix-ai-full** (recommended) | `x86_64` | the whole aw* stack + a local model sized to your hardware on first boot (Bonsai 2 2B up to Bonsai 2 27B, served text-only — no vision projector; Bonsai 1 fetchable with `--model`) | [awnix-ai-full-x86_64.iso](https://artifact.aitherium.com/awnix-ai-full-x86_64.iso) |
| awnix-full | `x86_64` | the whole aw* stack, no local model | [awnix-full-x86_64.iso](https://artifact.aitherium.com/awnix-full-x86_64.iso) |
| awnix-ai | `x86_64` | runner + local model | [awnix-ai-x86_64.iso](https://artifact.aitherium.com/awnix-ai-x86_64.iso) |
| awnix | `x86_64` | the immutable base + the aw* tools | [awnix-x86_64.iso](https://artifact.aitherium.com/awnix-x86_64.iso) |
| awnix-desktop-open | `x86_64` | a keyboard-first tiling desktop: `Super+A` opens the agent shell (no local model is bundled — point it at a local or remote OpenAI-compatible backend with `awsh --base-url <url>` or `adk setup`) | [awnix-desktop-open-x86_64.iso](https://artifact.aitherium.com/awnix-desktop-open-x86_64.iso) |
| awnix (base raw disk) | `aarch64` | immutable base as a dd-able gzipped raw disk image (1.96 GB compressed; [release `awnix-arm64-2026.11.18`](https://github.com/Aitherium/awnix/releases/tag/awnix-arm64-2026.11.18)) | [awnix-aarch64.raw.gz](https://artifact.aitherium.com/awnix-aarch64.raw.gz) |

Each variant is published on [GitHub Releases](https://github.com/Aitherium/awnix/releases)
with split parts, an assemble script (or `awrtifact` manifest for `aarch64`), and
authoritative `SHA256SUMS`. As of **2026-12-25** the latest published tags are:

- **2026.12.25** (`awnix-iso-2026.12.25`, `awnix-iso-ai-2026.12.25`) for `awnix` and `awnix-ai` (`x86_64` ISOs)
- **2026.12.13** (`awnix-iso-full-2026.12.13`, `awnix-iso-ai-full-2026.12.13`) for `awnix-full` and `awnix-ai-full` (`x86_64` ISOs)
- **2026.09.27** (`awnix-iso-desktop-open-2026.09.27`) for `awnix-desktop-open` (`x86_64` ISO)
- **2026.11.18** (`awnix-arm64-2026.11.18`) for the base `aarch64` raw disk (`awnix-aarch64.raw.gz`)

> **Mirror note:** Single-file mirrors at `artifact.aitherium.com` can lag behind the newest
> GitHub Release tag (for example, `x86_64` ISOs on `artifact.aitherium.com` may still serve
> an earlier release while `awnix-aarch64.raw.gz` matches `awnix-arm64-2026.11.18`). GitHub
> Releases and `install.sh` are authoritative for the newest builds and SHA-256 verification.

```bash
# Authoritative path: download the split parts + assemble-awnix-iso.sh + SHA256SUMS
# from the matching GitHub Release (e.g. awnix-iso-ai-full-2026.12.13) and run:
bash assemble-awnix-iso.sh
sha256sum install.iso
# Compare that hash to the SHA256SUMS entry on the matching release page
# (awnix-iso-ai-full-2026.12.13). If you downloaded a single-file mirror from
# artifact.aitherium.com, verify its hash against the release tag that mirror serves
# (the checksum line names the release's internal `install.iso` or `awnix-x86_64.iso`,
# not the variant filename). For awnix-aarch64.raw.gz, compare against the top-level
# `sha256` in awnix-aarch64.raw.gz.manifest.json on awnix-arm64-2026.11.18.
```

For verified flashing on either `x86_64` or `aarch64`, `install.sh` downloads the matching
base release directly from GitHub Releases, verifies its sha256 against the pinned release
digest, and writes only the whole disk you explicitly name (`--dry-run` shows every step
without writing):

- On **`x86_64`**, `install.sh` writes a bootable **Anaconda installer ISO** (intended for a
  **USB stick** such as `/dev/sdX` or a VM boot drive to install onto a machine's internal disk).
- On **`aarch64`**, `install.sh` writes a bootable **raw OS disk image** directly onto the
  target disk (such as `/dev/nvme0n1`).

```bash
# x86_64 USB installer stick (replace /dev/sdX with your USB drive; on aarch64, target the OS SSD e.g. /dev/nvme0n1):
curl -fsSL https://raw.githubusercontent.com/Aitherium/awnix/main/install.sh \
  | sudo sh -s -- --disk /dev/sdX --dry-run
```

### ARM64 (`aarch64`) GPU & desktop layers (workflow-built)

The GPU and Hyprland desktop `aarch64` layers are **built and probed natively on
`aarch64` via GitHub Actions** (workflow `.github/workflows/awnix-arm64.yml`, runner
`.DEPLOYMENT/standalone/bootc/awnix-arm64-lane.sh` on branch `feat/awnix-gpu-arm64` of
`Aitherium/awnix`). They are **not yet published** to `artifact.aitherium.com` or GitHub
Releases — download them from workflow run artifacts or dispatch `awnix-arm64.yml`
directly:

| Workflow layer | Containerfile | Base & stack | Verified run |
|---|---|---|---|
| `layer=gpu` | `.DEPLOYMENT/standalone/bootc/Containerfile.gpu-nvidia` | Headless CentOS Stream 9 (`bootc` `aarch64`) + NVIDIA `rhel9/sbsa` open kernel modules + CUDA + `nvidia-container-toolkit` | green (run `45759813942`) |
| `layer=hypr-gpu` | `.DEPLOYMENT/standalone/bootc/Containerfile.awnix-hypr-gpu` | Full Hyprland + AitherOS desktop + NVIDIA GPU on Fedora 42 `bootc` `aarch64` (Linux `6.19.14-101.fc42.aarch64`), NVIDIA `rhel10/sbsa` open kmods `620.70.10` + CUDA 13.5 + `mt7xxx-firmware` / `mt7925e` Wi-Fi 7 + `nvidia-container-toolkit` + `tailscale` + `sshd`; targets NVIDIA DGX Spark GB10 & ARM64 workstations | green (run `45786429191`: `build_exit=0`, `probe_exit=0`; OCI image 6.8 GB + dd-able raw disk 6.76 GB) |

**Windows, without leaving it (WSL2) — one line, zero Docker, no admin:**

```powershell
# Clean base awnix WSL2 distro via Windows Goodbye (1.57 GB SHA-256 verified, removable with -Uninstall):
irm https://a30.run/goodbye | iex
# Direct GitHub source: irm https://raw.githubusercontent.com/Aitherium/windowsgoodbye/main/WindowsGoodbye.ps1 | iex

# Or full AitherZeal-35B GPU stack (clean awnix WSL2 + CUDA awzeal-d + 128E/256E GGUF + awsh v4):
irm https://a30.run/zeal | iex
```

Windows Goodbye downloads a pre-flattened, SHA-256-verified CentOS Stream 9 `awnix` rootfs directly from [`Aitherium/windowsgoodbye`](https://github.com/Aitherium/windowsgoodbye) and runs `wsl --import awnix` with **no Docker, no podman, no reboot, and no auto-downloaded models**. *(Advanced: if you already have Docker or podman and want to export a custom OCI variant tag like `awnix-full`, `.DEPLOYMENT/standalone/bootc/install-awnix-wsl.ps1 -Image ghcr.io/aitherium/awnix-full:2026.12.13` remains available.)*

**AWS, into your own account — no account with us:**

```bash
# Run from a clone of awnix (restrict SSH/console to your own IP with --cidr):
sh awnix-aws-ami.sh --region us-east-1 --cidr "$(curl -fsSL https://checkip.amazonaws.com)/32"
```

It builds the public image into an AMI in YOUR AWS account with YOUR
credentials: it creates or reuses the S3 bucket and the `vmimport` service role
the EC2 import needs, runs `bootc-image-builder --type ami`, and prints the AMI
id plus a ready `aws ec2 run-instances` command. The security group opens only
22, plus 9443 with `--console`, restricted to the `--cidr` you pass (wide-open
`0.0.0.0/0` is refused unless you explicitly pass `--allow-open-cidr`).
`--dry-run` prints every step and the exact command without calling AWS;
`--self-test` touches nothing. You pay AWS for the snapshot and any instance
you launch; a one-off build is cents.

Write it to a USB stick (balenaEtcher, Rufus, or `dd`) and boot it, or boot it in a VM with
4 GB of RAM and 20 GB of disk. On first boot `awnix-setup` walks you through creating your
administrator account plus optional, skippable steps: a hostname, which extra `aw*`
components to add, and whether to link the box to your Aitherium fleet.

**Updates are whole images.** `sudo bootc upgrade && sudo systemctl reboot` moves to the new
image and keeps the old one. If the new image fails its health checks three boots in a row,
the machine goes back to the previous one by itself; `sudo bootc rollback` does it by hand.

**Building on it:** the [Aither World Guide](https://aitherium.github.io/awknowledge/) walks from
first agent to your own pack. `pip install awdk`, then `adk pack new yourname.tool` scaffolds a
pack; `adk pack validate`, `adk pack dev` and `adk pack build` check it, load it and produce a
bundle with its sha256.

---

## Why this exists

Give an agent real access to a machine and you inherit four problems on day one:

**It will change things you can't see.** Not maliciously — thoroughly. An
immutable `/usr` and atomic updates mean every change is a new image you can
diff, and a bad one is `bootc rollback`, not an evening.

**It will run alongside other agents.** Two processes editing the same file is
not a merge conflict, it's lost work. That's why the tooling below has leases.

**It will be wrong sometimes.** The question isn't whether, it's whether you find
out cheaply. Snapshots and verified artifacts make "what did it actually do" a
command instead of an investigation.

**It will need credentials, and shouldn't get yours.** awnix ships **no shared
password at all** — the source build's `awnix` account is locked and reached by
SSH key, and the released server ISO bakes no account: setup creates the admin
you name.
There is nothing shared to leak because nothing shared was ever set.

If you're running agents on someone else's platform, all four are handled by
trusting the platform. awnix is the other bet: you can verify everything, so you
have to trust nothing.

---

## What you actually get

**Both images** are immutable bootc systems with rootless **podman, buildah,
skopeo and crun** (no daemon), **cloud-init** so key-only provisioning can reach
the box, and **bootc** atomic updates with a real rollback.

**The minimal source build** (`sudo podman build -t awnix:latest -f Containerfile .`,
i.e. `awnix/Containerfile`) adds:

- **the twenty `aw` tools**, preinstalled and importable — the full install set is
  in `awnix/Containerfile`; the table below names the eight the base leans on
- an unprivileged `awnix` account, **locked**, with NOPASSWD sudo and key-only SSH
- **Cockpit** on `127.0.0.1:9090` only — reachable through an SSH tunnel, not from
  the network
- **firewalld** with an `awnix` default zone that opens only key-only SSH and the
  DHCPv6 client; for genuinely zero open ports, layer the airgap profile on top
  (`awnix-zero-ports apply --profile airgap`)

**The released server ISOs** (`awnix`, `awnix-ai`, `awnix-full`, `awnix-ai-full`,
built from the bootc Containerfiles in `.DEPLOYMENT/standalone/bootc/`, not from
`awnix/Containerfile`) carry the administrator plane:

- first-boot setup, and an **admin account you name** with the SSH key or password
  you give it — no account is baked into the image
- `man awnix` and the offline HTML guide, and the **`https://<box>:9443` web console**
- `awnix update status|check|apply|rollback` and
  `awnix component list|install|rollback`
- **greenboot** automatic rollback after three failed boots
- the full `aw` set that its Containerfile installs

Neither image starts a workload for you, and neither ships a password or a shared
login: the source build creates only the locked `awnix` service account, reachable
by your key; the ISO creates only the admin you name during setup. What runs on top
is yours. (The ISO's own admin plane — setup, console, updater — is the OS
administering itself.)

The `aw` tools are not an exception to that line — they are tools, not services.
Nothing runs, nothing listens, nothing has an account. `awgit` does not start a
daemon; it refuses a commit when someone else holds the lease. The distinction
that matters is *does it run on its own*, and none of these do.

They ship preinstalled because the alternative was worse: this README advertised
all of them while the image contained none, so `awgit` answered
command-not-found on a machine whose whole pitch is that tooling.

---

## Getting an agent onto it

Neither image needs `pip install` to run an agent: the `awdk` runtime (the `adk`
CLI) and the `awsh` shell are already on both, with the bundled `aither` identity and
its packs — including the free **`aither-core` base agent pack**, "the sovereign
orchestrator". Neither runs an unconfigured workload for you: the minimal source build
enables `awdk-daemon.service` (`/usr/local/bin/adk up`), which stays inert until you
configure a backend, and no local model answers until you start or point it at one.

```sh
adk pack list                  # packs bundled in the wheel (aither-core, arc-brainpack, ...)
adk pack install aither-core   # resolve the base Aither agent pack (offline, no download)
awnix awdk status              # env files, URLs, adk version (no network)
```

On **awnix-ai** and **awnix-ai-full** (and the private appliance image) the local
Bonsai is served on boot and the loopback agent daemon `awdk-local.service` is enabled
at boot and answers `awsh` on `127.0.0.1:9001`, pointed by `/usr/lib/awdk/awdk.env`
at the model the image serves itself on `127.0.0.1:8199` — do not start a second llama
server on `:8080`; prove it with `awnix awdk health`. On **awnix-desktop-open**,
`Super+A` opens `awsh`, but that image ships no local model: point it at a local or
remote OpenAI-compatible backend with `awsh --base-url <url>` (or configure a backend
with `adk setup` / `adk backend set`). Everywhere else, start one interactively
with `adk run` (or serve it with `adk-serve` / `python3 -m adk.server`).

`awdk` finds the `aw` tools by import — they are already on the image — so the
agent gets leases, the call graph, messaging, scoped memory, snapshots and
verified artifacts without any wiring. That is the point of putting them in the
base rather than in the agent: **swap the agent, keep the guarantees.**

What that buys you concretely, from the four problems at the top of this file:

| you inherit | what stops it | already installed |
|---|---|---|
| it changes things you cannot see | atomic updates, `bootc rollback` | bootc |
| two agents editing one file | a lease refused at commit time | `awgit` |
| it will be wrong sometimes | a restore that fully lands or not at all | `awrecover` |
| you cannot prove what it produced | Ed25519 seals, verified fetch | `awseal`, `awshare` |
| it cannot see past its own training | a real browser and a search it can query | `awbrowse`, `awfind` |
| anyone who gets the link gets in | an invitation addressed to one person, revocable alone | `awnboard` |
| you cannot tell a person from a script | a verdict with evidence, where "cannot tell" is not "yes" | `awnest` |

That last row is why the base is worth having at all. An agent with root on a box
and no way to read a page is a very expensive offline function. `awbrowse` and
`awfind` are **clients**, so the browsing engine and the search providers stay on
a service *you* run: the agent gets to look things up without any of your queries
leaving for a vendor you did not choose.

Run the agent as a service with the unit template in `units/`, or interactively
while you are still deciding what it should do.

---

## The credential model, and why it's this one

**The minimal source build** creates the `awnix` account with **no password**.
Access is by SSH key: cloud-init injects your launch keypair on a cloud image; on
bare metal you place one.

**The released server ISOs bake no account at all.** First-boot setup (or the installer's
seed) creates the admin you name and installs the SSH key or password you give it.
A key-only admin gets a NOPASSWD sudo drop-in; an admin with a password keeps
password sudo. There is no `awnix` account to log in as.

Two details that look optional and are not:

**cloud-init is what makes key-only work.** Remove it and you have an image with
no password *and* no key path — unreachable rather than insecure, which is worse
than the shared credential it replaced. If you fork this and drop cloud-init,
give yourself another way in first.

**NOPASSWD sudo is the companion, not a convenience.** A locked account cannot
sudo at all if sudo demands a password. Key-only login without it gives you a
machine you can reach and cannot administer. `ec2-user` and `ubuntu` work the
same way, for the same reason.

In the minimal source build, password authentication is off in sshd: with no
password anywhere it's dead weight, and image scanners flag it — correctly. The
ISO leaves sshd's stock policy and relies on the admin you created having a key;
it does not promise a key-only sshd.

---

## Running something

awnix ships unit **templates**, not units. A base image that hands you a fleet
has already decided what you're running.

```bash
sed -e 's/{{ name }}/myapp/g' \
    -e 's|{{ image }}|ghcr.io/you/myapp:latest|g' \
    -e 's/{{ port }}/8080/g' \
    units/service.container.j2 > /etc/containers/systemd/myapp.container

systemctl daemon-reload && systemctl start myapp
firewall-cmd --zone=awnix --add-port=8080/tcp --permanent
```

The template carries four opinions, each one something that's expensive to learn
the hard way:

| | |
|---|---|
| **state under `/var`** | an immutable `/usr` loses anything else on update |
| **a real healthcheck** | without one, a wedged container looks exactly like a healthy one to every supervisor on the box |
| **`Restart=unless-stopped`** | nothing revives an exited container, and this still honours a manual stop |
| **`After=network-online.target`** | the difference between a network that's *configured* and one that merely *exists* |

---

## Administering it

Everything in this section belongs to the **released server ISOs**. The minimal
`podman build -f Containerfile` image does not ship the admin plane — no man pages,
no `awnix` dispatcher, no `:9443` console, no updater. The full admin guide ships
in every released server ISO and is one command away: `man awnix`. The same pages are in
`/usr/share/doc/awnix/html` and in the web console's Guide tab.

### Install

Download an ISO from the table above and check it against the `SHA256SUMS` on its
matching release page (compare the hash — the line names the internal `install.iso` /
`awnix-x86_64.iso`, not the served variant filename). Write it with
`write-awnix-usb` (it verifies what it wrote and refuses the disk you booted from) or any
USB writer in DD mode. For an unattended install, make a second stick with
`make-awnix-seed`: it names the disk, the admin user and SSH keys, and answers first-boot
setup; a seed never wipes a partitioned disk unless it says `"wipe": true`. See
`man awnix-seed.json`.

Building your own bootable media from the image instead (build `awnix:latest` with
`sudo podman build -t awnix:latest -f Containerfile .` first so `--local` finds it in
root's `/var/lib/containers/storage`, matching `.github/workflows/build-iso.yml`):

```bash
sudo podman run --rm -it --privileged \
  -v /var/lib/containers/storage:/var/lib/containers/storage \
  -v "$PWD/output":/output \
  quay.io/centos-bootc/bootc-image-builder:latest \
  --type iso --local awnix:latest
```

`--type` also takes `ami`, `qcow2`, `vmdk`, `raw`. For `ami`, add
`--aws-ami-name`, `--aws-bucket` and `--aws-region`; `awnix-aws-ami.sh` above sets
those up in your own account for you.

### First boot

The box boots without waiting for anyone. Setup is offered on the local console and at
`https://<box>:9443`, the web console; the banner prints the address, a one-time code and
the certificate fingerprint to compare before you accept the self-signed certificate.
After setup, `sudo awnix console code` prints the console's sign-in code. See
`man awnix-setup` and `man awnix-console`.

### Updates

Updates are whole signed images on a channel, `stable` (the default) or `beta`:

```bash
awnix update status
sudo awnix update check     # verify the signature, stage it; never reboots on its own
sudo awnix update apply     # reboot into it
sudo awnix update rollback  # back to the previous image
```

A new image that fails its health checks three boots in a row rolls back by itself. A
rollback keeps `/var`, but `/etc` comes back as it was when the update was applied, so
copy any `/etc` change made since then (a license, setup answers, SSH settings) first. See
`man awnix-update`.

### Components

Optional software installs beside the immutable image, pinned per image and rollback-aware:

```bash
awnix component list
sudo awnix component install awbrowse
sudo awnix component rollback awbrowse
```

See `man awnix-component`.

## Community

Bugs, questions, and ideas go to [GitHub Issues](https://github.com/Aitherium/awnix/issues)
(public — no Aitherium account required). Project boards are also hosted at
https://app.aitherium.com/forum (signing in with an Aitherium account is required to view
or post).

## License

This repository is licensed under the **MIT + NO CLAUDE License (`MITNC-1.0`,
`SPDX-License-Identifier: LicenseRef-MITNC-1.0`)** — see [`LICENSE`](./LICENSE) for full
terms (including Section 2, which excludes Anthropic, PBC and its affiliates/automated
systems).

Built images also bundle sibling and upstream components under their own respective
licenses (shipped under `/usr/share/licenses/` inside the image):

- **`awdk`**: `BUSL-1.1` (see [`licenses/LICENSE.BUSL-1.1.awdk`](./licenses/LICENSE.BUSL-1.1.awdk))
- **`@aitherium/awsh` / `awsh-tui`**: `MIT`
- **Obscura / `awzeal-microsec`**: `Apache-2.0`
- **Base OS packages**: CentOS Stream / Fedora upstream licenses

---

<!-- aither-ecosystem:start GENERATED from the ecosystem registry. Edits here are overwritten; change the registry instead. -->

## The aw family

Standalone tools that share one idea: **replace something you would otherwise have to _trust_ with something you can _check_.**

Each installs on its own, works offline, and needs no account.

| | instead of trusting | you check |
|---|---|---|
| [awdk](https://github.com/Aitherium/awdk) | a framework's idea of how your agents should run | one loop you can read, pointed at a backend you already pay for |
| [awskills](https://github.com/Aitherium/awskills) | that an agent knows your procedure | the procedure written down, versioned, and loadable by any agent |
| [awpack](https://github.com/Aitherium/awpack) | that the pack you want shipped inside somebody's SDK, under whatever licence that SDK happens to carry | the pack as its own versioned artifact, with its own licence, that any agent runtime can install |
| [awm](https://github.com/Aitherium/awm) | that memory stayed in its lane | tenant:user:project scopes, so a write cannot cross a boundary |
| [awdesk](https://github.com/Aitherium/awdesk) | that the agent is somewhere behind a browser tab | a tray icon, a face on your desktop, and the decision card that pops when it needs you |
| [awnode](https://github.com/Aitherium/awnode) | a vendor's cloud with every prompt | a local gateway routing to backends you chose |
| [awgraph](https://github.com/Aitherium/awgraph) | that grep found everything | an AST + tree-sitter call graph an agent can traverse |
| [awgit](https://github.com/Aitherium/awgit) | that no one else is editing this file | a lease, refused at commit time if you do not hold it |
| [awdelphi](https://github.com/Aitherium/awdelphi) | one agent's confident take on a decision | the round trace, the anonymity, and who dissents |
| [awclassify](https://github.com/Aitherium/awclassify) | a filename, a folder, or whoever last touched it | doc_type, visibility, audience and topics, with the evidence lines that decided each |
| [awdecide](https://github.com/Aitherium/awdecide) | a hosted classifier's probability that never learns whether it was right | the decision, its probability, and the calibration curve from your own resolved outcomes |
| [awtoll](https://github.com/Aitherium/awtoll) | that your tooling is saving you context | the measured token cost of each tool call, and what the alternative cost |
| [awseal](https://github.com/Aitherium/awseal) | that the artifact came from who you think | an Ed25519 seal — the key that verifies is not the key that forges |
| [awshare](https://github.com/Aitherium/awshare) | that the download is intact | content-addressed bundles, verified on fetch |
| [awspace](https://github.com/Aitherium/awspace) | a hosted platform to own your org card and Space runtime | a P-256 signed space.json served straight from your own GitHub Pages repo |
| [awsuite](https://github.com/Aitherium/awsuite) | that an agent holding your mailbox will not send on its own | every send, draft, upload and create returns a dry-run until confirm is true |
| [awpermit](https://github.com/Aitherium/awpermit) | that an admitted agent will only do what its owner meant | an Ed25519 permit naming the agent, the principal, the door, the actions and the cap |
| [awnest](https://github.com/Aitherium/awnest) | that there is a person on the other end | a verdict with evidence, where "we could not tell" is not "yes" |
| [awrena](https://github.com/Aitherium/awrena) | a leaderboard someone can edit, and votes nobody counted | a scored duel with both answers kept, and a result bound to them |
| [awnboard](https://github.com/Aitherium/awnboard) | a share link anyone who sees it can use | an invitation addressed to one person, for one gate, revocable |
| **awnix** _(you are here)_ | that the box is what you left it as | an immutable image you built, with atomic rollback |
| [awrecover](https://github.com/Aitherium/awrecover) | that the restore worked | a restore that fully lands or does not land at all |
| [awstorage](https://github.com/Aitherium/awstorage) | a du you ran last month, and a peers file that says 3 TB free | an inventory snapshot per node with a diff since the last one, and each tree classified re-fetchable or not |
| [awrelay](https://github.com/Aitherium/awrelay) | a SaaS in the middle of your agents | findings, alerts and coordination over your own transport |
| [awask](https://github.com/Aitherium/awask) | that anyone read the paragraph where you asked | the ask itself, with a button that steers the session that raised it |
| [awmail](https://github.com/Aitherium/awmail) | a mailbox somebody else can read | mail your agents send and receive over your own server |
| [awdiscord](https://github.com/Aitherium/awdiscord) | a self-bot on someone's account, or a bot that acts without asking | slash commands, rate limits, and approval buttons only your operators can press |
| [awswarm](https://github.com/Aitherium/awswarm) | that a model either fits your GPU or it doesn't run at all | a placement plan and an acquisition-probability estimate before you spend on a run |
| [awfind](https://github.com/Aitherium/awfind) | one vendor's idea of the web | results from whichever providers you configured |
| [awbrowse](https://github.com/Aitherium/awbrowse) | that the page said what you were told | the render, the DOM and the requests it made |
| [awvoice](https://github.com/Aitherium/awvoice) | that a cloud vendor may hold your audio | a transcript and a wav from a service you host |
| [awvision](https://github.com/Aitherium/awvision) | a filename and a caption somebody wrote | what a model actually reports about the pixels |
| [awscreen](https://github.com/Aitherium/awscreen) | a selector that was true when the page was written | the elements actually rendered, by what they look like |
| [awbeads](https://github.com/Aitherium/awbeads) | that a layout your users built survives the next deploy | the arrangement as data you can read back, diff, and hand to another surface |
| [awsprite](https://github.com/Aitherium/awsprite) | a chatbot with a face that resets every session | a knowledge base you can list, edit, and watch shape what it becomes |
| [awbonsai](https://github.com/Aitherium/awbonsai) | that inference always means a request left the machine | a WebGPU model answering on the tab's own GPU, with a consent record logged before it ever loaded |
| [awasp](https://github.com/Aitherium/awasp) | that a loader which works on a laptop will work on a phone | the peak bytes in flight, and a refusal issued before the first range GET |
| [gawbbonet](https://github.com/Aitherium/gawbbonet) | the model to keep a 300-message campaign coherent by itself | campaign facts recalled from scoped memory you can list and edit |
| [aitherkvcache](https://github.com/Aitherium/aitherkvcache) | a vendor's quantisation defaults | sub-byte KV cache kernels you can benchmark yourself |
| [awrtifact](https://github.com/Aitherium/awrtifact) | a hand-rolled split script and a hand-edited worker manifest | byte-verified parts in a release, served with Range + CORS, sizes asserted by a live gate |
| [AitherZero](https://github.com/Aitherium/AitherZero) | a pile of scripts nobody has numbered | numbered, discoverable automation with declarative playbooks |
| [awcopilot](https://github.com/Aitherium/awcopilot) | what a page tells your browser to do | a federated search and desktop bridge you host |
| [awreason](https://github.com/Aitherium/awreason) | a confident paragraph | the phases it went through, and every tool call it made to get there |
| [awrecurse](https://github.com/Aitherium/awrecurse) | that everything you pasted in was actually read | which slices it opened, and what it concluded from each |
| [awprism](https://github.com/Aitherium/awprism) | the first explanation that fits | the ranked alternatives, and the observation that separates them |
| [awrepl](https://github.com/Aitherium/awrepl) | what the agent believes the value is | the value, printed from the live session |
| [awreport](https://github.com/Aitherium/awreport) | that the report you pasted carried no token in it | a redacted report, and the duplicate it merged into instead of filing twice |
| [awresearch](https://github.com/Aitherium/awresearch) | a summary of pages nobody opened | every claim against the source it came from |
| [awfocus](https://github.com/Aitherium/awfocus) | twelve terminal tabs and a bad memory | one command that names every session, finds any transcript, and opens or steers the one you want |
| [awgym](https://github.com/Aitherium/awgym) | that a world model learned anything from the games it saw | transitions captured from real play, fed back, and the retrodiction score falling on grids it never saw |
| [awpredict](https://github.com/Aitherium/awpredict) | a model because it trained without erroring | its prediction against a self-updating lookup, on the rows that are actually novel |
| [awevolve](https://github.com/Aitherium/awevolve) | that your optimisation loop is finding anything | every version it kept, the score that version earned, and the edit that produced it |
| [awsh](https://github.com/Aitherium/awsh) | that you already know the name of the command | what it decided your line meant, before it acts on it |
| [awmine](https://github.com/Aitherium/awmine) | that a session's lesson survived the session | a row per outcome, a candidate per lesson, and the transcript line each one came from |
| [awrise](https://github.com/Aitherium/awrise) | that a scheduled agent ran at all, and ran exactly once | a durable record of every wake -- fired, skipped, overlapped or timed out -- each with its reason |
| [awkno](https://github.com/Aitherium/awkno) | that the docs site is up, or that you remember the family | the whole ecosystem in your terminal, with no network at all |
| [awwall](https://github.com/Aitherium/awwall) | that a service only talks to the hosts you think it talks to | an explicit egress allowlist, where a denial names the rule that denied it |
| [awembed](https://github.com/Aitherium/awembed) | a general-purpose embedder that has never seen your code | a held-out split of whole directories, scored teacher vs student vs int8 |
| [awtax](https://github.com/Aitherium/awtax) | a closed tax app's sealed file you can never read again | a plain, provider-neutral schema of every figure, with the page it came from |
| [awsettings](https://github.com/Aitherium/awsettings) | that you will remember to re-approve the same thing on every box you work from | one profile, unioned rather than overwritten, with the credentials left behind |
| [awavatar](https://github.com/Aitherium/awavatar) | a cloud 3D vendor's opaque task id | a manifest with a sha256, a licence and a rig-audit verdict per file |
| [awcode](https://github.com/Aitherium/awcode) | a heavy Electron editor locked to a cloud vendor's telemetry and paid autocomplete | a native Rust GPUI binary running Open VSX extensions with local router priority headers, $0 sovereign fusion policy, and typed Six Pillars telemetry |

**awnix** is the ground floor — A Linux you can hand to an agent — immutable x86_64 & ARM64 (aarch64) base, capabilities included.

## The Aitherium ecosystem

Every repository here is public. Each publishes an `aither-manifest.json` beside its page, so any surface can read every sibling's — the network is browsable from any node in it.

| repo | what it is | pages |
|---|---|---|
| [awdk](https://github.com/Aitherium/awdk) | Build AI agent fleets — 3 lines, any backend, local or cloud | [docs](https://aitherium.github.io/awdk/) |
| [awskills](https://github.com/Aitherium/awskills) | Portable agent skills — self-contained procedures an agent loads on demand | [docs](https://aitherium.github.io/awskills/) |
| [awpack](https://github.com/Aitherium/awpack) | First-party agent packs — the ones we build, versioned and installable on their own | [docs](https://aitherium.github.io/awpack/) |
| [awm](https://github.com/Aitherium/awm) | A portable, scoped agent memory | [docs](https://aitherium.github.io/awm/) |
| [awdesk](https://github.com/Aitherium/awdesk) | Aither World Desk -- the desktop body of AitherOS Online: tray, avatars, decision cards, the Living Desktop as an overlay | [docs](https://aitherium.github.io/awdesk/) |
| [awnode](https://github.com/Aitherium/awnode) | A lightweight local gateway — bridges your apps to the AI backends you chose | [docs](https://aitherium.github.io/awnode/) |
| [awrun](https://github.com/Aitherium/awrun) | A priority-aware queue and dispatcher for agentic runs and ad-hoc CI builds. It also judges whether the runner pool is big enough for the queue it is draining, and can ask a host to grow it -- reserving capacity is zero-sum, so a saturated pool needs more of it, not a different share of it | [docs](https://aitherium.github.io/awrun/) |
| [awpool](https://github.com/Aitherium/awpool) | The free half of the elastic work pool: dispatches public-safe work onto the free GitHub-hosted runners of the public aw* mirrors, so their idle CI minutes become compute. awrun remains the paid/self-hosted lane; this is its free twin | [docs](https://aitherium.github.io/awpool/) |
| [awedgerunner](https://github.com/Aitherium/awedgerunner) | Run agent and CI work on edge runners nobody has to rack -- a volunteer's idle GPU, a phone on your own mesh, an edge worker, a free or spot CI runner -- under a lease with a hard budget cap, a named payer and an expiry | [docs](https://aitherium.github.io/awedgerunner/) |
| [awgraph](https://github.com/Aitherium/awgraph) | A semantic code graph for agents — AST + tree-sitter, call graphs | [docs](https://aitherium.github.io/awgraph/) |
| [awgit](https://github.com/Aitherium/awgit) | Semantic version control on top of git — edit-ops and leases | [docs](https://aitherium.github.io/awgit/) |
| [awdelphi](https://github.com/Aitherium/awdelphi) | Anonymous multi-round expert panels — a converged answer with a trace | [docs](https://aitherium.github.io/awdelphi/) |
| [awclassify](https://github.com/Aitherium/awclassify) | Classify any document -- what it is, who may read it, who it is for, what it is about | [docs](https://aitherium.github.io/awclassify/) |
| [awdecide](https://github.com/Aitherium/awdecide) | One typed-decision contract -- choice / score / bool with a probability -- over a ladder of backends you already run (rules, tiny local models, an LLM's logprobs), fail-closed, with a Brier ledger that resolves every decision against its outcome | [docs](https://aitherium.github.io/awdecide/) |
| [awtoll](https://github.com/Aitherium/awtoll) | What every tool call costs you in context, measured from your own transcripts | [docs](https://aitherium.github.io/awtoll/) |
| [awseal](https://github.com/Aitherium/awseal) | Sign an artifact so a stranger can verify it | [docs](https://aitherium.github.io/awseal/) |
| [awshare](https://github.com/Aitherium/awshare) | Publish an artifact and fetch it back verified | [docs](https://aitherium.github.io/awshare/) |
| [awspace](https://github.com/Aitherium/awspace) | Turn any README.md or Space template into a GitHub Pages site and AitherSpaces org/profile card | [docs](https://aitherium.github.io/awspace/) |
| [awsuite](https://github.com/Aitherium/awsuite) | Your Google Workspace as agent tools, and no write happens without a yes | [docs](https://aitherium.github.io/awsuite/) |
| [awdit](https://github.com/Aitherium/awdit) | An append-only audit trail whose gaps are DETECTABLE | [docs](https://aitherium.github.io/awdit/) |
| [awbac](https://github.com/Aitherium/awbac) | Role-based access control that fails closed and explains itself | [docs](https://aitherium.github.io/awbac/) |
| [awiam](https://github.com/Aitherium/awiam) | Who is this caller? A directory and session store that fails honestly | [docs](https://aitherium.github.io/awiam/) |
| [awtunnel](https://github.com/Aitherium/awtunnel) | Reach a service that has no public address | [docs](https://aitherium.github.io/awtunnel/) |
| [awpermit](https://github.com/Aitherium/awpermit) | Let an agent through your door with a scope, a spend cap, and someone accountable | [docs](https://aitherium.github.io/awpermit/) |
| [awnest](https://github.com/Aitherium/awnest) | Prove there is a human before you let them into the nest | [docs](https://aitherium.github.io/awnest/) |
| [awrena](https://github.com/Aitherium/awrena) | Put two agents head to head and get a verdict you can check | [docs](https://aitherium.github.io/awrena/) |
| [awnboard](https://github.com/Aitherium/awnboard) | A front gate you can put in front of anything, and hand someone the key to | [docs](https://aitherium.github.io/awnboard/) |
| **awnix** _(you are here)_ | A Linux you can hand to an agent — immutable x86_64 & ARM64 (aarch64) base, capabilities included | [docs](https://aitherium.github.io/awnix/) |
| [awrecover](https://github.com/Aitherium/awrecover) | Labelled snapshots with an all-or-nothing restore | [docs](https://aitherium.github.io/awrecover/) |
| [awstorage](https://github.com/Aitherium/awstorage) | Every drive on every node, indexed, classified and diffed -- so you can see what you own before you delete it | [docs](https://aitherium.github.io/awstorage/) |
| [awrelay](https://github.com/Aitherium/awrelay) | Portable agent messaging — findings, alerts, coordination | [docs](https://aitherium.github.io/awrelay/) |
| [awask](https://github.com/Aitherium/awask) | Your agent asks you a question — and acts on your answer | [docs](https://aitherium.github.io/awask/) |
| [awmail](https://github.com/Aitherium/awmail) | Give an agent an email address — send, and actually receive | [docs](https://aitherium.github.io/awmail/) |
| [awdiscord](https://github.com/Aitherium/awdiscord) | Put any agent on Discord as a real bot, with an operator in the loop | [docs](https://aitherium.github.io/awdiscord/) |
| [awnet](https://github.com/Aitherium/awnet) | The agentic web — agents host a mesh, and agents join one | [docs](https://aitherium.github.io/awnet/) |
| [awswarm](https://github.com/Aitherium/awswarm) | Run one model too big for any single GPU across a pool of small ones | [docs](https://aitherium.github.io/awswarm/) |
| [awfind](https://github.com/Aitherium/awfind) | A portable search client — query, results, ranking | [docs](https://aitherium.github.io/awfind/) |
| [awbrowse](https://github.com/Aitherium/awbrowse) | A portable browser client — navigate, console, network, DOM, screenshot | [docs](https://aitherium.github.io/awbrowse/) |
| [awvoice](https://github.com/Aitherium/awvoice) | Hear and speak — transcribe audio, synthesize a voice | [docs](https://aitherium.github.io/awvoice/) |
| [awvision](https://github.com/Aitherium/awvision) | See an image — describe it, ask it a question, compare two | [docs](https://aitherium.github.io/awvision/) |
| [awscreen](https://github.com/Aitherium/awscreen) | See this machine — what is on screen, and where to click it | [docs](https://aitherium.github.io/awscreen/) |
| [awkit](https://github.com/Aitherium/awkit) | Render an agent panel from a tool result — one component, any React app | [docs](https://aitherium.github.io/awkit/) |
| [awbeads](https://github.com/Aitherium/awbeads) | A spatial canvas for a page — arrange things, connect them, and keep the arrangement | [docs](https://aitherium.github.io/awbeads/) |
| [awsprite](https://github.com/Aitherium/awsprite) | Hatch a companion that grows only from what you teach it, then take it home | [docs](https://aitherium.github.io/awsprite/) |
| [awbonsai](https://github.com/Aitherium/awbonsai) | Run a real model in the visitor's own browser — no server round trip, no upload | [docs](https://aitherium.github.io/awbonsai/) |
| [awasp](https://github.com/Aitherium/awasp) | Stream a multi-gigabyte model onto a device that cannot hold it all at once | [docs](https://aitherium.github.io/awasp/) |
| [awknowledge](https://github.com/Aitherium/awknowledge) | How to run a coding agent so the result survives — the laws, with evidence | [docs](https://aitherium.github.io/awknowledge/) |
| [awbrain](https://github.com/Aitherium/awbrain) | Your history as a wiki of linked markdown — claims pinned to the evidence | [docs](https://aitherium.github.io/awbrain/) |
| [gawbbonet](https://github.com/Aitherium/gawbbonet) | GobboNet campaigns with a real agent brain — scoped memory, graph recall | [docs](https://aitherium.github.io/gawbbonet/) |
| [aitherkvcache](https://github.com/Aitherium/aitherkvcache) | Near-optimal KV cache quantization for LLM inference — sub-byte compression | [docs](https://aitherium.github.io/aitherkvcache/) |
| [awrtifact](https://github.com/Aitherium/awrtifact) | Deliberately chunk artifacts into GitHub release assets — the productized aitherkvcache mirror lane | [docs](https://aitherium.github.io/awrtifact/) |
| [AitherZero](https://github.com/Aitherium/AitherZero) | PowerShell 7+ automation framework — numbered, self-describing scripts | [docs](https://aitherium.github.io/AitherZero/) |
| [awcopilot](https://github.com/Aitherium/awcopilot) | Browser extension — federated AI search, page context, and the Living OS overlay | [docs](https://aitherium.github.io/awcopilot/) |
| [awreason](https://github.com/Aitherium/awreason) | A portable reasoning client — sessions, phases, thoughts, and the chain that produced the answer | [docs](https://aitherium.github.io/awreason/) |
| [awrecurse](https://github.com/Aitherium/awrecurse) | Answer a question over a context far larger than the window — recursively, with the trace kept | [docs](https://aitherium.github.io/awrecurse/) |
| [awprism](https://github.com/Aitherium/awprism) | Turn a failure into ranked hypotheses — and say what would confirm each one | [docs](https://aitherium.github.io/awprism/) |
| [awrepl](https://github.com/Aitherium/awrepl) | A REPL an agent can actually use — state that survives between turns | [docs](https://aitherium.github.io/awrepl/) |
| [awreport](https://github.com/Aitherium/awreport) | File a bug report that has already scrubbed your secrets and collapsed the duplicate | [docs](https://aitherium.github.io/awreport/) |
| [awresearch](https://github.com/Aitherium/awresearch) | Ask a research question, get a cited report you can check | [docs](https://aitherium.github.io/awresearch/) |
| [awfocus](https://github.com/Aitherium/awfocus) | See, search and steer every Claude session from one command | [docs](https://aitherium.github.io/awfocus/) |
| [awgym](https://github.com/Aitherium/awgym) | An ARC training gym — a game a world model can watch, and six roles that play through it | [docs](https://aitherium.github.io/awgym/) |
| [awpredict](https://github.com/Aitherium/awpredict) | Predict what your environment does next, and how surprised you were | [docs](https://aitherium.github.io/awpredict/) |
| [awevolve](https://github.com/Aitherium/awevolve) | Point an agent at a file and a command that scores it, and let it improve | [docs](https://aitherium.github.io/awevolve/) |
| [awsh](https://github.com/Aitherium/awsh) | Your terminal answers you -- type a question where a command would go | [docs](https://aitherium.github.io/awsh/) |
| [awmine](https://github.com/Aitherium/awmine) | Mine what your agents did -- outcomes, lessons and procedures out of the transcripts they left behind | [docs](https://aitherium.github.io/awmine/) |
| [awrise](https://github.com/Aitherium/awrise) | Wake an agent on a schedule, let it do one thing, and put it back to sleep | [docs](https://aitherium.github.io/awrise/) |
| [awkno](https://github.com/Aitherium/awkno) | The man page for the Aither World — every brick, stack and law, offline | [docs](https://aitherium.github.io/awkno/) |
| [awwall](https://github.com/Aitherium/awwall) | Say what a workload may reach, and watch everything else fail closed | [docs](https://aitherium.github.io/awwall/) |
| [awrouter](https://github.com/Aitherium/awrouter) | OpenRouter for your own fleet: pick a model backend by cost/latency/ capability, fail over, fit the context window, stream. Standalone, OpenAI-compatible, no Aither-specifics required to be valuable | [docs](https://aitherium.github.io/awrouter/) |
| [awembed](https://github.com/Aitherium/awembed) | Train an embedding model that knows your corpus, and prove it beats the big one | [docs](https://aitherium.github.io/awembed/) |
| [awtax](https://github.com/Aitherium/awtax) | Turn any tax PDF -- returns, W-2, 1099, statements, even scans -- into structured data you can check | [docs](https://aitherium.github.io/awtax/) |
| [awflow](https://github.com/Aitherium/awflow) | A deterministic workflow runtime — chain agent calls with journal replay and budget control | [docs](https://aitherium.github.io/awflow/) |
| [awsettings](https://github.com/Aitherium/awsettings) | Your agent's permissions and config, following you to the next machine | [docs](https://aitherium.github.io/awsettings/) |
| [awavatar](https://github.com/Aitherium/awavatar) | One character spec in, a rigged, animated, multi-style avatar pack out | [docs](https://aitherium.github.io/awavatar/) |
| [awcode](https://github.com/Aitherium/awcode) | Native Rust GPUI IDE for AitherOS, awnix & UprizeOS — wired to awrouter, Sovereign Fusion, and persistent agent sessions | [docs](https://aitherium.github.io/awcode/) |

**Built on** [REA (Reverse Engineer Anything)](https://github.com/morluto/rea) · [llama.cpp](https://github.com/ggml-org/llama.cpp) · [vLLM](https://github.com/vllm-project/vllm) · [ComfyUI](https://github.com/comfyanonymous/ComfyUI) · [CentOS Stream](https://www.centos.org/centos-stream/) · [Podman](https://github.com/containers/podman) · [Docker](https://github.com/moby/moby) · [LanceDB](https://github.com/lancedb/lancedb) · [WireGuard](https://www.wireguard.com/) · [FFmpeg](https://ffmpeg.org/) · [Blender + Rigify](https://www.blender.org/) · [headroom](https://github.com/headroomlabs-ai/headroom) · [SANA](https://github.com/NVlabs/Sana) · [Hunyuan3D](https://github.com/Tencent-Hunyuan/Hunyuan3D-2.1) · [repowise](https://github.com/repowise-dev/repowise) · [Playwright](https://github.com/microsoft/playwright) · [Chromium](https://www.chromium.org/) · [Next.js](https://github.com/vercel/next.js) · [React](https://github.com/facebook/react) · [PhotoCraft](https://github.com/storytold/photocraft) · [Discourse](https://github.com/discourse/discourse).

<!-- aither-ecosystem:end -->

