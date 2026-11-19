import os
import pytest
from datamesh.adapters.engine.duckdb_engine import DuckDBQueryEngine
from datamesh.adapters.go_bridge import GoCoreBridge
from datamesh.domain.errors import PolicyViolationError


def test_zero_microdata_enforcement(tmp_path):
    csv_file = tmp_path / "censo.csv"
    rows = [
        "id,departamento,votos",
        "1,La Paz,100",
        "2,La Paz,110",
        "3,La Paz,120",
        "4,La Paz,130",
        "5,La Paz,140",
        "6,Cochabamba,200",
        "7,Santa Cruz,300",
    ]
    csv_file.write_text("\n".join(rows) + "\n")

    engine = DuckDBQueryEngine()
    engine.register_table("bolivia:censo:personas", str(csv_file))
    engine.set_table_policy("bolivia:censo:personas", "zero_microdata")

    # 1. SELECT * must fail with PolicyViolationError
    with pytest.raises(PolicyViolationError) as exc_info:
        engine.execute_sql("SELECT * FROM 'bolivia:censo:personas'")
    assert "zero_microdata" in str(exc_info.value).lower()

    # 2a. GROUP BY without HAVING COUNT(*) >= 5 fails closed in OKF v0.3 (min_group_size=5)
    with pytest.raises(PolicyViolationError) as group_exc:
        engine.execute_sql(
            "SELECT departamento, COUNT(*), SUM(votos) FROM 'bolivia:censo:personas' GROUP BY departamento"
        )
    assert "having" in str(group_exc.value).lower() or "min_group_size" in str(group_exc.value).lower()

    # 2b. Ungrouped COUNT(*) and GROUP BY ... HAVING COUNT(*) >= 5 must succeed
    ungrouped = engine.execute_sql("SELECT COUNT(*), SUM(votos) FROM 'bolivia:censo:personas'")
    assert ungrouped["row_count"] == 1
    assert len(ungrouped["columns"]) == 2

    res = engine.execute_sql(
        "SELECT departamento, COUNT(*), SUM(votos) FROM 'bolivia:censo:personas' "
        "GROUP BY departamento HAVING COUNT(*) >= 5"
    )
    assert res["row_count"] == 1
    assert res["rows"][0][0] == "La Paz"
    assert len(res["columns"]) == 3

    # 3. Privileged identity (analyst / admin) must be allowed
    privileged_mapping = {
        "__identity__": {"role": "analyst", "trust_tier": "official"}
    }
    raw_res = engine.execute_sql("SELECT * FROM 'bolivia:censo:personas'", table_mapping=privileged_mapping)
    assert raw_res["row_count"] == 7


def test_deny_policy_enforcement(tmp_path):
    csv_file = tmp_path / "secret.csv"
    csv_file.write_text("a,b\n1,2\n")

    engine = DuckDBQueryEngine()
    engine.register_table("secret_data", str(csv_file))
    engine.set_table_policy("secret_data", "deny")

    # Public user denied
    with pytest.raises(PolicyViolationError) as exc_info:
        engine.execute_sql("SELECT COUNT(*) FROM secret_data")
    assert "deny" in str(exc_info.value).lower()

    # Admin user allowed
    admin_mapping = {"__identity__": {"role": "admin"}}
    res = engine.execute_sql("SELECT COUNT(*) FROM secret_data", table_mapping=admin_mapping)
    assert res["row_count"] == 1


def test_go_bridge_policy_evaluation():
    bridge = GoCoreBridge()
    if not bridge.available:
        pytest.skip("libdatamesh.so not available")

    # Evaluate allow_all
    decision = bridge.evaluate_policy("allow_all", "SELECT * FROM 'table'")
    assert decision["allowed"] is True

    # Evaluate zero_microdata on select star
    decision_star = bridge.evaluate_policy("zero_microdata", "SELECT * FROM 'censo'")
    assert decision_star["allowed"] is False
    assert decision_star["policy"] == "zero_microdata"

    # Evaluate zero_microdata on GROUP BY without HAVING (blocked under min_group_size=5)
    decision_group_no_having = bridge.evaluate_policy("zero_microdata", "SELECT dept, COUNT(*) FROM 'censo' GROUP BY dept")
    assert decision_group_no_having["allowed"] is False

    # Evaluate zero_microdata on ungrouped COUNT(*) and GROUP BY HAVING COUNT(*) >= 5
    decision_ungrouped = bridge.evaluate_policy("zero_microdata", "SELECT COUNT(*) FROM 'censo'")
    assert decision_ungrouped["allowed"] is True
    decision_agg = bridge.evaluate_policy(
        "zero_microdata",
        "SELECT dept, COUNT(*) FROM 'censo' GROUP BY dept HAVING COUNT(*) >= 5",
    )
    assert decision_agg["allowed"] is True
