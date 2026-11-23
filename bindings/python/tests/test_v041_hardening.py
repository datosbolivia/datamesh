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
        "SELECT dept, COUNT(DISTINCT id) FROM census GROUP BY dept HAVING COUNT(*) >= 5",
        "SELECT x FROM census QUALIFY ROW_NUMBER() OVER () = 1",
        "SELECT * FROM read_csv('/etc/passwd')",
        "PIVOT census ON dept USING COUNT(*)",
        "SELECT 1; DROP TABLE census;",
    ]
    for bad in bad_queries:
        with pytest.raises(PolicyViolationError):
            validate_sql_ast(bad, profile, subject_key="id")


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
