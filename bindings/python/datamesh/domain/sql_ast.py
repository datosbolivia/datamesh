from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Set

import duckdb

from datamesh.domain.errors import PolicyViolationError

_ALLOWED_ROOT_NODE_TYPES = frozenset({"SELECT_NODE", "SET_OPERATION_NODE", "CTE_NODE"})
_AGGREGATE_FUNCTIONS = frozenset({
    "count_star",
    "count",
    "sum",
    "avg",
    "mean",
    "min",
    "max",
    "median",
    "stddev",
    "stddev_samp",
    "stddev_pop",
    "variance",
    "var_samp",
    "var_pop",
    "quantile_cont",
    "quantile_disc",
    "approx_count_distinct",
    "mode",
})
_FORBIDDEN_TABLE_FUNCTIONS = frozenset({
    "read_csv",
    "read_csv_auto",
    "read_parquet",
    "parquet_scan",
    "read_json",
    "read_json_auto",
    "read_ndjson",
    "read_ndjson_objects",
    "read_blob",
    "read_text",
    "glob",
    "http_get",
    "duckdb_secrets",
    "duckdb_settings",
    "duckdb_extensions",
    "sqlite_scan",
    "postgres_scan",
    "mysql_scan",
    "iceberg_scan",
    "delta_scan",
})


def _walk_nodes(obj: Any):
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _walk_nodes(v)
    elif isinstance(obj, list):
        for item in obj:
            yield from _walk_nodes(item)


def _extract_group_column_names(node: Dict[str, Any]) -> Set[str]:
    names: Set[str] = set()
    for expr in node.get("group_expressions") or []:
        for sub in _walk_nodes(expr):
            if sub.get("type") == "COLUMN_REF":
                cols = sub.get("column_names") or []
                if cols:
                    names.add(str(cols[-1]).lower())
    return names


def _expr_contains_disallowed_leaf(expr: Any, group_cols: Set[str]) -> Optional[str]:
    """Verifies a SELECT expression under aggregate_only references aggregates or grouped columns only."""
    if not isinstance(expr, dict):
        return None
    node_type = str(expr.get("type") or "").upper()
    node_class = str(expr.get("class") or "").upper()

    if node_type == "STAR":
        return "SELECT * is prohibited under aggregate_only / zero_microdata policy"
    if node_class == "FUNCTION" or node_type == "FUNCTION":
        fn = str(expr.get("function_name") or "").lower()
        if fn in _AGGREGATE_FUNCTIONS:
            return None  # Arguments inside an aggregate function are aggregated
        for child in expr.get("children") or []:
            err = _expr_contains_disallowed_leaf(child, group_cols)
            if err:
                return err
        return None
    if node_type == "COLUMN_REF":
        cols = expr.get("column_names") or []
        col_name = str(cols[-1]).lower() if cols else ""
        if col_name not in group_cols:
            return f"Non-aggregated column '{col_name}' is prohibited under aggregate_only / zero_microdata policy"
        return None

    for k, v in expr.items():
        if k in ("left", "right", "child", "children", "cases", "then_expr", "else_expr", "when_expr", "test_expr"):
            if isinstance(v, list):
                for item in v:
                    err = _expr_contains_disallowed_leaf(item, group_cols)
                    if err:
                        return err
            elif isinstance(v, dict):
                err = _expr_contains_disallowed_leaf(v, group_cols)
                if err:
                    return err
    return None


def _is_count_expr(node: Any) -> bool:
    if not isinstance(node, dict):
        return False
    if node.get("filter") is not None:
        return False
    fn = str(node.get("function_name") or "").lower()
    return node.get("type") == "FUNCTION" and fn in ("count_star", "count")


def _extract_const_int(node: Any) -> Optional[int]:
    if not isinstance(node, dict):
        return None
    if node.get("type") == "VALUE_CONSTANT":
        val_obj = node.get("value") or {}
        if not val_obj.get("is_null"):
            raw = val_obj.get("value")
            try:
                return int(raw)
            except (TypeError, ValueError):
                return None
    return None


def _having_enforces_min_group_size(having: Any, min_group_size: int) -> bool:
    if not isinstance(having, dict):
        return False
    cmp_type = str(having.get("type") or "")
    if cmp_type == "CONJUNCTION_AND":
        return any(
            _having_enforces_min_group_size(ch, min_group_size)
            for ch in (having.get("children") or [])
        )
    if cmp_type == "CONJUNCTION_OR":
        children = having.get("children") or []
        return bool(children) and all(
            _having_enforces_min_group_size(ch, min_group_size)
            for ch in children
        )
    left = having.get("left")
    right = having.get("right")
    if cmp_type == "COMPARE_GREATERTHANOREQUALTO" and _is_count_expr(left):
        val = _extract_const_int(right)
        return val is not None and val >= min_group_size
    if cmp_type == "COMPARE_GREATERTHAN" and _is_count_expr(left):
        val = _extract_const_int(right)
        return val is not None and val + 1 >= min_group_size
    if cmp_type == "COMPARE_LESSTHANOREQUALTO" and _is_count_expr(right):
        val = _extract_const_int(left)
        return val is not None and val >= min_group_size
    if cmp_type == "COMPARE_LESSTHAN" and _is_count_expr(right):
        val = _extract_const_int(left)
        return val is not None and val + 1 >= min_group_size
    if isinstance(having.get("child"), dict):
        return _having_enforces_min_group_size(having["child"], min_group_size)
    return False


def validate_sql_ast(
    sql: str,
    profile: Dict[str, Any],
    subject_key: str = "",
    allow_secured_star: bool = False,
) -> None:
    """Validates governed SQL via DuckDB's serialized JSON AST (RES-P0-05).

    Rejects multi-statements, DDL/DML/ATTACH/COPY/PRAGMA/PIVOT, external table
    functions, QUALIFY, dynamic COLUMNS(), hidden columns, COUNT(DISTINCT) over
    subject/hidden keys, and non-aggregated or un-thresholded microdata reads.
    """
    clean_sql = (sql or "").strip()
    if not clean_sql:
        raise PolicyViolationError("SQL query cannot be empty")

    ast_conn = duckdb.connect(database=":memory:")
    try:
        row = ast_conn.execute("SELECT json_serialize_sql(?)", [clean_sql]).fetchone()
        if not row or not row[0]:
            raise PolicyViolationError("Failed to parse SQL into DuckDB AST")
        parsed = json.loads(row[0])
    except PolicyViolationError:
        raise
    except Exception as exc:
        raise PolicyViolationError(f"SQL AST serialization failed: {exc}") from exc
    finally:
        ast_conn.close()

    if parsed.get("error"):
        raise PolicyViolationError("SQL rejected: only valid core SELECT queries are permitted on governed data")

    statements: List[Dict[str, Any]] = parsed.get("statements") or []
    if len(statements) != 1:
        raise PolicyViolationError("Multi-statement SQL queries are prohibited on governed resources")

    root_node = (statements[0] or {}).get("node") or {}
    if str(root_node.get("type") or "") not in _ALLOWED_ROOT_NODE_TYPES:
        raise PolicyViolationError(f"Unsupported SQL statement type '{root_node.get('type')}' on governed resource")

    hidden_cols = {str(c).strip().lower() for c in (profile.get("hidden_columns") or []) if str(c).strip()}
    restricted_distinct_keys = set(hidden_cols)
    if subject_key and subject_key.strip():
        restricted_distinct_keys.add(subject_key.strip().lower())
    aggregate_only = bool(profile.get("aggregate_only"))
    min_group_size = int(profile.get("min_group_size") or 0)

    for node in _walk_nodes(root_node):
        ntype = str(node.get("type") or "")
        nclass = str(node.get("class") or "")

        if node.get("qualify") is not None:
            raise PolicyViolationError("QUALIFY clause is prohibited on governed resources")

        if ntype == "TABLE_FUNCTION":
            fn = str((node.get("function") or {}).get("function_name") or "").lower()
            raise PolicyViolationError(f"Table/file function '{fn or 'unknown'}' is prohibited on governed resources")

        if (nclass == "FUNCTION" or ntype == "FUNCTION"):
            fn = str(node.get("function_name") or "").lower()
            if fn in _FORBIDDEN_TABLE_FUNCTIONS:
                raise PolicyViolationError(f"External function '{fn}' is prohibited on governed resources")
            if fn == "count" and node.get("distinct") and aggregate_only:
                child_cols = {
                    str((ch.get("column_names") or [""])[-1]).lower()
                    for ch in _walk_nodes(node.get("children") or [])
                    if ch.get("type") == "COLUMN_REF"
                }
                if not restricted_distinct_keys or (child_cols & restricted_distinct_keys):
                    raise PolicyViolationError("COUNT(DISTINCT ...) over microdata/subject keys is prohibited under zero_microdata")

        if ntype == "STAR":
            if node.get("columns"):
                raise PolicyViolationError("Dynamic COLUMNS() expansion is prohibited on governed resources")
            if aggregate_only or (hidden_cols and not allow_secured_star):
                raise PolicyViolationError("SELECT * wildcard is prohibited on governed/zero_microdata tables")

        if ntype == "COLUMN_REF" and hidden_cols:
            cols = node.get("column_names") or []
            for c in cols:
                if str(c).lower() in hidden_cols:
                    raise PolicyViolationError(f"Column '{c}' is hidden/restricted under effective policy")

        if ntype == "SELECT_NODE" and aggregate_only:
            group_cols = _extract_group_column_names(node)
            select_list = node.get("select_list") or []
            for sel_expr in select_list:
                err = _expr_contains_disallowed_leaf(sel_expr, group_cols)
                if err:
                    raise PolicyViolationError(err)
                if min_group_size > 0:
                    for sub in _walk_nodes(sel_expr):
                        if sub.get("filter") is not None:
                            raise PolicyViolationError(
                                f"Aggregate FILTER (WHERE ...) clauses are prohibited under zero_microdata (min_group_size={min_group_size})"
                            )
            from_table = node.get("from_table") or {}
            has_from_table = str(from_table.get("type") or "").upper() not in ("", "EMPTY")
            if group_cols and min_group_size > 0:
                if not _having_enforces_min_group_size(node.get("having"), min_group_size):
                    raise PolicyViolationError(
                        f"GROUP BY queries under zero_microdata require HAVING COUNT(*) >= {min_group_size}"
                    )
            elif not group_cols and has_from_table:
                has_agg_expr = any(
                    (sub.get("class") == "FUNCTION" or sub.get("type") == "FUNCTION")
                    and str(sub.get("function_name") or "").lower() in _AGGREGATE_FUNCTIONS
                    for sel_expr in select_list
                    for sub in _walk_nodes(sel_expr)
                )
                if not has_agg_expr:
                    raise PolicyViolationError(
                        "Non-aggregated queries against tables are prohibited under aggregate_only / zero_microdata policy"
                    )
                if min_group_size > 0 and node.get("where_clause") is not None:
                    if not _having_enforces_min_group_size(node.get("having"), min_group_size):
                        raise PolicyViolationError(
                            f"Ungrouped queries with WHERE predicates under zero_microdata require HAVING COUNT(*) >= {min_group_size}"
                        )
