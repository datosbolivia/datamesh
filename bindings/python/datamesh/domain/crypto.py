from __future__ import annotations

import base64
import datetime
import hashlib
import json
import math
import struct
from typing import Any, Dict, List, Optional, Sequence, Tuple

from datamesh.domain.w3c import split_concept_document

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore[assignment]

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.exceptions import InvalidSignature
except ImportError:
    Ed25519PublicKey = None  # type: ignore[assignment,misc]
    InvalidSignature = Exception  # type: ignore[assignment,misc]

BASE58_BTC_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
ED25519_PUBLIC_KEY_BYTES = 32
ED25519_SIGNATURE_BYTES = 64

AUTH_UNSIGNED = "unsigned"
AUTH_SELF_SIGNED = "self-signed"
AUTH_TRUSTED_SIGNER = "trusted-signer"
AUTH_INVALID = "invalid"


def normalize_yaml_value(value: Any) -> Any:
    """Convert YAML-decoded Python values into deterministic JSON-compatible primitives.

    Args:
        value: Arbitrary structure returned by ``yaml.safe_load``.

    Returns:
        Normalized structure where dates/datetimes become ISO 8601 strings and mapping
        keys become strings.

    References:
        OKF v0.3 §7 (RFC 8785 JCS frontmatter preparation).
    """
    if isinstance(value, datetime.datetime):
        if value.tzinfo is None:
            dt = value.replace(tzinfo=datetime.timezone.utc)
        else:
            dt = value.astimezone(datetime.timezone.utc)
        if dt.microsecond:
            return dt.isoformat().replace("+00:00", "Z")
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, dict):
        return {str(k): normalize_yaml_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [normalize_yaml_value(item) for item in value]
    return value


def _write_jcs_value(parts: List[str], value: Any) -> None:
    if value is None:
        parts.append("null")
        return
    if isinstance(value, bool):
        parts.append("true" if value else "false")
        return
    if isinstance(value, int):
        parts.append(str(value))
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("RFC 8785 JCS forbids NaN or Infinity numbers")
        if value == 0.0:
            parts.append("0")
            return
        if value.is_integer() and abs(value) < 1e16:
            parts.append(str(int(value)))
            return
        parts.append(repr(value))
        return
    if isinstance(value, str):
        parts.append(json.dumps(value, ensure_ascii=False))
        return
    if isinstance(value, list):
        parts.append("[")
        for idx, elem in enumerate(value):
            if idx > 0:
                parts.append(",")
            _write_jcs_value(parts, elem)
        parts.append("]")
        return
    if isinstance(value, dict):
        keys = sorted((str(k) for k in value.keys()), key=lambda s: s.encode("utf-16-be"))
        parts.append("{")
        for idx, k in enumerate(keys):
            if idx > 0:
                parts.append(",")
            parts.append(json.dumps(k, ensure_ascii=False))
            parts.append(":")
            _write_jcs_value(parts, value[k])
        parts.append("}")
        return
    parts.append(json.dumps(str(value), ensure_ascii=False))


def canonicalize_jcs(value: Any) -> bytes:
    """Serialize a Python/YAML structure according to RFC 8785 (JCS).

    Orders object keys by UTF-16 code units, omits insignificant whitespace, leaves
    ``<``, ``>``, and ``&`` unescaped, and normalizes numeric formatting.

    Args:
        value: Arbitrary JSON/YAML structure.

    Returns:
        UTF-8 encoded RFC 8785 canonical JSON bytes.

    Raises:
        ValueError: When ``value`` contains NaN or Infinity floats.

    References:
        RFC 8785; OKF v0.3 §7 (eddsa-jcs-2022).
    """
    norm = normalize_yaml_value(value)
    parts: List[str] = []
    _write_jcs_value(parts, norm)
    return "".join(parts).encode("utf-8")


def compute_concept_signing_digest(raw_content: str) -> Tuple[bytes, bytes]:
    """Compute the OKF v0.3 SHA-256 signing digest over JCS frontmatter and raw body.

    Payload format: ``JCS(frontmatter without 'signatures') + b'\\n' + raw_body_utf8``.

    Args:
        raw_content: Full UTF-8 text of an OKF concept Markdown document.

    Returns:
        Tuple ``(sha256_digest_32bytes, canonical_payload_bytes)``.

    Raises:
        ValueError: Missing frontmatter delimiters or invalid YAML syntax.

    References:
        OKF v0.3 §7, §14.2 (W3C Data Integrity eddsa-jcs-2022).
    """
    fm_text, body, has_fm = split_concept_document(raw_content)
    if not has_fm:
        raise ValueError("document lacks valid YAML frontmatter delimiters '---'")

    if yaml is not None and fm_text.strip():
        loaded = yaml.safe_load(fm_text)
    elif not fm_text.strip():
        loaded = {}
    else:
        raise ValueError("PyYAML is required to parse concept frontmatter")

    if loaded is None:
        loaded = {}
    if not isinstance(loaded, dict):
        raise ValueError("frontmatter must be a YAML mapping")

    fm_map = dict(loaded)
    fm_map.pop("signatures", None)

    jcs_bytes = canonicalize_jcs(fm_map)
    payload = jcs_bytes + b"\n" + body.encode("utf-8")
    return hashlib.sha256(payload).digest(), payload


def _decode_base58btc(encoded: str) -> bytes:
    if not encoded:
        raise ValueError("empty base58 string")
    num = 0
    for ch in encoded:
        idx = BASE58_BTC_ALPHABET.find(ch)
        if idx == -1:
            raise ValueError(f"invalid base58 character '{ch}'")
        num = num * 58 + idx

    leading_zeros = 0
    for ch in encoded:
        if ch == "1":
            leading_zeros += 1
        else:
            break

    raw = num.to_bytes((num.bit_length() + 7) // 8, "big") if num > 0 else b""
    return (b"\x00" * leading_zeros) + raw


def _encode_base58btc(raw: bytes) -> str:
    num = int.from_bytes(raw, "big")
    chars: List[str] = []
    while num > 0:
        num, rem = divmod(num, 58)
        chars.append(BASE58_BTC_ALPHABET[rem])
    for b in raw:
        if b == 0:
            chars.append("1")
        else:
            break
    return "".join(reversed(chars))


def parse_did_key_ed25519(did_key: str) -> bytes:
    """Decode a W3C ``did:key:z6Mk...`` multibase Ed25519 key into 32 raw bytes.

    Args:
        did_key: DID string starting with ``did:key:z``.

    Returns:
        32-byte raw Ed25519 public key.

    Raises:
        ValueError: Invalid DID prefix, base58 encoding, or multicodec header (0xed01).

    References:
        W3C DID Key; OKF v0.3 §7, §14.2.
    """
    trimmed = (did_key or "").strip()
    if "#" in trimmed:
        trimmed = trimmed.split("#", 1)[0]
    if not trimmed.startswith("did:key:z"):
        raise ValueError("invalid did:key multibase Ed25519 public key")
    decoded = _decode_base58btc(trimmed[len("did:key:z") :])
    if len(decoded) != 2 + ED25519_PUBLIC_KEY_BYTES or decoded[0] != 0xED or decoded[1] != 0x01:
        raise ValueError("invalid did:key Ed25519 multicodec payload")
    return decoded[2:]


def encode_did_key_ed25519(pub_bytes: bytes) -> str:
    """Encode a 32-byte Ed25519 public key as a canonical ``did:key:z6Mk...`` URI."""
    if len(pub_bytes) != ED25519_PUBLIC_KEY_BYTES:
        raise ValueError("ed25519 public key must be exactly 32 bytes")
    return "did:key:z" + _encode_base58btc(b"\xed\x01" + pub_bytes)


def parse_openssh_ed25519_public_key(authorized_key_line: str) -> bytes:
    """Extract the 32-byte Ed25519 key from an OpenSSH ``ssh-ed25519`` key line.

    Args:
        authorized_key_line: Line such as ``ssh-ed25519 AAAAC3... comment``.

    Returns:
        32-byte raw Ed25519 public key.

    Raises:
        ValueError: Unsupported key type or malformed SSH wire framing.

    References:
        OKF v0.3 §7, §11 (Level 2 OpenSSH verification).
    """
    fields = (authorized_key_line or "").strip().split()
    if len(fields) < 2:
        raise ValueError("invalid openssh key format: expected 'ssh-ed25519 <base64>'")
    if fields[0] != "ssh-ed25519":
        raise ValueError(f"unsupported key type '{fields[0]}', only 'ssh-ed25519' is supported")

    raw = base64.b64decode(fields[1], validate=True)
    if len(raw) < 4 + 11 + 4 + ED25519_PUBLIC_KEY_BYTES:
        raise ValueError("openssh public key wire buffer is too short")

    type_len = struct.unpack(">I", raw[:4])[0]
    if type_len != 11 or raw[4 : 4 + type_len] != b"ssh-ed25519":
        raise ValueError("mismatched key type inside ssh wire format")

    offset = 4 + type_len
    key_len = struct.unpack(">I", raw[offset : offset + 4])[0]
    if key_len != ED25519_PUBLIC_KEY_BYTES or len(raw) < offset + 4 + key_len:
        raise ValueError(f"expected ed25519 key length {ED25519_PUBLIC_KEY_BYTES}, got {key_len}")
    return raw[offset + 4 : offset + 4 + key_len]


def _decode_flexible_base64(value: str) -> bytes:
    padded = value + ("=" * ((4 - len(value) % 4) % 4))
    for fn in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            return fn(padded)
        except Exception:
            continue
    raise ValueError("not valid base64")


def resolve_signature_public_key(sig: Dict[str, Any]) -> bytes:
    """Resolve 32-byte Ed25519 public key from ``public_key`` or ``key_id``."""
    for candidate in (str(sig.get("public_key") or "").strip(), str(sig.get("key_id") or "").strip()):
        if not candidate:
            continue
        if candidate.startswith("did:key:z"):
            return parse_did_key_ed25519(candidate)
        if candidate.startswith("ssh-ed25519 "):
            return parse_openssh_ed25519_public_key(candidate)
        if len(candidate) == 64:
            try:
                raw = bytes.fromhex(candidate)
                if len(raw) == ED25519_PUBLIC_KEY_BYTES:
                    return raw
            except ValueError:
                pass
        try:
            raw_b = _decode_flexible_base64(candidate)
            if len(raw_b) == ED25519_PUBLIC_KEY_BYTES:
                return raw_b
            return parse_openssh_ed25519_public_key("ssh-ed25519 " + candidate)
        except Exception:
            continue
    raise ValueError("signature entry is missing a resolvable public_key or did:key")


def decode_signature_bytes(raw_sig: str) -> bytes:
    """Decode a 64-byte Ed25519 signature from hex, base64, or OpenSSH wire blob."""
    clean = (raw_sig or "").strip()
    if not clean:
        raise ValueError("ed25519 signature is empty")
    if len(clean) == 128:
        try:
            raw = bytes.fromhex(clean)
            if len(raw) == ED25519_SIGNATURE_BYTES:
                return raw
        except ValueError:
            pass
    try:
        raw_b = _decode_flexible_base64(clean)
        if len(raw_b) == ED25519_SIGNATURE_BYTES:
            return raw_b
        if len(raw_b) == 4 + 11 + 4 + ED25519_SIGNATURE_BYTES and raw_b[4:15] == b"ssh-ed25519":
            sig_len = struct.unpack(">I", raw_b[15:19])[0]
            if sig_len == ED25519_SIGNATURE_BYTES:
                return raw_b[19:]
    except Exception:
        pass
    raise ValueError("invalid Ed25519 signature encoding or length")


def verify_ed25519_signature(public_key: str, message: bytes | str, signature: str) -> bool:
    """Verify an Ed25519 signature over raw message bytes or UTF-8 string.

    Supports ``did:key:z6Mk...``, ``ssh-ed25519 ...``, 64-char hex, or base64 public
    keys and hex, base64, or OpenSSH-framed 64-byte signatures. Fails closed (returns
    ``False``) when the ``cryptography`` library is unavailable or inputs are invalid.
    """
    if Ed25519PublicKey is None:
        return False
    msg_bytes = message.encode("utf-8") if isinstance(message, str) else bytes(message)
    try:
        pub_bytes = resolve_signature_public_key({"public_key": str(public_key or "")})
        sig_bytes = decode_signature_bytes(str(signature or ""))
        Ed25519PublicKey.from_public_bytes(pub_bytes).verify(sig_bytes, msg_bytes)
        return True
    except Exception:
        return False


def derive_trust_tier(manifest: Dict[str, Any]) -> str:
    """Derive canonical epistemic trust_tier from frontmatter ``verified``.

    Maps absent/empty ``verified`` -> ``unverified``, non-human verifiers ->
    ``machine-confirmed``, and any ``human:<id>`` verifier -> ``human-reviewed``.
    Treats a bare dict mapping as a one-element list per OKF v0.3 §5.2/§11.

    Args:
        manifest: Parsed concept frontmatter mapping.

    Returns:
        Canonical trust tier slug (``unverified``, ``machine-confirmed``, or ``human-reviewed``).

    References:
        OKF v0.3 §5.3, §7 (Orthogonal Epistemic Trust Tier).
    """
    verified = manifest.get("verified")
    if not verified:
        return "unverified"
    items = [verified] if isinstance(verified, dict) else (verified if isinstance(verified, list) else [])
    if not items:
        return "unverified"

    for entry in items:
        by = str(entry.get("by", "")).strip().lower() if isinstance(entry, dict) else str(entry).strip().lower()
        if by.startswith("human:"):
            return "human-reviewed"
    return "machine-confirmed"


def evaluate_authenticity_status(
    raw_content: str,
    signatures: Optional[Sequence[Dict[str, Any]]] = None,
    trusted_keys: Optional[Sequence[str]] = None,
) -> Tuple[str, List[str]]:
    """Evaluate cryptographic authenticity independently of epistemic trust_tier.

    Verifies Ed25519 signatures (``did:key:z6Mk...``, ``ssh-ed25519``, hex, or base64)
    against ``SHA-256(RFC 8785 JCS(frontmatter \\ signatures) + "\\n" + raw_body)``.

    Args:
        raw_content: Full UTF-8 concept Markdown text.
        signatures: Optional pre-parsed list of signature mappings; extracted from
            frontmatter when ``None``.
        trusted_keys: Optional sequence of root trust anchor keys (hex, ``did:key``,
            or ``ssh-ed25519``).

    Returns:
        Tuple ``(authenticity_status, errors)`` where ``authenticity_status`` is one of
        ``unsigned``, ``self-signed``, ``trusted-signer``, or ``invalid``.

    References:
        OKF v0.3 §7, §14.2, §16.2.5 (W3C Data Integrity eddsa-jcs-2022).
    """
    sig_list: List[Dict[str, Any]]
    if signatures is None:
        fm_text, _, has_fm = split_concept_document(raw_content)
        if not has_fm:
            return AUTH_UNSIGNED, []
        fm_data = yaml.safe_load(fm_text) if (yaml is not None and fm_text.strip()) else {}
        raw_sigs = fm_data.get("signatures") if isinstance(fm_data, dict) else None
        sig_list = [s for s in (raw_sigs or []) if isinstance(s, dict)] if isinstance(raw_sigs, list) else []
    else:
        sig_list = [s for s in signatures if isinstance(s, dict)]

    if not sig_list:
        return AUTH_UNSIGNED, []

    if Ed25519PublicKey is None:
        return AUTH_INVALID, ["cryptography library is required for Ed25519 verification"]

    try:
        digest, _ = compute_concept_signing_digest(raw_content)
    except Exception as exc:
        return AUTH_INVALID, [str(exc)]

    trusted_hex: set[str] = set()
    for tk in trusted_keys or ():
        try:
            pub_b = resolve_signature_public_key({"public_key": str(tk)})
            trusted_hex.add(pub_b.hex().lower())
        except Exception:
            continue

    errors: List[str] = []
    matched_trusted = False

    for idx, sig in enumerate(sig_list):
        alg = str(sig.get("algorithm") or "").strip().lower()
        if alg and alg not in ("ed25519", "ssh-ed25519", "eddsa-jcs-2022"):
            errors.append(f"signatures[{idx}]: unsupported signature algorithm '{sig.get('algorithm')}'")
            continue

        try:
            pub_bytes = resolve_signature_public_key(sig)
        except Exception as exc:
            errors.append(f"signatures[{idx}]: {exc}")
            continue

        try:
            sig_bytes = decode_signature_bytes(str(sig.get("signature") or ""))
        except Exception as exc:
            errors.append(f"signatures[{idx}]: {exc}")
            continue

        try:
            Ed25519PublicKey.from_public_bytes(pub_bytes).verify(sig_bytes, digest)
        except InvalidSignature:
            errors.append(f"signatures[{idx}]: Ed25519 cryptographic signature verification failed")
            continue
        except Exception as exc:
            errors.append(f"signatures[{idx}]: verification error: {exc}")
            continue

        if pub_bytes.hex().lower() in trusted_hex:
            matched_trusted = True

    if errors:
        return AUTH_INVALID, errors
    if matched_trusted:
        return AUTH_TRUSTED_SIGNER, []
    return AUTH_SELF_SIGNED, []
