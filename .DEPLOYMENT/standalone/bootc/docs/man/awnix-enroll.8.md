---
name: awnix-enroll
section: 8
summary: enroll this box in the workspace its account belongs to, then keep it reconciled
applies_to: ["*"]
cli: /usr/libexec/awnix/awnix-enroll
verbs_from: awnix-enroll.py
verbs_mode: list-verbs
files_from: [awnix-enroll.py, awnix-enroll.service, awnix-reconcile.service, awnix-reconcile.timer, awnix-enroll.tmpfiles.conf, Containerfile.awnix]
status: live
---
## SYNOPSIS

`awnix enroll` [`run`] [`--portal` *URL*] [`--no-login`] [`--dry-run`] [`--apply-bootc`] [`--json`]

`awnix enroll reconcile` [`--dry-run`] [`--apply-bootc`] [`--quiet`] [`--json`]

`awnix enroll status` [`--json`]

`awnix-enroll --self-test` · `awnix-enroll --list-verbs`

## DESCRIPTION

`awnix enroll` turns a generic box into a member of your workspace with no secret in the image. It signs in with a device code (the same flow as `awnix setup --link`: it prints the code and the page, and a QR when `qrencode` is installed), asks the control plane which workspace the account belongs to, and applies the answer:

1. joins that workspace's mesh (`awnix mesh join`; the one-time enroll token goes on stdin, never on a command line);
2. picks the box's model lane from its **own** GPU and RAM and writes it to `/etc/awnix/awzeal-lane.env` as `DEFAULT_LANE`;
3. records the workspace brand in `/etc/awnix/brand.json`;
4. writes the Day-2 reconciler's config;
5. advertises the box's `_aither._tcp` LAN beacon through Avahi (`adk awconnect beacon enable --tenant <id>`, best-effort: an absent `adk` or inactive Avahi logs a warning and never fails enrollment).

The workspace is decided by the control plane from your signed-in account. This command never sends a workspace name. The reply is checked against its own digest before anything is applied, and when an Ed25519 verifier public key is configured (`/usr/share/awnix/enroll-pubkey.pem`, `/etc/awnix/enroll-pubkey.pem`, `AITHER_ENROLL_PUBKEY_FILE`, or `AITHER_ENROLL_VERIFY_SIG=1`) both the initial manifest and every Day-2 desired-state response must carry a valid `manifest_signature` and `manifest_key_id` (failing closed on a missing or bad signature).

**Lanes.** 24 GB of VRAM or more with 24 GiB of RAM or more gets the 256E model; 8 GB to under 24 GB with 24 GiB of RAM gets 128E; anything smaller, no GPU, or under 24 GiB of RAM gets AitherBits-4B. A card sold as 8 GB (it reports 7.96 GiB) counts as 8.

**Day 2.** `awnix enroll reconcile` runs from `awnix-reconcile.timer` every 15 minutes. It fetches the workspace's desired state, which changes by pull request to the workspace's fleet manifest, and applies a closed set of settings: a lane (never one heavier than the hardware fits), `awsettings` keys in the desk, network, privacy, browser, hygiene, mods and companions domains, and a bootc image from the vendor registry. There is no field that carries a command. After applying, it runs a health check; if that fails it puts the lane and the settings back. A revision it has already applied is skipped.

**bootc is opt-in and staged only.** A workspace can ask for an image switch, but it is applied only when the box opted in (`--apply-bootc`, or `apply_bootc=1` in `/etc/awnix/enroll.conf`). It stages the image (`bootc switch --apply=false`, never `--apply` or `--soft-reboot`) and never surprise-reboots an active desktop session; a bad image is rolled back by greenboot after the next boot.

**Air gap.** On the airgap image profile enrollment is refused, and the boot unit does nothing. `auto=0` in `/etc/awnix/enroll.conf` makes the boot unit do nothing on any image; running `awnix enroll` by hand still works.

## COMMANDS

`run`
: enroll (the default verb). Signs in when there is no `/etc/awnix/link.token`. `--no-login` fails instead of asking; `--dry-run` shows what would change and changes nothing, and never signs in.

`reconcile`
: apply the workspace's desired state, or finish the enrollment of a box that is signed in but was offline at first boot. It never starts a sign-in.

`status`
: enrolled or not, the workspace, the lane and the last applied revision. Never prints a token.

## EXIT STATUS

`0`
: done, or nothing to do.

`1`
: refused or invalid: not signed in, the sign-in was declined, the account has no workspace, the reply failed its digest check, the air gap, or a health check failed and the settings were put back.

`2`
: offline, the control plane has not enabled enrollment yet, or could not judge. Nothing was changed; the timer tries again.

`3`
: the workspace is not licensed to enroll devices.

## FILES

`/etc/awnix/link.token`
: the sign-in bearer (0600), written by the setup and read by every awnix command.

`/etc/awnix/workspace.json`
: the enrollment record, written last (no credential). Its presence is what stops the first-boot unit from running again.

`/etc/awnix/awzeal-lane.env`
: `DEFAULT_LANE` and the model tier, from the box's hardware.

`/etc/awnix/brand.json`
: the workspace brand (name, company, domain).

`/etc/awnix/reconcile.json`
: the reconciler's config: the portal, the poll interval and any bootc image still waiting for an opt-in.

`/etc/awnix/enroll.conf`
: the admin's switches, `auto=0` and `apply_bootc=1`.

`/var/lib/awnix/enroll/applied.json`
: the last revision applied and its result (0600).

## SEE ALSO

awnix(8), awnix-mesh(8), awnix-setup(8), awnix-update(8)
