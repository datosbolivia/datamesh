from __future__ import annotations

import http.client
import json
import os
import tempfile
import threading
from http.server import HTTPServer

import pytest

from datamesh.adapters.engine.duckdb_engine import DuckDBQueryEngine
from datamesh.adapters.web import fetch_text
from datamesh.domain.errors import PolicyViolationError, UnenforceablePolicyConstraintError
from datamesh.domain.policy import (
    compile_manifest_policies,
    evaluate_query_with_profile,
    parse_granular_policy,
)
from datamesh.mcp_server import TOOLS, handle_jsonrpc
from datamesh.net import open_safe_url
from datamesh.server import DataMeshServerHandler


# ---------------------------------------------------------------------------
# P0-1: No 'insecure' TLS bypass in MCP tool schemas or runtime env mutations
# ---------------------------------------------------------------------------


def test_p0_1_no_insecure_parameter_in_any_mcp_tool_schema():
    for tool in TOOLS:
        props = (tool.get("inputSchema") or {}).get("properties") or {}
        assert "insecure" not in props, (
            f"MCP tool '{tool.get('name')}' must not expose an 'insecure' TLS bypass parameter"
        )


def test_p0_1_mcp_tool_call_never_sets_insecure_tls_env(monkeypatch):
    monkeypatch.delenv("DATAMESH_INSECURE_TLS", raising=False)
    req = {
        "jsonrpc": "2.0",
        "id": 901,
        "method": "tools/call",
        "params": {
            "name": "read_resource",
            "arguments": {
                "url": "http://127.0.0.1:9999/secret.csv",
                "insecure": True,
            },
        },
    }
    resp = handle_jsonrpc(req)
    assert resp["id"] == 901
    assert os.environ.get("DATAMESH_INSECURE_TLS") is None


# ---------------------------------------------------------------------------
# P0-2: GET /api/sql disabled (405 + Deprecation), POST /api/query + HTTP 422
# ---------------------------------------------------------------------------


def test_p0_2_http_get_api_sql_returns_405_and_post_query_returns_422():
    server = HTTPServer(("127.0.0.1", 0), DataMeshServerHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # 1. GET /api/sql must return 405 Method Not Allowed with Deprecation header
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/api/sql?q=SELECT+1")
        resp = conn.getresponse()
        body = resp.read().decode("utf-8")
        assert resp.status == 405, body
        assert resp.getheader("Deprecation") == "true"
        conn.close()

        # 2. GET /api/query must also return 405 Method Not Allowed
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/api/query?q=SELECT+1")
        resp = conn.getresponse()
        resp.read()
        assert resp.status == 405
        conn.close()

        # 3. POST /api/query with unenforceable policy must return 422
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        payload = json.dumps({
            "sql": "SELECT 1",
            "policy": "unknown_strict_policy_v99",
        }).encode("utf-8")
        conn.request(
            "POST",
            "/api/query",
            body=payload,
            headers={"Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        body = resp.read().decode("utf-8")
        assert resp.status == 422, body
        conn.close()
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# P0-3: zero_microdata blocks window functions, STRING_AGG/LIST, CTEs, raw cols
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT ci, COUNT(*) OVER () AS total FROM t",
        "SELECT STRING_AGG(ci, ',') FROM t",
        "SELECT GROUP_CONCAT(ci) FROM t",
        "SELECT ARRAY_AGG(ci) FROM t",
        "SELECT LIST(ci) FROM t",
        "SELECT FIRST(ci) FROM t",
        "SELECT LAST(ci) FROM t",
        "SELECT ANY_VALUE(ci) FROM t",
        "SELECT ci, COUNT(*) FROM t",
        "WITH leaked AS (SELECT ci FROM t) SELECT COUNT(*) FROM leaked",
        "SELECT COUNT(*) FROM (SELECT ci FROM t) sub",
        "SELECT COUNT(*) FROM t UNION SELECT ci FROM t",
    ],
)
def test_p0_3_zero_microdata_blocks_bypass_vectors_python_fallback(sql: str):
    profile = {
        "allowed": True,
        "aggregate_only": True,
        "hidden_columns": [],
        "hashed_columns": [],
        "row_filters": [],
    }
    decision = evaluate_query_with_profile(profile, sql)
    assert decision["allowed"] is False, f"Expected query to be blocked: {sql}"


def test_p0_3_zero_microdata_allows_legitimate_aggregates():
    profile = {
        "allowed": True,
        "aggregate_only": True,
        "hidden_columns": [],
        "hashed_columns": [],
        "row_filters": [],
    }
    assert evaluate_query_with_profile(profile, "SELECT COUNT(*) FROM t")["allowed"] is True
    assert evaluate_query_with_profile(
        profile, "SELECT depto, COUNT(*), AVG(edad) FROM t GROUP BY depto"
    )["allowed"] is True


# ---------------------------------------------------------------------------
# P0-4: DuckDB sandbox lock & SSRF/redirect defense
# ---------------------------------------------------------------------------


def test_p0_4_duckdb_sandbox_blocks_external_file_reads():
    with tempfile.NamedTemporaryFile("w+", suffix=".csv", delete=False) as tf:
        tf.write("a,b\n1,2\n")
        tf.flush()
        csv_path = tf.name
    try:
        engine = DuckDBQueryEngine(sandboxed=True)
        # Materialize in-memory table before locking external access
        engine.conn.execute(f"CREATE TABLE safe_tbl AS SELECT * FROM read_csv_auto('{csv_path}')")
        engine._registered_views["safe_tbl"] = ":memory:"
        engine.lock_sandbox()

        # Pre-materialized in-memory table still works
        res = engine.execute_sql('SELECT COUNT(*) AS n FROM "safe_tbl"')
        assert res["rows"] == [[1]]

        # Direct filesystem read at DuckDB level after lock_sandbox must fail
        with pytest.raises(Exception, match="file system operations are disabled"):
            engine.conn.sql(f"SELECT * FROM read_csv_auto('{csv_path}')").fetchall()

        # Re-enabling external access must also fail because configuration is locked
        with pytest.raises(Exception):
            engine.conn.execute("SET enable_external_access = true")
    finally:
        if os.path.exists(csv_path):
            os.remove(csv_path)


def test_p0_4_ssrf_blocks_dangerous_schemes_and_private_ips(monkeypatch):
    monkeypatch.delenv("DATAMESH_PROXY_ALLOW_PRIVATE", raising=False)
    with pytest.raises((ValueError, PermissionError)):
        fetch_text("gopher://127.0.0.1:70/1")
    with pytest.raises((ValueError, PermissionError)):
        open_safe_url("http://127.0.0.1:8080/internal")
    with pytest.raises((ValueError, PermissionError)):
        open_safe_url("http://169.254.169.254/latest/meta-data/")


# ---------------------------------------------------------------------------
# P0-5: Fail-closed PolicySpec & ODRL/DPV constraint compiler
# ---------------------------------------------------------------------------


def test_p0_5_fail_closed_on_unenforceable_policies_and_constraints():
    # 1. Unknown policy string
    with pytest.raises(UnenforceablePolicyConstraintError):
        parse_granular_policy("strict_unknown_policy")

    # 2. Unknown PolicySpec type
    with pytest.raises(UnenforceablePolicyConstraintError):
        compile_manifest_policies([{"type": "opa_rego", "inline": {"package": "authz"}}])

    # 3. Differential privacy (epsilon > 0) not yet implemented -> must fail closed
    with pytest.raises(UnenforceablePolicyConstraintError):
        parse_granular_policy({
            "type": "odrl:Set",
            "permission": [
                {
                    "action": "use",
                    "constraint": [
                        {
                            "leftOperand": "dpv:DifferentialPrivacy",
                            "operator": "lteq",
                            "rightOperand": 0.5,
                        }
                    ],
                }
            ],
        })

    # 4. Unknown ODRL leftOperand (e.g. odrl:dateTime) -> must fail closed
    with pytest.raises(UnenforceablePolicyConstraintError):
        parse_granular_policy({
            "type": "odrl:Set",
            "permission": [
                {
                    "action": "use",
                    "constraint": [
                        {
                            "leftOperand": "odrl:dateTime",
                            "operator": "lt",
                            "rightOperand": "2026-12-31",
                        }
                    ],
                }
            ],
        })

    # 5. Disjunctive ODRL 'or' logical constraint -> must fail closed
    with pytest.raises(UnenforceablePolicyConstraintError):
        parse_granular_policy({
            "type": "odrl:Set",
            "permission": [
                {
                    "action": "use",
                    "constraint": [
                        {
                            "or": [
                                {"leftOperand": "role", "operator": "eq", "rightOperand": "analyst"},
                                {"leftOperand": "role", "operator": "eq", "rightOperand": "public"},
                            ]
                        }
                    ],
                }
            ],
        })
