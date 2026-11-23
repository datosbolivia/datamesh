from __future__ import annotations

import base64
import datetime
import hashlib
import hmac
import json
import os
import secrets
import urllib.parse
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
    """Derive AES-256 key via RFC 5869 HKDF-SHA256 (Extract + Expand)."""
    prk = hmac.new(eph_pub + recipient_pub, shared_secret, hashlib.sha256).digest()
    return hmac.new(prk, b"okf-audit-escrow-v1\x01", hashlib.sha256).digest()


def compute_ed25519_jkt(pub_bytes: bytes) -> str:
    """Compute RFC 7638 JWK SHA-256 thumbprint for an Ed25519 OKP public key."""
    x_b64 = base64.urlsafe_b64encode(pub_bytes).decode("ascii").rstrip("=")
    canonical_jwk = json.dumps({"crv": "Ed25519", "kty": "OKP", "x": x_b64}, separators=(",", ":"), sort_keys=True)
    return base64.urlsafe_b64encode(hashlib.sha256(canonical_jwk.encode("utf-8")).digest()).decode("ascii").rstrip("=")


def _normalize_htu(raw_url: str) -> str:
    parsed = urllib.parse.urlparse(str(raw_url or "").strip())
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{parsed.path}"


def verify_dpop_proof(
    dpop_jwt: str,
    method: str,
    target_uri: str,
    access_token: str = "",
    expected_jkt: str = "",
    now_ts: Optional[float] = None,
) -> str:
    """Validate an RFC 9449 EdDSA DPoP JWT and return its jti or raise ValueError."""
    parts = str(dpop_jwt or "").strip().split(".")
    if len(parts) != 3:
        raise ValueError("Invalid DPoP JWT format")

    def _b64dec(s: str) -> bytes:
        return base64.urlsafe_b64decode(s + "=" * ((4 - len(s) % 4) % 4))

    try:
        hdr = json.loads(_b64dec(parts[0]).decode("utf-8"))
        claims = json.loads(_b64dec(parts[1]).decode("utf-8"))
        sig_bytes = _b64dec(parts[2])
    except Exception as exc:
        raise ValueError(f"Malformed DPoP JWT encoding: {exc}") from exc

    if str(hdr.get("typ") or "").lower() != "dpop+jwt" or hdr.get("alg") != "EdDSA":
        raise ValueError("DPoP header requires typ='dpop+jwt' and alg='EdDSA'")
    jwk = hdr.get("jwk") or {}
    if jwk.get("kty") != "OKP" or jwk.get("crv") != "Ed25519" or not jwk.get("x"):
        raise ValueError("DPoP jwk must be OKP Ed25519")
    pub_bytes = _b64dec(str(jwk["x"]))
    if len(pub_bytes) != 32 or len(sig_bytes) != 64:
        raise ValueError("Invalid Ed25519 key or signature size in DPoP proof")
    if not verify_ed25519_signature(pub_bytes.hex(), (parts[0] + "." + parts[1]).encode("utf-8"), sig_bytes.hex()):
        raise ValueError("DPoP signature verification failed")

    actual_jkt = compute_ed25519_jkt(pub_bytes)
    if expected_jkt and not hmac.compare_digest(actual_jkt, expected_jkt):
        raise ValueError("DPoP JWK thumbprint mismatch (cnf.jkt)")

    jti = str(claims.get("jti") or "").strip()
    if not jti:
        raise ValueError("DPoP jti is required")
    if str(claims.get("htm") or "").strip().upper() != str(method or "").strip().upper():
        raise ValueError(f"DPoP htm mismatch: {claims.get('htm')} vs {method}")
    htu = _normalize_htu(str(claims.get("htu") or ""))
    expected_htu = _normalize_htu(target_uri)
    if not htu or (expected_htu and htu != expected_htu):
        raise ValueError(f"DPoP htu mismatch: {claims.get('htu')} vs {target_uri}")

    cur_ts = now_ts if now_ts is not None else datetime.datetime.now(datetime.timezone.utc).timestamp()
    iat = int(claims.get("iat") or 0)
    if abs(cur_ts - iat) > 60:
        raise ValueError("DPoP iat outside +-60s window")

    if access_token:
        expected_ath = base64.urlsafe_b64encode(hashlib.sha256(access_token.encode("utf-8")).digest()).decode("ascii").rstrip("=")
        if not hmac.compare_digest(str(claims.get("ath") or "").strip(), expected_ath):
            raise ValueError("DPoP ath access token hash mismatch")
    return jti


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
        "alg": "X25519-HKDF-SHA256-AES256GCM",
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


AUTH_METHOD_NONE = "none"
AUTH_METHOD_API_KEY = "api_key"
AUTH_METHOD_OAUTH2 = "oauth2"
AUTH_METHOD_OIDC = "oidc"
AUTH_METHOD_ED25519 = "ed25519"
AUTH_METHOD_SSH_KEY = "ssh_key"
AUTH_METHOD_MTLS = "mtls"
AUTH_METHOD_X509_SIGNATURE = "digital_signature_x509"
AUTH_METHOD_DOCUMENT_APPROVAL = "document_approval"


def default_auth_governance_for_layer(layer: str) -> Dict[str, Any]:
    norm = parse_access_layer(layer)
    if norm == LAYER_L0:
        return {"allowed_methods": [AUTH_METHOD_NONE], "allowed_providers": [], "allowed_public_keys": [], "require_signature": False, "require_policy_adhesion": False, "min_loa": LOA_0}
    if norm == LAYER_L1:
        return {"allowed_methods": [AUTH_METHOD_OIDC, AUTH_METHOD_OAUTH2, AUTH_METHOD_API_KEY, AUTH_METHOD_ED25519, AUTH_METHOD_SSH_KEY], "allowed_providers": [], "allowed_public_keys": [], "require_signature": False, "require_policy_adhesion": True, "min_loa": LOA_1}
    if norm == LAYER_L2:
        return {"allowed_methods": [AUTH_METHOD_OIDC, AUTH_METHOD_OAUTH2, AUTH_METHOD_ED25519, AUTH_METHOD_SSH_KEY, AUTH_METHOD_MTLS, AUTH_METHOD_X509_SIGNATURE, AUTH_METHOD_DOCUMENT_APPROVAL], "allowed_providers": [], "allowed_public_keys": [], "require_signature": False, "require_policy_adhesion": True, "min_loa": LOA_2}
    return {"allowed_methods": [AUTH_METHOD_X509_SIGNATURE, AUTH_METHOD_MTLS, AUTH_METHOD_SSH_KEY], "allowed_providers": [], "allowed_public_keys": [], "require_signature": True, "require_policy_adhesion": True, "min_loa": LOA_3}


def _normalize_authorized_key_hex(raw_key: str) -> str:
    trimmed = str(raw_key or "").strip()
    if not trimmed:
        return ""
    try:
        from datamesh.domain.crypto import resolve_signature_public_key
        return resolve_signature_public_key({"public_key": trimmed}).hex().lower()
    except Exception:
        return trimmed.lower()


def validate_auth_governance(
    governance: Dict[str, Any],
    *,
    method: str,
    provider: str = "",
    is_signed: bool = False,
    subject_loa: str = LOA_0,
    presented_public_key: str = "",
) -> None:
    """Enforce custodian-configurable auth governance (pluggable OIDC, OAuth2, API key, SSH/Ed25519 keys, mTLS, X.509)."""
    norm_method = str(method or "").strip().lower()
    allowed_methods = {str(m).strip().lower() for m in (governance.get("allowed_methods") or [])}
    if norm_method not in allowed_methods:
        raise PolicyViolationError(f"AUTH_METHOD_NOT_ALLOWED: auth method '{method}' is not permitted by custodian governance.")
    allowed_providers = [str(p).strip().lower() for p in (governance.get("allowed_providers") or []) if str(p).strip()]
    if allowed_providers and norm_method not in (AUTH_METHOD_SSH_KEY, AUTH_METHOD_ED25519):
        norm_prov = str(provider or "").strip().lower()
        if not norm_prov or norm_prov not in allowed_providers:
            raise PolicyViolationError(f"AUTH_PROVIDER_NOT_ALLOWED: provider '{provider}' is not in custodian allowlist.")
    allowed_keys = [str(k).strip() for k in (governance.get("allowed_public_keys") or []) if str(k).strip()]
    if allowed_keys and norm_method in (AUTH_METHOD_SSH_KEY, AUTH_METHOD_ED25519):
        pres_norm = _normalize_authorized_key_hex(presented_public_key)
        allowed_norm = {_normalize_authorized_key_hex(k) for k in allowed_keys}
        if not pres_norm or pres_norm not in allowed_norm:
            raise PolicyViolationError("PUBLIC_KEY_NOT_ALLOWED: presented key is not in custodian allowed_public_keys.")
    if governance.get("require_signature") and not is_signed:
        raise PolicyViolationError("SIGNATURE_REQUIRED: custodian governance requires a cryptographically signed request.")
    min_loa = str(governance.get("min_loa") or "").strip()
    if min_loa and not meets_loa(subject_loa, min_loa):
        raise PolicyViolationError(f"INSUFFICIENT_LOA: custodian governance requires {min_loa}, got {subject_loa}.")


def build_policy_consent_challenge(
    resource_uri: str,
    access_layer: str,
    policy_jcs_sha256: str = "",
    auth_governance: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    norm_layer = parse_access_layer(access_layer)
    gov = auth_governance or default_auth_governance_for_layer(norm_layer)
    req_loa = str(gov.get("min_loa") or required_loa_for_layer(norm_layer))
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
        "allowed_auth_methods": list(gov.get("allowed_methods") or []),
        "allowed_providers": list(gov.get("allowed_providers") or []),
        "policy_jcs_sha256": policy_jcs_sha256,
        "policy_summary": f"Access to {norm_layer} resource requires signed PolicyGrant ({req_loa}).",
        "nonce": "nonce_" + secrets.token_hex(16),
        "expires_at": expires,
        "grants_endpoint": "/okf/v1/grants",
    }
