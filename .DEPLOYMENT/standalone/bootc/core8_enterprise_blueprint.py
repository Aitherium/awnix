#!/usr/bin/env python3
"""Core-8 Enterprise Appliance Blueprint validator, schema checker, and renderer.

Pure-Python (stdlib + PyYAML) CLI and library for:
  - Validating canonical `aitherspec/v1` Core-8 Enterprise product specs against
    the real `awspec.schema.json` + `awspec.py` engine and Core-8 pillar/fabric
    invariants.
  - Validating tenant Company Brain & Ontology Packs (`aither-company-brain/v1`),
    including `company-brain-pack.template.yaml` and `garg-core8-blueprint.yaml`.
  - Rendering a verifiable, zero-secret turnkey enterprise bundle:
      aitherspec.yaml, company-brain.yaml, core8.env,
      services-manifest.json, README.md

Usage:
  core8_enterprise_blueprint.py validate [<spec>] [<brain-pack>] [--json]
  core8_enterprise_blueprint.py render --tenant SLUG --domain DOMAIN \\
      --name "Org Name" --mode air-gap|hybrid --out DIR [--brain-pack FILE]
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import hashlib
import importlib.util
import ipaddress
import json
import math
import re
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

BOOTC_DIR = Path(__file__).resolve().parent
DEFAULT_CORE8_SPEC = BOOTC_DIR / "aither-spec-product-core8-enterprise.yaml"
DEFAULT_BRAIN_TEMPLATE = BOOTC_DIR / "company-brain-pack.template.yaml"
DEFAULT_GARG_BLUEPRINT = BOOTC_DIR / "garg-core8-blueprint.yaml"
DEFAULT_GARGBOT_SPEC = BOOTC_DIR / "aither-spec-product-gargbot.yaml"
DEFAULT_AWSPEC_ENGINE = BOOTC_DIR / "awspec.py"
DEFAULT_AWSPEC_SCHEMA = BOOTC_DIR / "awspec.schema.json"
DEFAULT_AWSPEC_BASE = BOOTC_DIR / "awspec-base.yaml"
DEFAULT_AWSPEC_ALIASES = BOOTC_DIR / "aither-spec-env-aliases.yaml"
DEFAULT_AWSPEC_SITE = BOOTC_DIR / "aither-spec-site-kind-appliance.yaml"

AITHERSPEC_SCHEMA_ID = "aitherspec/v1"
BRAIN_PACK_SCHEMA_ID = "aither-company-brain/v1"
MANIFEST_SCHEMA_ID = "aither-core8-manifest/v1"

VALID_MODES = ("air-gap", "hybrid")
VALID_CLOUD_LINKS = ("disabled", "optional", "enabled")
REQUIRED_FABRIC_ENGINES = ("awnest", "awshare", "awseal")
REQUIRED_FABRIC_PACKS = (
    "sync.awnest",
    "sync.awshare",
    "crypto.awseal",
    "audit.awdit",
    "rbac.awbac",
)
REQUIRED_BRAIN_ENGINES = ("aither-nexus", "awbrain", "awgraph")
REQUIRED_ONTOLOGY_ENTITIES = (
    "Person",
    "Project",
    "Document",
    "Decision",
    "Customer",
    "Asset",
)

CORE8_PILLARS: tuple[dict[str, Any], ...] = (
    {
        "id": "os",
        "pillar": "os",
        "label": "OS & Desktop Shell",
        "service_name": "AwdeskBridge",
        "systemd_unit": "aither-desktop.service",
        "port": 47931,
        "kind": "awdesk-bridge",
        "health_path": "/health",
        "depends_on": [],
    },
    {
        "id": "browser",
        "pillar": "browser",
        "label": "Sovereign Browser & Portal",
        "service_name": "AitherVeil",
        "systemd_unit": "aither-veil.service",
        "port": 3000,
        "kind": "aither-veil",
        "health_path": "/api/health",
        "depends_on": ["os"],
    },
    {
        "id": "docs",
        "pillar": "docs",
        "label": "AitherOne Sovereign Docs",
        "service_name": "AitherOne",
        "systemd_unit": "aither-one.service",
        "port": 8224,
        "kind": "aither-one",
        "health_path": "/api/health",
        "depends_on": ["files"],
    },
    {
        "id": "files",
        "pillar": "files",
        "label": "AitherStrata Files & Sync",
        "service_name": "AitherStrata",
        "systemd_unit": "awnix-strata-files.service",
        "port": 9445,
        "kind": "aither-strata",
        "health_path": "/api/sync/status",
        "depends_on": [],
    },
    {
        "id": "calendar",
        "pillar": "calendar",
        "label": "Calendar & Time Orchestration",
        "service_name": "AitherCalendar",
        "systemd_unit": "aither-calendar.service",
        "port": 8001,
        "kind": "aither-calendar",
        "health_path": "/health",
        "depends_on": [],
    },
    {
        "id": "mail",
        "pillar": "mail",
        "label": "AitherMail Sovereign Mail",
        "service_name": "AitherMail",
        "systemd_unit": "aither-mail.service",
        "port": 8205,
        "kind": "aither-mail",
        "health_path": "/health",
        "depends_on": [],
    },
    {
        "id": "messenger",
        "pillar": "messenger",
        "label": "AitherRoom Team Messenger",
        "service_name": "AitherRoom",
        "systemd_unit": "aither-room.service",
        "port": 8350,
        "kind": "aither-room",
        "health_path": "/health",
        "depends_on": ["ai_brain"],
    },
    {
        "id": "ai_brain",
        "pillar": "ai_brain",
        "label": "AitherNexus Company Brain & Ontology",
        "service_name": "AitherNexus",
        "systemd_unit": "aither-nexus.service",
        "port": 8225,
        "kind": "aither-nexus",
        "health_path": "/api/ontology/summary",
        "depends_on": ["files", "orchestrator"],
    },
)

NATIVE_AI_SERVICES: tuple[dict[str, Any], ...] = (
    {
        "id": "harness",
        "pillar": "ai_brain",
        "label": "Native AI Harness (awdk/awsh/awcopilot)",
        "service_name": "AwshHarness",
        "systemd_unit": "awsh-harness.service",
        "port": 8362,
        "kind": "awsh-harness",
        "health_path": "/health",
        "depends_on": ["orchestrator", "ai_brain"],
    },
    {
        "id": "orchestrator",
        "pillar": "ai_brain",
        "label": "Local Inference Lane (awzeal)",
        "service_name": "AwzealOrchestrator",
        "systemd_unit": "awzeal-orchestrator.service",
        "port": 10000,
        "kind": "awzeal",
        "health_path": "/health",
        "depends_on": [],
    },
    {
        "id": "fusion_router",
        "pillar": "ai_brain",
        "label": "MicroScheduler / Fusion Router",
        "service_name": "MicroSchedulerFusion",
        "systemd_unit": "aither-fusion-router.service",
        "port": 8150,
        "kind": "microscheduler-fusion",
        "health_path": "/health",
        "depends_on": ["orchestrator"],
    },
)

ALL_REQUIRED_ENDPOINTS: tuple[dict[str, Any], ...] = CORE8_PILLARS + NATIVE_AI_SERVICES

_SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{1,47}$")
_DOMAIN_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
_HOSTNAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_ENTITY_TYPE_RE = re.compile(r"^[A-Z][A-Za-z0-9_]{1,47}$")
_RELATION_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,47}$")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_SAFE_REL_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

# SPEC004-aligned + extended secret detection patterns.
_SECRET_KEY_RE = re.compile(
    r"(^|_)(api_?key|access_?key|secret_?key|private_?key|client_?secret|"
    r"secret|token|password|passwd|pwd|bearer|auth_?token|credential)(_|$)",
    re.IGNORECASE,
)
_ALLOWED_SCHEMA_KEYS = frozenset(
    {
        "master_key_source",
        "zero_plaintext_secrets",
        "secrets",
        "credential_refs",
    }
)
_SECRET_VALUE_RE = re.compile(
    r"(sk-ant-[A-Za-z0-9_\-]{8,}|sk-proj-[A-Za-z0-9_\-]{8,}|"
    r"sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{10,}|ghs_[A-Za-z0-9]{10,}|"
    r"gho_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,}|"
    r"AKIA[0-9A-Z]{12,}|pk_live_[A-Za-z0-9]{8,}|sk_live_[A-Za-z0-9]{8,}|"
    r"rk_live_[A-Za-z0-9]{8,}|xox[bpas]-[A-Za-z0-9\-]{8,}|"
    r"aither_sk_[A-Za-z0-9_\-]{8,}|AIza[0-9A-Za-z\-_]{30,}|"
    r"glpat-[A-Za-z0-9\-_]{10,}|"
    r"Bearer\s+[A-Za-z0-9._\-]{16,}|"
    r"-----BEGIN\s+[A-Z ]*PRIVATE KEY-----|"
    r"[a-z][a-z0-9+.\-]*://[^/\s@:]+:[^/\s@]+@)"
)
_PRIVATE_IP_RE = re.compile(
    r"(?<![0-9.])("
    r"100\.(?:6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.\d{1,3}\.\d{1,3}|"
    r"192\.168\.\d{1,3}\.\d{1,3}|"
    r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
    r")(?![0-9.])"
)
_SHELL_INJECTION_RE = re.compile(r"(\$\(|\$\{|`|\n|\r|\x00)")
_PROTECTED_OUT_ROOTS = frozenset(
    {
        "/",
        "/bin",
        "/boot",
        "/dev",
        "/etc",
        "/lib",
        "/lib64",
        "/proc",
        "/root",
        "/run",
        "/sbin",
        "/sys",
        "/usr",
        "/var",
    }
)


class BlueprintError(Exception):
    """Raised on invalid CLI arguments, security refusal, or render failure."""


@dataclasses.dataclass
class ValidationResult:
    target: str
    kind: str
    ok: bool
    errors: list[str] = dataclasses.field(default_factory=list)
    details: dict[str, Any] = dataclasses.field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


@dataclasses.dataclass
class RenderResult:
    out_dir: Path
    tenant: str
    domain: str
    org_name: str
    mode: str
    spec_hash: str
    files: dict[str, Path]
    checksums: dict[str, str]


_AWSPEC_MODULE: Any = None


def load_awspec_engine() -> Any:
    """Dynamically load the repo's canonical `.DEPLOYMENT/standalone/bootc/awspec.py`."""
    global _AWSPEC_MODULE
    if _AWSPEC_MODULE is not None:
        return _AWSPEC_MODULE
    if not DEFAULT_AWSPEC_ENGINE.is_file():
        raise BlueprintError(f"canonical awspec engine missing: {DEFAULT_AWSPEC_ENGINE}")
    spec = importlib.util.spec_from_file_location("core8_awspec_engine", DEFAULT_AWSPEC_ENGINE)
    if spec is None or spec.loader is None:
        raise BlueprintError(f"cannot load awspec engine from {DEFAULT_AWSPEC_ENGINE}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["core8_awspec_engine"] = mod
    spec.loader.exec_module(mod)
    _AWSPEC_MODULE = mod
    return mod


def load_yaml_mapping(path: Path) -> dict[str, Any]:
    """Read a YAML file safely and enforce that the root document is a mapping."""
    p = Path(path)
    if not p.is_file():
        raise BlueprintError(f"file does not exist: {p}")
    try:
        raw = p.read_text(encoding="utf-8")
    except OSError as exc:
        raise BlueprintError(f"cannot read {p}: {exc}") from exc
    try:
        doc = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise BlueprintError(f"invalid YAML in {p}: {exc}") from exc
    if not isinstance(doc, dict):
        raise BlueprintError(f"{p}: top-level YAML document must be a mapping")
    return doc


# ─── Input sanitization & secret hygiene ─────────────────────────────────────


def sanitize_tenant_slug(slug: str) -> str:
    if not isinstance(slug, str) or "\x00" in slug or "/" in slug or "\\" in slug or ".." in slug:
        raise BlueprintError(f"invalid --tenant slug {slug!r}: path/control characters forbidden")
    s = slug.strip()
    if not _SLUG_RE.match(s):
        raise BlueprintError(
            f"invalid --tenant slug {slug!r}: must match {_SLUG_RE.pattern} "
            "(2-48 lowercase alphanumeric/hyphen chars starting with a letter)"
        )
    return s


def sanitize_domain(domain: str) -> str:
    if (
        not isinstance(domain, str)
        or "\x00" in domain
        or "/" in domain
        or "\\" in domain
        or ".." in domain
        or "@" in domain
        or ":" in domain
    ):
        raise BlueprintError(f"invalid --domain {domain!r}: must be a bare DNS domain name")
    d = domain.strip().lower()
    if len(d) > 253 or not _DOMAIN_RE.match(d):
        raise BlueprintError(
            f"invalid --domain {domain!r}: must be a valid lowercase hostname/domain "
            "(e.g. acme.local or corp.example.com)"
        )
    return d


def sanitize_org_name(name: str) -> str:
    if not isinstance(name, str):
        raise BlueprintError("invalid --name: must be a string")
    if _SHELL_INJECTION_RE.search(name):
        raise BlueprintError("invalid --name: control characters or shell expansions are forbidden")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise BlueprintError("invalid --name: control characters are forbidden")
    cleaned = name.strip()
    if not (1 <= len(cleaned) <= 120):
        raise BlueprintError("invalid --name: length must be 1..120 characters")
    if _SECRET_VALUE_RE.search(cleaned):
        raise BlueprintError("invalid --name: looks like a credential/secret value")
    return cleaned


def sanitize_out_dir(out_dir: str | Path) -> Path:
    raw = str(out_dir)
    if not raw.strip() or "\x00" in raw:
        raise BlueprintError("invalid --out directory: empty or contains NUL")
    if any(part == ".." for part in Path(raw).parts):
        raise BlueprintError(f"invalid --out directory {raw!r}: '..' traversal segments forbidden")
    resolved = Path(raw).expanduser().resolve()
    if str(resolved) in _PROTECTED_OUT_ROOTS:
        raise BlueprintError(f"refusing to write bundle into protected system root: {resolved}")
    return resolved


def validate_relative_safe_path(rel_path: Any, field: str) -> list[str]:
    if not isinstance(rel_path, str) or not rel_path.strip():
        return [f"{field}: must be a non-empty relative path"]
    if "\x00" in rel_path or "\\" in rel_path or rel_path.startswith("/") or ":" in rel_path:
        return [f"{field}: {rel_path!r} must be a safe relative POSIX path"]
    parts = rel_path.split("/")
    for seg in parts:
        if seg in ("", ".", "..") or not _SAFE_REL_SEGMENT_RE.match(seg):
            return [f"{field}: unsafe path segment {seg!r} in {rel_path!r}"]
    return []


def scan_tree_for_secrets(obj: Any, path: str = "$") -> list[str]:
    """Recursively scan parsed YAML/JSON data for plaintext secrets or private fleet IPs."""
    errs: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            ks = str(k)
            child_path = f"{path}.{ks}"
            if ks not in _ALLOWED_SCHEMA_KEYS and _SECRET_KEY_RE.search(ks):
                if isinstance(v, str) and v.startswith("vault://"):
                    pass
                else:
                    errs.append(
                        f"SECRET {child_path}: secret-named field must not carry plaintext values "
                        "(use awseal vault:// references only)"
                    )
            if ks == "credential_refs":
                if not isinstance(v, list):
                    errs.append(f"SECRET {child_path}: credential_refs must be a list")
                else:
                    for idx, item in enumerate(v):
                        if not isinstance(item, str) or not item.startswith("vault://"):
                            errs.append(
                                f"SECRET {child_path}[{idx}]: must be a vault:// reference, "
                                "never a raw credential"
                            )
                        elif _SECRET_VALUE_RE.search(item):
                            errs.append(
                                f"SECRET {child_path}[{idx}]: credential_ref looks like a raw secret"
                            )
            errs.extend(scan_tree_for_secrets(v, child_path))
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            errs.extend(scan_tree_for_secrets(item, f"{path}[{i}]"))
    elif isinstance(obj, str):
        if _SECRET_VALUE_RE.search(obj):
            errs.append(f"SECRET {path}: string value matches a credential/key pattern")
        if _PRIVATE_IP_RE.search(obj):
            errs.append(
                f"SPEC002 {path}: non-loopback private IP literal found; "
                "host IPs belong in site layers, never reusable blueprints"
            )
    return errs


def scan_text_for_secrets(text: str, label: str) -> list[str]:
    errs: list[str] = []
    if _SECRET_VALUE_RE.search(text):
        errs.append(f"SECRET {label}: rendered output contains a secret/key-shaped pattern")
    if _PRIVATE_IP_RE.search(text):
        errs.append(f"SPEC002 {label}: rendered output contains a non-loopback private IP")
    return errs


def _is_non_loopback_ip(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return not ip.is_loopback


def validate_loopback_url(url: Any, field: str, expected_port: int | None = None) -> list[str]:
    if not isinstance(url, str) or not url:
        return [f"{field}: missing loopback URL"]
    parsed = urlparse(url)
    errs: list[str] = []
    if parsed.scheme not in ("http", "https"):
        errs.append(f"{field}: URL scheme must be http or https, got {parsed.scheme!r}")
    if parsed.username or parsed.password:
        errs.append(f"SECRET {field}: URL must not embed credentials/userinfo")
    if parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        errs.append(f"SPEC002 {field}: expected loopback host, got {parsed.hostname!r}")
    if parsed.port is None:
        errs.append(f"{field}: URL must specify an explicit port")
    elif expected_port is not None and parsed.port != expected_port:
        errs.append(f"{field}: expected port {expected_port}, got {parsed.port}")
    return errs


# ─── Validators ──────────────────────────────────────────────────────────────


def validate_aitherspec(spec_path: Path, require_core8: bool = True) -> ValidationResult:
    """Validate an `aitherspec/v1` product spec via awspec.schema.json + awspec.py + Core-8 rules."""
    p = Path(spec_path)
    errors: list[str] = []
    details: dict[str, Any] = {}
    try:
        doc = load_yaml_mapping(p)
        eng = load_awspec_engine()
        schema = eng.load_schema(DEFAULT_AWSPEC_SCHEMA)
    except BlueprintError as exc:
        return ValidationResult(str(p), "aitherspec/v1", False, [str(exc)])

    if doc.get("schema") != AITHERSPEC_SCHEMA_ID:
        errors.append(f"schema must be {AITHERSPEC_SCHEMA_ID!r}, got {doc.get('schema')!r}")
    if doc.get("layer") != "product":
        errors.append(f"layer must be 'product', got {doc.get('layer')!r}")

    for serr in eng.validate_schema(doc, schema):
        errors.append(f"SPEC001 {serr}")

    # SPEC002: no non-loopback IP hosts in product layer nodes.
    for node_name, node_cfg in (doc.get("nodes") or {}).items():
        host = str((node_cfg or {}).get("host", ""))
        if _is_non_loopback_ip(host):
            errors.append(f"SPEC002 nodes.{node_name}.host={host!r} is a non-loopback IP")

    # Secrets contract.
    secrets_cfg = doc.get("secrets") or {}
    if secrets_cfg.get("master_key_source") != "sealed-file":
        errors.append(
            f"secrets.master_key_source must be 'sealed-file', "
            f"got {secrets_cfg.get('master_key_source')!r}"
        )

    errors.extend(scan_tree_for_secrets(doc))

    # Resolve & render through canonical awspec engine.
    try:
        layers = [
            (str(DEFAULT_AWSPEC_BASE), eng.load_file(DEFAULT_AWSPEC_BASE)),
            (str(DEFAULT_AWSPEC_ALIASES), eng.load_file(DEFAULT_AWSPEC_ALIASES)),
            (str(p), doc),
            (str(DEFAULT_AWSPEC_SITE), eng.load_file(DEFAULT_AWSPEC_SITE)),
        ]
        resolved = eng.resolve(layers, schema=schema)
        for rule, msg in resolved.problems:
            errors.append(f"{rule} {msg}")
        if not resolved.problems:
            rendered = eng.render(resolved)
            details["spec_hash"] = resolved.hash
            details["rendered_outputs"] = sorted(rendered.keys())
    except Exception as exc:  # noqa: BLE001 — surface awspec SpecError/CannotJudgeError cleanly
        errors.append(f"awspec resolve/render failed: {exc}")

    product = doc.get("product") or {}
    details["product_name"] = product.get("name")
    details["mode"] = product.get("mode")

    if require_core8:
        if product.get("mode") != "appliance":
            errors.append(f"product.mode must be 'appliance', got {product.get('mode')!r}")
        locked = set(product.get("locked") or [])
        for req_lock in ("tls", "secrets"):
            if req_lock not in locked:
                errors.append(f"product.locked must include {req_lock!r}")
        if (doc.get("posture") or {}).get("locked"):
            for req_lock in ("air_gap", "posture"):
                if req_lock not in locked:
                    errors.append(
                        f"air-gap locked spec must include {req_lock!r} in product.locked"
                    )

        packs = set(product.get("packs") or [])
        for pillar in CORE8_PILLARS:
            pack_id = f"pillar.{pillar['id']}"
            if pack_id not in packs:
                errors.append(f"product.packs missing required pillar pack {pack_id!r}")
        for fpack in REQUIRED_FABRIC_PACKS:
            if fpack not in packs:
                errors.append(f"product.packs missing required fabric pack {fpack!r}")

        endpoints = doc.get("endpoints") or {}
        for svc in ALL_REQUIRED_ENDPOINTS:
            role = svc["id"]
            ep = endpoints.get(role)
            if not isinstance(ep, dict):
                errors.append(f"endpoints.{role} is missing")
                continue
            errors.extend(validate_loopback_url(ep.get("url"), f"endpoints.{role}.url", svc["port"]))

        # Verify outputs declare core8.env + fabric/audit/rbac/cloud_link metadata.
        outputs = doc.get("outputs") or []
        core8_out = next(
            (o for o in outputs if isinstance(o, dict) and o.get("file") == "core8.env"),
            None,
        )
        if core8_out is None:
            errors.append("outputs must declare an env output writing 'core8.env'")
        else:
            vals = core8_out.get("values") or {}
            cloud_link = str(vals.get("AITHER_CLOUD_LINK", ""))
            if cloud_link not in VALID_CLOUD_LINKS:
                errors.append(
                    f"outputs[core8.env].values.AITHER_CLOUD_LINK must be one of "
                    f"{VALID_CLOUD_LINKS}, got {cloud_link!r}"
                )
            sync_fabric = {
                x.strip() for x in str(vals.get("AITHER_SYNC_FABRIC", "")).split(",") if x.strip()
            }
            for eng_name in REQUIRED_FABRIC_ENGINES:
                if eng_name not in sync_fabric:
                    errors.append(f"AITHER_SYNC_FABRIC missing {eng_name!r}")
            if vals.get("AITHER_AUDIT_ENGINE") != "awdit":
                errors.append("AITHER_AUDIT_ENGINE must be 'awdit'")
            if vals.get("AITHER_ACCESS_CONTROL") != "awbac":
                errors.append("AITHER_ACCESS_CONTROL must be 'awbac'")
            if not vals.get("AITHER_VAULT_SEAL_MODE"):
                errors.append("AITHER_VAULT_SEAL_MODE must be declared")

        details["pillars_verified"] = [p["id"] for p in CORE8_PILLARS]

    return ValidationResult(str(p), "aitherspec/v1", not errors, errors, details)


def validate_brain_pack(pack_path: Path) -> ValidationResult:
    """Validate a tenant Company Brain & Ontology Pack (`aither-company-brain/v1`)."""
    p = Path(pack_path)
    errors: list[str] = []
    details: dict[str, Any] = {}
    try:
        doc = load_yaml_mapping(p)
    except BlueprintError as exc:
        return ValidationResult(str(p), BRAIN_PACK_SCHEMA_ID, False, [str(exc)])

    if doc.get("schema") != BRAIN_PACK_SCHEMA_ID:
        errors.append(f"schema must be {BRAIN_PACK_SCHEMA_ID!r}, got {doc.get('schema')!r}")

    extends = doc.get("extends")
    if not isinstance(extends, str) or not extends.strip():
        errors.append("extends must reference the base Core-8 product spec filename")
    else:
        errors.extend(validate_relative_safe_path(extends, "extends"))

    # org
    org = doc.get("org")
    if not isinstance(org, dict):
        errors.append("org must be a mapping")
        org = {}
    else:
        for fn, key in (
            (sanitize_tenant_slug, "slug"),
            (sanitize_domain, "domain"),
            (sanitize_org_name, "name"),
        ):
            try:
                fn(org.get(key))  # type: ignore[arg-type]
            except BlueprintError as exc:
                errors.append(f"org.{key}: {exc}")
        hostname = org.get("appliance_hostname")
        if not isinstance(hostname, str) or not _HOSTNAME_RE.match(hostname):
            errors.append(f"org.appliance_hostname {hostname!r} must be a valid lowercase hostname")
        details["org_slug"] = org.get("slug")
        details["org_domain"] = org.get("domain")

    # deployment
    dep = doc.get("deployment")
    if not isinstance(dep, dict):
        errors.append("deployment must be a mapping")
        dep = {}
    else:
        mode = dep.get("mode")
        if mode not in VALID_MODES:
            errors.append(f"deployment.mode must be one of {VALID_MODES}, got {mode!r}")
        cloud_link = dep.get("cloud_link")
        if cloud_link not in VALID_CLOUD_LINKS:
            errors.append(
                f"deployment.cloud_link must be one of {VALID_CLOUD_LINKS}, got {cloud_link!r}"
            )
        inf = dep.get("inference") or {}
        if not isinstance(inf, dict):
            errors.append("deployment.inference must be a mapping")
            inf = {}
        byok = inf.get("hybrid_byok") or {}
        if not isinstance(byok, dict):
            errors.append("deployment.inference.hybrid_byok must be a mapping")
            byok = {}
        daily_cap = byok.get("spend_cap_usd_daily", 0)
        monthly_cap = byok.get("spend_cap_usd_monthly", 0)
        if isinstance(daily_cap, bool) or not isinstance(daily_cap, (int, float)) or daily_cap < 0:
            errors.append("deployment.inference.hybrid_byok.spend_cap_usd_daily must be >= 0")
        if (
            isinstance(monthly_cap, bool)
            or not isinstance(monthly_cap, (int, float))
            or monthly_cap < 0
        ):
            errors.append("deployment.inference.hybrid_byok.spend_cap_usd_monthly must be >= 0")
        if mode == "air-gap":
            if byok.get("enabled") is not False:
                errors.append("air-gap deployment must set hybrid_byok.enabled=false")
            if daily_cap != 0 or monthly_cap != 0:
                errors.append("air-gap deployment must set hybrid spend caps to 0")
        elif mode == "hybrid":
            if byok.get("vault_provider") != "sealed-file":
                errors.append("hybrid deployment must set hybrid_byok.vault_provider='sealed-file'")
            if (
                not isinstance(daily_cap, bool)
                and isinstance(daily_cap, (int, float))
                and daily_cap <= 0
            ):
                errors.append("hybrid deployment must set spend_cap_usd_daily > 0")
            if (
                not isinstance(daily_cap, bool)
                and not isinstance(monthly_cap, bool)
                and isinstance(daily_cap, (int, float))
                and isinstance(monthly_cap, (int, float))
                and monthly_cap < daily_cap
            ):
                errors.append(
                    "hybrid deployment must set spend_cap_usd_monthly >= spend_cap_usd_daily"
                )

        companions = dep.get("companion_services") or {}
        if not isinstance(companions, dict):
            errors.append("deployment.companion_services must be a mapping")
        else:
            for cid, ccfg in companions.items():
                if not isinstance(ccfg, dict):
                    errors.append(f"deployment.companion_services.{cid} must be a mapping")
                    continue
                port = ccfg.get("port")
                exp_port = port if isinstance(port, int) and not isinstance(port, bool) else None
                errors.extend(
                    validate_loopback_url(
                        ccfg.get("url"),
                        f"deployment.companion_services.{cid}.url",
                        exp_port,
                    )
                )
        details["mode"] = mode

    # ontology
    ont = doc.get("ontology")
    declared_entities: set[str] = set()
    if not isinstance(ont, dict):
        errors.append("ontology must be a mapping")
    else:
        engines = set(ont.get("engines") or [])
        for req_eng in REQUIRED_BRAIN_ENGINES:
            if req_eng not in engines:
                errors.append(f"ontology.engines missing required engine {req_eng!r}")

        entities = ont.get("entities")
        if not isinstance(entities, list) or not entities:
            errors.append("ontology.entities must be a non-empty list")
        else:
            for idx, ent in enumerate(entities):
                if not isinstance(ent, dict):
                    errors.append(f"ontology.entities[{idx}] must be a mapping")
                    continue
                etype = ent.get("type")
                if not isinstance(etype, str) or not _ENTITY_TYPE_RE.match(etype):
                    errors.append(f"ontology.entities[{idx}].type {etype!r} is invalid")
                    continue
                if etype in declared_entities:
                    errors.append(f"ontology.entities duplicate entity type {etype!r}")
                declared_entities.add(etype)
                attrs = ent.get("attributes")
                if not isinstance(attrs, list) or not attrs:
                    errors.append(f"ontology.entities[{idx}] ({etype}) must list attributes")
            for req_ent in REQUIRED_ONTOLOGY_ENTITIES:
                if req_ent not in declared_entities:
                    errors.append(f"ontology.entities missing core entity type {req_ent!r}")

        relations = ont.get("relations")
        if not isinstance(relations, list) or not relations:
            errors.append("ontology.relations must be a non-empty list")
        else:
            for idx, rel in enumerate(relations):
                if not isinstance(rel, dict):
                    errors.append(f"ontology.relations[{idx}] must be a mapping")
                    continue
                rname = rel.get("name")
                if not isinstance(rname, str) or not _RELATION_NAME_RE.match(rname):
                    errors.append(f"ontology.relations[{idx}].name {rname!r} is invalid")
                src = rel.get("from")
                dst = rel.get("to")
                if src not in declared_entities:
                    errors.append(
                        f"ontology.relations[{idx}] ({rname}): 'from' entity {src!r} not declared"
                    )
                if dst not in declared_entities:
                    errors.append(
                        f"ontology.relations[{idx}] ({rname}): 'to' entity {dst!r} not declared"
                    )

        seed_paths = ont.get("seed_paths")
        if not isinstance(seed_paths, list) or not seed_paths:
            errors.append("ontology.seed_paths must be a non-empty list")
        else:
            for idx, sp in enumerate(seed_paths):
                errors.extend(validate_relative_safe_path(sp, f"ontology.seed_paths[{idx}]"))

        details["entity_count"] = len(declared_entities)
        details["relation_count"] = len(relations) if isinstance(relations, list) else 0

    # policies (validate early so role names are available to cross-check drives/rooms/notebooks)
    policies = doc.get("policies")
    declared_roles: set[str] = set()
    if not isinstance(policies, dict):
        errors.append("policies must be a mapping")
        policies = {}
    else:
        ac = policies.get("access_control") or {}
        if not isinstance(ac, dict):
            errors.append("policies.access_control must be a mapping")
        else:
            if ac.get("engine") != "awbac":
                errors.append(f"policies.access_control.engine must be 'awbac', got {ac.get('engine')!r}")
            roles_map = ac.get("roles")
            if not isinstance(roles_map, dict) or not roles_map:
                errors.append("policies.access_control.roles must be a non-empty mapping")
            else:
                declared_roles = set(roles_map.keys())
                if ac.get("default_role") not in declared_roles:
                    errors.append(
                        f"policies.access_control.default_role {ac.get('default_role')!r} "
                        "must exist in policies.access_control.roles"
                    )

        audit = policies.get("audit") or {}
        if not isinstance(audit, dict):
            errors.append("policies.audit must be a mapping")
        else:
            if audit.get("engine") != "awdit":
                errors.append(f"policies.audit.engine must be 'awdit', got {audit.get('engine')!r}")
            if audit.get("hash_chained") is not True:
                errors.append("policies.audit.hash_chained must be true")
            ret = audit.get("retention_days")
            if isinstance(ret, bool) or not isinstance(ret, int) or ret < 30:
                errors.append("policies.audit.retention_days must be an integer >= 30")

        sync = policies.get("sync_fabric") or {}
        if not isinstance(sync, dict):
            errors.append("policies.sync_fabric must be a mapping")
        else:
            s_eng = set(sync.get("engines") or [])
            for req_eng in REQUIRED_FABRIC_ENGINES:
                if req_eng not in s_eng:
                    errors.append(f"policies.sync_fabric.engines missing {req_eng!r}")
            if sync.get("seal_required") is not True:
                errors.append("policies.sync_fabric.seal_required must be true")

        inf_pol = policies.get("inference") or {}
        if not isinstance(inf_pol, dict):
            errors.append("policies.inference must be a mapping")
        else:
            if dep.get("mode") == "air-gap" and inf_pol.get("allow_cloud_egress") is not False:
                errors.append("air-gap pack must set policies.inference.allow_cloud_egress=false")
            if inf_pol.get("outbound_mail_requires_approval") is not True:
                errors.append("policies.inference.outbound_mail_requires_approval must be true")

        gov = policies.get("data_governance") or {}
        if not isinstance(gov, dict):
            errors.append("policies.data_governance must be a mapping")
        else:
            if gov.get("zero_plaintext_secrets") is not True:
                errors.append("policies.data_governance.zero_plaintext_secrets must be true")
            if gov.get("master_key_source") != "sealed-file":
                errors.append("policies.data_governance.master_key_source must be 'sealed-file'")

    # agents
    agents = doc.get("agents")
    declared_agents: set[str] = set()
    if not isinstance(agents, list) or not agents:
        errors.append("agents must be a non-empty list")
    else:
        for idx, ag in enumerate(agents):
            if not isinstance(ag, dict):
                errors.append(f"agents[{idx}] must be a mapping")
                continue
            aid = ag.get("id")
            if not isinstance(aid, str) or not _ID_RE.match(aid):
                errors.append(f"agents[{idx}].id {aid!r} is invalid")
            else:
                declared_agents.add(aid)
            if not ag.get("awbac_scope"):
                errors.append(f"agents[{idx}] ({aid}) must declare awbac_scope")
            if ag.get("outbound_approval_required") is not True:
                errors.append(
                    f"agents[{idx}] ({aid}) must set outbound_approval_required=true"
                )

    # seed_notebooks
    notebooks = doc.get("seed_notebooks")
    if not isinstance(notebooks, list) or not notebooks:
        errors.append("seed_notebooks must be a non-empty list")
    else:
        for idx, nb in enumerate(notebooks):
            if not isinstance(nb, dict):
                errors.append(f"seed_notebooks[{idx}] must be a mapping")
                continue
            if not isinstance(nb.get("id"), str) or not _ID_RE.match(nb["id"]):
                errors.append(f"seed_notebooks[{idx}].id is invalid")
            errors.extend(
                validate_relative_safe_path(nb.get("seed_path"), f"seed_notebooks[{idx}].seed_path")
            )
            acl_role = nb.get("default_acl_role")
            if declared_roles and acl_role not in declared_roles:
                errors.append(
                    f"seed_notebooks[{idx}].default_acl_role {acl_role!r} not in awbac roles"
                )

    # shared_drives
    drives = doc.get("shared_drives")
    if not isinstance(drives, list) or not drives:
        errors.append("shared_drives must be a non-empty list")
    else:
        for idx, drv in enumerate(drives):
            if not isinstance(drv, dict):
                errors.append(f"shared_drives[{idx}] must be a mapping")
                continue
            if not isinstance(drv.get("id"), str) or not _ID_RE.match(drv["id"]):
                errors.append(f"shared_drives[{idx}].id is invalid")
            errors.extend(
                validate_relative_safe_path(
                    drv.get("mount_subpath"), f"shared_drives[{idx}].mount_subpath"
                )
            )
            if drv.get("encryption") != "awseal":
                errors.append(f"shared_drives[{idx}].encryption must be 'awseal'")
            for role_field in ("read_roles", "write_roles"):
                rlist = drv.get(role_field)
                if not isinstance(rlist, list) or not rlist:
                    errors.append(f"shared_drives[{idx}].{role_field} must be a non-empty list")
                elif declared_roles:
                    for rname in rlist:
                        if rname not in declared_roles:
                            errors.append(
                                f"shared_drives[{idx}].{role_field} references unknown role {rname!r}"
                            )

    # rooms
    rooms = doc.get("rooms")
    if not isinstance(rooms, list) or not rooms:
        errors.append("rooms must be a non-empty list")
    else:
        for idx, rm in enumerate(rooms):
            if not isinstance(rm, dict):
                errors.append(f"rooms[{idx}] must be a mapping")
                continue
            if not isinstance(rm.get("id"), str) or not _ID_RE.match(rm["id"]):
                errors.append(f"rooms[{idx}].id is invalid")
            if declared_roles:
                for rname in rm.get("allowed_roles") or []:
                    if rname not in declared_roles:
                        errors.append(f"rooms[{idx}].allowed_roles references unknown role {rname!r}")
            for aid in rm.get("agents") or []:
                if aid not in declared_agents:
                    errors.append(f"rooms[{idx}].agents references undeclared agent {aid!r}")

    # Secret & private-IP hygiene across entire pack.
    errors.extend(scan_tree_for_secrets(doc))

    return ValidationResult(str(p), BRAIN_PACK_SCHEMA_ID, not errors, errors, details)


def validate_pair(spec_path: Path, pack_path: Path) -> list[ValidationResult]:
    """Validate an `aitherspec/v1` product spec together with a Company Brain Pack."""
    spec_res = validate_aitherspec(spec_path, require_core8=True)
    pack_res = validate_brain_pack(pack_path)
    if spec_res.ok and pack_res.ok:
        spec_doc = load_yaml_mapping(spec_path)
        pack_doc = load_yaml_mapping(pack_path)
        locked = set((spec_doc.get("product") or {}).get("locked") or [])
        spec_air_gap = bool((spec_doc.get("air_gap") or {}).get("enabled", True))
        pack_mode = (pack_doc.get("deployment") or {}).get("mode")
        if "air_gap" in locked and spec_air_gap and pack_mode != "air-gap":
            pack_res.errors.append(
                "pair mismatch: product spec locks air_gap=true, "
                f"cannot combine with brain pack mode={pack_mode!r}"
            )
            pack_res.ok = False
    return [spec_res, pack_res]


def validate_auto(path: Path) -> ValidationResult:
    """Auto-detect schema of a single YAML file and run the matching validator."""
    p = Path(path)
    try:
        doc = load_yaml_mapping(p)
    except BlueprintError as exc:
        return ValidationResult(str(p), "unknown", False, [str(exc)])
    schema = doc.get("schema")
    if schema == AITHERSPEC_SCHEMA_ID:
        pname = str((doc.get("product") or {}).get("name", ""))
        require_core8 = pname != "gargbot"
        return validate_aitherspec(p, require_core8=require_core8)
    if schema == BRAIN_PACK_SCHEMA_ID:
        return validate_brain_pack(p)
    return ValidationResult(
        str(p),
        str(schema or "unknown"),
        False,
        [f"unrecognized schema {schema!r}; expected {AITHERSPEC_SCHEMA_ID!r} or {BRAIN_PACK_SCHEMA_ID!r}"],
    )


def validate_repo_defaults() -> list[ValidationResult]:
    """Validate all canonical Core-8 blueprint & Gargbot parity specs in bootc/."""
    results: list[ValidationResult] = []
    results.extend(validate_pair(DEFAULT_CORE8_SPEC, DEFAULT_BRAIN_TEMPLATE))
    results.append(validate_brain_pack(DEFAULT_GARG_BLUEPRINT))
    results.append(validate_aitherspec(DEFAULT_GARGBOT_SPEC, require_core8=False))
    return results


# ─── Renderer ────────────────────────────────────────────────────────────────


def _format_usd(val: float) -> str:
    if float(val).is_integer():
        return str(int(val))
    return f"{val:.2f}"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_write_under(out_dir: Path, filename: str, content: str) -> Path:
    dest = (out_dir / filename).resolve()
    root = out_dir.resolve()
    if dest.parent != root:
        raise BlueprintError(f"refusing to write outside bundle directory: {dest}")
    dest.write_text(content, encoding="utf-8", newline="\n")
    return dest


def _build_readme(
    *,
    org_name: str,
    tenant: str,
    domain: str,
    mode: str,
    cloud_link: str,
    spec_hash: str,
    daily_cap: float,
    monthly_cap: float,
    pillars: Sequence[dict[str, Any]],
    native_ai: Sequence[dict[str, Any]],
    companions: Sequence[dict[str, Any]],
) -> str:
    lines: list[str] = [
        f"# {org_name} — Core-8 Enterprise Appliance Bundle",
        "",
        f"- **Tenant slug:** `{tenant}`",
        f"- **Appliance domain:** `{domain}`",
        f"- **Posture mode:** `{mode}` (`{'locked air-gap ($0 cloud inference)' if mode == 'air-gap' else f'hybrid BYOK/Fusion (vault-ref only; hard caps ${_format_usd(daily_cap)}/day, ${_format_usd(monthly_cap)}/mo)'}`)",
        f"- **Cloud link:** `{cloud_link}`",
        "- **Vault root:** `sealed-file` (`awseal`, zero plaintext secrets)",
        f"- **Resolved spec hash:** `{spec_hash}`",
        "",
        "## Bundle Artifacts",
        "",
        "| File | Purpose |",
        "| --- | --- |",
        "| `aitherspec.yaml` | Tenant `aitherspec/v1` product layer (validated by `awspec.py`) |",
        "| `company-brain.yaml` | Swappable Company Brain & Ontology Pack (`aither-company-brain/v1`) |",
        "| `core8.env` | Systemd/shell-safe environment file (zero secrets, SPEC004 verified) |",
        "| `services-manifest.json` | Machine-readable Core-8 service topology and SHA-256 artifact checksums |",
        "| `README.md` | Turnkey operator deployment and verification guide |",
        "",
        "## Core-8 Pillars & Native AI Endpoints (Loopback-Only)",
        "",
        "| Role | Service | Unit | Loopback URL | Health |",
        "| --- | --- | --- | --- | --- |",
    ]
    for svc in list(pillars) + list(native_ai) + list(companions):
        lines.append(
            f"| `{svc['id']}` | {svc['service_name']} | `{svc['systemd_unit']}` "
            f"| `{svc['url']}` | `{svc['health_path']}` |"
        )
    lines.extend(
        [
            "",
            "## First-Boot & Security Checklist",
            "",
            "1. Provision the `awseal` sealed-file vault root on the appliance host (never store plaintext keys in YAML or `.env` files).",
            "2. Copy `aitherspec.yaml` into `/etc/aither/spec.d/20-product-core8.yaml` and `company-brain.yaml` into `/etc/aither/core8/company-brain.yaml`.",
            "3. Verify sync fabric (`awnest` + `awshare` + `awseal`), immutable audit trail (`awdit`), and role scopes (`awbac`).",
            "4. To evolve ontology entities, seed notebooks, shared drives, or rooms, edit `company-brain.yaml` and re-run `core8_enterprise_blueprint.py render`.",
            "",
        ]
    )
    return "\n".join(lines)


def render_enterprise_bundle(
    *,
    tenant: str,
    domain: str,
    org_name: str,
    mode: str,
    out_dir: str | Path,
    spec_path: Path = DEFAULT_CORE8_SPEC,
    brain_pack_path: Path = DEFAULT_BRAIN_TEMPLATE,
    daily_cap_usd: float | None = None,
    monthly_cap_usd: float | None = None,
    cloud_link: str | None = None,
) -> RenderResult:
    """Render a verified, zero-secret Core-8 Enterprise deployment bundle into `out_dir`."""
    clean_slug = sanitize_tenant_slug(tenant)
    clean_domain = sanitize_domain(domain)
    clean_name = sanitize_org_name(org_name)
    if mode not in VALID_MODES:
        raise BlueprintError(f"invalid --mode {mode!r}: must be one of {VALID_MODES}")
    clean_out = sanitize_out_dir(out_dir)

    if cloud_link is not None and cloud_link not in VALID_CLOUD_LINKS:
        raise BlueprintError(
            f"invalid --cloud-link {cloud_link!r}: must be one of {VALID_CLOUD_LINKS}"
        )

    # Validate spend cap policy before rendering.
    if mode == "air-gap":
        if daily_cap_usd not in (None, 0, 0.0) or monthly_cap_usd not in (None, 0, 0.0):
            raise BlueprintError("air-gap mode forbids nonzero spend caps (--daily-cap/--monthly-cap must be 0)")
        eff_daily = 0.0
        eff_monthly = 0.0
    else:
        eff_daily = 25.0 if daily_cap_usd is None else float(daily_cap_usd)
        eff_monthly = 250.0 if monthly_cap_usd is None else float(monthly_cap_usd)
        if not math.isfinite(eff_daily) or not math.isfinite(eff_monthly):
            raise BlueprintError("spend caps must be finite numbers")
        if eff_daily <= 0:
            raise BlueprintError("hybrid mode requires --daily-cap > 0")
        if eff_monthly < eff_daily:
            raise BlueprintError("hybrid mode requires --monthly-cap >= --daily-cap")

    # Validate source templates first.
    src_spec_res = validate_aitherspec(spec_path, require_core8=True)
    if not src_spec_res.ok:
        raise BlueprintError(f"base product spec invalid: {'; '.join(src_spec_res.errors)}")
    src_pack_res = validate_brain_pack(brain_pack_path)
    if not src_pack_res.ok:
        raise BlueprintError(f"source brain pack invalid: {'; '.join(src_pack_res.errors)}")

    base_spec = load_yaml_mapping(spec_path)
    base_pack = load_yaml_mapping(brain_pack_path)

    eff_cloud_link = cloud_link or str(
        (base_pack.get("deployment") or {}).get("cloud_link") or "optional"
    )
    if eff_cloud_link not in VALID_CLOUD_LINKS:
        eff_cloud_link = "optional"

    # Build tenant aitherspec/v1 document (strictly compliant with awspec.schema.json).
    rendered_spec = copy.deepcopy(base_spec)
    rendered_spec["domain"] = clean_domain
    rendered_spec["description"] = (
        f"Core-8 Enterprise Appliance spec for {clean_name} ({clean_slug}.{clean_domain}) "
        f"in {mode} posture."
    )
    rendered_spec["product"]["name"] = f"core8-enterprise-{clean_slug}"
    if mode == "air-gap":
        rendered_spec["product"]["locked"] = ["tls", "air_gap", "secrets", "posture"]
        rendered_spec["posture"] = {"name": "air-gap", "locked": True}
        rendered_spec["air_gap"] = {"enabled": True, "cloud_fallback": False}
        byok_mode = "disabled"
    else:
        rendered_spec["product"]["locked"] = ["tls", "secrets"]
        rendered_spec["posture"] = {"name": "hybrid", "locked": False}
        rendered_spec["air_gap"] = {"enabled": False, "cloud_fallback": True}
        byok_mode = "vault-ref"

    rendered_spec["secrets"] = {"master_key_source": "sealed-file"}
    for out_cfg in rendered_spec.get("outputs") or []:
        if isinstance(out_cfg, dict) and out_cfg.get("file") == "core8.env":
            vals = out_cfg.setdefault("values", {})
            vals["AITHER_TENANT_SLUG"] = clean_slug
            vals["AITHER_ORG_NAME"] = clean_name
            vals["AITHER_CLOUD_LINK"] = eff_cloud_link
            vals["AITHER_HYBRID_BYOK_MODE"] = byok_mode
            vals["AITHER_HYBRID_SPEND_CAP_USD_DAILY"] = _format_usd(eff_daily)
            vals["AITHER_HYBRID_SPEND_CAP_USD_MONTHLY"] = _format_usd(eff_monthly)

    # Build tenant Company Brain & Ontology Pack.
    rendered_pack = copy.deepcopy(base_pack)
    rendered_pack["org"]["slug"] = clean_slug
    rendered_pack["org"]["name"] = clean_name
    rendered_pack["org"]["domain"] = clean_domain
    if rendered_pack["org"].get("appliance_hostname") in (None, "", "acme-core8-01"):
        rendered_pack["org"]["appliance_hostname"] = f"{clean_slug}-core8-01"
    rendered_pack["deployment"]["mode"] = mode
    rendered_pack["deployment"]["cloud_link"] = eff_cloud_link
    rendered_pack["deployment"]["locked_posture"] = mode == "air-gap"
    byok_cfg = rendered_pack["deployment"]["inference"]["hybrid_byok"]
    byok_cfg["enabled"] = mode == "hybrid"
    byok_cfg["vault_provider"] = "sealed-file"
    byok_cfg["spend_cap_usd_daily"] = eff_daily if not eff_daily.is_integer() else int(eff_daily)
    byok_cfg["spend_cap_usd_monthly"] = (
        eff_monthly if not eff_monthly.is_integer() else int(eff_monthly)
    )
    inf_pol = rendered_pack["policies"]["inference"]
    inf_pol["default_mode"] = mode
    inf_pol["allow_cloud_egress"] = mode == "hybrid"
    inf_pol["hybrid_spend_cap_usd_daily"] = byok_cfg["spend_cap_usd_daily"]
    inf_pol["hybrid_spend_cap_usd_monthly"] = byok_cfg["spend_cap_usd_monthly"]

    # Resolve & render core8.env via canonical awspec engine.
    eng = load_awspec_engine()
    schema = eng.load_schema(DEFAULT_AWSPEC_SCHEMA)
    schema_errs = eng.validate_schema(rendered_spec, schema)
    if schema_errs:
        raise BlueprintError(f"rendered aitherspec schema violation: {'; '.join(schema_errs)}")

    layers = [
        (str(DEFAULT_AWSPEC_BASE), eng.load_file(DEFAULT_AWSPEC_BASE)),
        (str(DEFAULT_AWSPEC_ALIASES), eng.load_file(DEFAULT_AWSPEC_ALIASES)),
        (f"rendered:{clean_slug}/aitherspec.yaml", rendered_spec),
        (str(DEFAULT_AWSPEC_SITE), eng.load_file(DEFAULT_AWSPEC_SITE)),
    ]
    resolved = eng.resolve(layers, schema=schema)
    if resolved.problems:
        joined = "; ".join(f"{r} {m}" for r, m in resolved.problems)
        raise BlueprintError(f"rendered aitherspec resolution failed: {joined}")
    rendered_outputs = eng.render(resolved)
    core8_env_text = rendered_outputs["core8-enterprise"]["content"]
    spec_hash = resolved.hash

    aitherspec_text = (
        f"# GENERATED by core8_enterprise_blueprint.py for tenant {clean_slug} ({mode}).\n"
        + yaml.safe_dump(rendered_spec, sort_keys=False, allow_unicode=False)
    )
    brain_text = (
        f"# GENERATED by core8_enterprise_blueprint.py for tenant {clean_slug} ({mode}).\n"
        + yaml.safe_dump(rendered_pack, sort_keys=False, allow_unicode=False)
    )

    # Assemble services-manifest.json
    endpoints = rendered_spec["endpoints"]
    pillars_list: list[dict[str, Any]] = []
    for pdef in CORE8_PILLARS:
        ep = endpoints[pdef["id"]]
        pillars_list.append(
            {
                "id": pdef["id"],
                "pillar": pdef["pillar"],
                "label": pdef["label"],
                "service_name": pdef["service_name"],
                "systemd_unit": pdef["systemd_unit"],
                "url": ep["url"],
                "port": pdef["port"],
                "kind": ep.get("kind", pdef["kind"]),
                "health_path": pdef["health_path"],
                "loopback_only": True,
                "depends_on": list(pdef["depends_on"]),
            }
        )

    native_ai_list: list[dict[str, Any]] = []
    for ndef in NATIVE_AI_SERVICES:
        ep = endpoints[ndef["id"]]
        entry = {
            "id": ndef["id"],
            "pillar": ndef["pillar"],
            "label": ndef["label"],
            "service_name": ndef["service_name"],
            "systemd_unit": ndef["systemd_unit"],
            "url": ep["url"],
            "port": ndef["port"],
            "kind": ep.get("kind", ndef["kind"]),
            "health_path": ndef["health_path"],
            "loopback_only": True,
            "depends_on": list(ndef["depends_on"]),
        }
        if ep.get("model"):
            entry["model"] = ep["model"]
        native_ai_list.append(entry)

    companion_list: list[dict[str, Any]] = []
    for cid, ccfg in sorted((rendered_pack["deployment"].get("companion_services") or {}).items()):
        companion_list.append(
            {
                "id": cid,
                "pillar": "tenant_addon",
                "label": ccfg.get("service_name", cid),
                "service_name": ccfg.get("service_name", cid),
                "systemd_unit": ccfg.get("systemd_unit", f"{cid}.service"),
                "url": ccfg["url"],
                "port": ccfg["port"],
                "kind": ccfg.get("kind", "addon"),
                "health_path": ccfg.get("health_path", "/health"),
                "loopback_only": True,
                "depends_on": list(ccfg.get("depends_on") or []),
            }
        )

    artifact_checksums = {
        "aitherspec.yaml": _sha256_bytes(aitherspec_text.encode("utf-8")),
        "company-brain.yaml": _sha256_bytes(brain_text.encode("utf-8")),
        "core8.env": _sha256_bytes(core8_env_text.encode("utf-8")),
    }

    manifest_doc: dict[str, Any] = {
        "schema": MANIFEST_SCHEMA_ID,
        "tenant": {
            "slug": clean_slug,
            "name": clean_name,
            "domain": clean_domain,
            "appliance_hostname": rendered_pack["org"]["appliance_hostname"],
            "mode": mode,
            "cloud_link": eff_cloud_link,
            "spec_hash": spec_hash,
        },
        "security": {
            "tls_enabled": True,
            "master_key_source": "sealed-file",
            "zero_plaintext_secrets": True,
            "locked": list(rendered_spec["product"]["locked"]),
            "access_control": "awbac",
            "audit_engine": "awdit",
            "sync_fabric": list(REQUIRED_FABRIC_ENGINES),
        },
        "posture": {
            "mode": mode,
            "locked": mode == "air-gap",
            "air_gap_enabled": mode == "air-gap",
            "cloud_fallback": mode == "hybrid",
            "byok_mode": byok_mode,
            "spend_cap_usd_daily": byok_cfg["spend_cap_usd_daily"],
            "spend_cap_usd_monthly": byok_cfg["spend_cap_usd_monthly"],
            "air_gap_cost_usd": 0,
        },
        "pillars": pillars_list,
        "native_ai": native_ai_list,
        "companion_services": companion_list,
        "brain_pack_summary": {
            "schema": rendered_pack["schema"],
            "entities": [e["type"] for e in rendered_pack["ontology"]["entities"]],
            "relations": [r["name"] for r in rendered_pack["ontology"]["relations"]],
            "seed_notebooks": [n["id"] for n in rendered_pack["seed_notebooks"]],
            "shared_drives": [d["id"] for d in rendered_pack["shared_drives"]],
            "rooms": [r["id"] for r in rendered_pack["rooms"]],
            "agents": [a["id"] for a in rendered_pack["agents"]],
            "awbac_roles": sorted(rendered_pack["policies"]["access_control"]["roles"].keys()),
        },
        "artifacts": {
            name: {"sha256": digest} for name, digest in sorted(artifact_checksums.items())
        },
    }
    manifest_text = json.dumps(manifest_doc, indent=2, sort_keys=False) + "\n"

    readme_text = _build_readme(
        org_name=clean_name,
        tenant=clean_slug,
        domain=clean_domain,
        mode=mode,
        cloud_link=eff_cloud_link,
        spec_hash=spec_hash,
        daily_cap=eff_daily,
        monthly_cap=eff_monthly,
        pillars=pillars_list,
        native_ai=native_ai_list,
        companions=companion_list,
    )

    # Zero-secret hygiene gate across ALL rendered bytes before writing to disk.
    file_payloads = {
        "aitherspec.yaml": aitherspec_text,
        "company-brain.yaml": brain_text,
        "core8.env": core8_env_text,
        "services-manifest.json": manifest_text,
        "README.md": readme_text,
    }
    secret_findings: list[str] = []
    for fname, body in file_payloads.items():
        secret_findings.extend(scan_text_for_secrets(body, fname))
    if secret_findings:
        raise BlueprintError(f"secret hygiene refused render: {'; '.join(secret_findings)}")

    clean_out.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    for fname, body in file_payloads.items():
        written[fname] = _safe_write_under(clean_out, fname, body)

    # Self-verify emitted YAML artifacts from disk before returning success.
    post_results = validate_pair(written["aitherspec.yaml"], written["company-brain.yaml"])
    post_errors = [err for res in post_results for err in res.errors]
    if post_errors:
        raise BlueprintError(f"post-render self-validation failed: {'; '.join(post_errors)}")

    return RenderResult(
        out_dir=clean_out,
        tenant=clean_slug,
        domain=clean_domain,
        org_name=clean_name,
        mode=mode,
        spec_hash=spec_hash,
        files=written,
        checksums=artifact_checksums,
    )


# ─── CLI ─────────────────────────────────────────────────────────────────────


def _print_validation_results(results: Iterable[ValidationResult], as_json: bool) -> int:
    res_list = list(results)
    all_ok = all(r.ok for r in res_list)
    if as_json:
        print(json.dumps({"ok": all_ok, "results": [r.to_dict() for r in res_list]}, indent=2))
    else:
        for r in res_list:
            status = "PASS" if r.ok else "FAIL"
            print(f"[{status}] ({r.kind}) {r.target}")
            for err in r.errors:
                print(f"  - {err}")
        passed = sum(1 for r in res_list if r.ok)
        print(f"core8-blueprint validate: {'OK' if all_ok else 'FAIL'} ({passed}/{len(res_list)} passed)")
    return 0 if all_ok else 1


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="core8_enterprise_blueprint.py",
        description="Core-8 Enterprise Appliance Blueprint validator and turnkey renderer",
    )
    sub = ap.add_subparsers(dest="cmd")

    v = sub.add_parser(
        "validate",
        help="Validate canonical repo specs or explicit <spec> [<brain-pack>]",
    )
    v.add_argument("spec", nargs="?", help="Path to aitherspec/v1 spec or company brain pack")
    v.add_argument("brain_pack", nargs="?", help="Optional Company Brain & Ontology Pack path")
    v.add_argument("--json", action="store_true", help="Emit machine-readable JSON output")

    r = sub.add_parser(
        "render",
        help="Render a verifiable zero-secret Core-8 Enterprise deployment bundle",
    )
    r.add_argument("--tenant", required=True, help="Tenant slug (lowercase, e.g. acme)")
    r.add_argument("--domain", required=True, help="Appliance domain (e.g. acme.local)")
    r.add_argument("--name", required=True, help="Organization display name")
    r.add_argument("--mode", required=True, choices=VALID_MODES, help="air-gap or hybrid")
    r.add_argument("--out", required=True, help="Output directory for rendered bundle")
    r.add_argument(
        "--spec",
        default=str(DEFAULT_CORE8_SPEC),
        help="Base Core-8 aitherspec/v1 product spec",
    )
    r.add_argument(
        "--brain-pack",
        default=str(DEFAULT_BRAIN_TEMPLATE),
        help="Company Brain & Ontology Pack YAML template or tenant file",
    )
    r.add_argument("--daily-cap", type=float, default=None, help="Hybrid daily USD spend cap")
    r.add_argument("--monthly-cap", type=float, default=None, help="Hybrid monthly USD spend cap")
    r.add_argument(
        "--cloud-link",
        choices=VALID_CLOUD_LINKS,
        default=None,
        help="Optional cloud link posture (disabled|optional|enabled)",
    )
    r.add_argument("--json", action="store_true", help="Emit machine-readable JSON output")
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.cmd:
        parser.print_help()
        return 2

    if args.cmd == "validate":
        if args.spec is None and args.brain_pack is None:
            results = validate_repo_defaults()
        elif args.spec is not None and args.brain_pack is None:
            results = [validate_auto(Path(args.spec))]
        else:
            results = validate_pair(Path(args.spec), Path(args.brain_pack))
        return _print_validation_results(results, args.json)

    if args.cmd == "render":
        try:
            res = render_enterprise_bundle(
                tenant=args.tenant,
                domain=args.domain,
                org_name=args.name,
                mode=args.mode,
                out_dir=args.out,
                spec_path=Path(args.spec),
                brain_pack_path=Path(args.brain_pack),
                daily_cap_usd=args.daily_cap,
                monthly_cap_usd=args.monthly_cap,
                cloud_link=args.cloud_link,
            )
        except BlueprintError as exc:
            if args.json:
                print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
            else:
                print(f"core8-blueprint render ERROR: {exc}", file=sys.stderr)
            return 1

        if args.json:
            print(
                json.dumps(
                    {
                        "ok": True,
                        "out_dir": str(res.out_dir),
                        "tenant": res.tenant,
                        "domain": res.domain,
                        "name": res.org_name,
                        "mode": res.mode,
                        "spec_hash": res.spec_hash,
                        "files": {k: str(v) for k, v in sorted(res.files.items())},
                        "checksums": res.checksums,
                    },
                    indent=2,
                )
            )
        else:
            print(
                f"core8-blueprint render: OK tenant={res.tenant} mode={res.mode} "
                f"spec={res.spec_hash} out={res.out_dir}"
            )
            for fname, fpath in sorted(res.files.items()):
                print(f"  wrote {fpath}")
        return 0

    return 2


if __name__ == "__main__":
    sys.exit(main())
