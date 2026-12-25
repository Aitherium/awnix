# Install Aither on Windows

This page is for anyone, including people who have never used a command window.
You need a Windows 10 or Windows 11 laptop or PC, an internet connection, and about
15 minutes. You can keep using the computer while it installs.

## The one thing to do

1. Press the **Windows key** and the **R** key at the same time. A small box called
   **Run** opens.

   > [screenshot: the Run box]

2. Copy this line, paste it into the box, and press **Enter**:

   ```powershell
   powershell -ep Bypass -c "irm https://a30.run/goodbye | iex"
   ```

   *(Or in an existing PowerShell window: `irm https://a30.run/goodbye | iex`.)*

   This runs **Windows Goodbye** ([`Aitherium/windowsgoodbye`](https://github.com/Aitherium/windowsgoodbye)):
   a prebuilt, SHA-256-verified CentOS Stream 9 `awnix` WSL2 rootfs (~1.57 GB), with
   **no Docker, no podman, no reboot** (when WSL2 is already enabled), and **no Aitherium
   account required**. If WSL2 is not turned on yet on this PC, run
   `wsl --install --no-distribution` once in an Administrator PowerShell and restart first
   (or use the guided reboot-resuming `install-aither-windows.ps1` lane below).

Prefer a file you can double-click? Download **Install-Aither.cmd** from the same place
and double-click it (it runs `irm https://a30.run/goodbye | iex`). Windows may show
**"Windows protected your PC"**, because the file is not signed. Click **More info**,
then **Run anyway**.

> [screenshot: "Windows protected your PC" with "More info" and "Run anyway"]

## What you will see

**Step 1 of 5: Checking this computer.** This takes a few seconds. Your web browser then
opens the Aitherium page. **You can start making things there straight away**, for example
your first AI video. You do not have to wait for the rest of the install.

> [screenshot: the Aitherium page in the browser]

**Step 2 of 5: Turning on Windows Subsystem for Linux.** Most computers need this only
once. Windows asks **"Do you want to allow this app to make changes to your device?"**
Click **Yes**. The installer then asks to restart the computer **one time**:

- Save anything you have open.
- Type **Y** and press **Enter** to restart now, or restart later yourself.
- After the restart, sign in as usual. **The blue window comes back by itself** and
  carries on.

> [screenshot: the restart question]

If you are sharing your screen, the restart ends the call. Join again after you sign in.

**Step 3 of 5: Downloading Aither.** This is the long part: about 1.57 GB (verified
against `SHA256SUMS` before import). If the internet drops, run the same command again.

> [screenshot: download progress with percentage]

**Step 4 of 5: Installing Aither.** A few minutes (`wsl --import awnix`). The bar can
stay still for a while. That is normal.

**Step 5 of 5: Ready (optional account link).** Windows Goodbye opens your `awnix` WSL2
shell right away with **no Aitherium account required**. If you use the guided
`install-aither-windows.ps1` lane on an edition that ships `awnix-setup`, linking to an
Aitherium account is offered as an optional device-code step.

## How long it takes

These are estimates for the `1.57 GB` (`rootfs-20261118-2247`) download size verified on
2026-12-25. The download times are plain arithmetic.

| step | 25 Mbps home internet | 100 Mbps home internet |
|---|---|---|
| 1. checking WSL readiness | under 10 seconds | under 10 seconds |
| 2. turning on WSL + one restart (only if needed) | about 4 to 7 minutes | about 4 to 7 minutes |
| 3. download (about 1.57 GB) | about 8 to 9 minutes | about 2 to 3 minutes |
| 4. installing (`wsl --import`) | about 1 to 3 minutes | about 1 to 3 minutes |
| 5. optional linking (only if desired) | under 1 minute | under 1 minute |
| **total, WSL already on** | **about 10 to 12 minutes** | **about 3 to 6 minutes** |
| **total, WSL needs turning on** | **about 14 to 19 minutes** | **about 7 to 12 minutes** |

You can start creating on the Aitherium page about **one minute** after pressing
Enter, whatever the speed of your internet. The work runs on the platform, not on this
computer.

## If something goes wrong

The window always says what to do next in one sentence. The common ones:

| the window says | do this |
|---|---|
| Virtualization is turned off | Restart, open the BIOS/UEFI setup (often F2, F10 or Del at start-up), turn on "Virtualization" (Intel VT-x or AMD SVM), then run the same line again. Ask someone to help if this sounds hard. |
| Windows has not finished turning on WSL | Restart the computer once, then run the same line again. |
| The disk is full | Free at least 12 GB, then run the same line again. |
| The internet connection kept dropping | When the internet works again, run the same line again. The download continues where it stopped. |
| Something unexpected happened | Take a screenshot of the window and send it to the person helping you. |

Running the same line again is always safe. It skips what is already done.

## For helpers: the three Windows / WSL2 lanes

1. **Primary one-liner (`irm https://a30.run/goodbye | iex` / `Install-Aither.cmd`)**:
   runs `WindowsGoodbye.ps1` from [`Aitherium/windowsgoodbye`](https://github.com/Aitherium/windowsgoodbye).
   Downloads the prebuilt, SHA-256-verified CentOS Stream 9 `awnix` rootfs (~1.57 GB),
   imports it via `wsl --import awnix`, and verifies `/etc/os-release`. Removable with
   `.\WindowsGoodbye.ps1 -Uninstall` or `wsl --unregister awnix`. No Docker or account needed.
2. **Guided reboot-resuming installer (`install-aither-windows.ps1`)**:
   turns on WSL2 with automatic post-reboot `RunOnce` resume; checks for
   `awnix-wsl-<edition>-<date>` releases on `Aitherium/awnix` first, and automatically
   falls back to **Windows Goodbye** (`https://a30.run/goodbye`) for the `base` edition
   when no `awnix-wsl-*` release is published yet. Supports `-DryRun`, `-NoBrowser`, and
   `-SelfTest`.
3. **Advanced OCI variant export (`install-awnix-wsl.ps1`)**:
   for users with Docker Desktop or podman who want the larger OCI variants (`awnix-full`
   or `awnix-ai-full`), e.g.:
   `.\install-awnix-wsl.ps1 -Image ghcr.io/aitherium/awnix-ai-full:2026.12.13`
   (or `ghcr.io/aitherium/awnix-full:2026.12.13`).

- To remove `awnix` at any time, open PowerShell and run `wsl --unregister awnix`. This
  deletes the distro and everything inside its virtual disk; Windows itself is untouched.
