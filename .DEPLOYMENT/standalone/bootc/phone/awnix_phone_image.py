#!/usr/bin/env python3
"""awnix-phone disk images: turn the awnix-phone bootc image into something a phone boots.

A phone has no installer. The artefact is a raw disk image written to a microSD card (or
the eMMC), and on an Allwinner A64 the boot ROM does not read a partition table at all:
it loads the first-stage bootloader from a FIXED BYTE OFFSET on the card. So a disk image
bootc-image-builder made -- GPT, ESP, /boot, root -- is correct and still does not boot
until U-Boot is written into the gap in front of the first partition.

    awnix_phone_image.py build --image localhost/awnix-phone:latest --pin 482913 --out DIR
    awnix_phone_image.py embed-uboot --disk disk.raw --uboot u-boot-sunxi-with-spl.bin
    awnix_phone_image.py bib-config --pin 482913 --out config.toml
    awnix_phone_image.py --self-test

Device: the PINE64 PinePhone (Allwinner A64). Measured 2026-12-11:
  * The A64 boot ROM reads the SPL at 8 KiB and at 128 KiB. On a GPT disk 8 KiB is INSIDE
    the partition entry array (LBA 2-33), so the only usable offset is 128 KiB.
  * Fedora 42 ships the bootloader in uboot-images-armv8 (noarch):
    /usr/share/uboot/pinephone/u-boot-sunxi-with-spl.bin, 801,813 bytes, built with TF-A
    and the crust suspend firmware. At 128 KiB it ends at byte 932,885; bootc-image-builder
    starts the first partition at 1 MiB (1,048,576). It fits with 113 KiB to spare.
  * U-Boot then boots the ESP over UEFI, which is what bootc/bootupd already installs.
Every one of those is ASSERTED below at write time, never assumed: a bootloader that grew
past the first partition would otherwise overwrite the ESP and produce an image that
looks fine and corrupts itself.

Exit: 0 done, 1 a check failed (nothing was written, or the write did not read back),
2 cannot judge / wrong host (no podman, not aarch64).

The image carries NO account. `build` creates the phone's one user at disk-build time,
with a PIN the builder supplies -- there is no default, so there is no default PIN to
forget to change.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

SECTOR = 512
#: The only SPL offset the A64 boot ROM reads that does not collide with a GPT.
SPL_OFFSET = 128 * 1024
#: Bytes 4..11 of every sunxi SPL: the boot ROM refuses the image without it.
EGON_MAGIC = b"eGON.BT0"
GPT_HEADER = struct.Struct("<8sIIIIQQQQ16sQIII")
GPT_ENTRY = struct.Struct("<16s16sQQQ72s")

#: device -> where its bootloader lives inside the awnix-phone image.
DEVICES = {
    "pinephone": {
        "uboot": "/usr/share/uboot/pinephone/u-boot-sunxi-with-spl.bin",
        "offset": SPL_OFFSET,
        "out": "awnix-phone-pinephone.img",
    },
}
USER = "phone"
HERE = Path(__file__).resolve().parent


class CheckError(Exception):
    """A property the image must have does not hold. Nothing is written after this."""


class CannotJudgeError(Exception):
    """The host cannot do this (exit 2), as opposed to the image being wrong (exit 1)."""


# ── GPT ─────────────────────────────────────────────────────────────────────────────
def read_gpt(disk: Path) -> dict:
    """Parse the primary GPT. Raises CheckError on anything that is not a valid one."""
    with disk.open("rb") as fh:
        fh.seek(SECTOR)
        raw = fh.read(SECTOR)
        if len(raw) < GPT_HEADER.size:
            raise CheckError(f"{disk.name} is too small to hold a partition table")
        (sig, _rev, hsize, hcrc, _res, _cur, _bak, first_usable, _last_usable, _guid,
         entries_lba, n_entries, entry_size, entries_crc) = GPT_HEADER.unpack_from(raw)
        if sig != b"EFI PART":
            raise CheckError(
                f"{disk.name} has no GPT (LBA 1 does not start with 'EFI PART'). This tool "
                f"only writes at 128 KiB on a GPT disk; an MBR image needs the 8 KiB "
                f"offset and a different layout check.")
        if not GPT_HEADER.size <= hsize <= SECTOR:
            raise CheckError(f"{disk.name}: GPT header size {hsize} is not sane")
        zeroed = bytearray(raw[:hsize])
        zeroed[16:20] = b"\0\0\0\0"
        if zlib.crc32(bytes(zeroed)) & 0xFFFFFFFF != hcrc:
            raise CheckError(f"{disk.name}: GPT header CRC does not match -- not trusting it")
        if entry_size < GPT_ENTRY.size or n_entries == 0 or n_entries > 4096:
            raise CheckError(
                f"{disk.name}: GPT entry table shape {n_entries}x{entry_size} is not sane")
        fh.seek(entries_lba * SECTOR)
        table = fh.read(n_entries * entry_size)
    if len(table) != n_entries * entry_size:
        raise CheckError(f"{disk.name}: GPT entry table is truncated")
    if zlib.crc32(table) & 0xFFFFFFFF != entries_crc:
        raise CheckError(f"{disk.name}: GPT entry table CRC does not match -- not trusting it")
    parts = []
    for i in range(n_entries):
        tguid, _u, first, last, _attr, name = GPT_ENTRY.unpack_from(table, i * entry_size)
        if tguid == b"\0" * 16:
            continue
        parts.append({"index": i + 1, "first_lba": first, "last_lba": last,
                      "name": name.decode("utf-16-le", "replace").rstrip("\0")})
    if not parts:
        raise CheckError(f"{disk.name}: GPT has no partitions")
    return {
        "entries_end": entries_lba * SECTOR + n_entries * entry_size,
        "first_usable": first_usable * SECTOR,
        "first_partition": min(p["first_lba"] for p in parts) * SECTOR,
        "partitions": parts,
    }


def embed_uboot(disk: Path, uboot: Path, offset: int = SPL_OFFSET) -> dict:
    """Write the SPL+U-Boot blob into the gap before the first partition, and prove it.

    Every refusal happens BEFORE the first byte is written.
    """
    blob = uboot.read_bytes()
    if len(blob) < 12 or blob[4:12] != EGON_MAGIC:
        raise CheckError(
            f"{uboot.name} is not a sunxi SPL image (bytes 4..11 are {blob[4:12]!r}, the "
            f"boot ROM requires {EGON_MAGIC!r}). Writing it would produce a card the "
            f"phone silently ignores.")
    if offset % SECTOR:
        raise CheckError(f"offset {offset} is not sector-aligned")
    gpt = read_gpt(disk)
    end = offset + len(blob)
    if offset < gpt["entries_end"]:
        raise CheckError(
            f"offset {offset} is inside the GPT (its entry table ends at byte "
            f"{gpt['entries_end']}); the bootloader would destroy the partition table")
    if end > gpt["first_partition"]:
        raise CheckError(
            f"the bootloader does not fit: {len(blob)} bytes at offset {offset} end at "
            f"byte {end}, but the first partition starts at {gpt['first_partition']} "
            f"({end - gpt['first_partition']} bytes over). Writing it would overwrite the "
            f"start of that partition.")
    with disk.open("r+b") as fh:
        fh.seek(offset)
        fh.write(blob)
        fh.flush()
        os.fsync(fh.fileno())
    with disk.open("rb") as fh:
        fh.seek(offset)
        back = fh.read(len(blob))
    if back != blob:
        raise CheckError(
            f"read-back of the bootloader from {disk.name} does not match what was written")
    read_gpt(disk)  # the table must still be valid after the write
    return {
        "offset": offset, "bootloader_bytes": len(blob), "bootloader_end": end,
        "first_partition": gpt["first_partition"], "spare_bytes": gpt["first_partition"] - end,
        "bootloader_sha256": hashlib.sha256(blob).hexdigest(),
    }


# ── the one account ─────────────────────────────────────────────────────────────────
def check_pin(pin: str) -> str:
    """The phone's lock screen is a numeric keypad, so the password has to be digits."""
    if not re.fullmatch(r"[0-9]{6,12}", pin or ""):
        raise CheckError("the PIN must be 6 to 12 digits (the lock screen is a numeric keypad)")
    if len(set(pin)) == 1 or pin in "0123456789012" or pin in "9876543210987":
        raise CheckError("that PIN is a run or a repeat; pick another")
    return pin


def bib_config(pin: str, ssh_key: str | None = None) -> str:
    """The bootc-image-builder config that creates the phone's user."""
    check_pin(pin)
    lines = ["[[customizations.user]]", f'name = "{USER}"', f'password = "{pin}"',
             'groups = ["wheel"]']
    if ssh_key:
        key = ssh_key.strip()
        if "\n" in key or '"' in key or "\\" in key or not re.match(r"^(ssh-|ecdsa-|sk-)", key):
            raise CheckError("--ssh-key must be ONE public key line (ssh-ed25519 AAAA... name)")
        lines.append(f'key = "{key}"')
    return "\n".join(lines) + "\n"


# ── build ───────────────────────────────────────────────────────────────────────────
def pinned_bib() -> str:
    """The bootc-image-builder digest, read from the arm64 lane: one pin, not two."""
    lane = HERE.parent / "awnix-arm64-lane.sh"
    try:
        m = re.search(r'(?m)^BIB="([^"\s]+@sha256:[0-9a-f]{64})"\s*$',
                      lane.read_text(encoding="utf-8"))
    except OSError as exc:
        raise CannotJudgeError(f"cannot read {lane}: {exc}") from exc
    if not m:
        raise CannotJudgeError(f"{lane.name} no longer carries a digest-pinned BIB= line")
    return m.group(1)


def build_plan(image: str, out: Path, cfg: Path, bib: str, sudo: bool) -> list[list[str]]:
    """The commands `build` runs, as data, so --dry-run and the self-test can read them."""
    pre = ["sudo"] if sudo else []
    return [
        pre + ["podman", "run", "--rm", "--privileged", "--network=host",
               "--security-opt", "label=type:unconfined_t",
               "-v", "/var/lib/containers/storage:/var/lib/containers/storage",
               "-v", f"{out}:/output", "-v", f"{cfg}:/config.toml:ro",
               bib, "--type", "raw", "--local", image],
    ]


def run_build(args: argparse.Namespace) -> int:
    dev = DEVICES[args.device]
    cfg_text = bib_config(args.pin, _read_key(args.ssh_key))
    out = Path(args.out).resolve()
    bib = pinned_bib()
    sudo = hasattr(os, "geteuid") and os.geteuid() != 0
    if args.dry_run:
        for cmd in build_plan(args.image, out, Path("<config.toml>"), bib, sudo):
            print(" ".join(cmd))
        return 0
    if platform.machine() != "aarch64":
        raise CannotJudgeError(
            f"this host is {platform.machine()}; bootc-image-builder makes a disk for the "
            f"host's own architecture, and the phone is aarch64. Run this on an aarch64 box.")
    if not shutil.which("podman"):
        raise CannotJudgeError("podman is not on PATH")
    pre = ["sudo"] if sudo else []
    inspect = ["podman", "image", "inspect", "--format", "{{.Architecture}}", args.image]
    arch = subprocess.run(pre + inspect, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if arch.returncode != 0:
        raise CannotJudgeError(
            f"{args.image} is not in the rootful podman store: {arch.stderr.strip()[:200]}")
    if arch.stdout.strip() != "arm64":
        raise CheckError(f"{args.image} is {arch.stdout.strip()}, not arm64")
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="awnix-phone-"))
    try:
        cfg = work / "config.toml"
        cfg.write_text(cfg_text, encoding="utf-8")
        cfg.chmod(0o600)
        for cmd in build_plan(args.image, out, cfg, bib, sudo):
            if subprocess.run(cmd).returncode != 0:
                raise CheckError("bootc-image-builder failed (its output is above)")
        raws = sorted(out.rglob("*.raw"))
        if len(raws) != 1:
            raise CheckError(f"expected one .raw under {out}, found {len(raws)}")
        if sudo:
            owner = f"{os.getuid()}:{os.getgid()}"
            subprocess.run(["sudo", "chown", "-R", owner, str(out)], check=True)
        blob = work / "u-boot-sunxi-with-spl.bin"
        cat = ["podman", "run", "--rm", "--entrypoint", "cat", args.image, dev["uboot"]]
        with blob.open("wb") as fh:
            got = subprocess.run(pre + cat, stdout=fh)
        if got.returncode != 0:
            raise CheckError(f"{args.image} does not carry {dev['uboot']}")
        ev = embed_uboot(raws[0], blob, dev["offset"])
        final = out / dev["out"]
        raws[0].replace(final)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    digest = hashlib.sha256()
    with final.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    ev.update({"image": str(final), "sha256": digest.hexdigest(), "size": final.stat().st_size,
               "device": args.device, "source": args.image, "user": USER})
    (out / (dev["out"] + ".json")).write_text(json.dumps(ev, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(ev, indent=2))
    print(f"\nWrite it to a microSD card (the WHOLE device, not a partition):\n"
          f"  sudo dd if={final} of=/dev/sdX bs=1M conv=fsync status=progress\n"
          f"The phone boots a microSD before its eMMC. Unlock with the PIN you chose.")
    return 0


def _read_key(path: str | None) -> str | None:
    if not path:
        return None
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise CheckError(f"cannot read --ssh-key {path}: {exc}") from exc


# ── self-test ───────────────────────────────────────────────────────────────────────
def _fake_gpt(path: Path, first_lba: int, size: int = 4 * 1024 * 1024) -> None:
    """A minimal valid primary GPT with one partition starting at first_lba."""
    entries = bytearray(128 * 128)
    GPT_ENTRY.pack_into(entries, 0, b"\x28\x73\x2a\xc1" + b"\x11" * 12, b"\x22" * 16,
                        first_lba, size // SECTOR - 34, 0, "EFI".encode("utf-16-le"))
    hdr = bytearray(GPT_HEADER.pack(b"EFI PART", 0x00010000, 92, 0, 0, 1, size // SECTOR - 1, 34,
                                    size // SECTOR - 34, b"\x33" * 16, 2, 128, 128,
                                    zlib.crc32(bytes(entries)) & 0xFFFFFFFF))
    hdr[16:20] = struct.pack("<I", zlib.crc32(bytes(hdr)) & 0xFFFFFFFF)
    with path.open("wb") as fh:
        fh.truncate(size)
        fh.seek(SECTOR)
        fh.write(hdr)
        fh.seek(2 * SECTOR)
        fh.write(entries)


def self_test() -> int:
    ok = True

    def chk(cond: bool, what: str) -> None:
        nonlocal ok
        print(("  ok   " if cond else "  FAIL ") + what)
        ok = ok and bool(cond)

    def refused(fn, needle: str) -> bool:
        try:
            fn()
        except CheckError as exc:
            return needle in str(exc)
        return False

    with tempfile.TemporaryDirectory(prefix="awnix-phone-st-") as tmp:
        t = Path(tmp)
        good = t / "u-boot.bin"
        good.write_bytes(b"\x16\x00\x00\xea" + EGON_MAGIC + os.urandom(801_813 - 12))

        disk = t / "disk.raw"
        _fake_gpt(disk, first_lba=2048)
        ev = embed_uboot(disk, good)
        chk(ev["bootloader_end"] == 932_885 and ev["spare_bytes"] == 115_691,
            "a Fedora-sized bootloader (801,813 bytes) lands at 128 KiB and ends before 1 MiB")
        with disk.open("rb") as fh:
            fh.seek(SPL_OFFSET + 4)
            chk(fh.read(8) == EGON_MAGIC, "the SPL magic is on disk where the boot ROM reads it")
        chk(read_gpt(disk)["first_partition"] == 1_048_576,
            "the partition table survives the write")

        tight = t / "tight.raw"
        _fake_gpt(tight, first_lba=1024)  # first partition at 512 KiB
        before = hashlib.sha256(tight.read_bytes()).hexdigest()
        chk(refused(lambda: embed_uboot(tight, good), "does not fit"),
            "a bootloader that would run into the first partition is refused")
        chk(hashlib.sha256(tight.read_bytes()).hexdigest() == before,
            "...and the refused disk is byte-identical (nothing was written)")

        chk(refused(lambda: embed_uboot(disk, good, offset=8192), "inside the GPT"),
            "the 8 KiB offset is refused on a GPT disk")

        bad = t / "not-spl.bin"
        bad.write_bytes(b"\x7fELF" + b"\0" * 4096)
        chk(refused(lambda: embed_uboot(disk, bad), "not a sunxi SPL"),
            "a blob without the eGON.BT0 magic is refused")

        mbr = t / "mbr.raw"
        with mbr.open("wb") as fh:
            fh.truncate(4 * 1024 * 1024)
        chk(refused(lambda: embed_uboot(mbr, good), "no GPT"), "a disk with no GPT is refused")

        corrupt = t / "corrupt.raw"
        _fake_gpt(corrupt, first_lba=2048)
        with corrupt.open("r+b") as fh:
            fh.seek(2 * SECTOR + 40)
            fh.write(b"\xff")
        chk(refused(lambda: embed_uboot(corrupt, good), "CRC"),
            "a GPT whose CRC is wrong is refused")

    cfg = bib_config("482913")
    chk('name = "phone"' in cfg and 'password = "482913"' in cfg and "key =" not in cfg,
        "the builder config creates the one user with the supplied PIN")
    for pin, why in (("", "empty"), ("12345", "too short"), ("abcdef", "not digits"),
                     ("111111", "a repeat"), ("123456", "a run"), ("987654", "a run backwards")):
        chk(refused(lambda p=pin: bib_config(p), "PIN"), f"PIN refused: {why}")
    chk(refused(lambda: bib_config("482913", 'ssh-ed25519 AAAA"\nname = "root"'), "ONE public key"),
        "an ssh key that would inject TOML is refused")
    chk('key = "ssh-ed25519 AAAAC3 me@box"' in bib_config("482913", "ssh-ed25519 AAAAC3 me@box\n"),
        "a well-formed ssh key is carried")

    try:
        bib = pinned_bib()
        plan = build_plan("localhost/awnix-phone:latest", Path("/o"), Path("/c.toml"), bib, True)
        flat = " ".join(plan[0])
        chk("@sha256:" in bib and plan[0][0] == "sudo" and "--type raw" in flat
            and flat.endswith("--local localhost/awnix-phone:latest"),
            "the build runs the lane's digest-pinned bootc-image-builder, raw, on the local image")
    except CannotJudgeError as exc:
        chk(False, f"the pinned builder could be read ({exc})")
    print("SELF-TEST " + ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--self-test", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    b = sub.add_parser("build", help="awnix-phone image -> a flashable disk image for one device")
    b.add_argument("--image", default="localhost/awnix-phone:latest")
    b.add_argument("--device", choices=sorted(DEVICES), default="pinephone")
    b.add_argument("--pin", required=True, help="6-12 digits; the phone user's lock-screen PIN")
    b.add_argument("--ssh-key", help="a public key FILE for the phone user (sshd takes keys only)")
    b.add_argument("--out", required=True)
    b.add_argument("--dry-run", action="store_true", help="print the builder command and stop")
    e = sub.add_parser("embed-uboot", help="write the bootloader into an existing GPT disk image")
    e.add_argument("--disk", required=True)
    e.add_argument("--uboot", required=True)
    e.add_argument("--offset", type=int, default=SPL_OFFSET)
    c = sub.add_parser("bib-config",
                       help="write the bootc-image-builder config that creates the user")
    c.add_argument("--pin", required=True)
    c.add_argument("--ssh-key")
    c.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    try:
        if args.self_test:
            return self_test()
        if args.cmd == "build":
            return run_build(args)
        if args.cmd == "embed-uboot":
            print(json.dumps(embed_uboot(Path(args.disk), Path(args.uboot), args.offset), indent=2))
            return 0
        if args.cmd == "bib-config":
            out = Path(args.out)
            out.write_text(bib_config(args.pin, _read_key(args.ssh_key)), encoding="utf-8")
            out.chmod(0o600)
            return 0
        ap.print_help()
        return 2
    except CheckError as exc:
        print(f"awnix-phone-image: FAILED: {exc}", file=sys.stderr)
        return 1
    except CannotJudgeError as exc:
        print(f"awnix-phone-image: CANNOT JUDGE: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
