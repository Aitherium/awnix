---
name: awnix-wayland
section: 8
summary: switch between headless awnix and the Hyprland Wayland desktop
applies_to: ["*"]
cli: /usr/libexec/awnix/awnix-wayland
verbs_from: awnix-wayland.py
verbs_mode: list-verbs
files_from: [awnix-wayland.py]
status: live
---
## SYNOPSIS

`awnix wayland status` [`--json`]

`sudo awnix wayland enable` [`--tenant` *slug*] [`--channel` {`beta`|`stable`}] [`--image` *ref*] [`--reboot`] [`--dry-run`] [`--json`]

`sudo awnix wayland disable` [`--tenant` *slug*] [`--channel` {`beta`|`stable`}] [`--image` *ref*] [`--reboot`] [`--dry-run`] [`--json`]

## DESCRIPTION

Headless awnix images ship without a Wayland compositor. Because awnix is bootc-managed, adding or removing the Hyprland Wayland desktop does not layer packages onto the host root; `awnix wayland` switches atomically to the matching Fedora 42 Hyprland/Wayland + GPU OCI image via `bootc switch`.

`/etc`, `/var` and `/home` (SSH keys, mesh state, local models and tenant data) are preserved across the switch, and the previous deployment remains available as a greenboot rollback entry in the boot menu.

## COMMANDS

`status [--json]`
: print the current mode (`wayland` or `headless`), running kernel, active bootc image, detected tenant and recommended switch target.

`enable [--tenant slug] [--channel beta|stable] [--image ref] [--reboot] [--dry-run] [--json]`
: root only (unless `--dry-run`). Stages `bootc switch` to the Hyprland Wayland + GPU image for the detected or specified tenant (`awnix-hypr-gpu` by default, or `<slug>-hypr-gpu` when a tenant slug is set). Pass `--reboot` to apply and reboot immediately.

`disable [--tenant slug] [--channel beta|stable] [--image ref] [--reboot] [--dry-run] [--json]`
: root only (unless `--dry-run`). Stages `bootc switch` back to the headless server image for the detected or specified tenant.

## On the garg appliance {variants: garg-appliance, garg-hypr-gpu}

On a headless `garg-appliance` box, `sudo awnix wayland enable` detects the tenant automatically from `/usr/lib/awnix/release.env` and stages `ghcr.io/aitherium/garg-hypr-gpu:beta`, preserving `/var/lib/gargbot` (Qdrant and baked models) and `/etc/gargbot`.

## FILES

`/usr/lib/awnix/release.env`
: variant name and image repository used for tenant detection.

`/usr/lib/awnix/endpoints.env`
: vendor default `AWNIX_REGISTRY` used to build the target OCI reference.

`/etc/awnix/endpoints.env`
: admin override for `AWNIX_REGISTRY`.

`/etc/awnix/tenant.conf`
: optional tenant config (`TENANT=`, `WAYLAND_REPO=`, `HEADLESS_REPO=`) used to select the tenant desktop target automatically.

## SEE ALSO

awnix(8), awnix-update(8), awnix-endpoints(8)
