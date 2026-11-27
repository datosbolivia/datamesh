# Arquitectura de Referencia: DataMesh Core SDK (Go + Python + TypeScript)

## 1. Diagrama Hexagonal

```text
       +--------------------------------------------------------------------------+
       |                            DRIVING / INBOUND                             |
       |  [CLI Adapter]      [C-Shared / ctypes]    [WASM Adapter]    [MCP Server] |
       +--------------------------------------------------------------------------+
                                            |
                                            v
       +--------------------------------------------------------------------------+
       |                              INBOUND PORTS                               |
       |  - CatalogServicePort (DiscoverAll, Discover, Search)                    |
       |  - DataProductServicePort (Resolve, Validate)                            |
       |  - QueryServicePort (Query, ExecuteSQL)                                  |
       |  - TranslationServicePort & InteractionServicePort (Translate, Exec)     |
       |  - ConfigServicePort (GetConfig)                                         |
       +--------------------------------------------------------------------------+
                                            |
                                            v
       +--------------------------------------------------------------------------+
       |                               USE CASES                                  |
       |  - DiscoverCatalogUseCase (Multi-catalog concurrent federation)          |
       |  - ResolveDataProductUseCase (OKF v0.3 W3C YAML-LD frontmatter parser)   |
       |  - QueryDataProductUseCase (ODRL 2.2/DPV-gated projection & SQL)         |
       |  - TranslateUseCase (Bijective W3C + _extras) & InteractUseCase (exec)   |
       |  - ConfigUseCase (Hierarchical loader)                                   |
       +--------------------------------------------------------------------------+
                                            |
                                            v
       +--------------------------------------------------------------------------+
       |                                 DOMAIN                                   |
       |  - DataProduct, Manifest (W3C YAML-LD + _extras), ResourceNature, Policy |
       |  - Catalog, CatalogEntry, AuthenticityStatus (eddsa-jcs-2022)            |
       |  - QueryRequest, QueryResult, EffectivePolicyProfile (min_group_size: 5) |
       |  - Config, BaseConfig (CatalogURLs list, Adapter options)                 |
       +--------------------------------------------------------------------------+
                                            |
                                            v
       +--------------------------------------------------------------------------+
       |                             OUTBOUND PORTS                               |
       |  - CatalogResolverPort                                                   |
       |  - DataProductResolverPort                                               |
       |  - StoragePort                                                           |
       |  - QueryEnginePort & InteractionPort                                     |
       |  - FormatTranslatorPort & TrustVerifierPort                              |
       |  - ManifestParserPort                                                    |
       |  - UnifiedMetadataReaderPort                                             |
       |  - ConfigLoaderPort                                                      |
       +--------------------------------------------------------------------------+
                                            |
                                            v
       +--------------------------------------------------------------------------+
       |                            DRIVEN / OUTBOUND                             |
       |  [UnifiedMetadataReader] (DataPackage JSON/YAML/YML, OKF Markdown, LLMs) |
       |  [FileStorage]  [InMemQueryEngine]  [ConfigLoader]                       |
       +--------------------------------------------------------------------------+
```


### 1.1 Memoria Operacional y Almacén Unificado de Cliente SQLite (`metadata.db`)
El SDK unifica la memoria de procedencia con el gestor de caché temporal en una única base de datos SQLite embebida de cliente en `$DATAMESH_HOME/metadata.db` (autoridad normativa: **ADR 0032**, **SPEC §18**):

- **Partición Arquitectónica:**
  - *Intención Declarativa (YAML):* `config.yaml` o `datamesh.yaml` para preferencias del usuario, timeouts, URLs semilla de catálogos y anclas raíz de confianza (`trusted_identities`). Borrar la base de datos jamás altera la configuración del usuario.
  - *Estado Operacional y Caché (SQLite):* `metadata.db` para datos de alta frecuencia, efímeros o derivados. Auto-reparable ante borrado accidental.
- **Esquema Relacional Unificado:**
  - `cache_entries`: Índice de recursos descargados (clave hash, URI original, ruta física, SHA-256, ETag, último acceso `last_accessed`).
  - `dns_cache`: Resolución y probing de nodos soberanos (`/.well-known/okf.json` prioritario y fallback `/.well-known/datamesh.json`, endpoints CKAN, capacidades, latencia y estado con TTL).
  - `keys_cache`: Caché de claves públicas criptográficas de autores (OpenSSH/Ed25519) sincronizadas remotamente.
  - `executions`: Eventos de ejecución de pipelines y scripts monitoreados (ID de corrida, tríada, duración, código de salida).
  - `lineage_sources`: Fuentes de entrada, con `cache_key` foránea hacia `cache_entries.key`.
  - `lineage_transformations`: Actividades lógicas, herramienta y hash SHA-256 del código ejecutor.
  - `artifacts`: Salidas y datasets generados, con `cache_key` foránea hacia `cache_entries.key`.
- **Puerto de Salida:** `LineageStorePort` (`datamesh/ports/lineage_store.py`)
  - `record_execution(record: Dict[str, Any]) -> str`
  - `get_execution(execution_id: str) -> Optional[Dict[str, Any]]`
  - `list_executions(target: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]`
  - `record_artifact(execution_id: str, artifact_path: str, format_name: Optional[str] = None) -> Dict[str, Any]`
  - `find_executions_for_cache_key(cache_key: str) -> List[Dict[str, Any]]`
  - `get_lineage_for_target(target: str) -> Dict[str, Any]`
- **Adaptadores Concretos:**
  - `LocalStorageManager` (`datamesh/adapters/storage/local_storage.py`): Administra `cache_entries` en `metadata.db` con sincronización y migración automática transparente desde `metadata.json`.
  - `SQLiteLineageStore` (`datamesh/adapters/storage/sqlite_lineage.py`): Administra las tablas de linaje y resuelve `cache_key` automáticamente.
- **Invariantes Operacionales:**
  - Modo WAL (`PRAGMA journal_mode = WAL;`) para concurrencia segura sin bloqueos entre CLI, agentes MCP y notebooks Jupyter.
  - Desalojo LRU (Least Recently Used) sobre `cache_entries` ordenado por `last_accessed` al exceder `max_cache_size_bytes`.
  - Revalidación HTTP 304 condicional con `ETag` y auto-sanación si un archivo local es purgado en disco.
- **Componente de Ejecución y Monitoreo:** `datamesh/track.py`
  - `@track_lineage`: Decorador de funciones analíticas con cómputo de hash de código.
  - `track_execution`: Context manager para bloques de procesamiento interactivo.
  - `run_script`: Ejecutor de scripts externos en subproceso con telemetría automática.

## 2. Esquema de Configuración

El SDK implementa una cascada de configuración estricta:

1. **Variables de Entorno (Máxima prioridad)**:
   - Base: `DATAMESH_{{BASE_VAR}}` (ej. `DATAMESH_CATALOG_URL`, `DATAMESH_STORAGE_PATH`, `DATAMESH_TIMEOUT`, `DATAMESH_LOG_LEVEL`)
   - Adaptadores: `DATAMESH__{{ADAPTADOR}}_{{VAR}}` (ej. `DATAMESH__KAGGLE_KEY`, `DATAMESH__GITHUB_TOKEN`)
2. **Archivos de Configuración**:
   - `datamesh.json` o `datamesh.yaml` / `datamesh.yml`
3. **Valores por Defecto (Fallback)**:
   - `catalog_url`: `https://datosbolivia.github.io/llms.txt`
   - `storage_path`: `.datamesh/cache`
   - `timeout`: `30s`
   - `log_level`: `info`

## 3. Motor SQL DuckDB y Normalización de Heterogeneidad

El adaptador `DuckDBQueryEngine` proporciona capacidades completas de analítica OLAP ANSI SQL sobre recursos federados:
- **Resolución Canónica:** Soporta sintaxis de 2 partes (`dataset:resource`) y 3 partes (`catalogo:dataset:resource`), así como nombres slugificados generados en gráficos.
- **Descubrimiento de Manifiestos Datapackage:** Localiza y analiza archivos `datapackage.yaml`, `datapackage.yml` y `datapackage.json` en nodos locales (`knowledge/nodes/`) o vía HTTP federado.
- **Acceso Remoto-Primero / Streaming:** Para objetos remotos (`kaggle`, `github`, `http`) siempre se descarga la última versión y se refresca la caché (`~/datamesh/cache`), normalizando URLs de GitHub a `raw.githubusercontent.com`. Las copias locales (caché o proyectos hermanos) sólo se usan si la descarga falla, con `logging.warning`; el cambio se detecta por `sha256` y la frecuencia declarada por el nodo se registra en la metadata (`update_frequency`). Autoridad normativa: **ADR 0023**.
- **Compatibilidad JSON:** Normalización recursiva de tipos de DuckDB (`Decimal`, `datetime`, `UUID`) para garantizar salida serializable limpia en JSON a través de CLI y MCP.

**Motor fallback puro Go (`InMemTabularQueryEngine`):** cuando no hay DuckDB (CLI/MCP de Go Core), el camino SQL sólo soporta el subconjunto honesto `SELECT <cols|*> FROM <tabla> [WHERE col = valor [AND ...]] [LIMIT n]` sobre **una única** tabla local CSV/TSV. Las construcciones fuera de ese subconjunto (agregaciones, funciones, `JOIN`, `GROUP BY`, `ORDER BY`, subconsultas) se **rechazan con un error explícito** en lugar de devolver resultados parciales o incorrectos (`core-go/domain/sqlsubset.go`). La selección entre motores registrados (`QueryEngineRegistry.SelectEngine`) es determinista (orden por nombre), no dependiente del orden de iteración del `map`. Autoridad normativa: **ADR 0019**.

## 4. Módulos Hexagonales en Python (`bindings/python/datamesh/`)

El runtime de Python implementa Arquitectura Hexagonal estricta con inversión de dependencias hacia el dominio:

```text
datamesh/
├── domain/                  # Entidades y Value Objects puros (inmutables, sin frameworks)
│   └── models.py            # StorageConfig, ResourceDescriptor, ResolvedResource, CacheEntryMetadata
├── ports/                   # Contratos e Interfaces abstractas
│   ├── storage.py           # StoragePort (operaciones de caché temporal y persistente)
│   ├── resolver.py          # ResourceAdapterPort, ConfigPort
│   └── engine.py            # QueryEnginePort (abstracción agnóstica de motor de consultas)
├── adapters/                # Implementaciones tecnológicas
│   ├── storage/
│   │   ├── local_storage.py # LocalStorageManager (~/datamesh/cache/, escrituras atómicas, metadata.json)
│   │   └── zip_extractor.py # extract_zip_tabular_resource (desempaquetado selectivo de microdatos tabulares en ZIP)
│   ├── config/
│   │   └── file_config.py   # FileConfigAdapter (~/datamesh/config.yaml)
│   ├── resolvers/           # Adaptadores multiproveedor (remoto-primero, ADR 0023)
│   │   ├── local_file.py    # LocalFileAdapter (archivos locales, proyectos hermanos)
│   │   ├── github.py        # GitHubAdapter (streaming CDN raw.githubusercontent.com; local clone solo como fallback con warning)
│   │   ├── kaggle.py        # KaggleAdapter (API oficial Kaggle ~/.kaggle/kaggle.json; sibling local solo como fallback con warning)
│   │   └── http.py          # HttpAdapter (endpoints web y Google Sheets; caché solo como fallback con warning)
│   ├── engine/
│   │   ├── duckdb_engine.py # DuckDBQueryEngine (motor OLAP columnar sobre caché local y zips extraídos)
│   │   ├── inmem_engine.py  # InMemTabularQueryEngine (motor en memoria puro sin binarios nativos)
│   │   └── go_engine.py     # GoCoreQueryEngine (delegación C-ABI hacia libdatamesh.so)
│   ├── catalog/
│   │   └── llmstxt_catalog.py # LLMSTxtCatalogFetcher (parseo de índices federados llms.txt)
│   ├── workspace/
│   │   └── local_workspace.py # LocalWorkspaceResolver (tríada -> ruta física: caché y proyectos hermanos)
│   ├── go_bridge.py         # GoCoreBridge (único puente ctypes/C-ABI hacia libdatamesh.so, incluyendo DataMeshTranslateManifest; retornos c_void_p liberados con DataMeshFreeString — ADR 0022, ADR 0033)
│   └── web.py               # fetch_text / safe_urlopen (lectura file://, http(s) y local)
├── usecases/                # Orquestación de aplicación
│   ├── resolve_resource.py  # ResolveAndCacheResourceUseCase (caché + adaptadores; lookup de datapackage delegado a LocalWorkspaceResolver)
│   ├── discover_catalog.py  # DiscoverCatalogUseCase (federación de catálogos llms.txt)
│   ├── query_resource.py    # QueryResourceUseCase (consulta tabular CSV/JSON, fallback puro Python)
│   ├── validate_resource.py # ValidateResourceUseCase (validación OKF/ODKF, fallback Python)
│   ├── resolve_dataproduct.py # ResolveDataProductUseCase (frontmatter de nodos, fallback Python)
│   └── datapackage_io.py     # load_datapackage / save_datapackage (YAML/JSON)
├── core.py                  # Composition Root delgado (cablea dependencias; sin lógica de negocio)
├── cli.py                   # Inbound Adapter: CLI
├── server.py                # Inbound Adapter: Sovereign HTTP Server (REST + Proxy + MCP)
└── mcp_server.py            # Inbound Adapter: Protocolo MCP JSON-RPC
```

## 5. Unificación de Manifiestos y Formatos de Lectura en Go Core (`open-knowledge-format/src/`)

Para desacoplar el núcleo de formatos específicos y garantizar cero dependencias de terceros en CGO y WASM (`gopkg.in/yaml.v3` como única dependencia externa):

- **Dominio (`open-knowledge-format/src/domain/`):** Entidad `DataProduct` y `Manifest` W3C YAML-LD con `@context` implícito (`urn:okf:ns:v0.3`), contenedor biyectivo `_extras.<namespace>` y campos inline (`CustomFields`), normalizando cualquier especificación abierta con resolución tolerante mediante `FindResource` y `Slugify`.
- **Puerto de Parser Abstracto (`src/ports/outbound/package_reader.go`):** Interfaz `ManifestParserPort` que desacopla la lectura física de archivos del análisis sintáctico (DCAT v3, CKAN, STAC, Schema.org, Frictionless).
- **Lector Unificado (`src/adapters/outbound/manifests/unified_reader.go`):** Implementa `UnifiedMetadataReaderPort` e inspecciona directorios de nodos y catálogos en orden de precedencia:
  1. `datapackage.json` (Frictionless JSON vía `DataPackageJSONParser`)
  2. `datapackage.yaml` y `datapackage.yml` (Frictionless YAML vía `DataPackageYAMLParser` nativo sin librerías externas)
  3. `index.md` (Open Knowledge Format v0.3 W3C YAML-LD vía `OKFMarkdownParser`, con regla `PE3` para Root Concept Manifest DCAT)
  4. `llms.txt` y `llms-full.txt` (Índices federados bilingües vía `domain.ParseLLMSTxtCatalog`)
- **Resolución Determinista de Tríadas (`TriadResolverPort`):** Vincula las tríadas canónicas `[catalogo:dataset:resource]` directamente al recurso físico subyacente tanto en C-ABI (`libdatamesh.so`) como en WebAssembly para navegadores web.

## 6. Separación Canónica: Go Core como Autoridad de Dominio y Bindings como Adaptadores de Borde

En cumplimiento del patrón Ports & Adapters y las directrices de `hexagonal-architecture`:

```text
+---------------------------------------------------------------------------------------------------------+
|                                      GO CORE (DOMAIN & USE CASES)                                       |
|  - Domain: ResourceTriad (Colon/Slash/URL syntax), DataProduct, PackageManifest                         |
|  - Inbound Ports: CatalogServicePort, DataProductServicePort, QueryServicePort                           |
|  - Outbound Ports: TriadResolverPort, QueryEnginePort, StoragePort, ManifestParser                       |
|  - Use Cases: DiscoverCatalog, ResolveDataProduct, QueryDataProduct, Config                              |
+---------------------------------------------------------------------------------------------------------+
                                                     |
               +-------------------------------------+-------------------------------------+
               |                                     |                                     |
               v                                     v                                     v
+-----------------------------+       +-------------------------------+       +-----------------------------+
|     PYTHON ADAPTER LAYER    |       |    TYPESCRIPT / WASM ADAPTER  |       |       R ADAPTER LAYER       |
| - Inbound: Python Facade dm |       | - Inbound: TS Client / Hooks  |       | - Inbound: R Facade dm_*    |
| - Outbound: DuckDBEngine    |       | - Outbound: DuckDBBrowser     |       | - Outbound: Go C-ABI dynload|
|   (with unverified SSL      |       |   (WebAssembly Engine)        |       | - Outbound: DuckDB R driver |
|    government fallback)     |       | - Outbound: InMemTabular      |       | - Pure R HTTP Fallback      |
| - Outbound: LocalStorageMgr |       | - Composition: useDataMesh()  |       | - Composition: .onLoad()    |
| - Composition: core.py      |       |   (isomorphic web/Node)       |       |   (CRAN-compliant package)  |
+-----------------------------+       +-------------------------------+       +-----------------------------+
```

### Principios Rectores:
1. **Autoridad de Dominio en Go Core**: Ningún binding redefine reglas de negocio ni heurísticas de validación de esquemas OKF/ODKF v0.3 (`open-knowledge-format/src/domain/`). Las tríadas canónicas (`cat:ds:res`), sintaxis de rutas con barras (`cat/ds/res`), direcciones DNS soberanas (`<dataset>.<resource>@<catalog>`) y URLs de datasets (`https://.../datasets/ds/res.ext`) son procesadas uniformemente.
2. **Fachada Unificada (`datamesh`)**:
   - `discover(catalog_url?)`
   - `discover_endpoint(target_url)`
   - `search(keyword, catalog_url?)`
   - `get(uri_or_url)`
   - `query(resource_uri, filters?, limit?)`
   - `sql(sql_query, options?)`
   - `validate(target)`
   - `translate(content_or_path, to?, from_format?, via?)`
   - `exec_contract(target, contract_name?, params?)`
   - `publish(dataset_path, targets?, options?)`
   - `align_semantics(datapackage_or_schema)`
   - `resolve_concept_correspondences(source_mapping, target_mapping, concept_catalog?)`
   - `generate_cross_dataset_join_sql(source_mapping, source_alias, target_mapping, target_alias, concept_catalog?, allow_close_match?)`
   - `diff_bundles(old_path, new_path)`
   - `attest_computation(concept_path, actual_sql?, actual_result?)`
   - `harvest_ckan(ckan_url, ...)`
   - `create_datapackage(name, title?, files?, resources?, output_file?, sources?, transformations?, lineage?)`
   - `link_concept(datapackage, resource, column, concept_ref?, value_mappings?)`
   - `explain_categories(datapackage, output_concepts_dir)`
   - `lineage(target?, search_dirs?, catalog_url?)`
   - `get_lineage(dataset_id_or_path, search_dirs?, catalog_url?)`
3. **Paridad de Herramientas MCP**: Servidores MCP exponen herramientas canónicas (`datamesh_discover_catalogs`, `datamesh_search_catalog`, `datamesh_get_dataproduct`, `datamesh_query_resource`, `datamesh_sql_query`, `datamesh_discover_endpoint`, `datamesh_get_lineage`, `datamesh_handshake`, `datamesh_resolve_context`, `datamesh_read_concept_body`, `datamesh_get_knowledge_graph`, `okf_translate_manifest`, `okf_execute_contract`) con idénticos contratos JSON-RPC 2.0.

4. **Resiliencia de Infraestructura en Adaptadores de Borde**:
   - Fallos de certificados SSL de portales de gobierno son absorbidos a nivel de adaptador (`DuckDBQueryEngine` -> `HttpAdapter` con `ssl.CERT_NONE` hacia temporal cache) sin contaminar los casos de uso ni la capa de dominio.

5. **Aislamiento Estricto de Capas (ADR 0017)**:
   - **Dominio**: concentra toda regla de negocio. Las reglas normativas OKF/ODKF (`ValidateConceptContent`, `ValidateBundle`, `ValidateTriad`, `NormalizeW3CFrontmatterMap`, `CanonicalizeJCS`, `VerifyConceptSignatures`, `EvaluateActionAccess`, `TranslateManifestBytes`) y la reconstrucción `CKANPackage -> PackageManifest` (`ReconstructManifestFromCKAN`) residen en `open-knowledge-format/src/domain/`.
   - **Puertos:** los adaptadores outbound dependen exclusivamente de puertos (`UnifiedMetadataReaderPort`, `CKANClientPort`), nunca de otro adaptador. Los casos de uso no acceden a detalles privados de otros casos de uso; dependen de puertos y del dominio.
   - El composition root (`cli/main.go`, `cmd/okf/main.go`, `cshared/exports.go`, `wasm/main_wasm.go`) es el único lugar que conoce e inyecta adaptadores concretos.

6. **Composition Root Delgado en Python (ADR 0018)**:
   - `datamesh/core.py` (`DataMeshRuntime`) se limita a instanciar y cablear dependencias; no contiene lógica de ctypes, parseo de catálogos, resolución de workspace ni fallbacks tabulares.
   - El **único** puente ctypes/C-ABI es `datamesh/adapters/go_bridge.py` (`GoCoreBridge`): carga `libdatamesh.so`, cablea símbolos y aplica el protocolo `call`/`free`/`decode`.
   - La lógica extraída vive en adaptadores (`llmstxt_catalog.py`, `local_workspace.py`, `web.py`) y casos de uso (`discover_catalog.py`, `query_resource.py`, `validate_resource.py`, `resolve_dataproduct.py`, `datapackage_io.py`).
   - La fachada pública expone `resolve_resource()` y `get_engine()`; ningún consumidor accede a miembros privados de `_runtime`.

7. **Resolución de Workspace Consciente del Entorno (ADR 0021)**:
   - `LocalWorkspaceResolver`, `DuckDBQueryEngine`, `InMemTabularQueryEngine` y `zip_extractor` resuelven home/caché vía `get_datamesh_home()`/`get_cache_dir()` en tiempo de ejecución (no constantes congeladas), de modo que `DATAMESH_HOME`/`DATAMESH_CACHE_DIR` se respetan.
   - `get_workspace_search_dirs()` trata `DATAMESH_PROJECTS_DIR`/`DATAMESH_WORKSPACE_DIR` como **raíz exclusiva** cuando se define; sin la variable conserva el escaneo por defecto (padre del CWD, `~/Projects`, `~/Proyectos`, `~/workspace`, `~/src`).
   - La suite de pruebas usa un workspace de fixtures y caché temporal (`bindings/python/tests/conftest.py`) para ser hermética y offline.


## 7. Ingesta de Catálogos CKAN, Autenticación (Keycloak/OAuth2/APIKey) y Descubrimiento Well-Known

```text
+-----------------------------------------------------------------------------------------------+
|                                      INGESTA & HARVESTING                                     |
|  [CLI: harvest-ckan, discover]      [dm.harvest_ckan()]       [dm.discover_endpoint()]        |
+-----------------------------------------------------------------------------------------------+
                                                |
                                                v
+-----------------------------------------------------------------------------------------------+
|                                        INBOUND PORTS                                          |
|  - HarvesterServicePort (DiscoverWellKnown, HarvestCKAN, ReconstructOKF)                      |
+-----------------------------------------------------------------------------------------------+
                                                |
                                                v
+-----------------------------------------------------------------------------------------------+
|                                          USE CASES                                            |
|  - DiscoverWellKnownUseCase (Sondeo /.well-known/okf.json -> fallback datamesh.json y CKAN) |
|  - HarvestCKANUseCase (Ingesta Action API v3, reconstrucción datapackage.yaml e index.md)    |
+-----------------------------------------------------------------------------------------------+
                                                |
                                                v
+-----------------------------------------------------------------------------------------------+
|                                     DOMAIN VALUE OBJECTS                                      |
|  - WellKnownDiscovery (SchemaVersion, CatalogMetadata, AuthConfiguration, Capabilities)       |
|  - CKANPackage, CKANResource, CKANDataStoreField, CKANHarvestResult                          |
+-----------------------------------------------------------------------------------------------+
                                                |
                                                v
+-----------------------------------------------------------------------------------------------+
|                                        OUTBOUND PORTS                                         |
|  - WellKnownResolverPort (FetchWellKnown)                                                     |
|  - CKANClientPort (SearchPackages, GetPackage, GetDataStoreSchema)                            |
|  - AuthProviderPort (GetAuthHeaders, GetAuthType)                                             |
+-----------------------------------------------------------------------------------------------+
                                                |
                                                v
+-----------------------------------------------------------------------------------------------+
|                                     OUTBOUND ADAPTERS                                         |
|  - WellKnownResolverAdapter (HTTP / JSON resolver con fallback heurístico)                    |
|  - CKANClientAdapter (Action API v3 client)                                                   |
|  - KeycloakAuthAdapter (OAuth2 Client Credentials con JWT in-memory cache)                    |
|  - APIKeyAuthAdapter / BearerTokenAuthAdapter (Static token headers)                          |
+-----------------------------------------------------------------------------------------------+
```

## 8. Construcción de Manifiestos e Interoperabilidad Semántica (`CreateDataPackage` & `LinkKnowledgeConcepts`)

```text
+-----------------------------------------------------------------------------------------------+
|                                   MANIFIESTOS Y SEMÁNTICA                                     |
|  [CLI: package-create, link, explain]    [dm.create_datapackage()]   [dm.explain_categories()] |
+-----------------------------------------------------------------------------------------------+
                                                |
                                                v
+-----------------------------------------------------------------------------------------------+
|                                          USE CASES                                            |
|  - CreateDataPackageUseCase: Inferencia DuckDB/CSV/Parquet de esquemas e inspección de ZIPs. |
|  - LinkKnowledgeConceptsUseCase: Enlace de columnas y categorías a conceptos SKOS / OKF v0.3 (`concept_id`, `rdf_type`). |
+-----------------------------------------------------------------------------------------------+
                                                |
                                                v
+-----------------------------------------------------------------------------------------------+
|                                     DOMAIN VALUE OBJECTS                                      |
|  - KnowledgeConceptDoc, CategoryConceptMapping, DataPackageBuildResult                        |
+-----------------------------------------------------------------------------------------------+
```

## 9. Trazabilidad Criptográfica, Grafo de Proveniencia y Linaje (`DatasetLineageUseCase`)

```text
+-----------------------------------------------------------------------------------------------+
|                                    PROVENIENCIA Y LINAJE                                      |
|  [CLI: datamesh lineage]       [dm.lineage()]       [dm.get_lineage()]       [MCP Tool]       |
+-----------------------------------------------------------------------------------------------+
                                                |
                                                v
+-----------------------------------------------------------------------------------------------+
|                                          USE CASES                                            |
|  - DatasetLineageUseCase: Escaneo de manifiestos, construcción de grafo DAG,                |
|    resolución recursiva upstream/downstream y generación Mermaid / ASCII / JSON.              |
+-----------------------------------------------------------------------------------------------+
                                                |
                                                v
+-----------------------------------------------------------------------------------------------+
|                                     DOMAIN VALUE OBJECTS                                      |
|  - LineageSource (Name, Dataset, Resource, URL, Hash)                                         |
|  - LineageTransformation (Tool, Type, Hash, Description, Query)                               |
|  - LineageInfo (DatasetID, Version, Sources, Transformations, WasDerivedFrom)                 |
|  - LineageNode, LineageEdge, LineageGraph (Upstream, Downstream, to_mermaid, to_ascii)         |
+-----------------------------------------------------------------------------------------------+
```

## 10. Interoperabilidad Soberana de Metadatos (MEFP + Lakequery + CKAN + DataPackage)

```text
+-----------------------------------------------------------------------------------------------+
|                                    CKAN / PORTAL MEFP                                         |
|  [ckanext-mefp Web UI]   [ckanext-metadata Audit/Quality]   [ckanext-lakequery DuckDB S3]     |
+-----------------------------------------------------------------------------------------------+
       |                                      |                                      |
       | (/dataset/<id>/datapackage.{json,yaml})| (/api/action/metadata_datapackage_show)    |
       v                                      v                                      v
+-----------------------------------------------------------------------------------------------+
|                       CANONICAL FRICTIONLESS DATAPACKAGE / OKF v0.3                           |
|  - Dialecto Unificado: string, integer, number, boolean, date, datetime, object, array       |
|  - Dimensiones: row_count/filas, columnas, fecha_minima, fecha_maxima, frecuencia_dias        |
|  - Gobernanza ODRL 2.2/DPV: zero_microdata (min_group_size: 5), allow_all, deny             |
|  - Ejecución Distribuida: lakequery spec { enabled, storage: {backend, bucket, key} }        |
|  - Esquema Tabular: schema: { fields: [{name, type, title, description, unit}] }              |
+-----------------------------------------------------------------------------------------------+
                                              |
                                              v
+-----------------------------------------------------------------------------------------------+
|                                     DATAMESH-SDK CORE                                         |
|  - CKANClientAdapter / HarvestCKANUseCase: Ingesta enriquecida sin pérdida semántica.        |
|  - DuckDB Query Engine: Ejecución analítica federada sobre URLs, S3, o archivos locales.     |
+-----------------------------------------------------------------------------------------------+
```

## 11. Pila Ontológica, Contratos Distribuidos y Gobernanza Epistémica (ADR 0014 & ADR 0015)

```text
+-----------------------------------------------------------------------------------------------+
|                    CAPA 4: INTELIGENCIA (Agentes Model Context Protocol - MCP)                |
|  [Razonamiento cruzado]  [Consultas analíticas sin alucinación]  [Falsabilidad Popperiana]    |
+-----------------------------------------------------------------------------------------------+
                                              |
                                              v
+-----------------------------------------------------------------------------------------------+
|                    CAPA 3: CONOCIMIENTO (Epistemología, Paradatos y Validación)               |
|  - Roles Epistémicos: emitter (productor + firma digital) y attester (validador + dictamen)  |
|  - Paradatos Narrativos: Metodología, supuestos de medición, sesgos y limitaciones en Body    |
|  - Falsabilidad Algorítmica: status (draft, stable, verified, refuted), supersedes: <uri>     |
+-----------------------------------------------------------------------------------------------+
                                              |
                                              v
+-----------------------------------------------------------------------------------------------+
|                    CAPA 2: INFORMACIÓN (Metadatos y Contratos Sintácticos)                    |
|  - Pluralidad: Contratos Inline vs By-Reference (contracts: [{type, ref: ./datapackage.yaml}])|
|  - Semántica Ontológica: skos (Wikidata, Schema.org), dimensiones analíticas                  |
+-----------------------------------------------------------------------------------------------+
                                              |
                                              v
+-----------------------------------------------------------------------------------------------+
|                    CAPA 1: DATOS (La Evidencia Bruta / Zero-Microdata)                        |
|  - Microdatos Distribuidos: Parquet, CSV, S3, Lakehouses, APIs REST, CKAN Datastore           |
|  - Direccionamiento Canónico: odkf://<namespace>/<catalog>/<dataset>[:<version>]               |
|  - Adaptadores Desacoplados: LocalFileAdapter, HttpAdapter, GitHubAdapter, KaggleAdapter      |
+-----------------------------------------------------------------------------------------------+
```


## 12. Ingesta As-Is y ODKF como Hub de Traducción Biyectiva (ADR 0013, ADR 0033)

El motor debe encontrar metadatos *tal y como están publicados* (sin depender del well-known), normalizarlos al modelo ODKF W3C YAML-LD canónico y traducir bijectivamente sin pérdida hacia estándares externos. Autoridad normativa: **ADR 0013** y **ADR 0033**.

- **Vía conformante:** Sondea primero `/.well-known/okf.json` (y `/.well-known/datamesh.json` como respaldo de compatibilidad) para resolver el tipo de backend y delegar en el puerto idiomático (`ckan`, `okf`, `git`, `dcat`).
- **Vía as-is:** si no hay well-known, `AsIsIngestUseCase` recorre la cadena de sondeo (ADR 0013): `llms.txt`/`llms-full.txt`, `datapackage.json`/`.yaml`/`.yml` (parsers registrados en `UnifiedMetadataReaderPort`), `index.md` OKF y, en fallback, `package_show`/`status_show` de CKAN via capa anticorrupción (`HarvestCKANUseCase`).
- **Elevación a ODKF v0.3:** cada manifiesto intermedio (Capa 2 Información) se normaliza a `DataProduct` canónico (Capa 3 Conocimiento) preservando claves personalizadas inline y atributos no mapeados en `_extras.<namespace>`.
- **Exportación y Traducción Biyectiva (`W3C + _extras`):** `open-knowledge-format/src/domain/knowledge_export.go` convierte `DataProduct` simétricamente entre `okf`, `dcat` (W3C DCAT v3 JSON-LD), `ckan`, `datapackage` (Frictionless v1/v2), `stac` y `schema-org`, expuesta mediante `DataMeshTranslateManifest` (C-ABI), `datamesh.translate` (Python), `translateManifest` / `translateManifestSync` (TypeScript) y `dm_translate` (R), además del puente CLI `--via` JSON-LD `stdin`/`stdout`.
- **Puerto:** `TranslationServicePort` / `FormatTranslatorPort`; casos de uso de referencia: **CU-21** y **CU-36** (antes CU-20 y CU-35) en `docs/reference/CASOS_DE_USO.md`.

## 13. Perímetro de Seguridad (ADR 0016, ADR 0033)

Autoridad normativa: **ADR 0016** y **ADR 0033**. La capa de entrada (HTTP REST, proxy CORS y MCP, en Python, Node y Go) opera bajo una política **default-deny** para SSRF, TLS, esquemas URL (`OE6`), contención de rutas (`OE7`) y lectura local:

| Superficie | Política | Aplica en |
| --- | --- | --- |
| Destinos de reenvío (`/proxy`, `read_resource`, fetch de `query_resource`, `openapi`) | Solo `http(s)` (`OE6`); se bloquean hosts que resuelven a loopback, RFC 1918, link-local (`169.254.169.254`), multicast, reservados o no especificados | `datamesh/net.py`, `bin/datamesh.js`, `open-knowledge-format/src/adapters/inbound/httpserver/` |
| Verificación TLS | Estricta por defecto; fallback `CERT_NONE` solo con `DATAMESH_INSECURE_TLS=1` y solo ante errores de certificado | `datamesh.net.open_url` |
| Referencias de recursos en MCP | Solo `http(s)` o tríadas canónicas; se rechazan rutas absolutas, `file://`, `..`, unidades Windows y UNC | `mcp_server.py`, `httpserver/server.go` |
| Contratos CLI y ZIP `#fragment` (`OE7`) | Ejecución vía `argv` discreto (`shell=False`, nunca `sh -c`); contención estricta dentro del bundle root; extracción ZIP acotada y resistente a Zip Slip | `domain.ExtractZIPMember`, `exec_contract`, `InteractUseCase` |
| SQL con datos del operador | Literales e identificadores escapados (`sql_string_literal`, `sql_identifier`) | `sql_utils.py` en `usecases/query_resource.py`, `server.py`, `mcp_server.py` |
| Serialización de configuración | `Config.Sanitized()` enmascara `token`, `secret`, `password`, `passwd`, `credential`, `api_key`, `apikey`, `client_secret` | `cmd/okf/main.go`, `cshared/exports.go` (`DataMeshInit`) |
| Bind del servidor | `127.0.0.1` por defecto (Python y Go); `0.0.0.0` explícito | `server.run_server`, `datamesh serve --host` |

**Variables de entorno de configuración (todas opt-in):**

- `DATAMESH_INSECURE_TLS=1` — degrada la verificación de certificado ante errores TLS.
- `DATAMESH_PROXY_ALLOWED_HOSTS=host1,host2` — allowlist SSRF; si está definida, solo esos hosts.
- `DATAMESH_PROXY_ALLOW_PRIVATE=1` — restaura destinos privados (federaciones de intranet).
- `DATAMESH_CORS_ORIGIN=...` — origen CORS permitido (default `*`).

## 14. Protocolo de Handshake, Autenticidad `eddsa-jcs-2022` y Gobernanza ODRL 2.2 / DPV (ADR 0026, ADR 0027, ADR 0033)

Autoridad normativa: **ADR 0026**, **ADR 0027** y **ADR 0033**.

### 14.1 Verificación Ortogonal de Confianza (`trust_tier` vs. `authenticity_status`)
- **Eje Epistémico (`trust_tier`):** Derivado exclusivamente de `verified[]` (`unverified`, `machine-confirmed`, `human-reviewed`) para preservar la consumibilidad de bundles Nivel 0.
- **Eje Criptográfico (`authenticity_status` / TS `AuthenticityStatus`):** Evaluado en runtime vía **W3C `eddsa-jcs-2022`** (`unsigned`, `self-signed`, `trusted-signer`, `invalid`) sobre `SHA-256(RFC 8785 JCS(frontmatter \ signatures) + "\n" + body)`, soportando `did:key:z6Mk...` (multibase Base58BTC + `0xed01`), `did:github:<usuario>`, hex Ed25519 y OpenSSH `ssh-ed25519` (`ParseOpenSSHEd25519PublicKey`, `ParseDIDKeyEd25519`, `VerifyGitHubDID`). Nunca se persiste `verified: true` en `Signature`.

### 14.2 Protocolo de Handshake de Descubrimiento
- **`GET /.well-known/okf.json` (y `/.well-known/datamesh.json`):** Descubrimiento de capacidades del servidor (`schema_version: "0.3.0"`, `@context: "urn:okf:ns:v0.3"`), esquemas de autenticación y endpoints.
- **`POST /api/v1/handshake`:** Negociación dinámica. El cliente envía su identidad verificable y recibe su `EffectivePolicyProfile` personalizado; la identidad jamás se deserializa desde JSON de consulta no confiable (`json:"-"`).
- **Herramienta MCP `datamesh_handshake`:** Expone el handshake directamente a agentes de IA para inspección autónoma de permisos.

### 14.3 Motor de Políticas W3C ODRL 2.2 / DPV y Vistas Virtuales Aseguradas (`OE3`)
- **`PolicySpec` y `PolicyRule`:** Compila perfiles abreviados (`allow_all`, `zero_microdata` con **`min_group_size: 5`**, `deny`), `GranularPolicy` y documentos polimórficos W3C ODRL 2.2 / DPV (`odrl:Set|Offer|Agreement`, `dpv:KAnonymity`, `dpv:PersonalData`) en `EffectivePolicyProfile`.
- **Evaluación por Acción (`EvaluateActionAccess`):** En `zero_microdata`, los llamantes no privilegiados (`public` / `unverified`) reciben rechazo *fail-closed* (`ErrPolicyViolation` / HTTP `403`) ante `odrl:read` crudo o SQL libre sin agrupar, autorizando únicamente contratos parametrizados marcados `odrl:aggregate` ($k \ge 5$).
- **Enforcement en DuckDB:** `EXCLUDE (hidden_columns)`, `REPLACE (sha256(CAST(col AS VARCHAR)) AS col)`, `WHERE <row_filters>` e intercepción de `SELECT *` o columnas ocultas.

## 15. Dependencia Normativa Upstream de Open Knowledge Format (OKF/ODKF v0.3) y Arquitectura de Conectores (ADR 0028, ADR 0033)

Autoridad normativa: **ADR 0028**, **ADR 0033** y [`open-knowledge-format/SPEC.md`](/home/andreschirinos/Proyectos/open-knowledge-format/SPEC.md).

### 15.1 Relación Jerárquica entre Especificación y Runtime
- **`open-knowledge-format` (Upstream / Single Source of Truth):** Define la ontología del conocimiento, el `@context` implícito W3C YAML-LD (`urn:okf:ns:v0.3`), el contenedor biyectivo `_extras`, las modalidades `ResourceNature`, la gobernanza W3C ODRL 2.2/DPV y la gramática del DNS Soberano (`dataset.recurso@catalogo`).
- **`datamesh-sdk` (Downstream Reference Runtime):** Materializa los puertos abstractos del estándar en Python, TypeScript/WASM, R y Node CLI mediante DuckDB zero-copy, Go Core C-ABI (`libdatamesh.so` / `DataMeshTranslateManifest`), extracción selectiva de ZIPs (`OE7`) y despacho multimodal de contratos (`exec_contract`).

### 15.2 Catálogo de Conectores y Puertos Hexagonales

| Puerto Normativo (OKF v0.3) | Adaptador Concreto (DataMesh SDK) | Función Arquitectónica |
| :--- | :--- | :--- |
| **`StoragePort`** | `LocalFileAdapter`, `HttpRangeAdapter`, `S3StorageAdapter` | Lectura y escritura en sistemas de archivos locales, servidores HTTP con soporte RFC 7233 y almacenamiento de objetos S3/MinIO. |
| **`StoragePort (Compuesto)`** | `ZipExtractorAdapter` (`extract_zip_tabular_resource`), `domain.ExtractZIPMember` | Extracción selectiva con protección Zip Slip (`OE7`) y límite de lectura para `#fragment`. |
| **`CatalogResolverPort`** | `LLMSTxtCatalogFetcher`, `WellKnownResolverAdapter`, `CKANClientAdapter` | Resolución de catálogos bilingües `llms.txt`, sondeo `/.well-known/okf.json` -> `datamesh.json` y portales CKAN. |
| **`DataProductResolverPort`** | `ResolveDataProductUseCase`, `UnifiedMetadataReader` | Normalización W3C YAML-LD de manifiestos OKF Markdown, JSON Schema y Frictionless Data Packages. |
| **`QueryEnginePort` & `InteractionPort`** | `DuckDBQueryEngine`, `InMemTabularQueryEngine`, `GoCoreQueryEngine`, `exec_contract` | Ejecución ANSI SQL, despacho seguro `okf-cli` (`argv`, `shell=False`) y contratos HTTP/OpenAPI/SPARQL (`OE6`). |
| **`FormatTranslatorPort`** | `DataMeshTranslateManifest` (C-ABI), `datamesh.translate`, `translateManifest`, `translateManifestSync`, `dm_translate` | Traducción biyectiva `W3C + _extras` entre `okf`, `dcat`, `ckan`, `datapackage`, `stac`, `schema-org` y plugins `--via`. |
| **`TrustVerifierPort`** | `SSHKeyTrustAdapter`, `GitHubDIDVerifier`, `HashlibChecksumAdapter`, `VerifyConceptSignatures` | Verificación criptográfica `eddsa-jcs-2022` (Ed25519 / `did:key` / `ssh-ed25519` / `did:github`) -> `AuthenticityStatus`. |
| **`SearchPort`** | `TypesenseSearchAdapter`, `SQLiteFTS5SearchAdapter`, `InMemSearchAdapter` (Go, Python, TS, R) | Indexación y búsqueda facetada con tolerancia tipográfica sobre nodos del grafo KG v2 y cuerpos textuales (`law`, `news`, `document`) bajo aislamiento `RFC-0002` (`L3` bloqueado *fail-closed*, `L0` por defecto). |

### 15.3 Bundles de Validación FAIR Bolivianos
El SDK incorpora 4 bundles canónicos en `examples/bundles/` como banco de pruebas empírico:
1. **`air_quality_bolivia`:** Recurso estático tabular con compresión Parquet Snappy, esquema Frictionless y anclaje semántico a Wikidata (`wd:Q5624508`).
2. **`cndc_despacho_electrico`:** Recurso dinámico `dcat:DataService` con telemetría horaria del SIN, linaje W3C PROV-O y consultas SQL analíticas.
3. **`censo_2024_cartografia`:** Recurso compuesto en archivo ZIP con fragment identifiers RFC 3986 y lectura selectiva departamental.
4. **`udabol_salud_syndicated`:** Sindicación multicatálogo Many-to-Many con co-referencia `owl:sameAs` y resolución de dirección soberana `dengue_2024.series_tiempo@udabol_salud`.

## 16. Adopción Transversal de OKF/ODKF v0.3 en Bindings y Pasarelas (ADR 0033)

| Capa / Lenguaje | Símbolos Públicos v0.3 | Capacidades Garantizadas |
| :--- | :--- | :--- |
| **C-ABI (`libdatamesh.so`)** | `DataMeshTranslateManifest` (junto a `DataMeshValidate`, `DataMeshDiffBundles`, `DataMeshAttestComputation`, etc.) | Traducción biyectiva `W3C + _extras` desde el binario puro Go sin CGO hacia Python y R. |
| **Python (`datamesh`)** | `translate`, `exec_contract`, CLI `datamesh translate`, `datamesh exec`, MCP `okf_translate_manifest`, `okf_execute_contract` | Traducción nativa + C-ABI + `--via`; ejecución de contratos multimodales con validación ODRL `zero_microdata` (`min_group_size: 5`), `OE6` y `OE7`. |
| **TypeScript / WASM** | `translateManifest`, `translateManifestSync`, `OKF_IMPLICIT_CONTEXT`, `AuthenticityStatus`, `ResourceNature` | Normalización CURIE W3C YAML-LD, traducción biyectiva vía WASM/TS, modalidades multimodales y tipado estricto de autenticidad. |
| **R (`datamesh`)** | `dm_translate` | Puente C-ABI hacia `DataMeshTranslateManifest` con fallback puro en R (`jsonlite`), preservación `_extras` y sondeo `/.well-known/okf.json`. |
| **Node CLI (`bin/datamesh.js`)** | `/.well-known/okf.json`, `okf_translate_manifest` en `/mcp` | Descubrimiento v0.3, proxy `/proxy` endurecido con `OE6` + guardia SSRF DNS/IP privada (`403`) y traducción MCP. |

## 17. Puerto Hexagonal de Búsqueda (`SearchPort`: Typesense / SQLite FTS5 / InMem) (ADR 0034)

Autoridad normativa: **ADR 0034**.

- **Puerto (`SearchPort`):** Define `index`, `search`, `delete` y `health` en Go Core (`ports/outbound/search.go`), Python (`datamesh.ports.search.SearchPort`), TypeScript (`SearchPort`) y R (`datamesh_search_adapter_*`).
- **Auto-configuración en `DataMeshRuntime`:** Usa `TypesenseSearchAdapter` si existen `TYPESENSE_URL` y `TYPESENSE_API_KEY`; de lo contrario inicializa `SQLiteFTS5SearchAdapter` embebido en `search_index.db` (`WAL`, cero infraestructura).
- **Seguridad `RFC-0002`:** `ValidateSearchDocument` / `validate_search_document` rechaza *fail-closed* documentos `access_layer="L3"` (`L3_INDEXING_PROHIBITED`), mientras las consultas aplican `allowed_layers=["L0"]` por defecto (incluyendo `GET/POST /api/search` en `httpserver`).
