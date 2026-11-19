# ADR 0033: Adopción de OKF/ODKF v0.3 — W3C YAML-LD, Traducción Biyectiva `_extras`, Gobernanza ODRL/DPV, Autenticidad `eddsa-jcs-2022` y Despacho Multimodal de Contratos

## Estado

Aceptado

## Fecha

2026-11-18

## Contexto y Planteamiento del Problema

Tras la reubicación del núcleo canónico en `open-knowledge-format/src/` (ADR 0028, ADR 0029) y la adopción del enfoque de meta-estándar tripartito (ADR 0030), una auditoría integral de la especificación v0.2 y del runtime evidenció cinco brechas críticas que impedían la interoperabilidad sin pérdida y la gobernanza segura entre lenguajes:

1. **Claves ad-hoc frente a W3C nativo:** Aunque OKF citaba estándares W3C, el frontmatter duplicaba campos (`lineage.sources` frente a `sources`, `freshness.expires` frente a `stale_after`, `concept_ref` frente a `concept_id`) sin un `@context` JSON-LD / YAML-LD normativo.
2. **Traducción con pérdida hacia estándares externos:** La exportación unidireccional hacia CKAN y DCAT descartaba anclajes `SKOS`, políticas, firmas, `semantic_fields` y atributos propietarios de origen (`private`, `organization_id`, extensiones STAC).
3. **Políticas `zero_microdata` permisivas e identidad manipulable:** `zero_microdata` carecía de un umbral mínimo de *k*-anonimato por defecto (`min_group_size: 5`), los flujos de consulta libre podían eludir la evaluación de acciones `odrl:read` vs. `odrl:aggregate`, y era necesario impedir la deserialización de identidades autodeclaradas desde payloads JSON no confiables.
4. **Confusión entre revisión epistémica y firma criptográfica:** Mezclar `trust_tier` con el estado de firmas `signatures[]` amenazaba la compatibilidad de bundles `level-0-core` sin llaves PKI y permitía confundir autofirmas con identidad de autoridad verificada.
5. **Sesgo tabular frente a activos multimodales:** Los contratos `okf-cli` y `openapi` no contaban con un puerto unificado de despacho seguro (*shell-free*) ni con proyección homogénea en Python, TypeScript, R y servidores MCP.

## Decisión Arquitectónica Adoptada

Se adopta la especificación normativa upstream **OKF/ODKF v0.3** (`open-knowledge-format/SPEC.md` v0.3 y documento de diseño `okf-v0.3-codebase-audit-remediation.md`) en todo el ecosistema `datamesh-sdk` (`bindings/python`, `bindings/typescript`, `bindings/r`, `bin/datamesh.js` y documentación de referencia):

### 1. Perfil W3C YAML-LD con `@context` Implícito (`OKF_IMPLICIT_CONTEXT`)

- Todo frontmatter OKF/ODKF v0.3 se interpreta como YAML-LD bajo el contexto JSON-LD implícito **`https://openknowledgeformat.org/ns/v0.3.jsonld`** (exportado en TypeScript como `OKF_IMPLICIT_CONTEXT`), mapeando 1:1 las claves cortas legibles a vocabularios W3C (`dcterms`, `dcat`, `prov`, `skos`, `odrl`, `dpv`, `dqv`, `qudt`).
- Los parsers aceptan indistintamente claves cortas (`title`, `sources`, `generated`, `verified`, `policy`, `contracts`, `quality`, `stale_after`) y CURIEs/IRIs W3C explícitos (`@type`/`dcat:Dataset`, `dcterms:title`, `prov:wasDerivedFrom`, `odrl:hasPolicy`, `dqv:hasQualityMeasurement`).
- Se deprecian los alias v0.2 `lineage.sources`, `freshness.expires` y `semantic_fields[].concept_ref`, conservando resolución de respaldo en lectura hacia `sources`, `stale_after` y `semantic_fields[].concept_id` (junto con `rdf_type`).

### 2. Traducción Biyectiva sin Pérdida (`W3C + _extras`)

- Se formaliza el contenedor con espacio de nombres **`_extras.<namespace>`** (`_extras.ckan`, `_extras.frictionless`, `_extras.stac`, `_extras.schema_org`) y la preservación inline de claves raíz personalizadas.
- Toda traducción $S_1 \leftrightarrow \text{OKF (W3C + \_extras)} \leftrightarrow S_2$ conserva el 100% de la semántica W3C mapeada y preserva los atributos no mapeados bajo `_extras`, rehidratándolos al regresar a $S_1$ o propagándolos a contenedores de extensión (`extras`, `custom`, `x-okf-extras`).
- Se soportan nativamente `okf`, `dcat`, `ckan`, `datapackage`, `stac` y `schema-org` en Go Core y bindings, más puente CLI `--via <ejecutable>` sobre `stdin`/`stdout` en JSON-LD + `_extras` para estándares XML/binarios (`ISO 19115`, `SDMX`, `DDI`, `Parquet`).
- **Superficie pública bloqueada por lenguaje:**
  - C-ABI (`libdatamesh.so`): `DataMeshTranslateManifest`
  - Python (`datamesh`): `translate(...)` y CLI `datamesh translate`
  - MCP (`datamesh.mcp_server` / `okf serve`): `okf_translate_manifest`
  - TypeScript: `translateManifest`, `translateManifestSync`
  - R: `dm_translate`

### 3. Gobernanza W3C ODRL 2.2 / DPV y `zero_microdata` (`min_group_size: 5`)

- Las políticas abreviadas (`allow_all`, `zero_microdata`, `deny`), `GranularPolicy` y documentos polimórficos **W3C ODRL 2.2 / DPV** (`odrl:Set|Offer|Agreement`, `dpv:KAnonymity`, `dpv:PersonalData`) se compilan en una única representación intermedia (`EffectivePolicyProfile`) evaluada con precedencia más-restrictiva-gana (`deny > zero_microdata > allow_all`).
- **`zero_microdata` fija `min_group_size: 5` por defecto:** Para identidades no privilegiadas (`public` / `unverified`), toda lectura cruda (`odrl:read`), previsualización de filas o SQL libre sin agregación falla de manera cerrada (*fail-closed*, `ErrPolicyViolation` / HTTP `403`).
- El consumo analítico público sobre conjuntos `zero_microdata` se canaliza exclusivamente a través de contratos parametrizados marcados como **`odrl:aggregate`** (`Attested Computation`, `okf-cli` u `openapi`) que respeten $k \ge 5$, o motores externos aislados (`opa`, `duckdb`).
- Las estructuras públicas de solicitud ignoran identidades autodeclaradas (`json:"-"` en Go; inyección exclusiva vía host confiable o verificación criptográfica).

### 4. Ejes Ortogonales de Confianza: `trust_tier` vs. `authenticity_status`

- **Eje 1 — Nivel Epistémico (`trust_tier`):** Conserva estrictamente los tres valores de OKF Parte I §5.3 (`unverified`, `machine-confirmed`, `human-reviewed`) derivados de `verified[]`, garantizando compatibilidad total con bundles `level-0-core` sin llaves.
- **Eje 2 — Autenticidad Criptográfica (`authenticity_status` / TS `AuthenticityStatus`):** Se calcula exclusivamente en tiempo de ejecución como `unsigned`, `self-signed`, `trusted-signer` o `invalid` (se elimina cualquier estado persistido `verified: true` en `Signature`).
- Las firmas en `signatures[]` siguen **W3C Data Integrity `eddsa-jcs-2022`** verificando Ed25519 (`did:key:z6Mk...` Base58BTC + `0xed01`, `did:github:<usuario>`, hex Ed25519 u OpenSSH `ssh-ed25519`) sobre:
  $$\text{SHA-256}\Big(\text{JCS}_{\text{RFC 8785}}\big(\text{frontmatter} \setminus \{\texttt{signatures}\}\big) \parallel \texttt{"\textbackslash n"} \parallel \text{body\_utf8\_bytes}\Big)$$

### 5. Despacho Multimodal de Contratos (`okf-cli`, `openapi`, `sparql`) y Descubrimiento `/.well-known/okf.json`

- Se adopta el eje de modalidad **`ResourceNature`** (`tabular`, `multidimensional`, `geospatial`, `document`, `graph`, `service_api`, `model`) y se implementa el despacho gobernado por ODRL de contratos declarativos (`exec_contract` en Python, CLI `datamesh exec`, herramienta MCP `okf_execute_contract`).
- Los contratos `okf-cli` / `owl-cli` / `cli_tool` validan tipos de `inputs[]` (`string`, `integer`, `number`, `boolean`) y ejecutan el binario mediante lista discreta `argv` (`shell=False`, contención `OE7` respecto a la raíz del bundle), prohibiendo terminantemente la interpolación en shell (`sh -c`).
- Los contratos `openapi` / `http` / `sparql` aplican validación de esquema URL `OE6` (`http://` / `https://`) y guardias anti-SSRF en proxies.
- El descubrimiento Well-Known (RFC 8615) sondea primero **`/.well-known/okf.json`** (anunciando `schema_version: "0.3.0"` y `@context: "https://openknowledgeformat.org/ns/v0.3.jsonld"`) con fallback transparente a **`/.well-known/datamesh.json`**.
- Complementariamente, la generación de joins semánticos (`generate_cross_dataset_join_sql`) excluye por defecto `skos:closeMatch` y falla explícitamente (`ErrNoExactCorrespondences`) cuando no existen correspondencias exactas verificadas.

## Alternativas Consideradas

### Alternativa A: Incrustar un parser SQL AST externo (`xwb1989/sqlparser`) y motores SIG/Cubes en Go Core
- **Pros:** Permitiría reescribir consultas SQL arbitrarias directamente en Go.
- **Contras:** Rompe el núcleo mono-dependencia (`gopkg.in/yaml.v3` únicamente), introduce incompatibilidades con dialecto ANSI/DuckDB, engrosa WASM/C-ABI y deja sin resolver modalidades geoespaciales o multidimensionales.
- **Rechazada:** La gobernanza `odrl:aggregate` + contratos declarativos `okf-cli` / `openapi` mantiene Go Core liviano, portable a WASM y extensible a cualquier herramienta externa.

### Alternativa B: Fusionar `trust_tier` y `signatures[]` en un único campo de estado
- **Pros:** Un solo atributo para UIs simples.
- **Contras:** Rompe la compatibilidad con bundles OKF Parte I sin firmas y confunde integridad del payload (autofirma) con autoridad verificada contra anclas de confianza (`trusted-signer`).
- **Rechazada:** La ortogonalidad preserva `level-0-core` intacto y evita escalación implícita de confianza.

### Alternativa C: Exportadores unidireccionales sin `_extras` ni puente CLI
- **Pros:** Menor código inicial por formato.
- **Contras:** Destruye campos institucionales (CKAN `organization_id`, extensiones STAC) en cada ronda de conversión e impide integrar formatos XML/binarios (`SDMX`, `ISO 19115`) sin modificar el core.
- **Rechazada:** `_extras.<namespace>` y el puente `stdin`/`stdout` JSON-LD aseguran biyectividad y extensibilidad abierta.

## Consecuencias y Compensaciones

### Positivas
- **Cero pérdida semántica y compatibilidad W3C:** Cualquier bundle OKF v0.3 es JSON-LD/YAML-LD válido sin requerir encabezados `@context` verbosos en los archivos Markdown.
- **Seguridad reforzada *fail-closed*:** Protección uniforme ante fugas `zero_microdata`, inyección de comandos (`shell=False`), Zip Slip / traversal (`OE7`), esquemas peligrosos (`OE6`), SSRF y manipulación de identidades.
- **Paridad multi-lenguaje:** Python, TypeScript/WASM, R, Node CLI, Go CLI y MCP comparten exactamente las mismas garantías v0.3 y contratos públicos.

### Negativas / Mitigaciones
- **Cambio de comportamiento en consultas `zero_microdata` sin autenticar:** Consultas crudas o sin agrupamiento $k \ge 5$ ahora retornan error de política (`ErrPolicyViolation` / HTTP `403`). *Mitigación:* Los mensajes de error orientan hacia los contratos `odrl:aggregate` declarados en el concepto.
- **Dependencia de binarios externos en `okf exec` y `--via`:** Requiere que el binario declarado (`duckdb`, `gdalinfo`, etc.) exista en `PATH` o dentro de la raíz del bundle. *Mitigación:* Validación previa con diagnóstico claro y deshabilitación controlada de ejecución CLI en builds WASM de navegador.
