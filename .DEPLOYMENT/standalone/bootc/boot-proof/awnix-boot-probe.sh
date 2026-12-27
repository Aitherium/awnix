#!/bin/bash
# awnix-boot-probe -- the in-guest half of awnix-boot-proof.sh.
#
# Waits for systemd to finish starting the machine, then prints ONE line on the serial
# console that the host turns into a verdict (boot_proof_verdict.py):
#
#   AWNIX-BOOT-PROOF: state=<is-system-running> default=<get-default>
#       graphical=<is-active> greetd=<is-active> greeter=<up|absent> failed=<a,b|none>
#
# followed by the journal tail of every failed unit and AWNIX-BOOT-END. It exists only
# in the throwaway image Containerfile.boot-proof derives; no shipped image carries it.
# Output goes to /dev/ttyS0 line by line, and to the journal. NOT journal+console: the
# kernel interleaves that copy with audit lines mid-word (run 37039603899), and a torn
# second copy of the verdict line is worse than none.
set -u

emit() {
    { printf '%s\r\n' "$1" > /dev/ttyS0; } 2>/dev/null || true
    echo "$1"
}

emit "AWNIX-BOOT-PROBE: started"
state=$(timeout "${AWNIX_BOOT_PROBE_WAIT:-480}" systemctl is-system-running --wait 2>/dev/null)
[ -n "$state" ] || state=timeout

# greetd forks the greeter a moment after the unit goes active; give it that moment.
greeter=absent
for _ in $(seq 1 20); do
    if pgrep -x tuigreet >/dev/null 2>&1; then greeter=up; break; fi
    sleep 1
done

default=$(systemctl get-default 2>/dev/null || echo unknown)
graphical=$(systemctl is-active graphical.target 2>/dev/null)
greetd=$(systemctl is-active greetd.service 2>/dev/null)
# `--failed` alone misses a unit that keeps being re-triggered: measured on runs
# 37036044182 and 37039603899, state=degraded with an empty --failed list (and
# Result=success, reset by the next start) while aither-license.service had failed four
# times in three seconds. The journal keeps every outcome, so it names the unit.
failed=$({
    systemctl list-units --failed --no-legend --plain 2>/dev/null | awk '{print $1}'
    journalctl -b --no-pager -o cat 2>/dev/null | sed -n "s/^\([^ ]*\): Failed with result '.*/\1/p"
} | sort -u | paste -sd, -)

emit "AWNIX-BOOT-PROOF: state=$state default=$default graphical=${graphical:-unknown} greetd=${greetd:-unknown} greeter=$greeter failed=${failed:-none}"

if [ -n "$failed" ]; then
    for u in $(echo "$failed" | tr ',' ' '); do
        journalctl -b -u "$u" --no-pager -n 15 -o cat 2>/dev/null | while IFS= read -r line; do
            emit "AWNIX-BOOT-FAILED-UNIT: $u: $line"
        done
    done
fi
emit "AWNIX-BOOT-END"
