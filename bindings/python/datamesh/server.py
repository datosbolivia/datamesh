from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional

import datamesh as dm
from datamesh.adapters.engine.sql_utils import read_expression
from datamesh.domain.errors import PolicyViolationError
from datamesh.net import open_safe_url, validate_proxy_url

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
    req = urllib.request.Request(url, headers={"User-Agent": "DataMesh-Handshake/0.4.1"})
    try:
        with open_safe_url(req, timeout=timeout) as resp:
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


_GOV_STORE_INIT_LOCK = threading.Lock()


def _is_allowed_mcp_origin(origin: Optional[str]) -> bool:
    if not origin or not origin.strip():
        return True
    low = origin.strip().lower()
    return low.startswith((
        "http://localhost",
        "https://localhost",
        "http://127.0.0.1",
        "https://127.0.0.1",
        "http://[::1]",
        "https://[::1]",
    ))


class DataMeshServerHandler(BaseHTTPRequestHandler):
    """HTTP Request Handler providing REST API, CORS Proxy, and MCP JSON-RPC 2.0 endpoints."""

    def _gov_store(self):
        store = getattr(self.server, "_okf_gov_store", None)
        if store is not None:
            return store
        with _GOV_STORE_INIT_LOCK:
            store = getattr(self.server, "_okf_gov_store", None)
            if store is None:
                from datamesh.adapters.storage.sqlite_governance import SQLiteGovernanceStore
                db_path = os.environ.get("OKF_GOVERNANCE_DB", ":memory:")
                store = SQLiteGovernanceStore(db_path)
                self.server._okf_gov_store = store
                self.server._okf_mcp_sessions = {"default"}
            return store

    def _mcp_sessions(self) -> set[str]:
        self._gov_store()
        return getattr(self.server, "_okf_mcp_sessions", {"default"})

    def _oversight_pub_bytes(self) -> Optional[bytes]:
        import base64 as _b64

        raw = getattr(self.server, "_okf_oversight_pub", None)
        if raw is None:
            raw = (
                os.environ.get("OKF_AUDIT_ESCROW_PUBKEY")
                or os.environ.get("OKF_OVERSIGHT_PUBKEY")
                or ""
            ).strip()
        if not raw:
            return None
        if isinstance(raw, (bytes, bytearray)):
            pub = bytes(raw)
        elif isinstance(raw, str):
            text = raw.strip()
            try:
                pub = bytes.fromhex(text)
            except ValueError:
                padded = text + "=" * ((4 - len(text) % 4) % 4)
                pub = _b64.urlsafe_b64decode(padded)
        else:
            raise ValueError("Invalid oversight X25519 public key type")
        if len(pub) != 32:
            raise ValueError("Oversight X25519 public key must be 32 bytes")
        return pub

    def _effective_htu(self, path_only: str) -> str:
        proto = self.headers.get("X-Forwarded-Proto") or "http"
        host = self.headers.get("Host") or f"{self.server.server_address[0]}:{self.server.server_address[1]}"
        return f"{proto.lower()}://{host}{path_only}"

    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", DEFAULT_CORS_ORIGIN)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header(
            "Access-Control-Allow-Headers",
            "Content-Type, Authorization, DPoP, Content-Digest, Signature, Signature-Input, Mcp-Session-Id, X-Requested-With",
        )
        self.send_header("Access-Control-Expose-Headers", "OKF-Receipt, Mcp-Session-Id, X-OKF-LLM-Context")

    def do_OPTIONS(self):
        self.send_response(200)
        self._send_cors_headers()
        self.end_headers()

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in ("/mcp", "/rpc"):
            if not _is_allowed_mcp_origin(self.headers.get("Origin")):
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(b'{"error": "Untrusted Origin rejected"}')
                return
            sess_id = (self.headers.get("Mcp-Session-Id") or "").strip()
            if not sess_id:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(b'{"error": "Mcp-Session-Id header is required for DELETE /mcp"}')
                return
            from datamesh.mcp_server import close_mcp_session
            close_mcp_session(sess_id)
            self._mcp_sessions().discard(sess_id)
            self.send_response(204)
            self._send_cors_headers()
            self.end_headers()
            return
        self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(b'{"error": "Endpoint not found"}')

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
                "version": "0.4.1",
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
                "context_urn": "urn:okf:ns:v0.4",
                "schema_version": "0.4.1",
                "service": "datamesh-server",
                "version": "0.4.1",
                "protocol": "OKF/ODKF v0.4",
                "rfc_support": ["RFC-0002"],
                "layers": ["L0", "L1", "L2", "L3"],
                "modalities": {
                    "L0": ["static-http-range", "llms-txt", "dcat-jsonld"],
                    "L1": ["attested-computation", "openapi-3.1", "okf-cli", "mcp-streamable-http"],
                    "L2": ["governed-sql-post", "ast-allowlist"],
                    "L3": ["clean-room-g2g", "audit-escrow"],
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
                    "type": "layered",
                    "required": False,
                    "schemes": ["did:github", "openssh", "ed25519", "dpop+ed25519"],
                    "handshake_endpoint": "/api/v1/handshake",
                    "grants_endpoint": "/okf/v1/grants",
                    "receipt_header": "OKF-Receipt",
                    "L0": {"type": "none", "required_loa": "LoA-0"},
                    "L1": {"type": "signed-conformant-request", "required_loa": "LoA-1", "schemes": ["github-id", "orcid", "ed25519"]},
                    "L2": {"type": "dpop+ed25519", "required_loa": "LoA-2", "schemes": ["did:web", "mtls-rfc8705", "x509-qes"]},
                    "L3": {"type": "dpop+ed25519", "required_loa": "LoA-3", "schemes": ["x509-qes", "mtls-rfc8705"]},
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
                    "attest": "/api/attest",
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

        # 1.6 MCP Streamable HTTP GET SSE endpoint (/mcp)
        if path in ("/mcp", "/rpc"):
            if not _is_allowed_mcp_origin(self.headers.get("Origin")):
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(b'{"error": "Untrusted Origin rejected"}')
                return
            sess_id = (self.headers.get("Mcp-Session-Id") or "").strip()
            if sess_id and sess_id not in self._mcp_sessions():
                self.send_response(404)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(b'{"error": "Unknown MCP session"}')
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(b": okf-mcp-stream\n\n")
            self.wfile.flush()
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
                    headers={"User-Agent": "DataMesh-Sovereign-Proxy/0.4.1 (+https://github.com/open-knowledge-format/open-knowledge-format)"},
                )
                resp_ctx = open_safe_url(req, timeout=30)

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
                accept_hdr = (self.headers.get("Accept") or "").lower()
                self.send_response(200)
                self.send_header("Vary", "Accept")
                if "application/ld+json" in accept_hdr:
                    self.send_header("Content-Type", "application/ld+json")
                    payload = {
                        "@context": "/.well-known/okf-context.jsonld",
                        "@type": "dcat:Catalog",
                        "dcterms:title": "OKF Sovereign Catalog",
                        "dcat:dataset": res if isinstance(res, list) else (res.get("entries") if isinstance(res, dict) else res),
                    }
                    self._send_cors_headers()
                    self.end_headers()
                    self.wfile.write(json.dumps(payload, default=str).encode("utf-8"))
                else:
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
            if not _is_allowed_mcp_origin(self.headers.get("Origin")):
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(b'{"error": "Untrusted Origin rejected"}')
                return
            try:
                import secrets as _sec
                rpc_req = json.loads(body.decode("utf-8"))
                from datamesh.mcp_server import handle_jsonrpc
                req_sess = (self.headers.get("Mcp-Session-Id") or "").strip()
                if rpc_req.get("method") == "initialize" and not req_sess:
                    req_sess = "mcp_" + _sec.token_hex(12)
                    self._mcp_sessions().add(req_sess)
                rpc_resp = handle_jsonrpc(rpc_req, session_id=req_sess or "default")

                if rpc_resp is None:
                    self.send_response(202)
                    self._send_cors_headers()
                    self.end_headers()
                    return

                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                if req_sess:
                    self.send_header("Mcp-Session-Id", req_sess)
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

        # 1.5 L1 Attested Computation stub (501 until v0.5.0 Wasmtime/attested runner)
        if path == "/api/attest":
            self.send_response(501)
            self.send_header("Content-Type", "application/json")
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(json.dumps({
                "error_code": "L1_ATTEST_NOT_ENABLED",
                "error": "L1 attested computation execution is scheduled for v0.5.0",
            }).encode("utf-8"))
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
                compute_actor_pseudonym,
                compute_rfc9530_content_digest,
                meets_loa,
                parse_access_layer,
                required_loa_for_layer,
                sign_okf_receipt,
                verify_dpop_proof,
                verify_rfc9530_content_digest,
            )
            from datamesh.domain.policy import compute_effective_policy, evaluate_query_with_profile
            try:
                store = self._gov_store()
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
                    auth_hdr = str(self.headers.get("Authorization") or "").strip()
                    resource_uri = str(req_json.get("resource_uri") or "")
                    if not auth_hdr:
                        if self.headers.get("X-OKF-Grant-ID"):
                            self.send_response(401)
                            self.send_header("Content-Type", "application/json")
                            self.send_header("WWW-Authenticate", 'DPoP error="invalid_request", algs="EdDSA"')
                            self._send_cors_headers()
                            self.end_headers()
                            self.wfile.write(json.dumps({"error": "Bare X-OKF-Grant-ID bearer token rejected; send Authorization: DPoP <grant_id>"}).encode("utf-8"))
                            return
                        challenge = build_policy_consent_challenge(resource_uri, access_layer)
                        store.save_nonce(challenge["nonce"], resource_uri, challenge["policy_jcs_sha256"])
                        self.send_response(428)
                        self.send_header("Content-Type", "application/json")
                        self._send_cors_headers()
                        self.end_headers()
                        self.wfile.write(json.dumps(challenge).encode("utf-8"))
                        return

                    if not auth_hdr.lower().startswith("dpop "):
                        self.send_response(401)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("WWW-Authenticate", 'DPoP error="invalid_token", algs="EdDSA"')
                        self._send_cors_headers()
                        self.end_headers()
                        self.wfile.write(json.dumps({"error": "Authorization header must use DPoP scheme"}).encode("utf-8"))
                        return
                    grant_id = auth_hdr[5:].strip()
                    digest_hdr = str(self.headers.get("Content-Digest") or "").strip()
                    dpop_hdr = str(self.headers.get("DPoP") or "").strip()
                    if not digest_hdr or not verify_rfc9530_content_digest(digest_hdr, body):
                        self.send_response(401)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("WWW-Authenticate", 'DPoP error="invalid_digest", algs="EdDSA"')
                        self._send_cors_headers()
                        self.end_headers()
                        self.wfile.write(json.dumps({"error": "Missing or mismatched RFC 9530 Content-Digest header"}).encode("utf-8"))
                        return
                    if not dpop_hdr:
                        self.send_response(401)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("WWW-Authenticate", 'DPoP error="invalid_dpop_proof", algs="EdDSA"')
                        self._send_cors_headers()
                        self.end_headers()
                        self.wfile.write(json.dumps({"error": "Missing DPoP proof JWT header"}).encode("utf-8"))
                        return

                    # Look up grant row for JKT before consuming quota
                    row = store._conn.execute("SELECT * FROM policy_grants WHERE grant_id = ?", (grant_id,)).fetchone()
                    if row is None:
                        challenge = build_policy_consent_challenge(resource_uri, access_layer)
                        store.save_nonce(challenge["nonce"], resource_uri, challenge["policy_jcs_sha256"])
                        self.send_response(428)
                        self.send_header("Content-Type", "application/json")
                        self._send_cors_headers()
                        self.end_headers()
                        self.wfile.write(json.dumps(challenge).encode("utf-8"))
                        return

                    try:
                        jti = verify_dpop_proof(
                            dpop_hdr,
                            "POST",
                            self._effective_htu(path),
                            access_token=grant_id,
                            expected_jkt=str(row["cnf_jkt"]),
                        )
                        store.record_dpop_jti(jti)
                    except ValueError as dpop_err:
                        self.send_response(401)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("WWW-Authenticate", 'DPoP error="invalid_dpop_proof", algs="EdDSA"')
                        self._send_cors_headers()
                        self.end_headers()
                        self.wfile.write(json.dumps({"error": str(dpop_err)}).encode("utf-8"))
                        return

                    grant = store.consume_grant(grant_id, access_layer, resource_uri)
                    if not grant:
                        challenge = build_policy_consent_challenge(resource_uri, access_layer)
                        store.save_nonce(challenge["nonce"], resource_uri, challenge["policy_jcs_sha256"])
                        self.send_response(428)
                        self.send_header("Content-Type", "application/json")
                        self._send_cors_headers()
                        self.end_headers()
                        self.wfile.write(json.dumps(challenge).encode("utf-8"))
                        return
                    if not meets_loa(grant.get("loa", ""), required_loa_for_layer(access_layer)):
                        raise PolicyViolationError(f"INSUFFICIENT_LOA: layer {access_layer} requires {required_loa_for_layer(access_layer)}")
                    active_grant = grant

                req_policy = req_json.get("policy")
                if isinstance(req_policy, str) and not req_policy.strip():
                    req_policy = None
                is_governed = (access_layer in (LAYER_L2, LAYER_L3)) or (req_policy is not None)
                effective_policy = req_policy
                if access_layer in (LAYER_L2, LAYER_L3):
                    if effective_policy is None or (isinstance(effective_policy, str) and effective_policy.strip().lower() == "allow_all"):
                        effective_policy = "zero_microdata"

                caller_identity = {"role": "public", "trust_tier": "unverified"}
                if effective_policy is not None:
                    profile = compute_effective_policy(effective_policy, caller_identity)
                    from datamesh.domain.sql_ast import validate_sql_ast
                    validate_sql_ast(sql_query, profile)
                    decision = evaluate_query_with_profile(profile, sql_query)
                    if not decision.get("allowed", False):
                        raise PolicyViolationError(decision.get("reason") or "Query rejected by policy.")

                if is_governed:
                    import re as _re
                    from datamesh.adapters.engine.duckdb_engine import slugify
                    engine = dm._runtime.duckdb_engine
                    raw_mapping = req_json.get("table_mapping")
                    sandbox_mapping: Dict[str, str] = {}
                    exec_sql = sql_query
                    if isinstance(raw_mapping, dict) and raw_mapping:
                        import tempfile as _tf
                        from datamesh.constants import get_cache_dir, get_workspace_search_dirs
                        allowed_roots = [
                            os.path.realpath(str(get_cache_dir())),
                            os.path.realpath(_tf.gettempdir()),
                            *(os.path.realpath(str(d)) for d in get_workspace_search_dirs()),
                        ]
                        registered_paths = {os.path.realpath(v) for v in engine._registered_views.values() if isinstance(v, str)}
                        for idx, (alias, path_val) in enumerate(raw_mapping.items()):
                            if not isinstance(alias, str) or not isinstance(path_val, str):
                                continue
                            real_p = os.path.realpath(path_val)
                            if real_p not in registered_paths and not any(
                                real_p == r or real_p.startswith(r + os.sep) for r in allowed_roots
                            ):
                                raise PolicyViolationError(
                                    f"table_mapping path for '{alias}' is outside permitted cache/workspace roots"
                                )
                            clean_alias = alias if _re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", alias) else (slugify(alias) or f"tbl_{idx}")
                            if clean_alias != alias:
                                exec_sql = exec_sql.replace(f"'{alias}'", f'"{clean_alias}"').replace(f'"{alias}"', f'"{clean_alias}"')
                            sandbox_mapping[clean_alias] = real_p
                    else:
                        for idx, table_ref in enumerate(engine._extract_table_references(sql_query)):
                            phys = engine._registered_views.get(table_ref)
                            if not phys and engine.resolver_usecase:
                                resolved = engine.resolver_usecase.resolve(table_ref)
                                if resolved:
                                    phys = str(resolved.local_path)
                            if not phys and engine.catalog_resolver:
                                phys = engine.catalog_resolver(table_ref)
                            if not phys:
                                phys = engine._resolve_table_locally(table_ref)
                            if not phys:
                                raise RuntimeError(
                                    f"DuckDB SQL execution error: Could not resolve table reference '{table_ref}'."
                                )
                            clean_alias = table_ref if _re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", table_ref) else (slugify(table_ref) or f"tbl_{idx}")
                            if clean_alias != table_ref:
                                exec_sql = exec_sql.replace(f"'{table_ref}'", f'"{clean_alias}"').replace(f'"{table_ref}"', f'"{clean_alias}"')
                            sandbox_mapping[clean_alias] = phys
                    res = engine.execute_sql_sandboxed(
                        exec_sql,
                        table_mapping=sandbox_mapping,
                        policy=effective_policy,
                        identity=caller_identity,
                    )
                else:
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
                    from datamesh.domain.layers import seal_audit_escrow
                    actor_pseudo = compute_actor_pseudonym(store.get_or_create_epoch_key(), active_grant.get("subject_id") or "")
                    oversight_pub = self._oversight_pub_bytes()
                    escrow_env = None
                    if oversight_pub is not None:
                        evidence = json.dumps(
                            {
                                "subject_id": str(active_grant.get("subject_id") or ""),
                                "grant_id": str(active_grant.get("grant_id") or ""),
                                "dpv_purpose": str(active_grant.get("dpv_purpose") or ""),
                                "loa": str(active_grant.get("loa") or ""),
                            },
                            separators=(",", ":"),
                        ).encode("utf-8")
                        escrow_env = seal_audit_escrow(evidence, oversight_pub)
                    signed = store.append_receipt_and_escrow(
                        sign_okf_receipt,
                        {
                            "grant_id": active_grant["grant_id"],
                            "policy_jcs_sha256": active_grant["policy_jcs_sha256"],
                            "request_digest": compute_rfc9530_content_digest(body),
                            "response_digest": compute_rfc9530_content_digest(resp_bytes),
                        },
                        actor_pseudo,
                        escrow_env=escrow_env,
                    )
                    rcpt_raw = json.dumps(signed).encode("utf-8")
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
            import hashlib as _hl
            import secrets as _sec
            from datamesh.domain.crypto import canonicalize_jcs, verify_ed25519_signature
            from datamesh.domain.errors import UnenforceablePolicyConstraintError
            from datamesh.domain.layers import (
                LAYER_L0,
                LAYER_L1,
                LOA_1,
                compute_actor_pseudonym,
                compute_ed25519_jkt,
                meets_loa,
                parse_access_layer,
                required_loa_for_layer,
            )
            try:
                store = self._gov_store()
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

                store.consume_nonce(
                    str(adhesion["nonce"]),
                    str(adhesion.get("resource_uri") or ""),
                    str(adhesion["policy_jcs_sha256"]),
                )

                loa = str(req_json.get("loa") or LOA_1).strip()
                req_loa = required_loa_for_layer(layer)
                if not meets_loa(loa, req_loa):
                    raise PolicyViolationError(f"INSUFFICIENT_LOA: layer {layer} requires {req_loa}, got {loa}")

                max_q = int(req_json.get("max_queries") or 100)
                if max_q <= 0 or max_q > 1000:
                    max_q = 100
                eph_pub = str(adhesion.get("ephemeral_pub_hex") or subject_pub).strip()
                try:
                    eph_bytes = bytes.fromhex(eph_pub)
                except ValueError as exc:
                    raise ValueError("ephemeral_pub_hex must be hex-encoded Ed25519 public key") from exc
                if len(eph_bytes) != 32:
                    raise ValueError("ephemeral_pub_hex must be 32 bytes")
                jkt = compute_ed25519_jkt(eph_bytes)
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
                actor_pseudo = compute_actor_pseudonym(store.get_or_create_epoch_key(), subject_id)
                store.save_grant(grant, actor_pseudo)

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

class ReusableHTTPServer(ThreadingHTTPServer):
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
    sys.stderr.write(f"  - REST Query: POST {addr_display}/api/query\n")
    sys.stderr.write(f"  - MCP RPC:    {addr_display}/mcp\n")
    sys.stderr.flush()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        sys.stderr.write("\nDataMesh Server shutting down gracefully...\n")
        httpd.server_close()
