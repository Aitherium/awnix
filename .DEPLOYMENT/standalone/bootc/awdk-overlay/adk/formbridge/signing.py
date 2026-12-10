"""Mapping-pack signatures — Ed25519 over the WHOLE pack directory.

A mapping pack is data that decides which captured PHI lands in which PDF field,
so the engine must not load one an attacker (or a stray copy) altered. The pack
ships a detached signature sidecar, ``pack.sig`` (hex Ed25519), over a canonical
digest of every file in the pack directory: one line per file, sorted by POSIX
relative path, ``<relpath>\\0<sha256 hex>\\n``. Covering every file (not just
mapping.yaml) means a swapped PDF template is caught too.

Signing uses the pack-signing seed held by the publisher at release time
(``sign_pack_dir``); verification uses ``adk.pack_verifier`` so the engine and
the pack marketplace share one key and one policy:

- a PRESENT signature must verify against the configured public key
  (``AITHER_PACK_PUBLIC_KEY``) or, when none is configured, the pinned Aitherium
  pack key shipped in ``adk.pack_verifier``. An invalid signature is always refused.
- an ABSENT signature is REFUSED by default. The pinned key is always present, so
  the pack is always verifiable; accepting an unsigned pack by default would let
  anyone who can edit the pack bypass verification by deleting ``pack.sig``
  (signature-strip downgrade). The only opt-out is an explicit
  ``AITHER_PACK_REQUIRE_SIGNING=false`` (dev/demo packs such as demo-clinic).
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

SIGNATURE_FILE = "pack.sig"


def pack_signing_payload(pack_dir: Path | str) -> bytes:
    """Canonical bytes a pack signature covers (every file except the sidecar)."""
    root = Path(pack_dir)
    lines: list[bytes] = []
    for p in sorted(root.rglob("*"), key=lambda q: q.relative_to(root).as_posix()):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if rel == SIGNATURE_FILE:
            continue
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        lines.append(f"{rel}\0{digest}\n".encode("utf-8"))
    return b"".join(lines)


def read_signature(pack_dir: Path | str) -> str | None:
    sig = Path(pack_dir) / SIGNATURE_FILE
    if not sig.is_file():
        return None
    text = sig.read_text(encoding="utf-8", errors="replace").strip()
    return text or None


def sign_pack_dir(pack_dir: Path | str, seed_hex: str) -> str:
    """Sign a pack directory with an Ed25519 seed and write ``pack.sig``.

    The seed comes from the vault (AITHER_PACK_SIGNING_KEY) at release time; it is
    never stored in the pack. Returns the signature hex.
    """
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(seed_hex))
    sig = key.sign(pack_signing_payload(pack_dir)).hex()
    (Path(pack_dir) / SIGNATURE_FILE).write_text(sig + "\n", encoding="utf-8")
    return sig


def verify_pack_dir(pack_dir: Path | str) -> tuple[bool, str]:
    """(ok, reason) for a pack directory under the shared pack-verifier policy."""
    from adk import pack_verifier

    sig = read_signature(pack_dir)
    if not sig:
        if unsigned_packs_allowed():
            return True, "No signature provided (unsigned pack, AITHER_PACK_REQUIRE_SIGNING=false)"
        return False, "Pack signature required but not provided (pack.sig missing)"
    # A signed pack on a box with no override verifies against the pinned
    # Aitherium root rather than being unverifiable.
    pub = pack_verifier.get_pack_public_key() or pack_verifier._DEFAULT_PUBLIC_KEY_HEX
    return pack_verifier.verify_pack_tarball(pack_signing_payload(pack_dir), sig, pub)


def unsigned_packs_allowed() -> bool:
    """True only when the operator explicitly opted out of pack signing.

    Fail closed: unset, empty or any value other than an explicit false keeps
    signing required.
    """
    raw = os.environ.get("AITHER_PACK_REQUIRE_SIGNING", "").strip().lower()
    return raw in ("false", "0", "no", "off")
