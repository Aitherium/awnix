#!/usr/bin/env python3
"""Turn the serial log of an awnix boot proof into a verdict.

The guest probe (awnix-boot-probe.sh) prints one line:

    AWNIX-BOOT-PROOF: state=running default=graphical.target graphical=active
        greetd=active greeter=up failed=none

Verdicts:
  BOOTS            systemd finished starting (state=running), graphical.target is the
                   default AND active, greetd is active and the greeter process is up.
  BOOTS-DEGRADED   the same, but systemd reports `degraded`: the machine reached the
                   greeter with failed units, which are named in the verdict.
  DOES-NOT-BOOT    the probe line is absent (the guest never got as far as
                   multi-user), or startup never finished, or the greeter is not up.
  UNJUDGED         no serial log / nothing was booted.

    boot_proof_verdict.py --serial serial.log [--out verdict.json] [--strict]
    boot_proof_verdict.py --self-test

Exit: 0 BOOTS (and BOOTS-DEGRADED unless --strict) * 1 DOES-NOT-BOOT (and
BOOTS-DEGRADED under --strict) * 2 UNJUDGED. The last stdout line is
`AWNIX-BOOT-VERDICT: <V>`. Python 3.10 compatible; stdlib only.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

MARK = "AWNIX-BOOT-PROOF:"
FAILED_MARK = "AWNIX-BOOT-FAILED-UNIT:"
KEYS = ("state", "default", "graphical", "greetd", "greeter", "failed")


def parse(serial: str) -> dict | None:
    """The last COMPLETE probe line wins. A line torn by interleaved kernel output
    (run 37039603899: the console copy split mid-word) never outranks a whole one."""
    best = None
    for raw in serial.splitlines():
        if MARK not in raw:
            continue
        fields = dict(re.findall(r"(\w+)=(\S+)", raw[raw.index(MARK) + len(MARK):]))
        probe = {k: fields.get(k, "missing") for k in KEYS}
        if best is None or "missing" not in probe.values() or "missing" in best.values():
            best = probe
    return best


def judge(serial: str | None) -> dict:
    if serial is None or not serial.strip():
        return {"verdict": "UNJUDGED", "reason": "no serial output: nothing was booted"}
    probe = parse(serial)
    if probe is None:
        started = "AWNIX-BOOT-PROBE: started" in serial
        why = ("the probe started but never reported: startup did not settle and the "
               "guest was stopped" if started else
               "no probe line on the serial console: the guest never reached multi-user")
        return {"verdict": "DOES-NOT-BOOT", "reason": why}
    failed = [] if probe["failed"] in ("none", "missing") else probe["failed"].split(",")
    out: dict = {"probe": probe, "failed_units": failed}
    detail = [ln[ln.index(FAILED_MARK) + len(FAILED_MARK):].strip()
              for ln in serial.splitlines() if FAILED_MARK in ln]
    if detail:
        out["failed_unit_log"] = detail[:80]
    wrong = []
    if probe["default"] != "graphical.target":
        wrong.append(f"default target is {probe['default']}")
    if probe["graphical"] != "active":
        wrong.append(f"graphical.target is {probe['graphical']}")
    if probe["greetd"] != "active":
        wrong.append(f"greetd.service is {probe['greetd']}")
    if probe["greeter"] != "up":
        wrong.append("no tuigreet process")
    if probe["state"] not in ("running", "degraded"):
        wrong.append(f"systemd state is {probe['state']}")
    if wrong:
        out.update(verdict="DOES-NOT-BOOT", reason="; ".join(wrong))
    elif probe["state"] == "degraded":
        out.update(verdict="BOOTS-DEGRADED",
                   reason="reached the greeter with failed units: "
                          + (", ".join(failed) or "unnamed"))
    else:
        out.update(verdict="BOOTS", reason="startup finished, graphical.target active, greeter up")
    return out


def exit_code(verdict: str, strict: bool) -> int:
    if verdict == "BOOTS":
        return 0
    if verdict == "BOOTS-DEGRADED":
        return 1 if strict else 0
    if verdict == "DOES-NOT-BOOT":
        return 1
    return 2


def self_test() -> int:
    ok = True

    def chk(cond: bool, label: str) -> None:
        nonlocal ok
        print(("  ok   " if cond else "  FAIL ") + label)
        ok = ok and cond

    good = ("[  OK  ] Reached target graphical.target\r\nAWNIX-BOOT-PROBE: started\r\n"
            "AWNIX-BOOT-PROOF: state=running default=graphical.target graphical=active "
            "greetd=active greeter=up failed=none\r\nAWNIX-BOOT-END\r\n")
    chk(judge(good)["verdict"] == "BOOTS", "a clean boot to the greeter is BOOTS")
    deg = good.replace("state=running", "state=degraded").replace(
        "failed=none", "failed=foo.service,bar.service") + (
        "AWNIX-BOOT-FAILED-UNIT: foo.service: exit 1\r\n")
    d = judge(deg)
    chk(d["verdict"] == "BOOTS-DEGRADED" and d["failed_units"] == ["foo.service", "bar.service"]
        and d["failed_unit_log"] == ["foo.service: exit 1"],
        "failed units with the greeter up is BOOTS-DEGRADED and names them")
    chk(exit_code("BOOTS-DEGRADED", False) == 0 and exit_code("BOOTS-DEGRADED", True) == 1,
        "--strict turns BOOTS-DEGRADED into exit 1")
    chk(judge(good.replace("greetd=active", "greetd=failed"))["verdict"] == "DOES-NOT-BOOT",
        "greetd failed is DOES-NOT-BOOT")
    chk(judge(good.replace("greeter=up", "greeter=absent"))["verdict"] == "DOES-NOT-BOOT",
        "greetd active with no greeter process is DOES-NOT-BOOT")
    chk(judge(good.replace("default=graphical.target", "default=multi-user.target"))["verdict"]
        == "DOES-NOT-BOOT", "a non-graphical default target is DOES-NOT-BOOT")
    chk(judge(good.replace("state=running", "state=timeout"))["verdict"] == "DOES-NOT-BOOT",
        "startup that never finishes is DOES-NOT-BOOT")
    chk(judge("[    1.0] Kernel panic - not syncing\r\n")["verdict"] == "DOES-NOT-BOOT",
        "a serial log with no probe line is DOES-NOT-BOOT")
    chk(judge("")["verdict"] == "UNJUDGED" and judge(None)["verdict"] == "UNJUDGED"
        and exit_code("UNJUDGED", False) == 2, "an empty serial log is UNJUDGED, exit 2")
    twice = good + good.replace("greetd=active", "greetd=failed")
    chk(judge(twice)["verdict"] == "DOES-NOT-BOOT", "the last probe line wins")
    torn = good + ("[   18.2] probe[826]: AWNIX-BOOT-PROOF: state=running "
                   "default=graphical.target graphical=active greetd=active "
                   "g[   18.5] audit: type=1131\r\nreeter=up\r\n")
    chk(judge(torn)["verdict"] == "BOOTS", "a torn copy of the line never outranks a whole one")
    chk(judge(torn.replace(good, ""))["verdict"] == "DOES-NOT-BOOT",
        "a torn line with no whole one is not a pass")
    print("self-test:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--serial")
    ap.add_argument("--out")
    ap.add_argument("--strict", action="store_true", help="BOOTS-DEGRADED exits 1")
    ap.add_argument("--meta", action="append", default=[], metavar="K=V",
                    help="extra fields recorded in the verdict (image, digest, run id)")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)
    if args.self_test:
        return self_test()
    serial = None
    if args.serial and Path(args.serial).is_file():
        serial = Path(args.serial).read_text(encoding="utf-8", errors="replace")
    result = judge(serial)
    for kv in args.meta:
        k, _, v = kv.partition("=")
        result[k] = v
    if args.out:
        Path(args.out).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    print(f"AWNIX-BOOT-VERDICT: {result['verdict']}")
    return exit_code(result["verdict"], args.strict)


if __name__ == "__main__":
    sys.exit(main())
