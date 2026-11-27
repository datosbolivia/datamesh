# Changelog — DataMesh SDK (`datamesh-sdk`)

Todos los cambios notables en la rama `feat/rfc0002-layered-protocol-v0.4` están documentados aquí.

## [v0.4.1] — 2026-11-23

Hardening analítico DuckDB, persistencia SQLite WAL para RFC-0002, runtime MCP `2025-03-26`, `SearchPort`, conformidad W3C `v0.4` y correcciones de empaquetado.

### Seguridad, AST DuckDB y Gobernanza RFC-0002
- **Validador AST DuckDB y Sandbox (`RES-P0-05`):** Implementa `datamesh/domain/sql_ast.py` (`validate_sql_ast` usando `SELECT json_serialize_sql(?)`) para rechazar multi-sentencias, DDL/DML/`ATTACH`/`COPY`/`PRAGMA`/`PIVOT`, funciones de tabla (`read_csv`, `glob`, etc.), `QUALIFY`, `COLUMNS()`, columnas ocultas, `COUNT(DISTINCT <subject_key>)` bajo `zero_microdata` y `GROUP BY` sin `HAVING COUNT(*) >= min_group_size`. Añade `DuckDBQueryEngine.execute_sql_sandboxed()` con conexión efímera `:memory:`, `memory_limit='512MB'`, `threads=1`, `enable_external_access=false` y `lock_configuration=true`.
- **DPoP RFC 9449 y SQLite WAL (`RES-P0-01`, `RES-P0-02`, `RES-P0-04`):** Añade `SQLiteGovernanceStore` (`bindings/python/datamesh/adapters/storage/sqlite_governance.py`), HKDF-SHA256 RFC 5869, `compute_ed25519_jkt` RFC 7638 y `verify_dpop_proof` en `datamesh/domain/layers.py`; cablea `ThreadingHTTPServer`, `Authorization: DPoP`, `Content-Digest` RFC 9530, anti-replay de nonces/`jti`, `POST /api/attest` (`501 L1_ATTEST_NOT_ENABLED`) y negociación `Accept: application/ld+json` en `/api/catalog` dentro de `datamesh/server.py`.
- **Hardening de Contratos (`RES-P0-08`):** Endurece `datamesh/usecases/exec_contract.py` usando `open_safe_url`, env limpio (`env_allowlist`, `secret_ref`), `workdir` contenido (`OE7`), timeout explícito y soporte `method`/`body_template`/`headers`.

### SearchPort, MCP `2025-03-26`, W3C `v0.4` y Empaquetado
- **SearchPort (ADR-0034):** Implementa `SearchPort` con adaptadores Typesense / SQLite FTS5 / InMem en Python, TypeScript (`bindings/typescript/src/search.ts`) y R, filtrando nodos `L3`.
- **MCP `2025-03-26` (`RES-P0-10`):** Migra estado global a sesiones `_MCP_SESSIONS` por `Mcp-Session-Id` (`close_mcp_session`, `GET /mcp` SSE, `DELETE /mcp` `204`, validación `Origin`, `_meta.okf_conformant_request` / `_meta.okf_policy_challenge`) en `datamesh/mcp_server.py` y `datamesh/server.py`.
- **Hardening adicional, Tests y Referencias:** Ampliación de pruebas en `bindings/python/tests/test_v041_hardening.py` y `test_reference_integrity.py` sobre `sql_ast.py`, `duckdb_engine.py`, `policy.py`, `server.py` y `sqlite_governance.py`; actualización de `docs/reference/ARQUITECTURA.md`, `docs/reference/CASOS_DE_USO.md` y `docs/reference/MCP_SERVER.md`.
- **Conformidad W3C y Empaquetado (`RES-P0-09`, `RES-P0-11`, `RES-P2-03`):** Adopta `urn:okf:ns:v0.4` en Python (`domain/w3c.py`, `domain/policy.py`), Node (`bin/datamesh.js`) y TypeScript (`bindings/typescript/src/index.ts`); añade `cryptography>=42.0.0` y versión `0.4.1` en `pyproject.toml` / `package.json`, retira `libdatamesh.so` obsoleto de Git, repara `Dockerfile` para runtime Python 3.11 auto-contenido con `DATAMESH_SERVER_SANDBOX=1`, y sustituye `.C`/`.Call` en `bindings/r/R/datamesh.R` por fallback L0 seguro.

## [v0.4.0] — 2026-11-21

- Añade primitivas RFC-0002 (`L0`–`L3`, `PolicyGrant`, `OKF-Receipt`, `AuditEscrow`), `auth_governance` conectable y bloqueo MCP `okf.context_isolation` para capa `L3`.
