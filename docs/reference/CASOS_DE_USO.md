# Casos de Uso del Core DataMesh SDK

## CU-01: Descubrimiento y Federación Multicatálogo (`DiscoverCatalogUseCase`)
- **Actor:** Usuario final, script Python, o cliente web en TypeScript / Agente MCP.
- **Entrada:** `catalogURL` opcional (si es omitido, descubre concurrentemente todos los catálogos en `Config.Base.CatalogURLs`).
- **Comportamiento:**
  1. Descarga concurrentemente los archivos `llms.txt` de todas las fuentes federadas.
  2. Parsea las secciones Markdown, extrayendo cada Data Product con título, URI relativa, descripción, dominio temático y recursos asociados.
  3. Resuelve URLs relativas contra la raíz de cada catálogo y etiqueta el origen en `catalog_source`.
  4. Deduplica entradas y retorna el agregado inmutable `domain.Catalog`.

## CU-02: Búsqueda Semántica/Palabra Clave (`Search`)
- **Actor:** Usuario final o agente de IA.
- **Entrada:** `keyword`, `catalogURL` opcional.
- **Comportamiento:**
  1. Ejecuta CU-01.
  2. Filtra entradas coincidentes en título, descripción o dominio a través de todos los catálogos federados.
  3. Retorna lista de `domain.CatalogEntry`.

## CU-03: Resolución y Validación de Data Product (`ResolveDataProductUseCase`)
- **Actor:** Consumidor de datos o agente MCP.
- **Entrada:** URI o URL del nodo (ej. `https://datosbolivia.github.io/raw/nodes/elecciones-bolivia/index.md`).
- **Comportamiento:**
  1. Obtiene el contenido Markdown del nodo.
  2. Extrae y parsea el frontmatter YAML-LD según especificación OKF / ODKF v0.3 (`@context` implícito `urn:okf:ns:v0.3`), normalizando CURIEs W3C (`dcterms:*`, `dcat:*`, `prov:*`, `odrl:*`), preservando `_extras` y aceptando alias deprecados v0.2 (`lineage.sources`, `freshness.expires`, `concept_ref`).
  3. Evalúa invariantes de dominio (`PE1`–`PE5`, `OE1`–`OE7`) y autenticidad criptográfica ortogonal (`trust_tier` vs. `authenticity_status` vía `eddsa-jcs-2022`).
  4. Construye y retorna la entidad `domain.DataProduct`.

## CU-04: Carga y Fusión de Configuración (`ConfigUseCase`)
- **Actor:** Inicializador del SDK.
- **Entrada:** Ruta opcional de archivo o variables de entorno del sistema.
- **Comportamiento:**
  1. Carga valores por defecto de la especificación.
  2. Aplica configuraciones del archivo `datamesh.json` o `datamesh.yaml` si existen (incluyendo lista `catalogs`).
  3. Aplica variables `DATAMESH_{{BASE_VAR}}` y `DATAMESH__{{ADAPTADOR}}_{{VAR}}`.
  4. Valida invariantes y expone la configuración activa.

## CU-05: Consulta Tabular en Memoria (`QueryDataProductUseCase`)
- **Actor:** Consumidor de datos, analista o Agente MCP.
- **Entrada:** `resource_uri`, `filters` clave-valor opcionales, `limit` entero opcional.
- **Comportamiento:**
  1. Carga los bytes del recurso desde caché local, archivo o HTTP.
  2. Determina el formato tabular (CSV o TSV).
  3. Ejecuta proyecciones y filtros de igualdad sobre las columnas especificadas.
  4. Retorna el resultado estructurado `domain.QueryResult` con columnas, filas y métricas de tiempo de ejecución.

## CU-06: Ejecución SQL ANSI/DuckDB con Resolución de Tríadas y Heterogeneidad (`DuckDBSQLQueryUseCase`)
- **Actor:** Consumidor de datos, analista, agente LLM (vía MCP `datamesh_sql_query`) o CLI (`datamesh sql`).
- **Entrada:** `sql_query` ANSI/DuckDB SQL (ej. `SELECT * FROM 'p2p-bob-exchange:advertiser' LIMIT 25`, `FROM "catalogo/dataset/recurso"`, o `FROM "https://datosbolivia.github.io/datasets/cartera-creditos/creditos.csv"`), `table_mapping` opcional.
- **Comportamiento:**
  1. Extrae referencias de tablas: tríadas con dos puntos (`catalogo:dataset:resource`), rutas con barras (`catalogo/dataset/recurso` o `dataset/recurso`), o URLs directas (`https://.../datasets/<dataset>/<resource.ext>`).
  2. Resuelve cada referencia contra manifiestos locales `datapackage.{yaml,yml,json}` en `knowledge/nodes/`, proyectos locales en el workspace (`DATAMESH_PROJECTS_DIR`) o catálogos federados HTTP (`llms.txt`).
  3. Soporta normalización transparente de heterogeneidad de formatos (Parquet, CSV, TSV, JSON, JSONL) y extensiones remotas (`httpfs` con normalización a `raw.githubusercontent.com`).
  4. Si DuckDB falla al registrar una vista remota por errores SSL de CA gubernamental o IO de red, descarga automáticamente el recurso a la caché temporal local con contexto SSL no verificado (`ssl.CERT_NONE`) y recrea la vista apuntando al archivo local.
  5. Registra vistas virtuales con alias canónicos y slugificados (`slugify`).
  6. Ejecuta la consulta SQL, normaliza tipos complejos (`Decimal`, fechas, UUIDs) a primitivas serializables en JSON, y retorna columnas, filas y conteo.
7. Si una tabla no existe o es inalcanzable, genera un error descriptivo y explícito sin fallar con errores crípticos de DuckDB.
   8. **Auto-recuperación de caché corrupta:** si el registro de la vista falla para un archivo local bajo `~/datamesh/cache/`, desaloja esa entrada (`evict`/`evict_by_path`) y re-resuelve la referencia una sola vez desde la fuente, evitando que una descarga corrupta se sirva indefinidamente (ver CU-08 Storage).
   9. En entornos sin DuckDB (CLI/MCP de Go Core), el motor fallback puro Go sólo ejecuta el subconjunto `SELECT <cols|*> FROM <tabla> [WHERE col = valor [AND ...]] [LIMIT n]` sobre una única tabla local y **rechaza explícitamente** el resto de construcciones (agregaciones, `JOIN`, `GROUP BY`, `ORDER BY`, subconsultas) remitiendo a DuckDB. Ver **ADR 0019**.

## CU-07: Fachada Unificada en Bindings (`UnifiedClientFacade`)
- **Actor:** Desarrolladores e integradores en Python (`import datamesh as dm`), TypeScript (`translateManifest`, `translateManifestSync`, `OKF_IMPLICIT_CONTEXT`, `AuthenticityStatus`, `ResourceNature`) y R (`dm_translate`).
- **Entrada:** Llamadas de una sola línea a la fachada canónica unificada:
  1. `discover([catalog_url])`: Catálogo federado completo o inspección de un endpoint específico.
  2. `search(keyword, [catalog_url])`: Búsqueda de productos de datos por palabra clave en título, descripción o dominio.
  3. `get(uri_or_url)`: Recuperación y validación de manifest y descripción de un producto de datos OKF/ODKF v0.3.
  4. `query(resource_uri | QueryRequest)`: Consulta tabular simple en memoria con filtros, paginación y control `zero_microdata` (`OE3`).
  5. `sql(sql_query, [table_mapping / options])`: Ejecución SQL ANSI/DuckDB con soporte para tríadas, URLs y políticas ODRL 2.2.
  6. `validate(target)`: Validación normativa de concepto, bundle o tríada.
  7. `translate(content_or_path, to?, from_format?, via?)`: Traducción biyectiva `W3C + _extras` entre estándares.
  8. `exec_contract(target, contract_name?, params?)`: Despacho multimodal de contratos (`okf-cli`, `openapi`, `sparql`) bajo gobernanza ODRL 2.2 / DPV.
- **Comportamiento:**
  1. Elimina duplicidad entre bindings y el núcleo Go asegurando paridad estricta de nombres, contratos y firmas.
  2. Expone las herramientas equivalentes en los servidores MCP tanto en Go (`open-knowledge-format/src/adapters/inbound/httpserver/server.go`) como en Python (`datamesh/server.py` y `datamesh/mcp_server.py`), incluyendo `okf_translate_manifest` y `okf_execute_contract`.

## CU-08: Gestión de Almacenamiento Temporal y Caché (`ManageStorageUseCase`) *(antes CU-07 Storage)*
- **Actor:** Motor analítico DuckDB, script de mantenimiento, o usuario final vía SDK (`datamesh.storage`).
- **Entrada:** Llave o URI de recurso, stream o bytes de datos, extensión de formato opcional, TTL o expiración.
- **Comportamiento:**
  1. Administra el directorio genérico `~/datamesh/` y la caché local `~/datamesh/cache/`.
  2. Registra y verifica la presencia en caché (`is_cached`) mediante hash SHA-256 de la URI.
  3. Realiza escrituras seguras y atómicas a disco previniendo descargas corruptas o truncadas.
4. Mantiene el índice `metadata.json` con tamaño, checksum SHA-256, timestamps UTC, ETag y servicio origen.
   5. Permite desalojo selectivo (`evict`), desalojo por ruta de archivo local (`evict_by_path`, usado para purgar copias corruptas) o purga total/por antigüedad (`clear`).

## CU-09: Descarga y Resolución Adaptativa Multiproveedor (`ResolveAndCacheResourceUseCase`)
- **Actor:** Adaptador `DuckDBQueryEngine` o consumidor del SDK.
- **Entrada:** URI del recurso, URL remota o referencia de tríada `[catalog:]dataset:resource`.
- **Comportamiento:**
  1. Normaliza los segmentos de la tríada a minúsculas reemplazando espacios en blanco por guiones (`-`) para legibilidad web/URI uniforme (`cat:dataset-name:resource-name`).
  2. Verifica si el recurso ya reside en la caché temporal `~/datamesh/cache`. Si existe, lo retorna de inmediato sin consultar la red.
  3. Si no está en caché, consulta los adaptadores de servicio en orden de precedencia:
     - `LocalFileAdapter`: Archivos directos del filesystem o repositorios locales en el workspace del usuario.
     - `GitHubAdapter`: Descarga y normaliza URLs a `raw.githubusercontent.com`.
     - `KaggleAdapter`: Descarga mediante API oficial de Kaggle (`~/.kaggle/kaggle.json`) o recupera copias locales consolidadas.
     - `HttpAdapter`: Streaming directo de endpoints web y exportaciones tabulares (Google Sheets).
  4. Almacena el recurso en `~/datamesh/cache/` con su formato inferido.
  5. Retorna el objeto `ResolvedResource` con la ruta física local para su escaneo directo por DuckDB.

## CU-10: Selección y Ejecución Polimórfica de Motor de Consultas (`ExecuteQueryEngineUseCase`)
- **Actor:** Usuario final vía SDK (`datamesh.sql(..., engine=...)`), CLI (`datamesh sql --engine ...`), o Agente IA.
- **Entrada:** Sentencia SQL estándar, mapeo opcional de tablas y nombre del motor objetivo (`duckdb`, `inmem`, `go`).
- **Comportamiento:**
  1. Valida el motor especificado contra el registro polimórfico (`QueryEnginePort`).
  2. Si se selecciona `duckdb`: aprovecha el motor OLAP columnar en memoria con joins multi-tabla y soporte para Parquet/CSV/JSON/TSV.
  3. Si se selecciona `inmem`: ejecuta proyección de columnas, filtros de igualdad y límites en Python/Go puro sin dependencias nativas externas.
  4. Si se selecciona `go`: delega la ejecución al núcleo canónico de Go (`core-go/`) mediante la interfaz C-ABI (`DataMeshExecuteSQL`).
  5. Retorna el resultado uniforme estructurado con `columns`, `rows` y `row_count`.

## CU-11: Lectura y Resolución Unificada de Manifiestos Heterogéneos (`UnifiedManifestReaderUseCase`)
- **Actor:** Núcleo canónico Go (`core-go/`), resolvedores de nodo/catálogo, bindings C-ABI y WebAssembly.
- **Entrada:** Ruta o URI a nodo o catálogo (`node_path`, `index.md`, `llms.txt`, `datapackage.{json,yaml,yml}`).
- **Comportamiento:**
  1. Abstrae el análisis de manifiestos mediante `ManifestParserPort`, desacoplando la especificación Frictionless de futuros estándares (DCAT, RO-Crate, CKAN).
  2. Implementa parsers modulares y sin dependencias externas:
     - `DataPackageJSONParser`: Procesa esquemas de metadatos Frictionless en `datapackage.json`.
     - `DataPackageYAMLParser`: Scanner nativo en Go puro para `datapackage.yaml` y `datapackage.yml`.
     - `OKFMarkdownParser`: Extrae frontmatter W3C YAML-LD y cuerpo markdown de `index.md` (norma OKF/ODKF v0.3, preservando `_extras`).
     - `LLMsTxtParser`: Parsea índices federados `llms.txt`, `llm.txt` y `llms-full.txt`.
  3. `UnifiedMetadataReader` escanea el directorio objetivo detectando automáticamente el formato presente y retornando un `PackageManifest` unificado.
  4. Resuelve nombres y recursos con `FindResource(nameOrSlug)` soportando nombres exactos, case-insensitive y slugificados (`slugify`).
  5. Facilita la resolución canónica de tríadas `[catalogo:dataset:resource]` en C-ABI y WASM con rutas normalizadas a recursos físicos.

## CU-12: Publicación Estandarizada Multi-Plataforma (`PublishDatasetUseCase`)
- **Actor:** Publicador de datos, analista, CLI (`datamesh publish`), o script ETL Python (`dm.publish()`).
- **Entrada:** `dataset_path` (directorio de bundle o archivo `datapackage.yaml`), lista de destinos `targets` (`local`, `portal`, `kaggle`), opciones adicionales (`destination`, `portal_dir`, `owner`).
- **Comportamiento:**
  1. Analiza y valida el contrato ODKF / Frictionless extrayendo esquema, metadatos espaciales (`SpatialCoverage`), temporales (`TemporalCoverage`), de calidad (`QualityProfile`) y recursos tabulares.
  2. Ejecuta los adaptadores de destino registrados concurrentemente o en secuencia:
     - `LocalBundlePublisherAdapter`: Genera o empaqueta el bundle OKF completo (`datapackage.yaml`, `index.md` con frontmatter conforme, carpeta de conceptos `concepts/`).
     - `PortalPublisherAdapter`: Publica directamente en el repositorio local o remoto de un catálogo soberano (`knowledge/nodes/<slug>/`).
     - `KagglePublisherAdapter`: Genera `dataset-metadata.json` con enriquecimiento de cobertura espacio-temporal y opcionalmente publica mediante Kaggle API.
  3. Retorna un informe estructurado con el estado de cada plataforma (`PublicationTargetResult`).

## CU-13: Mapeo y Normalización Semántica de Categorías (`SemanticAlignmentUseCase`)
- **Actor:** Analista de datos, motor de consultas DuckDB, Agente IA o CLI (`datamesh align`).
- **Entrada:** `datapackage_or_schema` con definiciones de columnas que enlazan a conceptos (`concept`) o diccionarios valor-concepto (`value_mapping`).
- **Comportamiento:**
  1. Extrae los mapeos ontológicos de cada columna declarados en el contrato sintáctico.
  2. Genera expresiones SQL estándar (`CASE WHEN raw = 'val' THEN 'concept:...' ELSE raw END`).
  3. Permite que DuckDB ejecute joins y agregaciones sobre columnas heterogéneas (ej. `"LP"`, `"02"`, `"La Paz"`) unificándolas bajo el mismo concepto canónico sin alterar los archivos de microdatos crudos.

## CU-14: Ingesta y Reconstrucción de Catálogos CKAN a OKF v0.3 (`HarvestCKANUseCase`)
- **Actor:** Administrador de catálogo, script de recolección (harvester), Agente IA o CLI (`datamesh harvest-ckan`, `dm.harvest_ckan()`).
- **Entrada:** `ckan_url` (URL del portal CKAN o endpoint de la Action API v3), `query`, `limit`, `offset`, credenciales de autenticación (`token`, `client_id`, `client_secret`), y directorio de salida opcional (`output_dir`).
- **Comportamiento:**
  1. Consulta la API de CKAN (`/api/3/action/package_search`, `/package_show`) con soporte de paginación e inyección de encabezados de autenticación (`AuthProviderPort`).
  2. Para cada dataset descubierto, extrae:
     - Recursos tabulares y binarios, sondeando esquemas de columnas en DataStore (`datastore_search`) cuando se encuentre activo.
     - Cobertura espacial (GeoJSON o BBox extraído de los campos `extras`: `spatial`, `spatial-coverage`).
     - Cobertura temporal (`temporal_start`, `temporal_end`, `frequency`).
     - Metadatos institucionales, etiquetas de clasificación y atributos específicos preservados en `_extras.ckan`.
  3. Reconstruye el paquete de datos OKF Frictionless (`datapackage.yaml` o `datapackage.json`).
  4. Genera el documento de conocimiento `index.md` con frontmatter estructurado OKF v0.3 y diccionario de recursos.
  5. Escribe los bundles en el directorio local de destino si fue especificado y retorna el resumen de ejecución `CKANHarvestResult`.

## CU-15: Descubrimiento Federado mediante Well-Known y Autenticación Unificada (`DiscoverWellKnownUseCase`)
- **Actor:** Cliente DataMesh, Agente IA o CLI (`datamesh discover`, `dm.discover_endpoint()`).
- **Entrada:** `target_url` (URL de un portal o dominio soberano, ej. `https://datos.gob.bo`).
- **Comportamiento:**
  1. Sondea primero la presencia del documento normativo **`/.well-known/okf.json`** y utiliza **`/.well-known/datamesh.json`** como respaldo de compatibilidad.
  2. Si el endpoint está disponible, parsea la configuración del catálogo (`schema_version`, `@context`), tipo de backend (`ckan`, `okf`, `dcat`), capacidades y requerimientos de autenticación (`keycloak`, `oauth2`, `api_key`, `none`).
  3. Si no existe well-known publicado, ejecuta un sondeo heurístico activo contra el endpoint de estado de CKAN (`/api/3/action/status_show`) y `/llms.txt`, deduciendo automáticamente las capacidades del portal.
  4. Inicializa transparentemente el proveedor de autenticación adecuado (`KeycloakAuthAdapter` para client credentials con token cache, `APIKeyAuthAdapter` para tokens de encabezado, o `NoAuthAdapter` para acceso público).

## CU-16: Extracción y Consulta de Recursos Tabulares en Contenedores ZIP (`ExtractAndQueryZipResourceUseCase`)
- **Actor:** Servidor Sovereign (`datamesh serve`), Agente MCP (herramientas `read_resource`, `datamesh_sql_query`), o motor DuckDB (`dm.sql`).
- **Entrada:** `zip_path` o URI canónica apuntando a un archivo `.zip` o a un recurso anidado dentro de un contenedor zip declarado en `datapackage.yaml` (`mediatype: zip`).
- **Comportamiento:**
  1. Detecta archivos `.zip` locales o en caché y abre el archivo con `zipfile.ZipFile`.
  2. Si existe un manifiesto interno `datapackage.json` o `datapackage.yaml` dentro del zip, identifica los recursos tabulares declarados (ej. `path: "municipio/persona-municipio-*.csv"` o `preresultados.csv`).
  3. Si no existe manifiesto interno, inspecciona los miembros con extensiones tabulares (`.parquet`, `.csv`, `.tsv`) o patrones compartidos.
  4. Extrae selectivamente los archivos a la caché temporal (`~/.datamesh/cache/unpacked/<hash>/`). Para previsualizaciones con límite (`read_resource`), extrae un lote de muestra en milisegundos sin descomprimir el archivo completo innecesariamente; para consultas SQL analíticas completas, extrae y almacena en caché.
  5. Proporciona la ruta o patrón glob extraído a DuckDB (`read_csv_auto` o `read_parquet`), permitiendo consultas analíticas de alto rendimiento sin errores de detección de dialecto de CSV sobre bytes binarios de compresión.
  6. En el SDK de TypeScript (`@datosbolivia/datamesh-client`) y el portal web (`catalogo-datamesh`), la función unificada `normalizeManifestResources` desempaqueta automáticamente los recursos anidados bajo objetos contenedor (`mediatype: zip`, `resources: [...]`), asignando nombres canónicos, esquemas de campos detallados, formatos y metadatos de contenedor (`container_path`, `container_mediatype`). Esto expone tablas internas de primer nivel en el explorador interactivo y breadcrumbs del catálogo sin valores `undefined`.

## CU-17: Creación e Inferencia de Manifiestos DataPackage (`CreateDataPackageUseCase`)
- **Actor:** Desarrollador, creador de catálogos soberanos, Agente IA o CLI (`datamesh package-create`, `dm.create_datapackage()`).
- **Entrada:** `name`, `title`, `description`, lista de archivos `files` (CSV, TSV, Parquet, ZIP) o recursos explícitos `resources`, y ruta de destino opcional `output_file`.
- **Comportamiento:**
  1. Para archivos CSV/TSV y Parquet, infiere automáticamente el esquema de columnas y tipos de datos Frictionless (`string`, `integer`, `number`, `boolean`, `datetime`) utilizando DuckDB o sniffer CSV estándar.
  2. Para archivos `.zip`, examina la estructura interna de archivos y miembros tabulares, construyendo la descripción del contenedor (`mediatype: zip`, `resources: [...]`).
  3. Estructura el manifiesto conforme a OKF / ODKF v0.3 y lo serializa como YAML legible (`datapackage.yaml`).

## CU-18: Vinculación Ontológica de Columnas y Explicación de Categorías (`LinkKnowledgeConceptsUseCase`)
- **Actor:** Curador de datos, Agente IA o CLI (`datamesh package-link`, `datamesh package-explain`, `dm.link_concept()`, `dm.explain_categories()`).
- **Entrada:** `datapackage_path_or_dict`, nombre del recurso, nombre de la columna, identificador de concepto (`concept_id`, con `concept_ref` aceptado como alias legado) y `rdf_type`, mapeo de categorías (`value_mappings`), o directorio de conceptos de salida.
- **Comportamiento:**
  1. Vincula columnas a documentos de conocimiento SKOS (`concept_id: "concepts/sexo.md"` o URIs externas `rdf_type` / Wikidata / QUDT).
  2. Registra etiquetas descriptivas y conceptos asociados por cada valor categórico (`value_labels`, `value_mapping`).
  3. Genera automáticamente artefactos de conocimiento OKF v0.3 (`concepts/<variable>.md`) con frontmatter SKOS (`prefLabel`, `altLabel`, `exactMatch`, `broader`) y tabla de explicaciones de categorías para enriquecer el catálogo y la comprensión de LLMs y agentes.

## CU-19: Rastreo y Grafo de Proveniencia de Datos (`DatasetLineageUseCase`)
- **Actor:** Analista de datos, auditor de calidad, Agente IA o CLI (`datamesh lineage`, `dm.lineage()`, `dm.get_lineage()`).
- **Entrada:** `target` opcional (identificador de dataset, archivo de manifiesto o tríada canónica), directorio de búsqueda `search_dirs`, y URL de catálogo federado opcional.
- **Comportamiento:**
  1. Escanea los manifiestos locales (`datapackage.yaml`, `datapackage.json`) y nodos OKF (`index.md`) extrayendo metadatos de linaje (`lineage`, `sources`, `transformations`, `was_derived_from`).
  2. Construye el grafo dirigido acíclico (`LineageGraph`) conectando las fuentes de datos aguas arriba (*upstream*) y los productos de datos derivados aguas abajo (*downstream*).
  3. Para un dataset objetivo específico, calcula de manera transitiva todos sus ancestros generadores y todos los datasets que han sido producidos como resultado directo o indirecto de él.
  4. Extrae las transformaciones intermedias (herramientas ETL, scripts, consultas SQL) con sus hashes criptográficos de integridad SHA-256 (conforme a OKF PE3 y PE5).
  5. Renderiza la topología del grafo en diagramas de flujo Mermaid (`flowchart LR`), diagramas jerárquicos de terminal ASCII o diccionarios JSON estructurados.

## CU-20: Interoperabilidad Unificada de Metadatos MEFP, CKAN, Lakequery y DataPackage (`UnifiedMetadataInteroperabilityUseCase`)
- **Actor:** Administrador de datos, analista, agente analítico LLM, portal MEFP (`ckanext-mefp`) o DataMesh SDK (`dm.harvest_ckan`).
- **Entrada:** Dataset o recurso en CKAN, consulta analítica Lakequery, o bundle DataPackage Frictionless / OKF v0.3.
- **Comportamiento:**
  1. Estandariza la taxonomía y tipos de columna en un dialecto unificado compartido (`string`, `integer`, `number`, `boolean`, `date`, `datetime`, `object`, `array`).
  2. Asocia y propaga consistentemente metadatos dimensionales (`row_count`/`filas`, `columnas`, `fecha_minima`, `fecha_maxima`, `frecuencia_actualizacion_dias`, `resource_family_id`), gobernanza (`policy` / `x-policy` legado), y ejecución distribuida (`lakequery: {enabled, storage}`).
  3. Permite la exportación e ingesta directa de paquetes como Frictionless DataPackage vía HTTP (`/dataset/<id>/datapackage.json` y `/dataset/<id>/datapackage.yaml`) y Action APIs (`metadata_datapackage_show` y `lakequery_datapackage_show`).
  4. Garantiza que cualquier dataset registrado o modificado en CKAN sea inmediatamente comprensible por el motor DuckDB de `datamesh-sdk` y consultable analíticamente por `ckanext-lakequery` sin desajustes de esquema ni transformaciones manuales.


## CU-21: Ingesta As-Is y Exportación ODKF como Hub (`AsIsIngestUseCase`)
- **Actor:** Cliente DataMesh, Agente IA, harvester genérico o SDK (`dm.discover_endpoint()`, `dm.get()`, `dm.harvest_ckan()`, `dm.translate()`).
- **Entrada:** `target` (URL de nodo OKF, `datapackage.json`/`.yaml`/`.yml`, `llms.txt`, `index.md`, dataset CKAN `package_show` o portal con well-known) y `auth_type` opcional.
- **Comportamiento:**
  1. **Vía conformante:** consulta `/.well-known/okf.json` (con fallback `/.well-known/datamesh.json`, CU-15) y, según el tipo (`okf`, `git`, `dcat`, `ckan`), delega en el puerto idiomático adecuado.
  2. **Vía as-is (ADR 0013):** si no hay well-known publicado, sondea el manifiesto *tal y como está* mediante `UnifiedMetadataReader` (cadena de parsers de `llms.txt`, `datapackage.json`/`yaml`/`yml`, `index.md` OKF, DCAT, RO-Crate registrables con `RegisterParser`).
  3. **Fallback CKAN:** si el destino parece un package de CKAN (`/api/3/action/package_show`, `/dataset/<id>`), lee el paquete crudo y lo reconstruye a OKF v0.3 con la capa anticorrupción preservando atributos de origen en `_extras.ckan`.
  4. **Elevación a ODKF:** todo manifiesto intermedio (capa Información) se normaliza a un `DataProduct` canónico (capa Conocimiento) validando invariantes OKF v0.3.
  5. **Exportación hub biyectiva:** el `DataProduct` ODKF se exporta, puro en el dominio (`W3C + _extras`), a CKAN/Frictionless DataPackage (`ToCKANDataPackageJSON`, `ToFrictionlessDataPackageJSON`), W3C DCAT JSON-LD (`ToDCATJSON`), STAC y Schema.org mediante `DataMeshTranslateManifest` y `dm.translate()`.
- **Nota de autoridad:** la lógica de conversión vive exclusivamente en `open-knowledge-format/src/`; los bindings solo aportan adaptadores que implementan los puertos definidos en Go (ADR 0013, ADR 0029, ADR 0033).

## CU-22: Almacenamiento y Resolución de Objetos S3 / MinIO Aistor (`S3StorageUseCase`)
- **Actor:** Usuario final, analista de datos, motor DuckDB (`dm.sql`), o script ETL.
- **Entrada:** URIs `s3://bucket/key`, `aistor://bucket/key`, prefijos o tríadas `mefp:dataset:recurso`.
- **Comportamiento:**
  1. Configura el cliente S3 conforme a variables de entorno institucionales (`AISTOR_ENDPOINT`, `S3_ENDPOINT`, `AISTOR_BUCKET`, `S3_BUCKET`, claves de acceso y región).
  2. Resuelve prefijos y nombres estables de repositorio (`repo_prefix`).
  3. Ejecuta operaciones seguras de almacenamiento: subida (`upload_file`, `put_object`), descarga, streaming, borrado y listado con orden cronológico (`fecha_desc`).
  4. Resuelve y descarga automáticamente recursos `s3://` a la caché temporal local con verificación de integridad para su escaneo directo por DuckDB.

## CU-23: Sincronización y Publicación en Portales CKAN con Metadatos Extendidos (`PublishCKANUseCase`)
- **Actor:** Publicador de datos, script ETL, pipeline de CI/CD, o CLI (`dm.publish(..., targets=['ckan'])`).
- **Entrada:** Ruta al paquete Frictionless / OKF v0.3 (`datapackage.json` o `datapackage.yaml`), archivos de datos, URL de CKAN, y token de acceso.
- **Comportamiento:**
  1. Lee y valida el manifiesto `datapackage` y el documento de descripción `README.md` o `index.md`.
  2. Autentica y sincroniza el paquete en CKAN (`package_create` / `package_patch`), asegurando el `owner_org`.
  3. Mapea exhaustivamente los campos de esquema tabular Frictionless a tipos nativos CKAN (`string` -> `text`, `integer` -> `int`, `number` -> `float`, `boolean` -> `bool`, etc.).
  4. Preserva y propaga metadatos dimensionales y operativos del MEFP (filas, columnas, fecha_minima, fecha_maxima, frecuencia_actualizacion_dias, resource_family_id, `x-policy` / `_extras.ckan` y Lakequery).
  5. Sube o actualiza los recursos tabulares asociados y DataStore cuando aplique.

## CU-24: CKAN como Catálogo Federado y Reconstrucción Automática OKF en Caché (`CKANCatalogDiscoveryAndResolution`)
- **Actor:** Analista de datos, Agente IA, motor SQL (`dm.sql`), o CLI.
- **Entrada:** Tríada canónica `[catalogo:]dataset:resource`, identificador de dataset en CKAN (`dm.get(dataset)`), o URL directa de recurso en CKAN (`dm.sql("SELECT ... FROM '<url>'")`).
- **Comportamiento:**
  1. Auto-carga hermética de perfiles de entorno desde `datamesh.env` o `.env` (`CKAN_URL`, `CKAN_ACCESS_KEY`, etc.).
  2. Al resolver tríadas o nombres de dataset ausentes en el workspace local, consulta dinámicamente el portal CKAN (`package_show`).
  3. Reconstruye el paquete OKF v0.3 con esquema completo, metadatos dimensionales, políticas y linaje (`datapackage.yaml` e `index.md`, preservando `_extras.ckan`).
  4. Almacena el nodo en caché local (`<cache_dir>/nodes/<dataset>/`) para consultas subsecuentes offline de ultra-alta velocidad.
  5. Pre-descarga recursos remotos protegidos con tokens de autenticación inyectados antes de DuckDB, evitando fallos en `read_csv_auto` y garantizando ejecución SQL instantánea.

## CU-25: Handshake de Reconocimiento y Autenticidad Criptográfica Ortogonal (`ServerHandshakeUseCase` & `eddsa-jcs-2022`)
- **Actor:** Cliente DataMesh, Agente MCP (`datamesh_handshake`), o consumidor de API REST (`POST /api/v1/handshake`).
- **Entrada:** `did` (`did:github:<usuario>` o `did:key:z6Mk...`), `public_key` (OpenSSH `ssh-ed25519` o hex), `challenge` y `signature` opcionales, y `dataset_policy`.
- **Comportamiento:**
  1. Cliente descubre el servidor mediante `GET /.well-known/okf.json` (con fallback `/.well-known/datamesh.json`), obteniendo `schema_version: "0.3.0"`, `@context` y esquemas de autenticación soportados.
  2. Valida la identidad criptográfica (`VerifyGitHubDID` contra `https://github.com/<usuario>.keys`, `ParseDIDKeyEd25519`, `ParseOpenSSHEd25519PublicKey`) y verifica firmas Ed25519 sobre `SHA-256(RFC 8785 JCS(frontmatter \ signatures) + "\n" + body)` (`eddsa-jcs-2022`).
  3. Calcula en runtime el eje **`authenticity_status`** (`unsigned`, `self-signed`, `trusted-signer`, `invalid`) de forma estrictamente ortogonal al eje epistémico **`trust_tier`** (`unverified`, `machine-confirmed`, `human-reviewed`).
  4. Computa el perfil de política efectivo (`ComputeEffectivePolicy`) aceptando identidades únicamente por inyección confiable del host o verificación criptográfica (nunca desde JSON autodeclarado no confiable).

## CU-26: Gobernanza Dinámica W3C ODRL 2.2 / DPV y Vistas Virtuales Aseguradas (`GranularPolicyEnforcementUseCase`)
- **Actor:** Motor de consultas DuckDB (`DuckDBQueryEngine`), motor Go (`InMemTabularQueryEngine`), analista o consumidor de datos.
- **Entrada:** `sql_query`, `table_mapping`, identidad verificada del host y políticas asociadas (`policy` / `policies` en W3C ODRL 2.2 / DPV o `GranularPolicy`).
- **Comportamiento:**
  1. Compila políticas polimórficas (ODRL `Set`/`Offer`/`Agreement`, DPV `KAnonymity`/`PersonalData`, `zero_microdata` con **`min_group_size: 5`**, `deny`, `allow_all`) en `EffectivePolicyProfile` bajo precedencia más-restrictiva-gana.
  2. Para identidades no privilegiadas (`public` / `unverified`) bajo `zero_microdata`, rechaza *fail-closed* (`PolicyViolationError` / `ErrPolicyViolation` / HTTP `403`) toda lectura cruda (`odrl:read`), previsualización de filas o SQL libre sin agregación ($k \ge 5$).
  3. Permite consumo analítico únicamente mediante consultas agregadas conformes o contratos parametrizados marcados `odrl:aggregate` (`exec_contract`).
  4. En DuckDB aplica vistas virtuales aseguradas: `EXCLUDE (hidden_columns)`, `REPLACE (sha256(CAST(col AS VARCHAR)) AS col)` y `WHERE <row_filters>`, protegiendo microdatos sin copias físicas en disco.

## CU-27: Extracción Segura de Fragmentos en Recursos Compuestos ZIP (`ZipFragmentResolutionUseCase`)
- **Actor:** Analista de datos, motor SQL DuckDB, o pipeline ETL.
- **Entrada:** URI con fragment identifier RFC 3986 (e.g. `censo_cartografia.zip#scz_manzanas.parquet`) o referencia a recurso ZIP compuesto (`dcat:packageFormat: application/zip`).
- **Comportamiento:**
  1. Identifica si el recurso destino es un paquete compuesto comprimido y valida el `#fragment` contra Zip Slip (`OE7`: normalización `\` a `/`, rechazo de `/` inicial o `..`, y tope de lectura acotado `io.LimitReader`).
  2. Si el recurso está en un servidor HTTP remoto con soporte `Range: bytes` (verificando `OE6` solo `http(s)`), lee únicamente la cabecera central de directorios al final del archivo ZIP sin descargar el cuerpo completo.
  3. Desempaqueta o transfiere en streaming exclusivamente el subarchivo especificado tras el delimitador `#` hacia la caché local o un buffer en memoria.
  4. Registra el formato detectado (`parquet`, `csv`, `json`) y vincula el archivo extraído como tabla virtual en DuckDB.
  5. Retorna la referencia física lista para ejecución analítica instantánea.

## CU-28: Consulta Dinámica y Telemetría en Servicios de Datos (`DataServiceQueryUseCase`)
- **Actor:** Analista de telemetría, sistema SCADA, o consumidor de streaming analítico.
- **Entrada:** URI o identificador de `dcat:DataService` (e.g. `cndc_despacho_electrico`), parámetros de filtro o sentencia SQL.
- **Comportamiento:**
  1. Resuelve el manifiesto y valida la declaración de tipo `dcat:DataService`.
  2. Inspecciona el protocolo de transporte anunciado (`flight-sql`, `openapi`, `websocket`).
  3. Conecta al servicio de streaming utilizando el cliente Apache Arrow Flight SQL o la API REST declarada.
  4. Transmite streams de `RecordBatch` directamente a DuckDB sin serializaciones intermedias en disco.
  5. Si el endpoint remoto no responde o la red se encuentra particionada, conmuta automáticamente a la réplica local o snapshot en caché (`data/snapshot_despacho.parquet`) aplicando la política de expiración TTL.

## CU-29: Sindicación y Co-referencia Multicatálogo (`MultiCatalogSyndicationUseCase`)
- **Actor:** Catálogo federado, nodo de investigación (UDABOL, UMSA, MinSalud), o motor de búsqueda semántica.
- **Entrada:** Identificador de recurso sindicado, registro `dcat:CatalogRecord`, o consulta con predicado `owl:sameAs`.
- **Comportamiento:**
  1. Rastrea las referencias cruzadas Many-to-Many entre catálogos independientes.
  2. Deduplica los registros de datos en el cliente basándose en el identificador de contenido inmutable (CID SHA-256).
  3. Si el usuario ya descargó el recurso desde un catálogo upstream (e.g. UDABOL), las consultas a catálogos sindicados downstream (e.g. UMSA o MinSalud) reutilizan el blob local verificado sin descargas redundantes.
  4. Preserva y documenta la procedencia de cada catálogo suscriptor en el grafo de linaje de metadatos.

## CU-30: Resolución y Descubrimiento en DNS Soberano P2P (`SovereignDNSResolutionUseCase`)
- **Actor:** Agente de IA, analista con cliente `okf-dig`, o CLI `datamesh`.
- **Entrada:** Dirección soberana con gramática `<dataset>.<recurso>@<catalogo>` (e.g. `dengue_2024.series_tiempo@udabol_salud`).
- **Comportamiento:**
  1. Parsea la dirección gramatical aislando el nombre del catálogo, el dataset y el recurso subyacente.
  2. Calcula la clave XOR de 256 bits para el catálogo y consulta la tabla de enrutamiento DHT Kademlia.
  3. Localiza el nodo soberano emisor y recupera los registros criptográficos tipados (`SOA`, `CAT`, `RES`, `SCH`, `LIN`, `SRV`).
  4. Valida la firma Ed25519 del registro SOA contra la clave pública o lista blanca federada.
  5. Selecciona el transporte óptimo (red de área local mDNS > conexión directa QUIC/TCP > fallback HTTP) y retorna la tabla conectada al runtime.

## CU-31: Ejecución Monitoreada de Scripts y Captura de Linaje en Background con Memoria SQLite (`TrackLineageUseCase` / `RunScriptUseCase`)
- **Actor:** Científico de datos, pipeline de machine learning, agente de IA o CLI `datamesh run`.
- **Entrada:** Ruta a script ejecutable (`.py`, `.sh`, `.sql`), argumentos opcionales, o función Python decorada con `@dm.track_lineage(target=...)`.
- **Comportamiento:**
  1. Computa la huella criptográfica SHA-256 del código fuente o script antes de ejecutarlo.
  2. Ejecuta el proceso o función midiendo con precisión de microsegundos la duración, hora de inicio y fin UTC.
  3. Intercepta los artefactos de salida generados en el sistema de archivos (computando su hash SHA-256, tamaño en bytes y formato).
  4. Persiste el evento operacional y sus relaciones de procedencia (sources, transformations, artifacts) en la base de datos relacional embebida `.datamesh/lineage.db`.
  5. Provee métodos de consulta instantánea (`store.get_lineage_for_target(target)`) para que el agente sintetice manifiestos `datapackage.yaml` y asista la publicación formal hacia catálogos federados sin desfase epistemológico.

## CU-32: Resolución de Correspondencias Semánticas `ValueLabel -> Concept -> SKOS` y Joins Inter-Dataset (`SemanticAlignmentUseCase`)
- **Actor:** Científico de datos, Agente IA, motor SQL (`DuckDBQueryEngine` / `GoCoreBridge`).
- **Entrada:** `source_mapping` (`SemanticFieldMapping` con `concept_id`, `rdf_type` y `ValueLabelConceptEntry`), `target_mapping`, y catálogo de conceptos (`ConceptNodeSKOS` con `skos`, `exact_match`, `close_match`, `broader`).
- **Comportamiento:**
  1. Mapea cada `ValueLabel` (valor crudo o código categorial en una columna del dataset) hacia su `Concept` local o canónico (`concept_id`).
  2. Inspecciona los anclajes SKOS de cada `Concept` (`skos`, `exact_match`, `close_match`) que lo relacionan con ontologías externas (Wikidata, Schema.org, QUDT) o directamente con conceptos de otros datasets (`direct_concept_ref`).
  3. Empareja determinísticamente los valores de dos datasets heterogéneos ($A$ y $B$) cuando sus conceptos asociados comparten un URI ontológico externo o se referencian mutuamente (`resolve_concept_correspondences`).
  4. Compila un predicado ANSI SQL `CASE ... END = CASE ... END` (`generate_cross_dataset_join_sql`) excluyendo por defecto `skos:closeMatch` (salvo opt-in explícito `allow_close_match=True`) y fallando explícitamente (*fail-fast* `ErrNoExactCorrespondences`) cuando no quedan correspondencias exactas verificadas.

## CU-33: Diferenciación SemVer de Bundles y Atestación Determinista (`DiffBundles` & `AttestComputation`)
- **Actor:** Pipeline CI/CD, auditor criptográfico, o cliente SDK (`dm.diff_bundles`, `dm.attest_computation`).
- **Entrada:** Rutas a dos versiones de un bundle (`old_path`, `new_path`) o ruta a un concepto `Attested Computation` junto con SQL/resultados observados.
- **Comportamiento:**
  1. `diff_bundles` compara dos bundles OKF/ODKF y clasifica los cambios según SemVer 2.0.0 (`PATCH` para prosa/paradatos, `MINOR` para adición retrocompatible de conceptos/columnas, `MAJOR` para eliminación de conceptos o cambios incompatibles de tipo/política/unidades UCUM-QUDT).
  2. `attest_computation` normaliza la consulta SQL declarada de forma segura frente a literales de cadena, backticks y comentarios (`NormalizeSQLCanonical`), verifica su hash SHA-256 canónico sin ejecutar scripts `attester.resource` no confiables en el host y contrasta contra el `receipt`, emitiendo el contrato JSON `AttestationVerdict` (`verified`, `refuted`, `error`).

---

## CU-34: Síntesis Markdown-First de Contratos (`datapackage`, `openapi`, `owl-cli`)

- **Actor:** Agente IA (MCP `datamesh_get_dataproduct` / `datamesh_read_concept_body`) o Desarrollador (`dm.get()`).
- **Caso de Uso / Servicio:** `ResolveDataProductUseCase` (`synthesize_contract_markdown`, `strip_ojs_blocks`) y `UnifiedMetadataReader.ReadNode` (Go Core).
- **Flujo Principal:**
  1. Al inspeccionar un nodo por URL, ruta local o slug (`dm.get("bcb-semanal")`), el lector resuelve el manifiesto `index.md` y los contratos adjuntos (`datapackage.yaml`/`.json`, `openapi.yaml`, `okf-cli`/`owl-cli`).
  2. Filtra bloques de visualización interactiva ` ```ojs ... ``` ` y sintetiza automáticamente la sección `## Contrato de Datos y Esquema Semántico (Sintetizado)` con las tríadas SQL (`"<dataset>:<resource>"`), consultas rápidas y tablas Markdown de columnas, parámetros de entrada/salida y conceptos SKOS/OWL.

---

## CU-35: Grafo de Conocimiento Universal v2 y Mapa de Contexto Semántico (`datamesh_resolve_context`)

- **Actor:** Agente IA (MCP `datamesh_get_knowledge_graph`, `datamesh_resolve_context`).
- **Caso de Uso / Servicio:** `build_knowledge_graph_v2` y `build_semantic_context_map` (`bindings/python/datamesh/mcp_server.py`).
- **Flujo Principal:**
  1. `datamesh_get_knowledge_graph` indexa nodos tipados (`dataset`, `resource`, `service`, `cli_tool`, `concept`) y aristas semánticas (`HAS_RESOURCE`, `MEASURES_CONCEPT`, `ACCEPTS_CONCEPT`, `RETURNS_CONCEPT`, `DERIVED_FROM`, `SKOS_MATCH`).
  2. `datamesh_resolve_context` recibe una consulta de dominio y devuelve un Mapa de Contexto Semántico en Markdown de 4 secciones: (1) significado SKOS/OWL, (2) datasets estáticos y tríadas SQL, (3) servicios OpenAPI y herramientas CLI (`okf-cli`/`owl-cli`), y (4) sugerencia de `JOIN` semántico entre tablas.

---

## CU-36: Traducción Biyectiva Multi-Estándar `W3C + _extras` (`TranslateUseCase`)

- **Actor:** Usuario, pipeline de publicación o Agente IA vía Python (`dm.translate()`), CLI (`datamesh translate`), MCP (`okf_translate_manifest`), C-ABI (`DataMeshTranslateManifest`), TypeScript (`translateManifest`, `translateManifestSync`) o R (`dm_translate`).
- **Entrada:** Manifiesto o ruta en formato `okf`, `dcat`, `ckan`, `datapackage`, `stac` o `schema-org`, formato destino `to`, formato origen `from_format` (`auto` por defecto) y plugin externo opcional `via`.
- **Comportamiento:**
  1. Normaliza el documento de entrada al modelo canónico OKF v0.3 W3C YAML-LD gobernado por `@context` implícito `urn:okf:ns:v0.3` (`OKF_IMPLICIT_CONTEXT`).
  2. Mapea las claves estándar a vocabularios W3C (`dcterms`, `dcat`, `prov`, `skos`, `odrl`, `dpv`, `dqv`, `qudt`) y captura todo atributo específico no mapeado bajo `_extras.<namespace>` (y claves raíz inline).
  3. Serializa al estándar destino rehidratando las claves nativas de `_extras.<target>` o propagando `_extras` en contenedores de extensión (`extras`, `custom`, `x-okf-extras`), garantizando ronda de ida y vuelta sin pérdida ($S_1 \rightarrow \text{OKF} \rightarrow S_1$).
  4. Si se especifica `via` (ej. para XML/binarios como `ISO 19115`, `SDMX` o `DDI`), invoca el binario externo con `shell=False` intercambiando `W3C JSON-LD + _extras` por `stdin`/`stdout`.

---

## CU-37: Despacho Multimodal de Contratos (`okf-cli`, `openapi`, `sparql`) bajo Gobernanza ODRL 2.2 / DPV (`InteractUseCase` / `exec_contract`)

- **Actor:** Analista, script de automatización o Agente IA vía Python (`dm.exec_contract()`), CLI (`datamesh exec`), o MCP (`okf_execute_contract`).
- **Entrada:** `target` (archivo `.md`, bundle o tríada canónica), selector opcional `contract_name` y mapa `params` tipado.
- **Comportamiento:**
  1. Resuelve el concepto OKF v0.3 y su modalidad `ResourceNature` (`tabular`, `multidimensional`, `geospatial`, `document`, `graph`, `service_api`, `model`), seleccionando el contrato declarativo (`okf-cli`, `owl-cli`, `cli_tool`, `openapi`, `http`, `sparql`).
  2. Evalúa las políticas W3C ODRL 2.2 / DPV del nodo (`EffectivePolicyProfile`): bajo `zero_microdata` (`min_group_size: 5`), rechaza *fail-closed* acciones `odrl:read` para llamantes no privilegiados y autoriza contratos sancionados marcados `odrl:aggregate`.
  3. Valida tipos de parámetros (`string`, `integer`, `number`, `boolean`) declarados en `inputs[]`.
  4. Para contratos CLI (`okf-cli`/`owl-cli`), verifica contención de ruta `OE7` respecto a la raíz del bundle y ejecuta mediante slice discreto `argv` (`shell=False`, prohibiendo `sh -c`); para contratos HTTP/OpenAPI/SPARQL, aplica guardia de esquema URL `OE6` (`http`/`https`) y protecciones SSRF.
  5. Retorna la salida estructurada del contrato junto con código de salida y metadatos de acción/formato.

---

## CU-38: Indexación y Búsqueda Full-Text + Grafo de Conocimiento vía `SearchPort` (`SearchKnowledgeUseCase` / Typesense / FTS5)

- **Actor:** Analista, portal web o Agente IA vía Go (`SearchKnowledgeUseCase`, `GET/POST /api/search`), Python (`dm.index_documents()`, `dm.index_bundle()`, `dm.search_knowledge()`, `dm.set_search_adapter()`), TypeScript (`TypesenseSearchAdapter`, `InMemSearchAdapter`) o R (`dm_index()`, `dm_search_docs()`).
- **Entrada:** Colección de `SearchDocument` o directorio de bundle OKF (`law`, `news`, `document`, `dataset`, `concept`, `service`, `cli_tool`), más `SearchQuery` con filtros (`doc_kinds`, `domains`, `allowed_layers`, `facet_by`, `typo_tolerance`).
- **Comportamiento:**
  1. Valida cada documento de forma *fail-closed*, rechazando con `L3_INDEXING_PROHIBITED` (`ErrL3IndexingProhibited` / `L3IndexingProhibitedError`) cualquier documento con `access_layer="L3"` (y omitiendo nodos `L3` durante `index_bundle`).
  2. Indexa vía el adaptador configurado (`TypesenseSearchAdapter` REST v1 con NDJSON upsert, `SQLiteFTS5SearchAdapter` BM25 embebido o `InMemSearchAdapter`).
  3. Normaliza tildes/mayúsculas, aplica `allowed_layers=["L0"]` por defecto en consultas públicas y devuelve `SearchResult` con hits ponderados, snippets resaltados y conteos de facetas.

---

## Trazabilidad de Renumeración

Para resolver la duplicación histórica del encabezado `## CU-07:` (`UnifiedClientFacade` y `ManageStorageUseCase`), los casos de uso desde almacenamiento temporal en adelante se renumeraron secuencialmente (`CU-08`–`CU-38`):
- `CU-08` (`ManageStorageUseCase`): antes `CU-07` (Storage).
- `CU-09`–`CU-38`: antes `CU-08`–`CU-37` respectivamente (e.g., `CU-14`/`CU-15` corresponden a antiguos `CU-13`/`CU-14` en ADR 0013; `CU-21`/`CU-36` a antiguos `CU-20`/`CU-35` en `ARQUITECTURA.md`; `CU-32`–`CU-35` a antiguos `CU-31`–`CU-34` en `docs/log.md`).

