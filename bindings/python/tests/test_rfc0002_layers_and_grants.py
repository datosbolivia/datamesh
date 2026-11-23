from __future__ import annotations

import base64
import hashlib
import http.client
import json
import threading
import time
from http.server import ThreadingHTTPServer

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from datamesh.domain.crypto import canonicalize_jcs
from datamesh.domain.errors import PolicyViolationError
from datamesh.domain.layers import (
    ContextIsolationRequiredError,
    L1RawSQLProhibitedError,
    LAYER_L0,
    LAYER_L1,
    LAYER_L2,
    LAYER_L3,
    LOA_2,
    LOA_3,
    PolicyConsentRequiredError,
    RevocationDataStaleError,
    compute_actor_pseudonym,
    compute_ed25519_jkt,
    compute_rfc9530_content_digest,
    open_audit_escrow,
    seal_audit_escrow,
    validate_layer_access,
    verify_okf_receipt,
    verify_rfc9530_content_digest,
)
from datamesh.server import DataMeshServerHandler


def _sign_test_dpop_jwt(priv: Ed25519PrivateKey, method: str, htu: str, access_token: str, jti: str) -> str:
    pub_raw = priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    hdr_b = json.dumps({
        "typ": "dpop+jwt",
        "alg": "EdDSA",
        "jwk": {
            "kty": "OKP",
            "crv": "Ed25519",
            "x": base64.urlsafe_b64encode(pub_raw).decode("ascii").rstrip("="),
        },
    }).encode("utf-8")
    ath = base64.urlsafe_b64encode(hashlib.sha256(access_token.encode("utf-8")).digest()).decode("ascii").rstrip("=")
    payload_b = json.dumps({
        "jti": jti,
        "htm": method,
        "htu": htu,
        "iat": int(time.time()),
        "ath": ath,
    }).encode("utf-8")
    signing_input = (
        base64.urlsafe_b64encode(hdr_b).decode("ascii").rstrip("=")
        + "."
        + base64.urlsafe_b64encode(payload_b).decode("ascii").rstrip("=")
    )
    sig = priv.sign(signing_input.encode("utf-8"))
    return signing_input + "." + base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")


def test_rfc0002_domain_layer_access_orthogonality():
    # L0 open static allows anonymous
    validate_layer_access(layer=LAYER_L0, modality="static-read")

    # OE8-L1-NO-RAW-SQL
    with pytest.raises(L1RawSQLProhibitedError):
        validate_layer_access(
            layer=LAYER_L1,
            modality="governed-sql",
            subject_loa=LOA_3,
            has_valid_grant=True,
            revocation_checked_ok=True,
            custodian_acl_allowed=True,
        )

    # Missing grant -> 428 POLICY_CONSENT_REQUIRED
    with pytest.raises(PolicyConsentRequiredError):
        validate_layer_access(layer=LAYER_L2, modality="governed-sql", has_valid_grant=False)

    # AuthN != AuthZ: LoA-3 valid cert without Custodian ACL -> denied
    with pytest.raises(PolicyViolationError, match="CUSTODIAN_ACL_DENIED"):
        validate_layer_access(
            layer=LAYER_L3,
            modality="compute-to-data",
            subject_loa=LOA_3,
            has_valid_grant=True,
            revocation_checked_ok=True,
            custodian_acl_allowed=False,
            host_context_isolation=True,
        )

    # Stale CRL -> 503 fail-closed
    with pytest.raises(RevocationDataStaleError):
        validate_layer_access(
            layer=LAYER_L3,
            modality="compute-to-data",
            subject_loa=LOA_3,
            has_valid_grant=True,
            revocation_stale=True,
            custodian_acl_allowed=True,
            host_context_isolation=True,
        )

    # L3 without host okf.context_isolation -> 403 CONTEXT_ISOLATION_REQUIRED
    with pytest.raises(ContextIsolationRequiredError):
        validate_layer_access(
            layer=LAYER_L3,
            modality="compute-to-data",
            subject_loa=LOA_3,
            has_valid_grant=True,
            revocation_checked_ok=True,
            custodian_acl_allowed=True,
            host_context_isolation=False,
        )

    # Fully compliant L3 -> allowed
    validate_layer_access(
        layer=LAYER_L3,
        modality="compute-to-data",
        subject_loa=LOA_3,
        has_valid_grant=True,
        revocation_checked_ok=True,
        custodian_acl_allowed=True,
        host_context_isolation=True,
    )


def test_rfc0002_audit_escrow_and_pseudonym():
    oversight_priv = X25519PrivateKey.generate()
    oversight_pub_bytes = oversight_priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    payload = b'{"x5c":"MII...","subject":"urn:okf:qes:bo:adsib:999"}'
    env = seal_audit_escrow(payload, oversight_pub_bytes)
    assert open_audit_escrow(env, oversight_priv) == payload

    wrong_priv = X25519PrivateKey.generate()
    with pytest.raises(Exception):
        open_audit_escrow(env, wrong_priv)

    p1 = compute_actor_pseudonym(b"epoch-2026-11", "urn:okf:github:42")
    p2 = compute_actor_pseudonym(b"epoch-2026-12", "urn:okf:github:42")
    assert len(p1) == 64 and p1 != p2


def test_rfc0002_http_well_known_l1_block_428_grants_and_receipt():
    server = ThreadingHTTPServer(("127.0.0.1", 0), DataMeshServerHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # 1. /.well-known/okf.json v0.4.1
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/.well-known/okf.json")
        resp = conn.getresponse()
        wk = json.loads(resp.read().decode("utf-8"))
        assert resp.status == 200
        assert wk["schema_version"] == "0.4.1"
        assert wk["@context"] == "/.well-known/okf-context.jsonld"
        assert wk["context_urn"] == "urn:okf:ns:v0.4"
        assert wk["auth"]["type"] == "layered"
        assert "RFC-0002" in wk["rfc_support"]
        assert wk["endpoints"]["grants"] == "/okf/v1/grants"
        assert wk["endpoints"]["attest"] == "/api/attest"
        conn.close()

        # 1b. Node-local /.well-known/okf-context.jsonld returns 200 application/ld+json
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/.well-known/okf-context.jsonld")
        resp = conn.getresponse()
        ctx_doc = json.loads(resp.read().decode("utf-8"))
        assert resp.status == 200
        assert "application/ld+json" in (resp.getheader("Content-Type") or "")
        assert ctx_doc["@context"]["@vocab"] == "urn:okf:ns:v0.4#"
        conn.close()

        # 1c. POST /api/attest returns 501 L1_ATTEST_NOT_ENABLED
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("POST", "/api/attest", body=b"{}", headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        att_body = json.loads(resp.read().decode("utf-8"))
        assert resp.status == 501
        assert att_body["error_code"] == "L1_ATTEST_NOT_ENABLED"
        conn.close()

        # 2. L1 raw SQL -> 403 L1_RAW_SQL_PROHIBITED
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request(
            "POST",
            "/api/query",
            body=json.dumps({"sql": "SELECT 1", "access_layer": "L1"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        body = json.loads(resp.read().decode("utf-8"))
        assert resp.status == 403
        assert body["error_code"] == "L1_RAW_SQL_PROHIBITED"
        conn.close()

        # 3. L2 query without grant -> 428 POLICY_CONSENT_REQUIRED
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request(
            "POST",
            "/api/query",
            body=json.dumps({"sql": "SELECT 1", "access_layer": "L2", "resource_uri": "okf://bo/censo/personas"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        challenge = json.loads(resp.read().decode("utf-8"))
        assert resp.status == 428
        assert challenge["error_code"] == "POLICY_CONSENT_REQUIRED"
        assert challenge["grants_endpoint"] == "/okf/v1/grants"
        conn.close()

        # 4. Sign PolicyAdhesionPayload -> POST /okf/v1/grants -> 201 Created
        priv = Ed25519PrivateKey.generate()
        pub_hex = priv.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        ).hex()
        adhesion = {
            "resource_uri": challenge["resource_uri"],
            "policy_jcs_sha256": challenge["policy_jcs_sha256"],
            "dpv_purpose": "dpv:AcademicResearch",
            "nonce": challenge["nonce"],
            "ephemeral_pub_hex": pub_hex,
        }
        digest = hashlib.sha256(canonicalize_jcs(adhesion)).digest()
        sig_hex = priv.sign(digest).hex()

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request(
            "POST",
            "/okf/v1/grants",
            body=json.dumps({
                "subject_id": "did:web:universidad.edu.bo",
                "subject_public_key": pub_hex,
                "loa": LOA_2,
                "access_layer": LAYER_L2,
                "adhesion": adhesion,
                "signature": sig_hex,
                "max_queries": 5,
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        grant = json.loads(resp.read().decode("utf-8"))
        assert resp.status == 201, grant
        assert grant["grant_id"].startswith("grt_")
        assert grant["cnf_jkt"] == compute_ed25519_jkt(bytes.fromhex(pub_hex))
        conn.close()

        # 4b. Replaying same server challenge nonce on /okf/v1/grants -> 401
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request(
            "POST",
            "/okf/v1/grants",
            body=json.dumps({
                "subject_id": "did:web:universidad.edu.bo",
                "subject_public_key": pub_hex,
                "loa": LOA_2,
                "access_layer": LAYER_L2,
                "adhesion": adhesion,
                "signature": sig_hex,
                "max_queries": 5,
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        _ = resp.read()
        assert resp.status == 401
        conn.close()

        # 5a. Bare X-OKF-Grant-ID bearer MUST be rejected on L2 (401)
        q_raw = json.dumps({"sql": "SELECT 1", "access_layer": "L2", "resource_uri": "okf://bo/censo/personas"}).encode("utf-8")
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request(
            "POST",
            "/api/query",
            body=q_raw,
            headers={"Content-Type": "application/json", "X-OKF-Grant-ID": grant["grant_id"]},
        )
        resp = conn.getresponse()
        _ = resp.read()
        assert resp.status == 401
        conn.close()

        # 5b. Execute L2 POST /api/query with RFC 9449 DPoP + RFC 9530 Content-Digest -> 200 OK + OKF-Receipt
        htu = f"http://127.0.0.1:{port}/api/query"
        dpop_jwt = _sign_test_dpop_jwt(priv, "POST", htu, grant["grant_id"], "py-jti-1")
        content_digest = compute_rfc9530_content_digest(q_raw)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request(
            "POST",
            "/api/query",
            body=q_raw,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"DPoP {grant['grant_id']}",
                "DPoP": dpop_jwt,
                "Content-Digest": content_digest,
            },
        )
        resp = conn.getresponse()
        resp_body = resp.read()
        assert resp.status == 200, resp_body
        rcpt_b64 = resp.getheader("OKF-Receipt")
        assert rcpt_b64
        padded = rcpt_b64 + "=" * ((4 - len(rcpt_b64) % 4) % 4)
        rcpt = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        assert verify_okf_receipt(rcpt) is True
        assert rcpt["grant_id"] == grant["grant_id"]
        assert verify_rfc9530_content_digest(rcpt["request_digest"], q_raw) is True
        assert verify_rfc9530_content_digest(rcpt["response_digest"], resp_body) is True
        conn.close()

        # 5c. Replaying same DPoP jti -> 401
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request(
            "POST",
            "/api/query",
            body=q_raw,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"DPoP {grant['grant_id']}",
                "DPoP": dpop_jwt,
                "Content-Digest": content_digest,
            },
        )
        resp = conn.getresponse()
        _ = resp.read()
        assert resp.status == 401
        conn.close()

        # 6. MCP 2025-03-26 session lifecycle over HTTP
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request(
            "POST",
            "/mcp",
            body=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"capabilities": {}}}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        _ = resp.read()
        sess_id = resp.getheader("Mcp-Session-Id")
        assert resp.status == 200 and sess_id
        conn.close()

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("DELETE", "/mcp", headers={"Mcp-Session-Id": sess_id})
        resp = conn.getresponse()
        _ = resp.read()
        assert resp.status == 204
        conn.close()
    finally:
        server.shutdown()
        server.server_close()


def test_rfc0002_mcp_context_isolation_negotiation_and_l3_guard():
    from datamesh.mcp_server import handle_jsonrpc

    # 1. Initialize WITHOUT okf.context_isolation -> L3 tool call MUST fail closed
    init_no_iso = handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {"capabilities": {}},
    })
    assert init_no_iso["result"]["protocolVersion"] == "2025-03-26"
    okf_caps = init_no_iso["result"]["capabilities"]["experimental"]["okf"]
    assert "RFC-0002" in okf_caps["rfc_support"]
    assert okf_caps["host_context_isolation_negotiated"] is False

    l3_blocked = handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {
            "name": "datamesh_sql_query",
            "arguments": {"sql_query": "SELECT 1", "access_layer": "L3"},
        },
    })
    assert l3_blocked["result"]["isError"] is True
    assert "CONTEXT_ISOLATION_REQUIRED" in l3_blocked["result"]["content"][0]["text"]

    # 2. Initialize WITH okf.context_isolation: True -> L3 guard passes
    init_with_iso = handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 3,
        "method": "initialize",
        "params": {"capabilities": {"experimental": {"okf.context_isolation": True}}},
    })
    assert init_with_iso["result"]["capabilities"]["experimental"]["okf"]["host_context_isolation_negotiated"] is True

    l3_challenge = handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 4,
        "method": "tools/call",
        "params": {
            "name": "datamesh_sql_query",
            "arguments": {"sql_query": "SELECT 1 AS n", "access_layer": "L3"},
        },
    })
    assert l3_challenge["result"].get("isError") is True
    assert "POLICY_CONSENT_REQUIRED" in l3_challenge["result"]["content"][0]["text"]
    assert "_meta" in l3_challenge["result"] and "okf_policy_challenge" in l3_challenge["result"]["_meta"]

    l3_allowed = handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 5,
        "method": "tools/call",
        "params": {
            "name": "datamesh_sql_query",
            "arguments": {"sql_query": "SELECT 1 AS n", "access_layer": "L3"},
            "_meta": {"okf_conformant_request": {"grant_id": "grt_test_l3"}},
        },
    })
    assert l3_allowed["result"].get("isError") is not True
    assert l3_allowed["result"]["_meta"]["okf_conformant_grant_id"] == "grt_test_l3"


def test_rfc0002_custodian_auth_governance_pluggable_methods():
    from datamesh.domain.layers import (
        AUTH_METHOD_API_KEY,
        AUTH_METHOD_OAUTH2,
        AUTH_METHOD_OIDC,
        AUTH_METHOD_X509_SIGNATURE,
        validate_auth_governance,
    )

    gov_oidc = {
        "allowed_methods": [AUTH_METHOD_OIDC, AUTH_METHOD_OAUTH2],
        "allowed_providers": ["bo-ciudadania-digital", "keycloak-mefp"],
        "require_signature": False,
        "min_loa": LOA_2,
    }
    validate_auth_governance(gov_oidc, method=AUTH_METHOD_OIDC, provider="bo-ciudadania-digital", is_signed=False, subject_loa=LOA_2)

    with pytest.raises(PolicyViolationError, match="AUTH_METHOD_NOT_ALLOWED"):
        validate_auth_governance(gov_oidc, method=AUTH_METHOD_API_KEY, provider="keycloak-mefp", is_signed=False, subject_loa=LOA_2)

    with pytest.raises(PolicyViolationError, match="AUTH_PROVIDER_NOT_ALLOWED"):
        validate_auth_governance(gov_oidc, method=AUTH_METHOD_OIDC, provider="github-oidc", is_signed=False, subject_loa=LOA_2)

    gov_strict = {
        "allowed_methods": [AUTH_METHOD_X509_SIGNATURE],
        "allowed_providers": ["bo-adsib-ley164"],
        "require_signature": True,
        "min_loa": LOA_3,
    }
    with pytest.raises(PolicyViolationError, match="SIGNATURE_REQUIRED"):
        validate_auth_governance(gov_strict, method=AUTH_METHOD_X509_SIGNATURE, provider="bo-adsib-ley164", is_signed=False, subject_loa=LOA_3)

    validate_auth_governance(gov_strict, method=AUTH_METHOD_X509_SIGNATURE, provider="bo-adsib-ley164", is_signed=True, subject_loa=LOA_3)

    # Self-sovereign machine SSH keys (zero external IdP/PKI required)
    from datamesh.domain.layers import AUTH_METHOD_SSH_KEY, LOA_1
    k1 = Ed25519PrivateKey.generate().public_key().public_bytes(
        encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw
    ).hex()
    k2 = Ed25519PrivateKey.generate().public_key().public_bytes(
        encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw
    ).hex()
    gov_ssh = {
        "allowed_methods": [AUTH_METHOD_SSH_KEY],
        "allowed_public_keys": [k1],
        "require_signature": True,
        "min_loa": LOA_1,
    }
    validate_auth_governance(gov_ssh, method=AUTH_METHOD_SSH_KEY, is_signed=True, subject_loa=LOA_1, presented_public_key=k1)
    with pytest.raises(PolicyViolationError, match="PUBLIC_KEY_NOT_ALLOWED"):
        validate_auth_governance(gov_ssh, method=AUTH_METHOD_SSH_KEY, is_signed=True, subject_loa=LOA_1, presented_public_key=k2)
