"""Unit tests for awnix_setup.core validate_seed/apply_seed type-safety guards."""
from __future__ import annotations

import json
import sys
from pathlib import Path

BOOTC_DIR = Path(__file__).resolve().parents[1]


def _load_core():
    if str(BOOTC_DIR) not in sys.path:
        sys.path.insert(0, str(BOOTC_DIR))
    from awnix_setup import core

    return core


def test_validate_seed_rejects_malformed_types_without_crashing():
    core = _load_core()
    base = {"schema": core.SEED_SCHEMA, "admin": {"name": "admin"}}

    # Non-list admin.ssh_keys (int & str) and non-str elements inside list
    for bad_keys in (123, "ssh-ed25519 AAAA test@host", [123]):
        seed = {**base, "admin": {"name": "admin", "ssh_keys": bad_keys}}
        errs = core.validate_seed(seed)
        assert any("ssh_keys" in e for e in errs), (
            f"expected ssh_keys error for {bad_keys!r}: {errs}"
        )

    # Non-str admin.github_user
    for bad_gh in (123, ["alice"], "", "   "):
        seed = {**base, "admin": {"name": "admin", "github_user": bad_gh}}
        errs = core.validate_seed(seed)
        assert any("github_user" in e for e in errs), (
            f"expected github_user error for {bad_gh!r}: {errs}"
        )

    # Non-str hostname (e.g. int 12345 or list)
    for bad_host in (12345, ["awnix0"], {"name": "awnix0"}):
        seed = {**base, "hostname": bad_host}
        errs = core.validate_seed(seed)
        assert any("hostname" in e for e in errs), (
            f"expected hostname error for {bad_host!r}: {errs}"
        )

    # Non-dict admin must not crash forbidden-field check
    errs = core.validate_seed({"schema": core.SEED_SCHEMA, "admin": 42})
    assert any("admin.name" in e for e in errs)


def test_apply_seed_rejects_bad_types_cleanly(tmp_path: Path):
    core = _load_core()
    seed_file = tmp_path / "seed.json"
    seed_file.write_text(
        json.dumps(
            {
                "schema": core.SEED_SCHEMA,
                "admin": {"name": "admin", "ssh_keys": 999, "github_user": 123},
                "hostname": 12345,
            }
        ),
        encoding="utf-8",
    )
    rc, report = core.apply_seed(seed_file)
    assert rc == 1
    assert any("ssh_keys" in e for e in report["failed"])
    assert any("github_user" in e for e in report["failed"])
    assert any("hostname" in e for e in report["failed"])
