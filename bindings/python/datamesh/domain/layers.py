from __future__ import annotations

import base64
import datetime
import hashlib
import hmac
import os
import secrets
from typing import Any, Dict, Optional, Tuple

from datamesh.domain.crypto import (
    canonicalize_jcs,
    verify_ed25519_signature,
)
from datamesh.domain.errors import PolicyViolationError, UnenforceablePolicyConstraintError

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives import serialization
except ImportError:
    Ed25519PrivateKey = None  # type: ignore[assignment,misc]
    X25519PrivateKey = None  # type: ignore[assignment,misc]
    X25519PublicKey = None  # type: ignore[assignment,misc]
    AESGCM = None  # type: ignore[assignment,misc]
    serialization = None  # type: ignore[assignment]

LAYER_L0 = "L0"
LAYER_L1 = "L1"
LAYER_L2 = "L2"
LAYER_L3 = "L3"

LOA_0 = "LoA-0"
LOA_1 = "LoA-1"
LOA_2 = "LoA-2"
LOA_3 = "LoA-3"

_LOA_RANK = {
    "": 0,
    "LOA-0": 0,
    "LOA-1": 1,
    "LOA-2": 2,
    "LOA-3": 3,
}

_REQUIRED_LOA = {
    LAYER_L0: LOA_0,
    LAYER_L1: LOA_1,
    LAYER_L2: LOA_2,
    LAYER_L3: LOA_3,
}


class PolicyConsentRequiredError(PolicyViolationError):
    """Maps to HTTP 428 Precondition Required (RFC-0002 §4.1)."""


class L1RawSQLProhibitedError(PolicyViolationError):
    """Maps to HTTP 403 L1_RAW_SQL_PROHIBITED (RFC-0002 §2.1 OE8-L1-NO-RAW-SQL)."""


class RevocationDataStaleError(RuntimeError):
    """Maps to HTTP 503 ERR_REVOCATION_DATA_STALE (RFC-0002 §5.2)."""


class ContextIsolationRequiredError(PolicyViolationError):
    """Maps to HTTP 403 CONTEXT_ISOLATION_REQUIRED (RFC-0002 §6)."""


def parse_access_layer(raw: Optional[str]) -> str:
    norm = str(raw or "").strip().upper()
    if norm in ("", "L0"):
        return LAYER_L0
    if norm in (LAYER_L1, LAYER_L2, LAYER_L3):
        return norm
    raise UnenforceablePolicyConstraintError(f"Unknown access_layer '{raw}'.")


def required_loa_for_layer(layer: str) -> str:
    return _REQUIRED_LOA.get(parse_access_layer(layer), LOA_3)


def meets_loa(subject_loa: str, required_loa: str) -> bool:
    s = _LOA_RANK.get(str(subject_loa or "").strip().upper(), -1)
    r = _LOA_RANK.get(str(required_loa or "").strip().upper(), -1)
    return s >= 0 and r >= 0 and s >= r


def validate_layer_access(
    *,
    layer: str,
    modality: str = "governed-sql",
    subject_loa: str = LOA_0,
    has_valid_grant: bool = False,
    revocation_checked_ok: bool = False,
    revocation_stale: bool = False,
    custodian_acl_allowed: bool = False,
    host_context_isolation: bool = False,
) -> None:
    """Enforce RFC-0002 orthogonal authorization, L1 raw SQL prohibition, fail-closed CRL, and L3 context isolation."""
    norm_layer = parse_access_layer(layer)
    if norm_layer == LAYER_L0:
        return
    if norm_layer == LAYER_L1 and modality == "governed-sql":
        raise L1RawSQLProhibitedError(
            "L1_RAW_SQL_PROHIBITED: free-text SQL is prohibited on L1 resources; "
            "invoke a sanctioned attested computation or okf-cli contract."
        )
    if not has_valid_grant:
        raise PolicyConsentRequiredError(f"POLICY_CONSENT_REQUIRED: signed PolicyGrant required for {norm_layer}.")
    req_loa = required_loa_for_layer(norm_layer)
    if not meets_loa(subject_loa, req_loa):
        raise PolicyViolationError(f"INSUFFICIENT_LOA: layer {norm_layer} requires {req_loa}, got {subject_loa}.")
    if revocation_stale or (norm_layer == LAYER_L3 and not revocation_checked_ok):
        raise RevocationDataStaleError("ERR_REVOCATION_DATA_STALE: CRL/OCSP revocation data is stale or unverified.")
    if not custodian_acl_allowed:
        raise PolicyViolationError(f"CUSTODIAN_ACL_DENIED: subject not authorized by Custodian ACL for {norm_layer}.")
    if norm_layer == LAYER_L3 and not host_context_isolation:
        raise ContextIsolationRequiredError(
            "CONTEXT_ISOLATION_REQUIRED: L3 responses require host capability 'okf.context_isolation'."
        )


def compute_policy_jcs_hash(policy: Any) -> str:
    canonical = canonicalize_jcs(policy)
    return "sha256:" + hashlib.sha256(canonical).hexdigest()


def compute_rfc9530_content_digest(body: bytes) -> str:
    digest = hashlib.sha256(body).digest()
    return "sha-256=:" + base64.b64encode(digest).decode("ascii") + ":"


def verify_rfc9530_content_digest(header: str, body: bytes) -> bool:
    expected = compute_rfc9530_content_digest(body)
    return hmac.compare_digest(str(header or "").strip(), expected)


def _receipt_signing_digest(receipt: Dict[str, Any]) -> bytes:
    unsigned = {
        "receipt_id": str(receipt.get("receipt_id") or ""),
        "grant_id": str(receipt.get("grant_id") or ""),
        "policy_jcs_sha256": str(receipt.get("policy_jcs_sha256") or ""),
        "request_digest": str(receipt.get("request_digest") or ""),
        "response_digest": str(receipt.get("response_digest") or ""),
        "prev_receipt_hash": str(receipt.get("prev_receipt_hash") or ""),
        "issued_at": str(receipt.get("issued_at") or ""),
        "node_public_key": str(receipt.get("node_public_key") or ""),
    }
    return hashlib.sha256(canonicalize_jcs(unsigned)).digest()


def sign_okf_receipt(receipt: Dict[str, Any], priv_key: Any) -> Dict[str, Any]:
    if Ed25519PrivateKey is None or serialization is None:
        raise RuntimeError("cryptography library is required to sign OKF receipts")
    pub_hex = priv_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    ).hex()
    out = dict(receipt)
    out["node_public_key"] = pub_hex
    out.setdefault("issued_at", datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    digest = _receipt_signing_digest(out)
    out["signature"] = priv_key.sign(digest).hex()
    return out


def verify_okf_receipt(receipt: Dict[str, Any]) -> bool:
    pub_hex = str(receipt.get("node_public_key") or "").strip()
    sig_hex = str(receipt.get("signature") or "").strip()
    if not pub_hex or not sig_hex:
        return False
    digest = _receipt_signing_digest(receipt)
    return verify_ed25519_signature(pub_hex, digest, sig_hex)


def compute_actor_pseudonym(epoch_key: bytes, subject_id: str) -> str:
    return hmac.new(epoch_key, str(subject_id or "").strip().encode("utf-8"), hashlib.sha256).hexdigest()


def _derive_escrow_key(shared_secret: bytes, eph_pub: bytes, recipient_pub: bytes) -> bytes:
    mac = hmac.new(b"okf-audit-escrow-v1", digestmod=hashlib.sha256)
    mac.update(shared_secret)
    mac.update(eph_pub)
    mac.update(recipient_pub)
    return mac.digest()


def seal_audit_escrow(plaintext: bytes, oversight_pub_bytes: bytes) -> Dict[str, str]:
    if X25519PrivateKey is None or X25519PublicKey is None or AESGCM is None or serialization is None:
        raise RuntimeError("cryptography library is required for Audit Escrow")
    recipient_pub = X25519PublicKey.from_public_bytes(oversight_pub_bytes)
    eph_priv = X25519PrivateKey.generate()
    eph_pub_bytes = eph_priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    shared = eph_priv.exchange(recipient_pub)
    aes_key = _derive_escrow_key(shared, eph_pub_bytes, oversight_pub_bytes)
    nonce = os.urandom(12)
    ct = AESGCM(aes_key).encrypt(nonce, plaintext, b"okf-audit-escrow-v1")
    return {
        "alg": "X25519-HMAC-SHA256-AES256GCM",
        "epk": eph_pub_bytes.hex(),
        "nonce": nonce.hex(),
        "ciphertext": ct.hex(),
    }


def open_audit_escrow(envelope: Dict[str, str], oversight_priv: Any) -> bytes:
    if X25519PublicKey is None or AESGCM is None or serialization is None:
        raise RuntimeError("cryptography library is required for Audit Escrow")
    eph_pub_bytes = bytes.fromhex(envelope["epk"])
    recipient_pub_bytes = oversight_priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    shared = oversight_priv.exchange(X25519PublicKey.from_public_bytes(eph_pub_bytes))
    aes_key = _derive_escrow_key(shared, eph_pub_bytes, recipient_pub_bytes)
    nonce = bytes.fromhex(envelope["nonce"])
    ct = bytes.fromhex(envelope["ciphertext"])
    return AESGCM(aes_key).decrypt(nonce, ct, b"okf-audit-escrow-v1")


def build_policy_consent_challenge(
    resource_uri: str,
    access_layer: str,
    policy_jcs_sha256: str = "",
) -> Dict[str, Any]:
    norm_layer = parse_access_layer(access_layer)
    req_loa = required_loa_for_layer(norm_layer)
    if not policy_jcs_sha256:
        policy_jcs_sha256 = compute_policy_jcs_hash({"access_layer": norm_layer})
    expires = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=10)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    return {
        "error_code": "POLICY_CONSENT_REQUIRED",
        "resource_uri": resource_uri,
        "access_layer": norm_layer,
        "required_loa": req_loa,
        "policy_jcs_sha256": policy_jcs_sha256,
        "policy_summary": f"Access to {norm_layer} resource requires signed PolicyGrant ({req_loa}).",
        "nonce": "nonce_" + secrets.token_hex(16),
        "expires_at": expires,
        "grants_endpoint": "/okf/v1/grants",
    }
