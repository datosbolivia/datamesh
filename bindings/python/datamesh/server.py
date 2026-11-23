from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Dict, Optional

import datamesh as dm
from datamesh.adapters.engine.sql_utils import read_expression
from datamesh.domain.errors import PolicyViolationError
from datamesh.net import open_url, validate_proxy_url

DEFAULT_CORS_ORIGIN = os.environ.get("DATAMESH_CORS_ORIGIN", "*")

_GH_KEYS_CACHE: Dict[str, tuple[float, str]] = {}

def fetch_github_public_keys(username: str, timeout: int = 10) -> str:
    """Fetches public OpenSSH keys from GitHub for a given username with 5-minute cache."""
    now = time.time()
    if username in _GH_KEYS_CACHE:
        ts, keys = _GH_KEYS_CACHE[username]
        if now - ts < 300:
            return keys
    url = f"https://github.com/{username}.keys"
    req = urllib.request.Request(url, headers={"User-Agent": "DataMesh-Handshake/0.2.0"})
    try:
        with open_url(req, timeout=timeout) as resp:
            keys_data = resp.read().decode("utf-8")
        _GH_KEYS_CACHE[username] = (now, keys_data)
        return keys_data
    except Exception as e:
        raise ValueError(f"Could not retrieve public keys for GitHub user '{username}': {e}") from e


def process_handshake(
    payload: Dict[str, Any],
    bridge: Optional[Any] = None,
) -> Dict[str, Any]:
    """Processes an identity handshake using OpenSSH GitHub DID and returns effective policy profile."""
    from datamesh.adapters.go_bridge import GoCoreBridge
    from datamesh.domain.models import compute_effective_policy_fallback

    bridge = bridge or GoCoreBridge()
    did = str(payload.get("did") or "").strip()
    claimed_pub_key = str(payload.get("public_key") or "").strip()
    challenge = str(payload.get("challenge") or "").strip()
    signature = str(payload.get("signature") or "").strip()
    dataset_policy = payload.get("dataset_policy") or payload.get("policy")
    github_keys_raw = payload.get("github_keys_raw")

    identity: Dict[str, Any] = {
        "id": "anonymous",
        "role": "public",
        "trust_tier": "unverified",
        "public_key": "",
    }

    if did:
        if not did.startswith("did:github:"):
            raise ValueError(f"Unsupported DID scheme '{did}'; only 'did:github:<user>' is supported.")
        username = did.split(":", 2)[2].strip()
        if not username:
            raise ValueError("Empty username in did:github:<user> scheme.")

        if not github_keys_raw:
            github_keys_raw = fetch_github_public_keys(username)

        # 1. Match OpenSSH public key against GitHub keys
        matched = False
        pub_key_hex = ""
        if bridge and bridge.available:
            verify_res = bridge.verify_github_identity(did, claimed_pub_key, github_keys_raw)
            if isinstance(verify_res, dict) and verify_res.get("matched"):
                matched = True
                pub_key_hex = verify_res.get("public_key_hex", "")
        else:
            # Fallback check
            for line in (github_keys_raw or "").splitlines():
                line = line.strip()
                if claimed_pub_key and (claimed_pub_key in line or line in claimed_pub_key):
                    matched = True
                    pub_key_hex = claimed_pub_key
                    break

        if not matched:
            raise ValueError(f"Claimed public key does not match GitHub public keys for user '{username}'.")

        # 2. Verify cryptographic challenge signature (fail-closed: mandatory for DID auth; zero mock fallback)
        if not challenge or not signature:
            raise ValueError(
                "Cryptographic challenge and signature are required to authenticate a DID."
            )

        valid_sig = False
        if bridge and bridge.available and pub_key_hex:
            sig_res = bridge.verify_signature(pub_key_hex, challenge, signature)
            if isinstance(sig_res, dict) and sig_res.get("valid"):
                valid_sig = True
        else:
            from datamesh.domain.crypto import verify_ed25519_signature
            valid_sig = verify_ed25519_signature(pub_key_hex or claimed_pub_key, challenge.encode("utf-8"), signature)

        if not valid_sig:
            raise ValueError("Cryptographic challenge signature verification failed.")

        # Never trust caller-supplied role (prevents privilege escalation to admin).
        # Authenticated GitHub DID receives server-assigned role 'analyst' (or 'public' by default).
        identity = {
            "id": did,
            "role": "analyst",
            "trust_tier": "machine-confirmed",
            "public_key": pub_key_hex,
        }

    # 3. Compute Effective Policy Profile for caller
    effective_profile: Dict[str, Any]
    if dataset_policy:
        if bridge and bridge.available:
            effective_profile = bridge.compute_effective_policy(dataset_policy, identity) or {}
        else:
            effective_profile = compute_effective_policy_fallback(dataset_policy, identity)
    else:
        effective_profile = {
            "role": identity["role"],
            "trust_tier": identity["trust_tier"],
            "allowed": True,
            "aggregate_only": False,
            "hidden_columns": [],
            "hashed_columns": [],
            "row_filters": [],
            "active_rule_ids": [],
        }

    return {
        "status": "authenticated",
        "identity": identity,
        "effective_policy": effective_profile,
        "server_time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


class DataMeshServerHandler(BaseHTTPRequestHandler):
    """HTTP Request Handler providing REST API, CORS Proxy, and MCP JSON-RPC 2.0 endpoints."""


    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", DEFAULT_CORS_ORIGIN)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Requested-With")

    def do_OPTIONS(self):
        self.send_response(200)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query_params = urllib.parse.parse_qs(parsed.query)

        # 1. Health check & Ping
        if path in ("/health", "/ping", "/proxy/ping"):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self._send_cors_headers()
            self.end_headers()
            resp = {
                "status": "ok",
                "pong": True,
                "service": "datamesh-server",
                "runtime": "python",
                "version": "0.3.0",
                "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            self.wfile.write(json.dumps(resp).encode("utf-8"))
            return

        # 1.4 Node-local dereferenceable W3C JSON-LD 1.1 Context (/.well-known/okf-context.jsonld)
        if path == "/.well-known/okf-context.jsonld":
            from datamesh.domain.w3c import W3C_STANDARD_NAMESPACES
            self.send_response(200)
            self.send_header("Content-Type", "application/ld+json")
            self._send_cors_headers()
            self.end_headers()
            ctx = {"@version": 1.1}
            ctx.update(W3C_STANDARD_NAMESPACES)
            ctx.update({
                "type": "@type",
                "resource": "@id",
                "id": "@id",
                "title": "dcterms:title",
                "description": "dcterms:description",
                "license": "dcterms:license",
                "tags": "dcat:keyword",
                "contracts": "dcterms:conformsTo",
                "sources": "prov:wasDerivedFrom",
                "generated": "prov:qualifiedGeneration",
                "verified": "prov:wasAttributedTo",
                "policy": "odrl:hasPolicy",
                "policies": "odrl:hasPolicy",
                "quality": "dqv:hasQualityMeasurement",
                "stale_after": "okf:staleAfter",
                "access_layer": "okf:accessLayer",
                "exact_match": "skos:exactMatch",
                "close_match": "skos:closeMatch",
                "broader": "skos:broader",
                "spatial": "dcterms:spatial",
                "temporal": "dcterms:temporal",
            })
            self.wfile.write(json.dumps({"@context": ctx}).encode("utf-8"))
            return

        # 1.5 Protocol Discovery & Authentication Specs
        if path in ("/.well-known/datamesh.json", "/.well-known/okf.json"):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self._send_cors_headers()
            self.end_headers()
            host_header = self.headers.get("Host") or "127.0.0.1:8000"
            origin = f"http://{host_header}"
            info = {
                "@context": "/.well-known/okf-context.jsonld",
                "context_urn": "urn:okf:ns:v0.3",
                "schema_version": "0.4.0",
                "service": "datamesh-server",
                "version": "0.4.0",
                "protocol": "OKF/ODKF v0.4",
                "rfc_support": ["RFC-0002"],
                "layers": ["L0", "L1", "L2"],
                "modalities": {
                    "L0": ["static-http-range", "llms-txt", "dcat-jsonld"],
                    "L1": ["attested-computation", "openapi-3.1", "okf-cli", "mcp-streamable-http"],
                    "L2": ["governed-sql-post", "ast-allowlist"],
                },
                "catalog": {
                    "name": "datamesh_sovereign_node",
                    "title": "DataMesh Sovereign Node",
                    "type": "okf",
                    "catalog_url": f"{origin}/api/catalog",
                    "api_endpoint": f"{origin}/api/query",
                    "description": "Sovereign DataMesh HTTP, DuckDB SQL & MCP Node",
                },
                "auth": {
                    "type": "none",
                    "required": False,
                    "schemes": ["did:github", "openssh", "ed25519"],
                    "handshake_endpoint": "/api/v1/handshake",
                    "grants_endpoint": "/okf/v1/grants",
                    "receipt_header": "OKF-Receipt",
                    "L0": {"type": "none", "required_loa": "LoA-0"},
                    "L1": {"type": "signed-conformant-request", "required_loa": "LoA-1", "schemes": ["github-id", "orcid", "ed25519"]},
                    "L2": {"type": "signed-conformant-request", "required_loa": "LoA-2", "schemes": ["did:web", "mtls-rfc8705", "x509-qes"]},
                },
                "capabilities": {
                    "search": True,
                    "sql_query": True,
                    "knowledge_graph": True,
                    "catalog": True,
                    "mcp": True,
                    "proxy": True,
                    "granular_policy": True,
                    "openssh_handshake": True,
                    "layered_access": True,
                    "signed_grants": True,
                },
                "endpoints": {
                    "catalog": "/api/catalog",
                    "query": "/api/query",
                    "sql": "/api/sql",
                    "grants": "/okf/v1/grants",
                    "mcp": "/mcp",
                    "handshake": "/api/v1/handshake",
                },
                "mcp": {
                    "transport": "streamable-http",
                    "protocol_version": "2025-03-26",
                    "supports_elicitation": True,
                    "context_isolation_required_layers": ["L3"],
                },
            }
            self.wfile.write(json.dumps(info).encode("utf-8"))
            return


        # 2. CORS Proxy Endpoint (/proxy?url=...)
        if path == "/proxy":
            target_url = query_params.get("url", [None])[0]
            if not target_url:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(b'{"error": "Missing \'url\' query parameter"}')
                return

            # SSRF guard: only http/https to allowed (non-private) hosts.
            try:
                validate_proxy_url(target_url)
            except (ValueError, PermissionError) as guard_err:
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(guard_err)}).encode("utf-8"))
                return

            # A. First check if DataMesh runtime resolver can resolve target_url
            try:
                resolved = dm.resolve_resource(target_url)
                if resolved and resolved.local_path and os.path.exists(resolved.local_path):
                    local_p = str(resolved.local_path)
                    # If target requested .csv but resolved is .parquet or .zip, convert on the fly if needed or stream
                    wants_csv = target_url.lower().endswith(".csv")
                    is_parquet = local_p.lower().endswith(".parquet")
                    is_zip = local_p.lower().endswith(".zip")
                    
                    if wants_csv and is_parquet:
                        import duckdb
                        conn = duckdb.connect(database=":memory:")
                        try:
                            csv_data = conn.execute(f"SELECT * FROM {read_expression(local_p)}").fetchdf().to_csv(index=False).encode("utf-8")
                        finally:
                            conn.close()
                        self.send_response(200)
                        self.send_header("Content-Type", "text/csv; charset=utf-8")
                        self._send_cors_headers()
                        self.end_headers()
                        self.wfile.write(csv_data)
                        return
                    elif wants_csv and is_zip:
                        from datamesh.adapters.storage.zip_extractor import extract_zip_tabular_resource
                        extracted_p, _ = extract_zip_tabular_resource(local_p)
                        if extracted_p:
                            import duckdb
                            conn = duckdb.connect(database=":memory:")
                            try:
                                csv_data = conn.execute(f"SELECT * FROM {read_expression(extracted_p)}").fetchdf().to_csv(index=False).encode("utf-8")
                            finally:
                                conn.close()
                            self.send_response(200)
                            self.send_header("Content-Type", "text/csv; charset=utf-8")
                            self._send_cors_headers()
                            self.end_headers()
                            self.wfile.write(csv_data)
                            return
                    else:
                        content_type = "application/octet-stream"
                        if local_p.endswith(".parquet"):
                            content_type = "application/vnd.apache.parquet"
                        elif local_p.endswith(".csv"):
                            content_type = "text/csv; charset=utf-8"
                        elif local_p.endswith(".json"):
                            content_type = "application/json"
                        elif local_p.endswith(".zip"):
                            content_type = "application/zip"
                        
                        with open(local_p, "rb") as f:
                            file_bytes = f.read()

                        self.send_response(200)
                        self.send_header("Content-Type", content_type)
                        self._send_cors_headers()
                        self.end_headers()
                        self.wfile.write(file_bytes)
                        return
            except Exception as resolve_err:
                sys.stderr.write(f"[datamesh serve] Resolver fallback skipped: {resolve_err}\n")

            # B. Direct HTTP fetch attempt (TLS verification on unless DATAMESH_INSECURE_TLS=1)
            try:
                req = urllib.request.Request(
                    target_url,
                    headers={"User-Agent": "DataMesh-Sovereign-Proxy/0.2.0 (+https://datosbolivia.org)"},
                )
                resp_ctx = open_url(req, timeout=30)

                with resp_ctx as resp:
                    status_code = resp.status
                    content_type = resp.headers.get("Content-Type", "application/octet-stream")
                    body = resp.read()

                self.send_response(status_code)
                self.send_header("Content-Type", content_type)
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(body)
                return
            except urllib.error.HTTPError as e:
                self.send_response(e.code)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps({"error": f"Upstream HTTP {e.code}: {e.reason}"}).encode("utf-8"))
                return
            except Exception as e:
                self.send_response(502)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps({"error": f"Proxy request failed: {str(e)}"}).encode("utf-8"))
                return

        # 3. REST API: /api/catalog
        if path == "/api/catalog":
            cat_url = query_params.get("url", [None])[0]
            try:
                res = dm.discover(cat_url)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps(res, default=str).encode("utf-8"))
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            return

        # 4. REST API: GET /api/sql is disabled for security (use POST /api/query)
        if path in ("/api/sql", "/api/query"):
            self.send_response(405)
            self.send_header("Content-Type", "application/json")
            self.send_header("Allow", "POST, OPTIONS")
            if path == "/api/sql":
                self.send_header("Deprecation", "true")
                self.send_header("Link", '</api/query>; rel="successor-version"')
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(b'{"error": "GET SQL queries are disabled for security; use POST /api/query with a JSON body"}')
            return

        # Not found
        self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(b'{"error": "Endpoint not found"}')

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length)

        # 1. MCP Server / JSON-RPC 2.0 Endpoint (/mcp)
        if path in ("/mcp", "/rpc"):
            try:
                rpc_req = json.loads(body.decode("utf-8"))
                from datamesh.mcp_server import handle_jsonrpc
                rpc_resp = handle_jsonrpc(rpc_req)

                if rpc_resp is None:
                    self.send_response(202)
                    self._send_cors_headers()
                    self.end_headers()
                    return

                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps(rpc_resp, default=str).encode("utf-8"))
            except Exception as e:
                err_resp = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse or execution error: {str(e)}"},
                }
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps(err_resp).encode("utf-8"))
            return

        # 2. REST API: POST /api/query (canonical) & POST /api/sql (deprecated alias)
        if path in ("/api/query", "/api/sql"):
            import base64 as _b64
            from datamesh.domain.errors import UnenforceablePolicyConstraintError
            from datamesh.domain.layers import (
                LAYER_L1,
                LAYER_L2,
                LAYER_L3,
                build_policy_consent_challenge,
                compute_rfc9530_content_digest,
                meets_loa,
                parse_access_layer,
                required_loa_for_layer,
                sign_okf_receipt,
            )
            from datamesh.domain.policy import compute_effective_policy, evaluate_query_with_profile
            try:
                req_json = json.loads(body.decode("utf-8"))
                sql_query = req_json.get("query") or req_json.get("sql")
                if not sql_query:
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self._send_cors_headers()
                    self.end_headers()
                    self.wfile.write(b'{"error": "Missing \'query\' in request body"}')
                    return

                access_layer = parse_access_layer(req_json.get("access_layer"))
                if access_layer == LAYER_L1:
                    self.send_response(403)
                    self.send_header("Content-Type", "application/json")
                    self._send_cors_headers()
                    self.end_headers()
                    self.wfile.write(json.dumps({
                        "error_code": "L1_RAW_SQL_PROHIBITED",
                        "error": "Free-text SQL is prohibited on L1 resources; invoke a sanctioned attested computation or okf-cli contract.",
                    }).encode("utf-8"))
                    return

                active_grant = None
                if access_layer in (LAYER_L2, LAYER_L3):
                    grant_id = str(req_json.get("grant_id") or self.headers.get("X-OKF-Grant-ID") or "").strip()
                    grant_store = getattr(self.server, "_okf_grants", {})
                    grant = grant_store.get(grant_id)
                    now_ts = time.time()
                    if not grant or grant.get("revoked") or now_ts > grant.get("expires_ts", 0) or grant.get("used_queries", 0) >= grant.get("max_queries", 0):
                        challenge = build_policy_consent_challenge(
                            str(req_json.get("resource_uri") or ""),
                            access_layer,
                        )
                        self.send_response(428)
                        self.send_header("Content-Type", "application/json")
                        self._send_cors_headers()
                        self.end_headers()
                        self.wfile.write(json.dumps(challenge).encode("utf-8"))
                        return
                    if not meets_loa(grant.get("loa", ""), required_loa_for_layer(access_layer)):
                        raise PolicyViolationError(f"INSUFFICIENT_LOA: layer {access_layer} requires {required_loa_for_layer(access_layer)}")
                    grant["used_queries"] = int(grant.get("used_queries", 0)) + 1
                    active_grant = grant

                req_policy = req_json.get("policy")
                if req_policy is not None:
                    profile = compute_effective_policy(req_policy, {"role": "public", "trust_tier": "unverified"})
                    decision = evaluate_query_with_profile(profile, sql_query)
                    if not decision.get("allowed", False):
                        raise PolicyViolationError(decision.get("reason") or "Query rejected by policy.")

                res = dm.sql(sql_query)
                resp_bytes = json.dumps(res, default=str).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                if path == "/api/sql":
                    self.send_header("Deprecation", "true")
                    self.send_header("Link", '</api/query>; rel="successor-version"')
                if access_layer == LAYER_L3:
                    self.send_header("X-OKF-LLM-Context", "local-only")
                if active_grant is not None:
                    node_priv = getattr(self.server, "_okf_node_priv", None)
                    if node_priv is not None:
                        seq = getattr(self.server, "_okf_rcpt_seq", 0) + 1
                        self.server._okf_rcpt_seq = seq
                        prev_hash = getattr(self.server, "_okf_prev_rcpt_hash", "genesis")
                        rcpt = sign_okf_receipt(
                            {
                                "receipt_id": f"rcpt_{seq:06d}",
                                "grant_id": active_grant["grant_id"],
                                "policy_jcs_sha256": active_grant["policy_jcs_sha256"],
                                "request_digest": compute_rfc9530_content_digest(body),
                                "response_digest": compute_rfc9530_content_digest(resp_bytes),
                                "prev_receipt_hash": prev_hash,
                            },
                            node_priv,
                        )
                        rcpt_raw = json.dumps(rcpt).encode("utf-8")
                        import hashlib as _hl
                        self.server._okf_prev_rcpt_hash = "sha256:" + _hl.sha256(rcpt_raw).hexdigest()
                        rcpt_b64 = _b64.urlsafe_b64encode(rcpt_raw).decode("ascii").rstrip("=")
                        self.send_header("OKF-Receipt", rcpt_b64)
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(resp_bytes)
            except UnenforceablePolicyConstraintError as e:
                self.send_response(422)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            except PolicyViolationError as e:
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            return

        # 2.5 RFC-0002 Step 1: Signed Policy Adhesion & Ephemeral Grant Issuance (POST /okf/v1/grants)
        if path == "/okf/v1/grants":
            import base64 as _b64
            import hashlib as _hl
            import secrets as _sec
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            from datamesh.domain.crypto import canonicalize_jcs, verify_ed25519_signature
            from datamesh.domain.errors import UnenforceablePolicyConstraintError
            from datamesh.domain.layers import (
                LAYER_L0,
                LAYER_L1,
                LOA_1,
                meets_loa,
                parse_access_layer,
                required_loa_for_layer,
            )
            try:
                req_json = json.loads(body.decode("utf-8"))
                layer = parse_access_layer(req_json.get("access_layer"))
                if layer == LAYER_L0:
                    layer = LAYER_L1
                subject_id = str(req_json.get("subject_id") or "").strip()
                subject_pub = str(req_json.get("subject_public_key") or "").strip()
                adhesion = req_json.get("adhesion") or {}
                sig_hex = str(req_json.get("signature") or "").strip()
                if not subject_id or not subject_pub or not sig_hex or not isinstance(adhesion, dict):
                    raise ValueError("subject_id, subject_public_key, adhesion, and signature are required")
                if not adhesion.get("policy_jcs_sha256") or not adhesion.get("nonce"):
                    raise ValueError("adhesion.policy_jcs_sha256 and adhesion.nonce are required")

                digest = _hl.sha256(canonicalize_jcs(adhesion)).digest()
                if not verify_ed25519_signature(subject_pub, digest, sig_hex):
                    raise ValueError("Invalid cryptographic signature over PolicyAdhesionPayload")

                loa = str(req_json.get("loa") or LOA_1).strip()
                req_loa = required_loa_for_layer(layer)
                if not meets_loa(loa, req_loa):
                    raise PolicyViolationError(f"INSUFFICIENT_LOA: layer {layer} requires {req_loa}, got {loa}")

                max_q = int(req_json.get("max_queries") or 100)
                if max_q <= 0 or max_q > 1000:
                    max_q = 100
                eph_pub = str(adhesion.get("ephemeral_pub_hex") or subject_pub).strip()
                jkt = _b64.urlsafe_b64encode(_hl.sha256(eph_pub.encode("utf-8")).digest()).decode("ascii").rstrip("=")
                now_ts = time.time()
                grant = {
                    "grant_id": "grt_" + _sec.token_hex(12),
                    "subject_id": subject_id,
                    "access_layer": layer,
                    "loa": loa,
                    "resource_uri": str(adhesion.get("resource_uri") or ""),
                    "policy_jcs_sha256": str(adhesion.get("policy_jcs_sha256")),
                    "dpv_purpose": str(adhesion.get("dpv_purpose") or ""),
                    "ephemeral_pub_hex": eph_pub,
                    "cnf_jkt": jkt,
                    "max_queries": max_q,
                    "used_queries": 0,
                    "expires_ts": now_ts + 1800,
                    "expires_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_ts + 1800)),
                    "revoked": False,
                }
                if not hasattr(self.server, "_okf_grants"):
                    self.server._okf_grants = {}
                if not hasattr(self.server, "_okf_node_priv"):
                    self.server._okf_node_priv = Ed25519PrivateKey.generate()
                self.server._okf_grants[grant["grant_id"]] = grant

                self.send_response(201)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps(grant).encode("utf-8"))
            except UnenforceablePolicyConstraintError as e:
                self.send_response(422)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            except PolicyViolationError as e:
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            except ValueError as e:
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            return

        # 3. Authentication & Handshake: POST /api/v1/handshake
        if path in ("/api/v1/handshake", "/handshake"):
            try:
                req_json = json.loads(body.decode("utf-8"))
                handshake_res = process_handshake(req_json)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps(handshake_res, default=str).encode("utf-8"))
            except ValueError as ve:
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(ve)}).encode("utf-8"))
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            return


        # Not found
        self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(b'{"error": "Endpoint not found"}')

    def log_message(self, format, *args):
        # Terse logging
        sys.stderr.write(f"[datamesh serve] {args[0]} {args[1]} -> {args[2]}\n")
        sys.stderr.flush()

class ReusableHTTPServer(HTTPServer):
    allow_reuse_address = True

def run_server(host: str = "127.0.0.1", port: int = 8000):
    """Starts the DataMesh HTTP REST, CORS proxy, and MCP server.

    Binds to loopback by default; pass host='0.0.0.0' explicitly to expose it.
    """
    server_address = (host, port)
    httpd = ReusableHTTPServer(server_address, DataMeshServerHandler)

    addr_display = f"http://{host if host not in ('0.0.0.0', '') else 'localhost'}:{port}"
    sys.stderr.write(f"DataMesh Sovereign Server started on {addr_display}\n")
    sys.stderr.write(f"  - Health:     {addr_display}/health\n")
    sys.stderr.write(f"  - CORS Proxy: {addr_display}/proxy?url=<target_url>\n")
    sys.stderr.write(f"  - REST Cat:   {addr_display}/api/catalog\n")
    sys.stderr.write(f"  - REST SQL:   {addr_display}/api/sql?q=<sql_query>\n")
    sys.stderr.write(f"  - MCP RPC:    {addr_display}/mcp\n")
    sys.stderr.flush()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        sys.stderr.write("\nDataMesh Server shutting down gracefully...\n")
        httpd.server_close()
