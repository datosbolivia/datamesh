# ADR 0034: Puerto Hexagonal `SearchPort` y Adaptadores Enchufables Typesense, SQLite FTS5 e InMem

## Estado

Aceptado

## Fecha

2026-11-23

## Contexto y Planteamiento del Problema

La exploración por catálogo (`discover` / `search` sobre `llms.txt`) resulta insuficiente cuando los nodos soberanos OKF/ODKF crecen para abarcar tanto el **Grafo de Conocimiento unificado** (`dataset`, `resource`, `concept`, `service`, `cli_tool`) como **cuerpos textuales extensos** (leyes, decretos supremos, reglamentos, noticias institucionales e informes). Además:

1. Se requiere búsqueda rápida tolerante a errores tipográficos, normalización de tildes en español (`áéíóúüñ`) y facetas combinables (`doc_kind`, `domain`, `nature`, `access_layer`, `tags`).
2. El núcleo Go (`open-knowledge-format/src/go.mod`) debe mantener su invariante de cero dependencias externas adicionales (`gopkg.in/yaml.v3` únicamente, `0` CGO) y todos los bindings (Python, TypeScript, R) deben funcionar tanto con infraestructura cero como contra un sidecar **Typesense**.
3. Bajo **RFC-0002**, la indexación debe operar de forma *fail-closed* para impedir copias de microdatos soberanos **`L3`** en índices compartidos y filtrar por defecto exclusivamente documentos públicos **`L0`**.

## Decisión Arquitectónica Adoptada

Se introduce el puerto hexagonal **`SearchPort`** junto con el caso de uso **`SearchKnowledgeUseCase`** en Go Core y en los tres bindings oficiales (`Python`, `TypeScript`, `R`):

1. **Modelo Canónico Compartido (`SearchDocument`, `SearchQuery`, `SearchHit`, `SearchResult`):**
   - Unifica nodos del grafo (`dataset`, `concept`, `service`, `cli_tool`) y documentos textuales (`law`, `news`, `document`) bajo un esquema único con `access_layer` (`L0`–`L2`), `tags`, `skos_concepts`, `references` y `published_at`.
2. **Invariantes de Seguridad RFC-0002 (*Fail-Closed*):**
   - Todo intento de indexar un documento con `access_layer == "L3"` falla de manera cerrada (`ErrL3IndexingProhibited` / `L3IndexingProhibitedError` / `L3_INDEXING_PROHIBITED`) antes de mutar estado o emitir llamadas de red.
   - `SearchQuery.allowed_layers` adopta `["L0"]` por defecto y excluye `L3` para evitar filtración accidental de niveles `L1`/`L2`.
3. **Adaptadores Intercambiables Sin Dependencias Pesadas:**
   - **`TypesenseSearchAdapter`** (Go `net/http`, Python `urllib.request`, TypeScript `fetch`, R `curl`/`http_fn`): habla la API REST v1 de Typesense (`/collections`, NDJSON `/documents/import?action=upsert`, `/documents/search` con `filter_by` obligatorio por capa, `/health`, `DELETE`) con validación `OE6` (`http`/`https`).
   - **`SQLiteFTS5SearchAdapter`** (Python `sqlite3` WAL): motor BM25 embebido por defecto en `~/datamesh/search_index.db` cuando no se configuran `TYPESENSE_URL`/`TYPESENSE_API_KEY`, con sanitización segura de operadores FTS5 y tokenización `unicode61 remove_diacritics 2`.
   - **`InMemSearchAdapter`** (Go, Python, TypeScript, R): respaldo en memoria con ponderación por campo (`title > tags/skos > domain > content`), plegado de diacríticos, tolerancia a errores tipográficos ($\text{Levenshtein} \le 1$) y cálculo de facetas.
4. **Exposición HTTP Soberana (`/api/search`):**
   - `open-knowledge-format` expone `GET`/`POST /api/search` en `httpserver`, forzando `allowed_layers = ["L0"]` para llamantes no autenticados y anunciando `"search": "/api/search"` y `"search_port"` en `/.well-known/okf.json`.

## Consecuencias y Compensaciones

### Positivas
- **Índice derivado y descartable:** El repositorio Git/bundle OKF sigue siendo la única fuente de verdad; Typesense o SQLite FTS5 pueden reconstruirse con `index_bundle` / `BuildSearchDocumentsFromBundle` en cualquier momento.
- **Compatibilidad retroactiva:** `dm.search(...)` conserva su firma intacta; la nueva capacidad se expone vía `dm.search_knowledge(...)`, `dm.index_documents(...)`, `dm.index_bundle(...)` y `dm.set_search_adapter(...)`.

### Negativas / Mitigaciones
- Un sidecar Typesense aporta latencia sub-10ms y tolerancia tipográfica avanzada a gran escala, pero requiere desplegar el proceso Typesense. *Mitigación:* `SQLiteFTS5SearchAdapter` (Python) e `InMemSearchAdapter` (Go/TS/R) funcionan de inmediato sin servicios externos.
