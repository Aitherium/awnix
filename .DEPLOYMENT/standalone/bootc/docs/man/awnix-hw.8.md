---
name: awnix-hw
section: 8
summary: probe OEM hardware, apply driver profiles live, and package bootc driver layers
applies_to: ["*"]
cli: /usr/libexec/awnix/awnix-hw
verbs_from: awnix-hw.py
verbs_mode: list-verbs
files_from: [awnix-hw.py, Containerfile.awnix-hypr]
status: live
---
## SYNOPSIS

`awnix hw list` [`--json`]

`awnix hw probe` [`--sysroot` *DIR*] [`--json`]

`awnix hw apply` [*PROFILE*|`--auto`] [`--dry-run`] [`--no-reload`] [`--json`]

`awnix hw package` [*PROFILE*|`--auto`] [`--base` *IMAGE*] [`--out` *DIR*] [`--tag` *TAG*] [`--json`]

`awnix hw doctor` [`--sysroot` *DIR*] [`--json`]

`awnix hw kbd` {`status`|`up`|`down`|`set` *LEVEL*} [`--device` *NAME*] [`--json`]

`awnix hw --self-test` · `awnix hw --list-verbs`

## DESCRIPTION

`awnix hw` brings up OEM laptop hardware on immutable bootc images using declarative profiles stored in `/usr/share/awnix/hw-profiles` (and local overrides in `/etc/awnix/hw-profiles`). It targets the common causes of broken laptop keyboard backlights and touchscreens: missing udev permissions on `/sys/class/leds/*kbd*` and vendor hidraw nodes, USB autosuspend putting composite HID and touchscreen controllers to sleep, missing I2C/SPI/Intel-THC touch drivers in early boot, and small-range keyboard LEDs (`max_brightness` of 3) where percentage steps truncate to zero.

For hardware that needs extra RPM packages or third-party COPR daemons such as `asusctl` and `asusd`, `awnix hw package` generates a reproducible child `Containerfile`, initramfs dracut config, udev rules, and a SHA-256 verified `manifest.json` so you can build, sign, and roll out a clean bootc layer.

## COMMANDS

`list`
: list all built-in and local OEM hardware driver profiles with their priority, COPR repositories, RPM count, kernel modules, and udev rule count.

`probe`
: read DMI identifiers, loaded kernel modules, keyboard backlight LEDs, input handlers (touchscreens, touchpads, tablets, keyboards), USB devices (flagging `power/control=auto` autosuspend suspects), and I2C/SPI devices, then rank matching profiles.

`apply`
: render and install a profile's `/etc/modules-load.d`, `/etc/modprobe.d`, `/etc/udev/rules.d`, and `/etc/awnix/hw` files, load declared kernel modules, reload udev, disable USB autosuspend on matched vendor devices, enable installed systemd units, and wake a dark keyboard backlight. Use `--dry-run` to preview without changing the system.

`package`
: emit a self-contained bootc driver layer directory under `/var/lib/awnix/hw-packs` (or `--out`) containing a `Containerfile`, all rendered `/etc` drop-ins, dracut initramfs driver config, and a SHA-256 `manifest.json`. Supports `--extra-rpm` and `--extra-module` for custom SKUs.

`doctor`
: run checks HWD001 through HWD006 covering profile application, keyboard backlight permissions, touchscreen input binding, USB autosuspend traps, required OEM daemons, and Hyprland `touchdevice` config.

`kbd`
: inspect or step keyboard backlight brightness safely. Uses exact `+1`/`-1` stepping whenever `max_brightness` is 10 or less (preventing percentage truncation on 3-level ASUS LEDs) and falls back to `asusctl` or `brightnessctl` when needed.

## EXIT STATUS

`0`
: ok.

`1`
: an action is needed, a check failed, or the input was refused.

`2`
: could not judge (missing sysfs or invalid usage).

## FILES

`/usr/libexec/awnix/awnix-hw`
: this command.

`/usr/share/awnix/hw-profiles`
: built-in declarative OEM hardware driver profiles.

`/etc/awnix/hw-profiles`
: optional machine-local profile overrides (higher precedence than built-in profiles).

`/etc/awnix/hw/applied.json`
: state and SHA-256 checksums of the last applied hardware profile.

`/etc/modules-load.d`
: persistent kernel module autoload drop-ins written by `apply`.

`/etc/modprobe.d`
: persistent module option drop-ins written by `apply`.

`/etc/udev/rules.d`
: `91-awnix-hw-*.rules` permissions and USB autosuspend exemption rules.

`/var/lib/awnix/hw-packs`
: default output directory for packaged bootc driver layers.

## SEE ALSO

awnix(8), awnix-update(8), awnix-secureboot(8)
