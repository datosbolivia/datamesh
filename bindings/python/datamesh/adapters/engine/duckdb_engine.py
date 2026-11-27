from __future__ import annotations

import datetime
from decimal import Decimal
import os
import re
from typing import Any, Dict, List, Optional, Set, Tuple
import uuid
import duckdb

from datamesh.constants import get_cache_dir, get_workspace_search_dirs
from datamesh.domain.errors import (
    AuthenticationRequiredError,
    InvalidContentTypeError,
    CatalogConnectionError,
    PolicyViolationError,
)
from datamesh.ports.engine import QueryEnginePort

# Matches table names in FROM and JOIN clauses (quoted or unquoted, including slashes, @, #, and URLs)
TABLE_REF_PATTERN = re.compile(
    r'\b(?:FROM|JOIN)\s+(?:ONLY\s+)?(?:["\']([^"\']+)["\']|([a-zA-Z0-9_\-\.:/@#]+))',
    re.IGNORECASE
)

# Matches any quoted identifier containing colons (e.g. "dataset:resource" or "cat:ds:res")
QUOTED_COLON_PATTERN = re.compile(r'["\']([^"\':\s]+:[^"\']+)["\']')
# Matches any quoted identifier containing slashes (e.g. "dataset/resource" or "cat/ds/res")
QUOTED_SLASH_PATTERN = re.compile(r'["\']([^"\'\s]+/[^"\'\s]+)["\']')
# Matches any quoted Sovereign DNS identifier (e.g. "dataset.resource@catalog[#fragment]")
QUOTED_AT_PATTERN = re.compile(r'["\']([a-zA-Z0-9_\-]+\.[a-zA-Z0-9_\-]+@[a-zA-Z0-9_\-\.#/]+)["\']')

def slugify(text: str) -> str:
    """Sanitizes text replacing non-alphanumeric chars with underscores."""
    return re.sub(r'[^a-zA-Z0-9]+', '_', text).lower().strip('_')

def _normalize_cell_value(val: Any) -> Any:
    """Recursively converts DuckDB/Python types (Decimal, datetime, date, UUID, bytes) to JSON-serializable primitives."""
    if val is None:
        return None
    if isinstance(val, (int, str, bool)):
        return val
    if isinstance(val, float):
        return val
    if isinstance(val, Decimal):
        return int(val) if val % 1 == 0 else float(val)
    if isinstance(val, (datetime.date, datetime.datetime, datetime.time)):
        return val.isoformat()
    if isinstance(val, uuid.UUID):
        return str(val)
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    if isinstance(val, (list, tuple)):
        return [_normalize_cell_value(x) for x in val]
    if isinstance(val, dict):
        return {str(k): _normalize_cell_value(v) for k, v in val.items()}
    try:
        import numpy as np
        if isinstance(val, (np.integer,)):
            return int(val)
        if isinstance(val, (np.floating,)):
            return float(val)
        if isinstance(val, (np.bool_,)):
            return bool(val)
    except ImportError:
        pass
    return str(val)

class DuckDBQueryEngine(QueryEnginePort):
    """Full ANSI/DuckDB SQL execution engine with canonical triad resolution and format normalization."""

    def __init__(
        self,
        catalog_resolver: Optional[Any] = None,
        resolver_usecase: Optional[Any] = None,
        storage: Optional[Any] = None,
        bridge: Optional[Any] = None,
        sandboxed: Optional[bool] = None,
    ):
        self.sandboxed = (
            bool(sandboxed)
            if sandboxed is not None
            else os.environ.get("DATAMESH_SERVER_SANDBOX", "").strip().lower() in ("1", "true", "yes")
        )
        self.conn = duckdb.connect(database=":memory:")
        if not self.sandboxed:
            try:
                self.conn.execute("INSTALL httpfs; LOAD httpfs;")
                self.conn.execute("SET allow_asterisks_in_http_paths = true;")
            except Exception:
                pass
        self.catalog_resolver = catalog_resolver
        self.resolver_usecase = resolver_usecase
        self.storage = storage
        self.bridge = bridge
        self._table_policies: Dict[str, str] = {}
        self._registered_views: Dict[str, str] = {}
        self._view_errors: Dict[str, str] = {}
        self._healed_refs: Set[str] = set()
        self._sandbox_locked: bool = False

    def lock_sandbox(self) -> None:
        """Locks DuckDB configuration and disables external filesystem/HTTP access (P0-4 server isolation)."""
        if self._sandbox_locked:
            return
        self.conn.execute("SET enable_external_access = false;")
        self.conn.execute("SET lock_configuration = true;")
        self._sandbox_locked = True

    def set_table_policy(self, table_ref: str, policy: Any) -> None:
        """Sets access policy (allow_all, zero_microdata, deny, or GranularPolicy dict) for a registered table reference."""
        if not policy:
            return
        aliases = self._generate_aliases(table_ref)
        for a in aliases:
            self._table_policies[a] = policy
        self._table_policies[table_ref] = policy

    def _evaluate_policy(self, policy: Any, sql_query: str, identity: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Evaluates access policy using authoritative Go Core bridge, falling back to local domain."""
        if self.bridge and hasattr(self.bridge, "available") and self.bridge.available:
            res = self.bridge.evaluate_policy(policy, sql_query, identity)
            if isinstance(res, dict):
                return res
        from datamesh.domain.models import evaluate_query_policy_fallback
        return evaluate_query_policy_fallback(policy, sql_query, identity)

    def _compute_effective_profile(self, policy: Any, identity: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Computes effective policy profile using authoritative Go Core bridge, falling back to local domain."""
        if self.bridge and hasattr(self.bridge, "available") and self.bridge.available:
            res = self.bridge.compute_effective_policy(policy, identity)
            if isinstance(res, dict):
                return res
        from datamesh.domain.models import compute_effective_policy_fallback
        return compute_effective_policy_fallback(policy, identity)

    def _register_secured_view(self, table_ref: str, physical_path: str, profile: Dict[str, Any]) -> None:
        """Rewrites virtual views in DuckDB to apply column hiding (EXCLUDE), masking (REPLACE sha256), and row filters."""
        read_expr = self._get_read_expression(physical_path)
        try:
            actual_cols = self.conn.sql(f"SELECT * FROM {read_expr} LIMIT 0").columns
        except Exception:
            return

        cols_lower_map = {c.lower(): c for c in actual_cols}
        hidden_cols = [cols_lower_map[c.lower()] for c in (profile.get("hidden_columns") or []) if c.lower() in cols_lower_map]
        hashed_cols = [
            cols_lower_map[c.lower()]
            for c in (profile.get("hashed_columns") or [])
            if c.lower() in cols_lower_map and cols_lower_map[c.lower()] not in hidden_cols
        ]
        row_filters = profile.get("row_filters") or []

        if not hidden_cols and not hashed_cols and not row_filters:
            return

        parts = ["SELECT *"]
        if hidden_cols:
            cols_joined = ", ".join(f'"{c}"' for c in hidden_cols)
            parts.append(f"EXCLUDE ({cols_joined})")
        if hashed_cols:
            replace_clauses = [f'sha256(CAST("{c}" AS VARCHAR)) AS "{c}"' for c in hashed_cols]
            parts.append(f"REPLACE ({', '.join(replace_clauses)})")

        view_sql = f"{' '.join(parts)} FROM {read_expr}"
        if row_filters:
            view_sql += f" WHERE {' AND '.join(row_filters)}"

        aliases = self._generate_aliases(table_ref)
        for alias in aliases:
            try:
                self.conn.execute(f'CREATE OR REPLACE VIEW "{alias}" AS {view_sql}')
                if re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', alias):
                    self.conn.execute(f'CREATE OR REPLACE VIEW {alias} AS {view_sql}')
            except Exception as e:
                logger.debug("Secured view rewrite for %s failed: %s", alias, e)


    @property
    def name(self) -> str:
        return "duckdb"

    def supports_format(self, format_name: str) -> bool:
        norm = format_name.lower().strip().lstrip(".")
        return norm in ("csv", "tsv", "parquet", "pq", "json", "jsonl", "txt")

    def supports_cross_format_join(self) -> bool:
        return True

    def execute_sql(self, sql_query: str, table_mapping: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        """
        Executes a full SQL query against registered or dynamically resolved triad tables.
        """
        # 1. Extract all table references in the query
        tables = self._extract_table_references(sql_query)
        rewritten_sql = sql_query

        # 2. Resolve and register virtual views in DuckDB for each table reference
        for table_ref in tables:
            physical_path = None
            resolved = None
            if table_mapping and table_ref in table_mapping:
                physical_path = table_mapping[table_ref]
            elif table_ref in self._registered_views:
                if f"'{table_ref}'" in rewritten_sql:
                    rewritten_sql = rewritten_sql.replace(f"'{table_ref}'", f'"{table_ref}"')
                continue
            elif os.path.exists(table_ref) and os.path.isfile(table_ref):
                physical_path = os.path.abspath(table_ref)
            elif self.resolver_usecase:
                resolved = self.resolver_usecase.resolve(table_ref)
                if resolved:
                    physical_path = str(resolved.local_path)

            if not physical_path and self.catalog_resolver:
                physical_path = self.catalog_resolver(table_ref)

            if not physical_path:
                resolved = None
                physical_path = self._resolve_table_locally(table_ref)

            if physical_path:
                if resolved and hasattr(resolved, "x_policy") and resolved.x_policy:
                    self.set_table_policy(table_ref, resolved.x_policy)
                ok = self.register_table_aliases(table_ref, physical_path)
                if f"'{table_ref}'" in rewritten_sql:
                    rewritten_sql = rewritten_sql.replace(f"'{table_ref}'", f'"{table_ref}"')
                # Self-heal (ADR 0013 robustness): a cached copy that fails to parse
                # (e.g. a corrupt download) is evicted once and re-fetched from source.
                if not ok and table_ref not in self._healed_refs and self._can_self_heal(physical_path):
                    if self._self_heal_cached_table(table_ref, physical_path, resolved):
                        self._healed_refs.add(table_ref)
            else:
                raise RuntimeError(
                    f"DuckDB SQL execution error: Could not resolve table reference '{table_ref}' "
                    f"to any physical resource, local dataset file, or catalog manifest."
                )

        # 2.5 Policy Enforcement Check (Zero-Microdata, Deny, Granular Rules, etc.)
        identity = (table_mapping or {}).get("__identity__") if isinstance(table_mapping, dict) else None
        if not identity and isinstance(table_mapping, dict) and "identity" in table_mapping:
            identity = table_mapping["identity"]

        for table_ref in tables:
            policy = self._table_policies.get(table_ref)
            if not policy:
                for a in self._generate_aliases(table_ref):
                    if a in self._table_policies:
                        policy = self._table_policies[a]
                        break
            if policy and str(policy).lower() != "allow_all":
                profile = self._compute_effective_profile(policy, identity)
                if not profile.get("allowed", True):
                    raise PolicyViolationError(
                        profile.get("reason")
                        or f"Query rejected: Access to '{table_ref}' denied under policy."
                    )

                phys_p = self._registered_views.get(table_ref) or (table_mapping.get(table_ref) if table_mapping else None)
                from datamesh.domain.sql_ast import validate_sql_ast

                validate_sql_ast(
                    rewritten_sql,
                    profile,
                    allow_secured_star=bool(phys_p and not profile.get("aggregate_only")),
                )

                # Check hidden columns
                for col in profile.get("hidden_columns", []):
                    if re.search(r'\b' + re.escape(col) + r'\b', sql_query, re.I):
                        raise PolicyViolationError(
                            f"Query rejected: Column '{col}' is hidden/restricted for your identity tier."
                        )

                # Check aggregate only
                if profile.get("aggregate_only"):
                    decision = self._evaluate_policy(policy, sql_query, identity)
                    if not decision.get("allowed", False):
                        raise PolicyViolationError(
                            decision.get("reason")
                            or f"Query rejected: Access to '{table_ref}' requires aggregation under policy."
                        )

                # Apply secured view rewrite for column hashing, hiding, and row filtering
                phys_p = self._registered_views.get(table_ref) or (table_mapping.get(table_ref) if table_mapping else None)
                if phys_p:
                    self._register_secured_view(table_ref, phys_p, profile)

        # 3. Execute query with DuckDB
        try:
            rel = self.conn.sql(rewritten_sql)
            if rel is None:
                return {"columns": [], "rows": [], "row_count": 0}

            columns = rel.columns
            rows = rel.fetchall()

            formatted_rows = [[_normalize_cell_value(cell) for cell in r] for r in rows]

            return {
                "columns": columns,
                "rows": formatted_rows,
                "row_count": len(formatted_rows),
            }
        except Exception as e:
            err_msg = str(e)
            for ref in tables:
                if ref in self._view_errors:
                    err_msg += f" (View registration for '{ref}' failed: {self._view_errors[ref]})"
            if "ssl" in err_msg.lower() or "certificate" in err_msg.lower():
                err_msg += (
                    "\nTIP: The remote endpoint's TLS certificate could not be verified. "
                    "Re-run with '--insecure' / '-k' or set 'DATAMESH_INSECURE_TLS=1' to proceed."
                )
            raise RuntimeError(f"DuckDB SQL execution error: {err_msg}") from e

    def execute_sql_sandboxed(
        self,
        sql_query: str,
        table_mapping: Optional[Dict[str, str]] = None,
        policy: Any = None,
        identity: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Executes governed SQL in a fresh locked ephemeral :memory: DuckDB connection (RES-P0-05)."""
        from datamesh.adapters.engine.sql_utils import read_expression
        from datamesh.domain.sql_ast import validate_sql_ast

        profile: Dict[str, Any] = {}
        if policy and str(policy).lower() != "allow_all":
            profile = self._compute_effective_profile(policy, identity)
            if not profile.get("allowed", True):
                raise PolicyViolationError(profile.get("reason") or "Access denied under effective policy")
            validate_sql_ast(sql_query, profile)
        else:
            validate_sql_ast(sql_query, {})

        conn = duckdb.connect(database=":memory:")
        try:
            conn.execute("SET memory_limit='512MB';")
            conn.execute("SET threads=1;")
            for alias, source_path in (table_mapping or {}).items():
                clean_alias = str(alias).strip()
                if not re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", clean_alias):
                    raise ValueError(f"Unsafe table alias {clean_alias!r}")
                expr = read_expression(str(source_path))
                select_clause = "SELECT *"
                row_filters = profile.get("row_filters") or []
                if profile:
                    try:
                        actual_cols = conn.sql(f"SELECT * FROM {expr} LIMIT 0").columns
                        cols_lower_map = {c.lower(): c for c in actual_cols}
                        hidden_cols = [cols_lower_map[c.lower()] for c in (profile.get("hidden_columns") or []) if c.lower() in cols_lower_map]
                        hashed_cols = [
                            cols_lower_map[c.lower()]
                            for c in (profile.get("hashed_columns") or [])
                            if c.lower() in cols_lower_map and cols_lower_map[c.lower()] not in hidden_cols
                        ]
                        parts = ["SELECT *"]
                        if hidden_cols:
                            cols_joined = ", ".join(f'"{c}"' for c in hidden_cols)
                            parts.append(f"EXCLUDE ({cols_joined})")
                        if hashed_cols:
                            replace_clauses = [f'sha256(CAST("{c}" AS VARCHAR)) AS "{c}"' for c in hashed_cols]
                            parts.append(f"REPLACE ({', '.join(replace_clauses)})")
                        select_clause = " ".join(parts)
                    except Exception:
                        pass
                mat_sql = f'CREATE OR REPLACE TABLE "{clean_alias}" AS {select_clause} FROM {expr}'
                if row_filters:
                    mat_sql += f" WHERE {' AND '.join(row_filters)}"
                conn.execute(mat_sql)
            conn.execute("SET enable_external_access = false;")
            conn.execute("SET lock_configuration = true;")

            rel = conn.sql(sql_query)
            if rel is None:
                return {"columns": [], "rows": [], "row_count": 0}
            columns = rel.columns
            rows = rel.fetchall()
            return {
                "columns": columns,
                "rows": [[_normalize_cell_value(cell) for cell in r] for r in rows],
                "row_count": len(rows),
            }
        finally:
            conn.close()

    def register_table(self, table_ref: str, file_path_or_url: str) -> bool:
        """Backward-compatible alias for register_table_aliases."""
        return self.register_table_aliases(table_ref, file_path_or_url)

    def register_table_aliases(self, table_ref: str, file_path_or_url: str) -> bool:
        """
        Registers a physical resource as a DuckDB virtual view under multiple canonical and slugified aliases.
        If registering a remote URL fails (e.g. SSL peer verification or HTTP IO error),
        downloads the file to local cache and registers the local copy.
        Returns True if at least one alias was registered successfully.
        """
        frag_hint: Optional[str] = None
        if "#" in table_ref:
            frag_hint = table_ref.split("#", 1)[1].strip() or None
        read_expr = self._get_read_expression(file_path_or_url, target_hint=frag_hint)
        aliases = self._generate_aliases(table_ref)

        registered_ok = False
        actual_path = file_path_or_url
        is_remote = actual_path.startswith(("http://", "https://"))

        # Pre-fetch if remote URL to ensure authentication, catalog rules, and content-type validation
        if is_remote and (self.resolver_usecase or self.storage):
            try:
                resolved = None
                if self.resolver_usecase:
                    resolved = self.resolver_usecase.resolve(actual_path)
                elif self.storage:
                    from datamesh.adapters.resolvers.http import HttpAdapter
                    resolved = HttpAdapter().resolve_and_fetch(actual_path, self.storage)

                if resolved and resolved.local_path and os.path.exists(resolved.local_path):
                    actual_path = str(resolved.local_path)
                    is_remote = False
                    read_expr = self._get_read_expression(actual_path, target_hint=frag_hint)
            except (AuthenticationRequiredError, InvalidContentTypeError, CatalogConnectionError) as explicit_err:
                raise explicit_err
            except Exception as dl_err:
                logger.debug("Pre-fetch of remote URL %s failed: %s", actual_path, dl_err)

        for alias in aliases:
            if self._registered_views.get(alias) != actual_path:
                view_sql = f'CREATE OR REPLACE VIEW "{alias}" AS SELECT * FROM {read_expr}'
                try:
                    self.conn.execute(view_sql)
                    registered_ok = True
                    self._registered_views[alias] = actual_path
                    if re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', alias):
                        self.conn.execute(f'CREATE OR REPLACE VIEW {alias} AS SELECT * FROM {read_expr}')
                except Exception as e:
                    # If remote URL failed with SSL/IO/network error, fetch locally via resolver/storage and retry
                    if is_remote and (self.resolver_usecase or self.storage):
                        try:
                            resolved = None
                            if self.resolver_usecase:
                                resolved = self.resolver_usecase.resolve(actual_path)
                            elif self.storage:
                                from datamesh.adapters.resolvers.http import HttpAdapter
                                resolved = HttpAdapter().resolve_and_fetch(actual_path, self.storage)

                            if resolved and resolved.local_path and os.path.exists(resolved.local_path):
                                actual_path = str(resolved.local_path)
                                is_remote = False
                                read_expr = self._get_read_expression(actual_path)
                                view_sql = f'CREATE OR REPLACE VIEW "{alias}" AS SELECT * FROM {read_expr}'
                                self.conn.execute(view_sql)
                                registered_ok = True
                                self._registered_views[alias] = actual_path
                                if re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', alias):
                                    self.conn.execute(f'CREATE OR REPLACE VIEW {alias} AS SELECT * FROM {read_expr}')
                                continue
                        except (AuthenticationRequiredError, InvalidContentTypeError, CatalogConnectionError) as explicit_err:
                            raise explicit_err
                        except Exception as dl_err:
                            self._view_errors[alias] = f"Remote view failed ({e}) and local cache fetch failed ({dl_err})"
                            continue

                    self._view_errors[alias] = str(e)

        return registered_ok

    def _can_self_heal(self, physical_path: str) -> bool:
        """Only cached local files under the managed cache dir are safe to evict and re-fetch."""
        if not (self.storage and self.resolver_usecase):
            return False
        if not os.path.isfile(physical_path):
            return False
        cache_root = str(self.storage.get_cache_dir())
        return str(physical_path).startswith(cache_root)

    def _self_heal_cached_table(self, table_ref: str, physical_path: str, resolved: Optional[Any]) -> bool:
        """Evicts the corrupt cached copy and re-resolves the table reference once (retry)."""
        evicted = False
        meta = resolved.metadata if resolved else None
        if meta and meta.original_uri:
            evicted = self.storage.evict(meta.original_uri)
        if not evicted:
            evicted = self.storage.evict_by_path(physical_path)
        if not evicted or not self.resolver_usecase:
            return False

        redone = self.resolver_usecase.resolve(table_ref)
        if not (redone and redone.local_path):
            return False
        new_path = str(redone.local_path)
        if new_path == physical_path:
            return False

        for alias in list(self._view_errors):
            if alias in self._generate_aliases(table_ref):
                del self._view_errors[alias]
        return self.register_table_aliases(table_ref, new_path)

    def _generate_aliases(self, table_ref: str) -> List[str]:
        aliases = [table_ref]
        clean_slug = slugify(table_ref)
        if clean_slug:
            aliases.append(clean_slug)

        # 1. URL pattern: https://..., s3://..., aistor://...
        if table_ref.startswith(("http://", "https://", "file://", "s3://", "aistor://")):
            parsed_path = table_ref.split("?")[0].split("#")[0].rstrip("/")
            # Remove scheme
            for scheme in ("http://", "https://", "file://", "s3://", "aistor://"):
                if parsed_path.startswith(scheme):
                    parsed_path = parsed_path[len(scheme):]
                    break
            path_parts = [p for p in parsed_path.split("/") if p]
            if len(path_parts) >= 2:
                ds = path_parts[-2]
                res_raw = path_parts[-1]
                res = res_raw.rsplit(".", 1)[0] if "." in res_raw else res_raw
                aliases.extend([
                    f"{ds}:{res}",
                    f"{ds}/{res}",
                    res,
                    slugify(f"{ds}_{res}"),
                    slugify(res),
                ])
            elif len(path_parts) == 1:
                res_raw = path_parts[0]
                res = res_raw.rsplit(".", 1)[0] if "." in res_raw else res_raw
                aliases.extend([res, slugify(res)])

        from datamesh.domain.models import normalize_triad_segment

        # 2. Colon-separated format ('cat:ds:res' or 'ds:res')
        if ":" in table_ref:
            parts = table_ref.split(":")
            if len(parts) == 3:
                cat_n = normalize_triad_segment(parts[0])
                ds_n = normalize_triad_segment(parts[1])
                res_n = normalize_triad_segment(parts[2])
                aliases.append(f"{cat_n}:{ds_n}:{res_n}")
                aliases.append(f"{parts[1]}:{parts[2]}")
                aliases.append(f"{ds_n}:{res_n}")
                aliases.append(f"{parts[0]}/{parts[1]}/{parts[2]}")
                aliases.append(f"{cat_n}/{ds_n}/{res_n}")
                aliases.append(f"{parts[1]}/{parts[2]}")
                aliases.append(f"{ds_n}/{res_n}")
                aliases.append(parts[1])
                aliases.append(parts[2])
                aliases.append(ds_n)
                aliases.append(res_n)
                aliases.append(slugify(f"{parts[1]}_{parts[2]}"))
                aliases.append(slugify(parts[2]))
            elif len(parts) == 2:
                ds_n = normalize_triad_segment(parts[0])
                res_n = normalize_triad_segment(parts[1])
                aliases.append(f"{ds_n}:{res_n}")
                aliases.append(f"{parts[0]}/{parts[1]}")
                aliases.append(f"{ds_n}/{res_n}")
                aliases.append(parts[0])
                aliases.append(parts[1])
                aliases.append(ds_n)
                aliases.append(res_n)
                aliases.append(slugify(f"{parts[0]}_{parts[1]}"))
                aliases.append(slugify(parts[1]))

        # 3. Slash-separated format ('cat/ds/res' or 'ds/res')
        if "/" in table_ref and not table_ref.startswith(("http://", "https://", "file://")):
            parts = [p.strip() for p in table_ref.split("/") if p.strip()]
            if len(parts) == 3:
                cat_n = normalize_triad_segment(parts[0])
                ds_n = normalize_triad_segment(parts[1])
                res_n = normalize_triad_segment(parts[2])
                aliases.append(f"{parts[0]}:{parts[1]}:{parts[2]}")
                aliases.append(f"{cat_n}:{ds_n}:{res_n}")
                aliases.append(f"{parts[1]}:{parts[2]}")
                aliases.append(f"{ds_n}:{res_n}")
                aliases.append(parts[1])
                aliases.append(parts[2])
                aliases.append(ds_n)
                aliases.append(res_n)
                aliases.append(slugify(f"{parts[1]}_{parts[2]}"))
                aliases.append(slugify(parts[2]))
            elif len(parts) == 2:
                ds_n = normalize_triad_segment(parts[0])
                res_n = normalize_triad_segment(parts[1])
                aliases.append(f"{parts[0]}:{parts[1]}")
                aliases.append(f"{ds_n}:{res_n}")
                aliases.append(parts[0])
                aliases.append(parts[1])
                aliases.append(ds_n)
                aliases.append(res_n)
                aliases.append(slugify(f"{parts[0]}_{parts[1]}"))
                aliases.append(slugify(parts[1]))

        return list(dict.fromkeys(filter(None, aliases)))

    def _get_read_expression(self, path: str, target_hint: Optional[str] = None) -> str:
        clean_path = path.replace("file://", "")
        if "#" in clean_path:
            clean_path, frag = clean_path.split("#", 1)
            if not target_hint and frag.strip():
                target_hint = frag.strip()
        if "github.com/" in clean_path and "/raw/" in clean_path:
            clean_path = re.sub(r'https?://github\.com/([^/]+)/([^/]+)/raw/(.+)', r'https://raw.githubusercontent.com/\1/\2/\3', clean_path)
        elif "github.com/" in clean_path and "/blob/" in clean_path:
            clean_path = re.sub(r'https?://github\.com/([^/]+)/([^/]+)/blob/(.+)', r'https://raw.githubusercontent.com/\1/\2/\3', clean_path)

        lower = clean_path.lower()
        if lower.endswith(".zip"):
            from datamesh.adapters.storage.zip_extractor import extract_zip_tabular_resource
            extracted_path, _ = extract_zip_tabular_resource(clean_path, target_hint=target_hint)
            if extracted_path:
                clean_path = extracted_path
                lower = clean_path.lower()

        if lower.endswith(".parquet") or lower.endswith(".pq"):
            return f"read_parquet('{clean_path}')"
        elif lower.endswith(".json") or lower.endswith(".jsonl"):
            return f"read_json_auto('{clean_path}')"
        elif lower.endswith(".tsv"):
            return f"read_csv_auto('{clean_path}', delim='\\t')"
        else:
            return f"read_csv_auto('{clean_path}')"

    def _extract_table_references(self, query: str) -> List[str]:
        candidates = []
        for m in TABLE_REF_PATTERN.finditer(query):
            table = m.group(1) or m.group(2)
            if table and table not in candidates:
                candidates.append(table.strip())

        for m in QUOTED_COLON_PATTERN.finditer(query):
            table = m.group(1)
            if table and table not in candidates:
                candidates.append(table.strip())

        for m in QUOTED_SLASH_PATTERN.finditer(query):
            table = m.group(1)
            if table and table not in candidates:
                candidates.append(table.strip())

        for m in QUOTED_AT_PATTERN.finditer(query):
            table = m.group(1)
            if table and table not in candidates:
                candidates.append(table.strip())

        return candidates

    def _resolve_table_locally(self, table_ref: str) -> Optional[str]:
        """Searches local projects and datasets to locate data files."""
        if os.path.exists(table_ref):
            return os.path.abspath(table_ref)

        dataset = ""
        resource = ""
        if table_ref.startswith(("http://", "https://")):
            parsed_path = table_ref.split("?")[0].split("#")[0].rstrip("/")
            path_parts = [p for p in parsed_path.split("/") if p]
            if len(path_parts) >= 2:
                dataset = path_parts[-2]
                res_raw = path_parts[-1]
                resource = res_raw.rsplit(".", 1)[0] if "." in res_raw else res_raw
        elif ":" in table_ref:
            parts = table_ref.split(":")
            dataset = parts[-2]
            resource = parts[-1]
        elif "/" in table_ref:
            parts = [p.strip() for p in table_ref.split("/") if p.strip()]
            dataset = parts[-2]
            resource = parts[-1]
        else:
            parts = table_ref.split("_")
            dataset = parts[0]
            resource = table_ref

        STOPWORDS = {"table", "data", "dataset", "file", "resource", "json", "csv", "parquet", "tsv", "mock"}
        raw_keywords = [dataset.lower(), slugify(resource)]
        for w in re.split(r'[^a-zA-Z0-9]+', resource):
            if len(w) > 3:
                raw_keywords.append(w.lower())
        keywords = [k for k in dict.fromkeys(raw_keywords) if k and k not in STOPWORDS]

        search_roots = [
            os.path.abspath("core-go/testdata"),
            str(get_cache_dir()),
            os.path.abspath(".datamesh/cache"),
        ]

        for s_dir in get_workspace_search_dirs():
            search_roots.append(str(s_dir))

        for root in search_roots:
            if os.path.exists(root):
                for dirpath, dirnames, filenames in os.walk(root):
                    dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in ("node_modules", "dist", "__pycache__", "build", ".cache", ".git")]
                    for f in filenames:
                        full_p = os.path.join(dirpath, f)
                        if os.path.isfile(full_p) and full_p.endswith((".parquet", ".csv", ".json", ".tsv")):
                            f_low = f.lower()
                            if any(kw in f_low for kw in keywords if len(kw) > 3):
                                return full_p

        return None
