from __future__ import annotations

import os
from pathlib import Path

import pytest

from datamesh.adapters.engine.duckdb_engine import DuckDBQueryEngine
from datamesh.adapters.storage.sqlite_governance import SQLiteGovernanceStore
from datamesh.domain.errors import PolicyViolationError
from datamesh.domain.layers import compute_rfc9530_content_digest, sign_okf_receipt, verify_okf_receipt
from datamesh.domain.sql_ast import validate_sql_ast
import datamesh as dm


def test_sql_ast_validator_allows_safe_aggregates_and_blocks_bypasses():
    profile = {
        "aggregate_only": True,
        "hidden_columns": ["ci", "salario"],
        "min_group_size": 5,
    }

    # Valid aggregated query with >= min_group_size threshold
    validate_sql_ast("SELECT dept, COUNT(*) AS n FROM census GROUP BY dept HAVING COUNT(*) >= 5", profile)
    validate_sql_ast("SELECT COUNT(*) FROM census", profile)

    # Blocked constructs under AST validation
    bad_queries = [
        "SELECT ci, dept FROM census",
        "SELECT dept, salario FROM census GROUP BY dept, salario HAVING COUNT(*) >= 5",
        "SELECT * FROM census",
        "SELECT COLUMNS('a.*') FROM census",
        "SELECT dept, COUNT(*) FROM census GROUP BY dept",
        "SELECT dept, COUNT(*) FROM census GROUP BY dept HAVING COUNT(*) >= 2",
        "SELECT dept, COUNT(*) FROM census GROUP BY dept HAVING COUNT(*) >= 5 OR 1 = 1",
        "SELECT COUNT(*) FROM census WHERE id = 1",
        "SELECT SUM(salario) FROM census WHERE dept = 'LPZ'",
        "SELECT COUNT(*) FILTER (WHERE id = 1) FROM census",
        "SELECT 1 FROM census",
        "SELECT dept, COUNT(DISTINCT id) FROM census GROUP BY dept HAVING COUNT(*) >= 5",
        "SELECT x FROM census QUALIFY ROW_NUMBER() OVER () = 1",
        "SELECT * FROM read_csv('/etc/passwd')",
        "PIVOT census ON dept USING COUNT(*)",
        "SELECT 1; DROP TABLE census;",
    ]
    for bad in bad_queries:
        with pytest.raises(PolicyViolationError):
            validate_sql_ast(bad, profile, subject_key="id")

    # Ungrouped aggregate with WHERE is permitted ONLY when HAVING enforces >= min_group_size
    validate_sql_ast("SELECT COUNT(*) FROM census WHERE dept = 'LPZ' HAVING COUNT(*) >= 5", profile)


def test_duckdb_sandboxed_execution_blocks_external_access(tmp_path: Path):
    csv_file = tmp_path / "sales.csv"
    csv_file.write_text("dept,amount\nLPZ,10\nLPZ,20\nLPZ,30\nLPZ,40\nLPZ,50\n", encoding="utf-8")

    eng = DuckDBQueryEngine(sandboxed=True)
    res = eng.execute_sql_sandboxed(
        "SELECT dept, COUNT(*) AS cnt, SUM(amount) AS total FROM sales GROUP BY dept HAVING COUNT(*) >= 5",
        table_mapping={"sales": str(csv_file)},
        policy="zero_microdata",
    )
    assert res["row_count"] == 1
    assert res["rows"][0][0] == "LPZ"
    assert res["rows"][0][1] == 5

    # External file read from inside query after enable_external_access=false MUST fail closed
    with pytest.raises(PolicyViolationError):
        eng.execute_sql_sandboxed(
            f"SELECT * FROM read_csv('{csv_file}')",
            table_mapping={"sales": str(csv_file)},
            policy="allow_all",
        )


def test_exec_contract_cli_strips_ambient_secrets(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "super-secret-leak")
    monkeypatch.setenv("SAFE_PUBLIC_FLAG", "allowed-val")

    script = tmp_path / "show_env.py"
    script.write_text(
        "import json, os; print(json.dumps({k: v for k, v in os.environ.items() if k in ('AWS_SECRET_ACCESS_KEY', 'SAFE_PUBLIC_FLAG')}))\n",
        encoding="utf-8",
    )
    concept = tmp_path / "index.md"
    concept.write_text(
        f"""---
type: dcat:Dataset
title: Env Isolated CLI Contract
policy: allow_all
contracts:
  - type: okf-cli
    binary: python3
    action: odrl:read
    env_allowlist: ["SAFE_PUBLIC_FLAG"]
    inputs:
      - name: script
        position: 1
        type: string
        required: true
---
# Env Test
""",
        encoding="utf-8",
    )
    out = dm.exec_contract(str(concept), contract_name="python3", params={"script": str(script)})
    assert "allowed-val" in out["output"]
    assert "super-secret-leak" not in out["output"]


def test_sqlite_governance_store_persistence_and_replay(tmp_path: Path):
    db_file = tmp_path / "gov.db"
    store1 = SQLiteGovernanceStore(db_file)
    store1.save_nonce("nonce_1", "okf://bo/ds", "sha256:abc", ttl_seconds=120)
    store1.consume_nonce("nonce_1", "okf://bo/ds", "sha256:abc")
    with pytest.raises(ValueError):
        store1.consume_nonce("nonce_1", "okf://bo/ds", "sha256:abc")

    grant = {
        "grant_id": "grt_test1",
        "subject_id": "did:web:example.bo",
        "access_layer": "L2",
        "loa": "LoA-2",
        "resource_uri": "okf://bo/ds",
        "policy_jcs_sha256": "sha256:abc",
        "ephemeral_pub_hex": "00" * 32,
        "cnf_jkt": "thumb",
        "max_queries": 2,
        "used_queries": 0,
        "expires_ts": 9999999999.0,
        "revoked": False,
    }
    store1.save_grant(grant, "pseudo1")

    # Reload from disk in second instance
    store2 = SQLiteGovernanceStore(db_file)
    fk_row = store2._conn.execute("PRAGMA foreign_keys;").fetchone()
    assert fk_row is not None and int(fk_row[0]) == 1

    g = store2.consume_grant("grt_test1", "L2", "okf://bo/ds")
    assert g is not None and g["grant_id"] == "grt_test1"
    signed = store2.append_receipt_and_escrow(
        sign_okf_receipt,
        {
            "grant_id": "grt_test1",
            "policy_jcs_sha256": "sha256:abc",
            "request_digest": compute_rfc9530_content_digest(b"q"),
            "response_digest": compute_rfc9530_content_digest(b"r"),
        },
        "pseudo1",
    )
    assert verify_okf_receipt(signed) is True


def test_http_l2_default_zero_microdata_sandbox_and_audit_escrow(tmp_path: Path):
    import base64
    import hashlib
    import http.client
    import json
    import threading
    import time
    from http.server import ThreadingHTTPServer

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

    from datamesh.domain.crypto import canonicalize_jcs
    from datamesh.domain.layers import LAYER_L2, LOA_2, open_audit_escrow
    from datamesh.server import DataMeshServerHandler

    csv_file = tmp_path / "l2_censo.csv"
    csv_file.write_text(
        "id,dept,salary\n1,LPZ,100\n2,LPZ,200\n3,LPZ,300\n4,LPZ,400\n5,LPZ,500\n6,SCZ,900\n",
        encoding="utf-8",
    )

    oversight_priv = X25519PrivateKey.generate()
    oversight_pub_bytes = oversight_priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )

    server = ThreadingHTTPServer(("127.0.0.1", 0), DataMeshServerHandler)
    server._okf_oversight_pub = oversight_pub_bytes
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        # 1. Obtain L2 grant
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request(
            "POST",
            "/api/query",
            body=json.dumps({"sql": "SELECT 1", "access_layer": "L2", "resource_uri": "okf://bo/l2/censo"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        challenge = json.loads(conn.getresponse().read().decode("utf-8"))
        conn.close()

        priv = Ed25519PrivateKey.generate()
        pub_hex = priv.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        ).hex()
        adhesion = {
            "resource_uri": challenge["resource_uri"],
            "policy_jcs_sha256": challenge["policy_jcs_sha256"],
            "dpv_purpose": "dpv:PublicBenefit",
            "nonce": challenge["nonce"],
            "ephemeral_pub_hex": pub_hex,
        }
        sig_hex = priv.sign(hashlib.sha256(canonicalize_jcs(adhesion)).digest()).hex()

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request(
            "POST",
            "/okf/v1/grants",
            body=json.dumps({
                "subject_id": "did:web:auditor.gob.bo",
                "subject_public_key": pub_hex,
                "loa": LOA_2,
                "access_layer": LAYER_L2,
                "adhesion": adhesion,
                "signature": sig_hex,
                "max_queries": 10,
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        grant = json.loads(conn.getresponse().read().decode("utf-8"))
        conn.close()

        def _dpop(body_bytes: bytes, jti: str) -> dict[str, str]:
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
            ath = base64.urlsafe_b64encode(hashlib.sha256(grant["grant_id"].encode("utf-8")).digest()).decode("ascii").rstrip("=")
            payload_b = json.dumps({
                "jti": jti,
                "htm": "POST",
                "htu": f"http://127.0.0.1:{port}/api/query",
                "iat": int(time.time()),
                "ath": ath,
            }).encode("utf-8")
            si = (
                base64.urlsafe_b64encode(hdr_b).decode("ascii").rstrip("=")
                + "."
                + base64.urlsafe_b64encode(payload_b).decode("ascii").rstrip("=")
            )
            dpop_tok = si + "." + base64.urlsafe_b64encode(priv.sign(si.encode("utf-8"))).decode("ascii").rstrip("=")
            return {
                "Content-Type": "application/json",
                "Authorization": f"DPoP {grant['grant_id']}",
                "DPoP": dpop_tok,
                "Content-Digest": compute_rfc9530_content_digest(body_bytes),
            }

        # 2. L2 query omitting "policy" with raw SELECT * MUST fail closed (403)
        bad_raw = json.dumps({
            "sql": "SELECT * FROM l2_censo",
            "table_mapping": {"l2_censo": str(csv_file)},
            "access_layer": "L2",
            "resource_uri": "okf://bo/l2/censo",
        }).encode("utf-8")
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("POST", "/api/query", body=bad_raw, headers=_dpop(bad_raw, "jti-raw"))
        resp = conn.getresponse()
        _ = resp.read()
        assert resp.status == 403
        conn.close()

        # 3. L2 ungrouped WHERE without HAVING COUNT(*) >= 5 MUST fail closed (403)
        bad_where = json.dumps({
            "sql": "SELECT COUNT(*) FROM l2_censo WHERE dept = 'SCZ'",
            "table_mapping": {"l2_censo": str(csv_file)},
            "access_layer": "L2",
            "resource_uri": "okf://bo/l2/censo",
        }).encode("utf-8")
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("POST", "/api/query", body=bad_where, headers=_dpop(bad_where, "jti-where"))
        resp = conn.getresponse()
        _ = resp.read()
        assert resp.status == 403
        conn.close()

        # 4. L2 compliant aggregated query executes sandboxed AND writes audit_escrow
        good_raw = json.dumps({
            "sql": "SELECT dept, COUNT(*) AS n FROM l2_censo GROUP BY dept HAVING COUNT(*) >= 5",
            "table_mapping": {"l2_censo": str(csv_file)},
            "access_layer": "L2",
            "resource_uri": "okf://bo/l2/censo",
        }).encode("utf-8")
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("POST", "/api/query", body=good_raw, headers=_dpop(good_raw, "jti-good"))
        resp = conn.getresponse()
        data = json.loads(resp.read().decode("utf-8"))
        assert resp.status == 200, data
        assert data["rows"] == [["LPZ", 5]]
        conn.close()

        escrow_rows = server._okf_gov_store._conn.execute("SELECT * FROM audit_escrow").fetchall()
        assert len(escrow_rows) == 1
        env = {
            "alg": escrow_rows[0]["alg"],
            "epk": escrow_rows[0]["epk"],
            "nonce": escrow_rows[0]["nonce"],
            "ciphertext": escrow_rows[0]["ciphertext"],
        }
        plaintext = json.loads(open_audit_escrow(env, oversight_priv).decode("utf-8"))
        assert plaintext["subject_id"] == "did:web:auditor.gob.bo"
        assert plaintext["grant_id"] == grant["grant_id"]
    finally:
        server.shutdown()
        server.server_close()
