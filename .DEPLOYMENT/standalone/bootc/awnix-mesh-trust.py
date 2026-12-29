#!/usr/bin/python3.11
"""awnix-mesh-trust — Customer-controlled 1-command One-Way Mesh Trust Kill-Switch.

Usage:
    awnix-mesh-trust off --customer <slug> --mesh-b-cidr <cidr> --mesh-b-domain <domain> [--apply]
    awnix-mesh-trust on  --customer <slug> --mesh-b-cidr <cidr> --mesh-b-domain <domain> \\
        --ticket <ticket.json> [--pubkey <hex>] [--apply]
    awnix-mesh-trust status [--state-dir /var/lib/awnix/mesh-trust]

Delegates directly to the canonical AitherOS ``lib.mesh.two_mesh_trust`` module
(or ``adk.mesh_trust``) with zero standalone shell wrappers and strict ``awdit``
hash-chained audit logging.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence


def _bootstrap_paths() -> None:
    here = Path(__file__).resolve()
    candidates = [
        Path("/opt/aitheros/AitherOS"),
        Path("/app/AitherOS"),
        here.parents[3] / "AitherOS" if len(here.parents) >= 4 else Path("/nonexistent"),
        here.parents[3] / "awdk" if len(here.parents) >= 4 else Path("/nonexistent"),
    ]
    for base in candidates:
        if base.is_dir():
            for p in (base, base / "packages" / "awseal", base / "packages" / "awdit"):
                if p.is_dir() and str(p) not in sys.path:
                    sys.path.insert(0, str(p))


def main(argv: Optional[Sequence[str]] = None) -> int:
    _bootstrap_paths()
    from adk.mesh_trust import add_trust_arguments, run_trust_cli  # type: ignore

    parser = argparse.ArgumentParser(
        prog="awnix-mesh-trust",
        description=(
            "Customer-controlled 1-command Two-Sovereign-Mesh One-Way Trust "
            "kill-switch (on | off | status)"
        ),
    )
    add_trust_arguments(parser)
    args = parser.parse_args(argv)
    return run_trust_cli(args)


if __name__ == "__main__":
    raise SystemExit(main())
