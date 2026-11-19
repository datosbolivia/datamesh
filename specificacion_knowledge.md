# Open Knowledge Format (OKF) & Open Data Knowledge Format (ODKF)

**Versión:** 0.3 — Especificación Normativa Sincronizada  
**Fecha:** 2026-11-18  
**Estado:** Estándar Normativo  
**Fuente Normativa Upstream:** [`open-knowledge-format/SPEC.md`](../open-knowledge-format/SPEC.md)

> [!IMPORTANT]
> Las palabras clave **DEBE** (`MUST`), **NO DEBE** (`MUST NOT`), **REQUERIDO** (`REQUIRED`), **DEBERÍA** (`SHOULD`), **NO DEBERÍA** (`SHOULD NOT`), **RECOMENDADO** (`RECOMMENDED`) y **OPCIONAL** (`OPTIONAL`) deben interpretarse conforme a **BCP 14** (`RFC 2119` y `RFC 8174`).

OKF (Open Knowledge Format) es un formato abierto, legible por humanos y agentes de Inteligencia Artificial, para representar **conocimiento**: metadatos, contexto, proveniencia y criterio curado alrededor de datos y sistemas. Si puedes ejecutar `cat` sobre un archivo o `git clone` sobre un repositorio, puedes leer y distribuir OKF.

**ODKF v0.3 (Open Data Knowledge Format)** es el perfil opcional (Parte II) sobre OKF para ecosistemas soberanos de malla de datos. Evoluciona el contenedor hacia un **meta-estándar nativo W3C** (YAML-LD con `@context` implícito `https://openknowledgeformat.org/ns/v0.3.jsonld`), traducción biyectiva sin pérdida vía **`W3C + _extras`**, gobernanza **W3C ODRL 2.2 / DPV** (`zero_microdata` con `min_group_size: 5`), autenticidad criptográfica ortogonal (`eddsa-jcs-2022`) y despacho multimodal declarativo de contratos (`okf-cli`, `openapi`, `cwl`, MCP).

---

# Parte I — Core Open Knowledge Format (OKF §1–§13)

## 1. Motivación y Principios Rectores

Cuando la mayor parte de un corpus de conocimiento es generada o mantenida continuamente por agentes IA, un consumidor necesita cinco garantías de primera clase: **proveniencia** (de qué fuentes deriva), **confianza** (quién confirmó el contenido), **frescura** (si sigue vigente), **ciclo de vida** (si es la versión actual) y **atestación** (si un valor calculado ejecutó la definición sancionada).

- **Legible sin herramientas:** Archivos Markdown UTF-8 limpios con bloque frontmatter YAML.
- **Parseable por agentes sin SDKs propietarios:** Estructura mínima con `type` como única clave universalmente obligatoria.
- **Versionable en Git:** Difusión, auditoría, *blame* y revisión mediante diffs línea por línea.
- **No-objetivos del Core:** OKF Core **NO** impone una taxonomía fija de tipos de concepto, **NO** prescribe motores de almacenamiento/consulta y **NO** reemplaza esquemas de dominio (Frictionless, Parquet, OpenAPI, SDMX), sino que los referencia.

---

## 2. Terminología Canónica

- **Knowledge Bundle (Bundle):** Árbol de directorios autocontenido de archivos Markdown; unidad de distribución.
- **Concept (Concepto):** Unidad atómica de conocimiento representada como un archivo `.md`.
- **Concept ID:** Ruta relativa del archivo dentro del bundle sin el sufijo `.md` (ej. `computations/revenue`).
- **Frontmatter:** Bloque YAML delimitado por `---` al inicio de cada documento de concepto.
- **Body (Cuerpo):** Contenido Markdown UTF-8 posterior al frontmatter; interfaz cognitiva y operacional humano-IA.
- **Actor:** Cadena normalizada `<producer>/<version>` para agentes/herramientas, `human:<id>` para personas y `process:<id>` para procesos automatizados.
- **Trust Tier (Nivel Epistémico):** Nivel derivado de `verified[]`: `unverified`, `machine-confirmed` o `human-reviewed`.
- **Authenticity Status (Autenticidad Criptográfica):** Estado en tiempo de ejecución derivado de `signatures[]` (`unsigned`, `self-signed`, `trusted-signer`, `invalid`), estrictamente ortogonal a `trust_tier`.
- **Attested Computation:** Concepto (`type: Attested Computation`) que declara el código sancionado, parámetros tipados, `executor` y `attester` determinista.

---

## 3. Estructura de Bundle y Archivos Reservados (§3, §8, §9)

```text
ruta/al/bundle/
├── index.md                      # Opcional. Índice jerárquico (divulgación progresiva).
├── log.md                        # Opcional. Bitácora cronológica (YYYY-MM-DD, más reciente primero).
├── <concepto>.md                 # Concepto en la raíz del bundle.
└── <subdirectorio>/
    ├── index.md
    ├── <concepto>.md
    └── references/               # Convención para fuentes, skills, scripts y attesters.
```

### Archivos Reservados (§3.1)

| Archivo | Propósito | Regla en Core OKF vs. ODKF (`PE3`) |
| :--- | :--- | :--- |
| `index.md` | Listado de directorio para divulgación progresiva (§8). | Sin frontmatter salvo `okf_version`; en ODKF raíz **PUEDE** actuar como *Root Concept Manifest* únicamente si declara una clase DCAT explícita (`dcat:Dataset`, `dcat:DataService`, `dcat:CatalogRecord`). |
| `log.md` | Bitácora histórica de cambios (§9). | Encabezados de fecha obligatorios en formato ISO 8601 `YYYY-MM-DD`, orden descendente. |

> [!WARNING]
> Declarar formas abreviadas como `type: dataset` o `type: service` dentro de `index.md` o `log.md` emite la advertencia `PE3-RESERVED-FILE` (`WARNING`). Los archivos `README.md` dentro de directorios de bundle quedan exentos de `PE1-SYNTAX`.

---

## 4. Documentos de Concepto: Frontmatter y Cuerpo (§4)

Cada concepto es un archivo Markdown UTF-8 con bloque frontmatter YAML delimitado por `---` en líneas independientes. Toda marca temporal **DEBE** ser ISO 8601 UTC con desplazamiento explícito (ej. `2026-06-30T14:00:00Z`).

- **Campo obligatorio:** `type` (cadena no vacía de vocabulario abierto; los consumidores **DEBEN** tolerar tipos desconocidos sin rechazar el documento).
- **Campos recomendados:** `title`, `description`, `resource`, `license` (identificador SPDX o URL, ej. `CC-BY-4.0`) y `tags`.
- **Extensibilidad sin pérdida:** Los productores **PUEDEN** incluir claves personalizadas en la raíz o dentro del contenedor con espacio de nombres `_extras.<namespace>` (§16.4); los consumidores **DEBEN** preservarlas en traducciones y rondas de ida y vuelta.

### Encabezados Convencionales del Cuerpo (§4.2)

| Encabezado Convencional | Propósito | Consumidor Objetivo |
| :--- | :--- | :--- |
| `## Description & Domain Context` | Prosa descriptiva de dominio, alcance y relevancia del activo. | Humano / Agente |
| `## Methodology, Scope & Biases` | Marco muestral, limitaciones estadísticas y restricciones de privacidad. | Auditor / Investigador / Agente |
| `## Operational Interaction & Example Queries` | Bloques de código SQL, comandos CLI o invocaciones MCP listas para ejecutar. | Herramientas Agénticas / Analista |
| `## Data Dictionary & Semantic Anchors` | Mapeo estructurado de columnas, unidades de medida y URIs SKOS. | Humano / Máquina |
| `# Computation` | Definición sancionada de un concepto `Attested Computation` (§10). | Runtime / Verificador |

---

## 5. Proveniencia, Confianza, Ciclo de Vida y Autenticidad (§5, §7, §10)

### 5.1 Familias de Proveniencia, Confianza y Ciclo de Vida (§5)

- **Proveniencia (`sources`):** Lista de entradas con `resource` obligatorio y señales objetivas opcionales (`id`, `title`, `author`, `usage_count`, `last_modified`, junto al hermano `usage_window: { from, to }`). La atribución por afirmación usa notas al pie Markdown `[^id]` enlazadas a `sources[].id`.
- **Generación y Verificación (`generated`, `verified`):** `generated: { by, at }` registra autoría de contenido; `verified` registra uno o más eventos `{ by, at }` de confirmación contra las fuentes. Un mapeo único en `verified` **DEBE** interpretarse como lista de un elemento.
- **Ciclo de Vida (`status`, `stale_after`):** `status` admite vocabulario abierto (`draft`, `stable` por defecto, `deprecated`, `superseded` con `superseded_by` requerido). Un concepto está vencido cuando $\text{now} \ge \text{stale\_after}$. Por retrocompatibilidad se acepta `freshness.expires` como alias legado de `stale_after`.

### 5.2 Dos Ejes Ortogonales de Confianza (§5.3, §7)

OKF v0.3 separa estrictamente la revisión epistémica de la verificación criptográfica para mantener consumibles los bundles `level-0-core` sin infraestructura PKI:

| Eje de Confianza | Fuente de Derivación | Valores Canónicos | Naturaleza |
| :--- | :--- | :--- | :--- |
| **`trust_tier`** (Epistémico) | Campo `verified[]` (§5.3) | `unverified`, `machine-confirmed`, `human-reviewed` | Señal epistémica declarada; nunca rechaza documentos Nivel 0. |
| **`authenticity_status`** (Criptográfico) | `signatures[]` vía `eddsa-jcs-2022` (§7) | `unsigned`, `self-signed`, `trusted-signer`, `invalid` | Salida calculada exclusivamente en runtime; jamás se persiste como `verified: true`. |

#### Protocolo Criptográfico `eddsa-jcs-2022` (RFC 8785 JCS + Ed25519)

Las firmas en `signatures[]` admiten claves `did:key:z6Mk...` (multibase Base58BTC + multicodec `0xed 0x01`), `did:github:<usuario>`, hex Ed25519 (32 bytes) u OpenSSH `ssh-ed25519`, con firmas en hex o Base64. El resumen firmado es:

$$d = \text{SHA-256}\Big(\text{JCS}\big(\text{frontmatter} \setminus \{\texttt{signatures}\}\big) \parallel \texttt{"\textbackslash n"} \parallel \text{body\_utf8\_bytes}\Big)$$

donde $\text{JCS}(\cdot)$ corresponde al esquema de canonicalización JSON **RFC 8785** sobre el frontmatter parseado excluyendo la clave `signatures`. En Nivel 2 (`level-2-sovereign`) y evaluación de políticas privilegiadas, los roles elevados (`official`, `admin`, `analyst`) **DEBEN** exigir `trusted-signer` (contra anclas configuradas en `trust.yaml` o `did:github` verificado) o inyección confiable del host, y **NO DEBEN** aceptar identidades autodeclaradas en payloads JSON no confiables.

### 5.3 Cómputo Atestado (`Attested Computation`, §10)

Un concepto `type: Attested Computation` fija `runtime`, `parameters` (`{ name, type, required }`), `computation` (ruta externa o bloque `# Computation`), `executor: { resource, receipt }` y `attester: { resource }`.

> [!WARNING]
> **Invariante de Seguridad de Atestación (§10.2):** La verificación por defecto (`okf attest` / `attest_computation`) opera como **atestación estática/declarativa** (normalización SQL y comparación SHA-256 contra `canonical_query_hash` sin ejecutar scripts en el host). Los consumidores **NO DEBEN** ejecutar automáticamente scripts `attester.resource` provenientes de bundles no confiables sin invocación explícita del usuario o aislamiento de procesos.

---

## 6. Perfiles de Conformidad W3C QA SpecGL y Versionado (§11–§13)

| Perfil | Identificador | Alcance Normativo |
| :--- | :--- | :--- |
| **Nivel 0** | `level-0-core` | Bundle Markdown + YAML (`type` requerido), enlaces cruzados, `index.md`, `log.md`, `sources`, `generated`, `verified`, `status`, `stale_after` y `Attested Computation` (§1–§13). |
| **Nivel 1** | `level-1-contracts` | Nivel 0 + `contracts[]` (Frictionless/DCAT/OpenAPI/CWL/`okf-cli`), tríadas canónicas, anclas `skos`, unidades **UCUM/QUDT** (`unit`, `aggregation_behavior`), contratos CLI (`diff`, `attest`) y gobernanza `zero_microdata` (`min_group_size: 5`) (§14). |
| **Nivel 2** | `level-2-sovereign` | Nivel 1 + direccionamiento `okf://` y DNS Soberano `<dataset>.<resource>@<catalog>`, extracción selectiva `#fragment` (RFC 7233), firmas Ed25519/`did:key`/`ssh-ed25519` y transporte P2P opcional Kademlia DHT / GossipSub (§14–§15). |

- **Versionado de Formato (§12):** Los bundles pueden declarar `okf_version: "0.3"` (o `"0.2"` legado) en `index.md` raíz. La evolución de datos y `diff_bundles` sigue **SemVer 2.0.0** (`MAJOR.MINOR.PATCH`).
- **Cambios Históricos desde v0.1 (§13):** `timestamp` fue reemplazado por `generated.at` y la sección `# Citations` del cuerpo por `sources` en frontmatter (ambos conservan lectura de respaldo).

---

# Parte II — Perfil ODKF v0.3: Meta-Estándar W3C, Despacho Multimodal y Gobernanza (§14–§18)

## 7. Principios Fundamentales de ODKF v0.3 (§14.1)

1. **Meta-Estándar ("Índice de Índices"):** OKF cataloga y vincula estándares de dominio (**W3C DCAT v3**, **Frictionless DataPackage**, **OpenAPI 3.1**, **CWL**, **STAC**, **Schema.org**) sin duplicar datos ni esquemas.
2. **Resolución por Referencia (`ref:` / `path:`):** Mantiene la Fuente Única de Verdad (SSOT) resolviendo esquemas y políticas bajo demanda.
3. **Separación Epistemológica Tripartita:** Distingue **Metadato** (qué representa el activo), **Paradato** (cómo se produjo, verificó y transformó) y **Dato** (carga útil física o servicio).
4. **Matriz Operacional Multimodal (`nature`):** Soporta siete modalidades de recurso: `tabular`, `multidimensional`, `geospatial`, `document`, `graph`, `service_api` y `model`, cruzadas por dinamismo (estático/dinámico) y localidad (local/remoto).
5. **Plano Declarativo de Despacho de Herramientas (`InteractionPort`):** En lugar de incrustar motores pesados de SQL o SIG en el núcleo, los conceptos declaran contratos `okf-cli`, `cwl`, `openapi`, `sparql` o `Attested Computation` proyectables a CLI (`datamesh exec` / `okf exec`) y MCP (`okf_execute_contract`).
6. **Privacidad Zero-Microdata por Diseño (W3C ODRL 2.2 + DPV):** Bloquea lecturas crudas (`odrl:read`) y SQL libre no autenticado sobre microdatos restringidos, canalizando la analítica hacia contratos parametrizados etiquetados `odrl:aggregate` con umbral mínimo de anonimato $k \ge 5$ (`min_group_size: 5`).

---

## 8. Perfil W3C YAML-LD, `@context` Implícito y Contenedor `_extras` (§14.2, §16.4)

Todo documento de concepto ODKF v0.3 es un documento **YAML-LD** gobernado por el `@context` JSON-LD implícito **`https://openknowledgeformat.org/ns/v0.3.jsonld`** (`OKF_IMPLICIT_CONTEXT`). Los parsers **DEBEN** aceptar tanto las claves legibles cortas como los CURIEs o IRIs W3C explícitos.

| Clave Corta OKF v0.3 | IRI / CURIE W3C Canónico | Vocabulario / Rol | Alias v0.2 Deprecado (Lectura) |
| :--- | :--- | :--- | :--- |
| `type` | `@type` (`dcat:Dataset`, `dcat:DataService`, `skos:Concept`) | JSON-LD / W3C DCAT v3 | `dataset`, `service` (en no-reservados) |
| `resource` / `id` | `@id` | JSON-LD | — |
| `title`, `description`, `license` | `dcterms:title`, `dcterms:description`, `dcterms:license` | Dublin Core Terms | `dct:*`, `schema:*` |
| `tags` | `dcat:keyword` | W3C DCAT v3 | `schema:keywords` |
| `contracts` | `dcat:conformsTo` | W3C DCAT v3 | `dcterms:conformsTo` |
| `sources` | `prov:wasDerivedFrom` | W3C PROV-O | `lineage.sources` / `lineage.source` |
| `generated` | `prov:qualifiedGeneration` | W3C PROV-O | `timestamp` (v0.1) |
| `verified` | `prov:wasAttributedTo` | W3C PROV-O | — |
| `lineage.transformations` | `prov:Activity` / `prov:wasGeneratedByActivity` | W3C PROV-O | — |
| `skos`, `exact_match`, `close_match`, `broader` | `dcat:theme`, `skos:exactMatch`, `skos:closeMatch`, `skos:broader` | W3C SKOS / DCAT | — |
| `policy` / `policies` | `odrl:hasPolicy` | W3C ODRL 2.2 + DPV | `x-policy` (en Frictionless) |
| `quality` | `dqv:hasQualityMeasurement` | W3C DQV | — |
| `stale_after` | `okf:staleAfter` | OKF Lifecycle | `freshness.expires` |
| `semantic_fields[].concept_id` | `skos:Concept` / `rdf_type` / `qudt:unit` | W3C SKOS + QUDT/UCUM | `semantic_fields[].concept_ref` |

### Ejemplo Normativo de Concepto ODKF v0.3 (W3C YAML-LD + `_extras`)

```yaml
---
type: dcat:Dataset
nature: tabular                        # tabular | multidimensional | geospatial | document | graph | service_api | model
title: Atlas Electoral y Censo de Bolivia
description: Estadísticas oficiales agregadas por municipio
license: CC-BY-4.0
tags: [demografia, elecciones, censo]
generated: { by: process:ine-export, at: 2026-05-01T00:00:00Z }
sources:
  - id: raw-censo
    resource: https://raw.source.gob.bo/censo_raw.csv
skos:
  - http://www.wikidata.org/entity/Q39825
  - https://schema.org/GovernmentData
dimensions: [departamento, municipio, año]

contracts:
  - type: datapackage
    path: datapackage.yaml
  - type: openapi
    ref: https://api.gob.bo/v3/api-docs
  - type: okf-cli
    binary: duckdb
    action: odrl:aggregate
    inputs:
      - { name: departamento, flag: "--depto", type: string, required: true }
    outputs: { format: json }

semantic_fields:
  - field_name: entidad_municipal
    concept_id: presupuesto_2025:concepts/entidad.md
    rdf_type: https://schema.org/AdministrativeArea
    unit: http://qudt.org/vocab/unit/NUM
    aggregation_behavior: sum
    value_labels:
      - raw_value: "GAM La Paz"
        concept_id: presupuesto_2025:concepts/gam_la_paz.md
        alt_labels: ["GAMLP", "Alcaldía de La Paz"]

policy:
  profile: zero_microdata
  min_group_size: 5
policies:
  - type: odrl
    ref: https://www.w3.org/ns/odrl/2/policy.json

signatures:
  - key_id: did:key:z6MkhaXgBZDvotDkL5257faiztiGiC2QtKLGpbnnEGta2doK
    algorithm: ssh-ed25519
    signature: AAAAC3NzaC1lZDI1NTE5AAAAI...

_extras:
  ckan:
    organization_id: ine-bolivia
    private: false
---
```

---

## 9. Contratos Extensibles, Correspondencia Semántica y Despacho Multimodal (§14.3)

### 9.1 Taxonomía Abierta de Contratos (`contracts[]`) y Políticas (`policy` / `policies`)

| Categoría | Ejemplos de `type` | Estándares de Referencia |
| :--- | :--- | :--- |
| **Esquemas Tabulares y Estadísticos** | `datapackage`, `sdmx`, `ddi`, `json_schema`, `avro`, `parquet` | Frictionless DataPackage (v1/v2), ISO 17369 (SDMX), DDI, JSON Schema |
| **Catálogo y Metadato Geoespacial** | `dcat`, `iso19115`, `stac` | W3C DCAT (v2/v3), ISO 19115, STAC |
| **Interfaces de Servicio y Streaming** | `openapi`, `asyncapi`, `graphql`, `grpc`, `flight_sql` | OpenAPI v3.0/v3.1, AsyncAPI, GraphQL, Arrow Flight SQL |
| **Pipelines y Herramientas CLI** | `cwl`, `okf-cli`, `owl-cli`, `cli_tool`, `dbt` | Common Workflow Language, contratos CLI semánticos |
| **Gobernanza y Privacidad** | `okf_builtin`, `odrl`, `dpv`, `opa`, `rego`, `xacml` | Built-in (`allow_all`, `zero_microdata`, `deny`), W3C ODRL 2.2, W3C DPV, OPA/Rego, XACML |

### 9.2 Resolución Semántica `ValueLabel -> Concept -> SKOS` (§14.3.1)

Dos datasets heterogéneos $A$ y $B$ resuelven correspondencias mediante cuatro predicados: `direct_concept_ref`, `skos:exactMatch`, `skos_anchor` y `skos:closeMatch` (no transitivo).

> [!IMPORTANT]
> **Restricción Fail-Fast en Joins Automáticos:** Dado que `skos:closeMatch` carece de transitividad y cardinalidad estricta, la generación automática de SQL (`generate_cross_dataset_join_sql`) **DEBE** excluir `skos:closeMatch` salvo opt-in exploratorio explícito (`allow_close_match=True`). Si tras filtrar quedan cero correspondencias exactas verificadas, la función **DEBE** fallar con un error explícito (`ErrNoExactCorrespondences`) en lugar de degradar a igualdad cruda de columnas.

### 9.3 Contratos Declarativos de Herramientas y APIs (`okf-cli`, `openapi`, MCP, §14.3.2)

- **Contratos `okf-cli` / `owl-cli` / `cli_tool`:** Declaran `binary` (nombre ejecutable o ruta relativa contenida en el bundle verificada vía `OE7`), `subcommand` opcional, `action` (`odrl:read` por defecto u `odrl:aggregate`), `inputs[]` tipados (`string`, `integer`, `number`, `boolean` con `flag` o `position`) y `outputs`. Los runtimes **DEBEN** validar tipos y pasar argumentos como slice discreto `argv` al sistema operativo (`execve` / `subprocess.run(..., shell=False)`), **PROHIBIENDO** la interpolación en shell (`sh -c`).
- **Contratos `openapi` / `http` / `sparql` / `flight_sql`:** Validan esquemas de URL `http(s)` conforme a `OE6` y credenciales vía `AuthProviderPort`.
- **Proyección en SDK, CLI y MCP:** Se invocan vía `datamesh.exec_contract()`, CLI `datamesh exec` (u `okf exec`), herramienta MCP `okf_execute_contract` y proyección dinámica por contrato (`okf_exec_<slug>` en el servidor HTTP/MCP Go).

---

## 10. Direccionamiento Canónico, Invariantes (`PE1`–`PE5`, `OE1`–`OE7`) y Reglas (`RULE-01`–`RULE-12`) (§14.4–§14.5)

### 10.1 Cinco Formas Canónicas de Tríada y Fragmentos `#fragment` (§14.4)

1. **Forma Canónica con Dos Puntos:** `[catalog:]dataset:resource` (ej. `bolivia:elecciones:votos`)
2. **Forma con Barras:** `[catalog/]dataset/resource` (ej. `bolivia/elecciones/votos`)
3. **DNS Soberano Inverso:** `<dataset>.<resource>@<catalog>` (soporta puntos citados: `"censo.2024".votos@bolivia`)
4. **Esquema URI Soberano:** `okf://[catalog/]dataset/resource` (y alias `odkf://`, `datamesh://`)
5. **URL Física Directa:** `https://.../dataset/resource.csv` o `file:///.../dataset/resource.parquet`

Las cinco formas admiten identificadores de fragmento RFC 3986 (`#subruta/archivo.csv`) para extracción selectiva en memoria sobre archivos compuestos ZIP/TAR (incluyendo HTTP Range `RFC 7233`).

### 10.2 Invariantes de Productor (`PE1`–`PE5`) y Consumidor (`OE1`–`OE7`) (§14.5)

- **PE1 (Markdown + YAML):** Todo archivo de concepto no reservado inicia con frontmatter YAML válido delimitado por `---`.
- **PE2 (`type` obligatorio):** El frontmatter contiene `type` no vacío.
- **PE3 (Integridad de Reservados):** `index.md` y `log.md` no usan abreviaturas `type: dataset` / `service`; `index.md` raíz solo puede actuar como *Root Concept Manifest* con clase DCAT explícita (`dcat:Dataset`, `dcat:DataService`, `dcat:CatalogRecord`).
- **PE4 (Validez de Contratos):** Cada entrada en `contracts[]` declara `type` y `path` local o `ref` HTTP(S) (`http(s)` dentro de `path` emite `PE4-REMOTE-IN-PATH`).
- **PE5 (Integridad SHA-256):** Todo `lineage.transformations[].hash` cumple `^sha256:[a-fA-F0-9]{64}$` y coincide con el artefacto.
- **OE1 (Divulgación Progresiva):** Metadatos parseables desde frontmatter sin cargar todo el cuerpo.
- **OE2 (Tolerancia Multimodal):** Soporte uniforme de `nature` (`tabular`, `multidimensional`, `geospatial`, `document`, `graph`, `service_api`, `model`) y despacho a contratos declarados en `contracts[]`.
- **OE3 (Gobernanza ODRL/DPV `zero_microdata`):** Evaluación nativa de W3C ODRL 2.2 + DPV (`allow_all`, `zero_microdata` con `min_group_size: 5`, `deny`). Para llamantes no privilegiados (`public` / `unverified`) bajo `zero_microdata`, rechaza `odrl:read`, vistas previas crudas y SQL libre no verificado (*fail-closed* `ErrPolicyViolation` / HTTP `403`), permitiendo únicamente contratos parametrizados `odrl:aggregate` ($k \ge 5$) o motores externos aislados (`opa`, `duckdb`). Jamás confía en identidades JSON autodeclaradas.
- **OE4 (Resolución de 5 Tríadas):** Soporte completo de las 5 sintaxis y `#fragment`.
- **OE5 (Fallback Offline / Air-Gapped):** Resolución local mediante caché (`$OKF_HOME/cache` / `.okf/cache` o `$DATAMESH_HOME/cache`).
- **OE6 (Guardia de Esquema URL):** Toda dereferenciación remota (`sources`, `contracts[].ref`, `/.well-known/`, rangos HTTP, `openapi`) **DEBE** permitir únicamente `https://` (y `http://` cuando proceda), bloqueando `file://`, `gopher://`, `ftp://` (y en proxies multi-tenant direcciones privadas RFC 1918, loopback y metadatos cloud `169.254.169.254`).
- **OE7 (Contención de Rutas y Zip Slip):** Toda ruta local relativa (`contracts[].path`, `policies[].path`, `computation`, `binary` relativo) se limpia léxicamente, resuelve symlinks y **DEBE** permanecer dentro de la raíz del bundle (`OE7-PATH-TRAVERSAL`). Los extractores `#fragment` en ZIP **DEBEN** normalizar `\` a `/` antes de recortar prefijos, rechazar segmentos `..` o `/` inicial, y acotar lectura (límite por defecto de 64 MiB).

### 10.3 Reglas de Validación (`RULE-01` a `RULE-12`)

| Regla | Verificación | Severidad | Referencia |
| :--- | :--- | :--- | :--- |
| **RULE-01** | Frontmatter YAML sintácticamente válido. | `ERROR` | `PE1` |
| **RULE-02** | `type` presente y no vacío. | `ERROR` | `PE2` |
| **RULE-03** | Si `type == dataset`, `skos` ausente es `WARNING`; URI `skos` malformada es `ERROR`. | `WARNING` / `ERROR` | §14.2 |
| **RULE-04** | Cada `contracts[]` tiene `type` y `path` o `ref`; URL en `path` emite `PE4-REMOTE-IN-PATH`; ruta local inexistente emite `WARNING`. | `WARNING` | `PE4` |
| **RULE-05** | `lineage.transformations[].hash` cumple `sha256:<hex64>`. | `ERROR` | `PE5` |
| **RULE-06** | `policy` / `policies` corresponde a `allow_all`, `zero_microdata`, `deny` o definición ODRL/DPV/OPA válida. | `ERROR` | §14.2 |
| **RULE-07** | Bundle no vacío (`RULE-07-EMPTY-BUNDLE`); traversal detiene ciclos. | `ERROR` | §14.5 |
| **RULE-08** | Tríada canónica cumple la gramática de las 5 formas permitidas. | `ERROR` | §14.4 |
| **RULE-09** | Formato de actor válido en `generated.by`, `verified[].by` y `signatures[].signer`. | `WARNING` / `ERROR` | §7 |
| **RULE-10** | `status` válido; si `status == superseded`, exige `superseded_by`. | `WARNING` / `ERROR` | §5.4 |
| **RULE-11** | Sintaxis temporal ISO 8601 válida y duración ISO 8601 (`P1D`, `P1W`, `P1M`). | `WARNING` / `ERROR` | §5.2, §5.5 |
| **RULE-12** | Relaciones estructurales (`supersedes`, `superseded_by`, `relations`) forman un DAG estricto (ciclo = `ERROR`); enlaces en cuerpo toleran ciclos (`WARNING`). | `ERROR` / `WARNING` | §5.4, §14.2 |

---

## 11. Descubrimiento `llms.txt` / Well-Known y Contratos CLI (`§14.6`–`§14.7`)

- **Catálogo Ultraligero (`llms.txt`):** Principio tri-legible (humano, máquina e IA). Los parsers aceptan encabezados bilingües (español/inglés: `Domain`/`Dominio`, `Resources`/`Recursos`).
- **Descubrimiento RFC 8615:** Los clientes sondean primero **`/.well-known/okf.json`** y mantienen **`/.well-known/datamesh.json`** como respaldo de compatibilidad, exponiendo `schema_version: "0.3.0"` y `@context: "https://openknowledgeformat.org/ns/v0.3.jsonld"`.
- **`AttestationVerdict` (`okf attest` / `attest_computation`):** Normaliza SQL de forma segura ante literales de cadena, identificadores con comillas invertidas y comentarios (`NormalizeSQLCanonical`), emitiendo `{ verdict: "verified" | "refuted" | "error", canonical_query_hash, checked_at, reason }`.
- **Evolución Semántica (`okf diff` / `diff_bundles`):** Clasifica cambios según SemVer 2.0.0 (`PATCH`, `MINOR`, `MAJOR`).

---

## 12. Puertos Hexagonales, Traducción Biyectiva `W3C + _extras` y Estado Operacional (§15–§18)

### 12.1 Puertos Abstractos Normativos (§16.2)

| Puerto Normativo | Responsabilidad Principal | Realización de Referencia |
| :--- | :--- | :--- |
| **`StoragePort`** | Lectura binaria y rangos RFC 7233 (`#fragment` ZIP/Parquet). | `LocalFileAdapter`, `HttpRangeAdapter`, `S3StorageAdapter` |
| **`CatalogResolverPort`** | Resolución y búsqueda federada ($MAX\_DEPTH = 8$). | `LLMSTxtCatalogFetcher`, `CKANClientAdapter`, DHT P2P (§15) |
| **`DataProductResolverPort`** | Normalización YAML-LD y evaluación `PE1`–`PE5`, `OE1`–`OE7`. | `UnifiedMetadataReader`, `ResolveDataProductUseCase` |
| **`QueryEnginePort` & `InteractionPort`** | SQL analítico (`execute_sql`) y despacho multimodal (`execute_contract`). | `DuckDBQueryEngine`, `InMemTabularQueryEngine`, `exec_contract` |
| **`TrustVerifierPort`** | Integridad SHA-256 y autoría `eddsa-jcs-2022` -> `AuthenticityStatus`. | `src/domain/crypto.go` + verificadores Ed25519/`did:key`/`ssh-ed25519` |
| **`FormatTranslatorPort`** | Traducción biyectiva sin pérdida vía `W3C + _extras` y puente `--via`. | `DataMeshTranslateManifest`, `datamesh.translate()`, `translateManifest()` |

### 12.2 Garantía de Traducción Biyectiva $S_1 \leftrightarrow \text{OKF (W3C + \_extras)} \leftrightarrow S_2$ (§16.4)

Las traducciones nativas cubren **`okf` (`okf-markdown`)**, **`dcat` (`w3c-jsonld` DCAT v3)**, **`ckan`**, **`datapackage` (Frictionless v1/v2)**, **`stac`**, **`schema-org`** y **`llms-txt`**. Los atributos sin equivalente W3C directo se preservan en `_extras.<namespace>` (e.g. `_extras.ckan`, `_extras.frictionless`, `_extras.stac`, `_extras.schema_org`) y rehidratan sus campos nativos al volver a $S_1$ o se propagan en contenedores de extensión (`extras`, `custom`, `x-okf-extras`). Para estándares XML/binarios (`ISO 19115`, `SDMX`, `DDI`, `Parquet`), `okf translate --via <bin>` / `datamesh.translate(..., via=...)` intercambia `W3C JSON-LD + _extras` por `stdin`/`stdout`.

### 12.3 Interfaz de Consumo en DataMesh SDK v0.3 y Estado Local (§17–§18)

```python
import datamesh as dm

# 1. Traducción biyectiva sin pérdida (W3C + _extras)
dcat_jsonld = dm.translate("./nodes/air_quality/index.md", to="dcat")
ckan_roundtrip = dm.translate(dcat_jsonld, to="ckan", from_format="dcat")

# 2. Ejecución gobernada por ODRL 2.2 de contratos multimodales (okf-cli / openapi)
res = dm.exec_contract("censo:poblacion:index", contract_name="okf-cli", params={"anio": "2024"})

# 3. Descubrimiento (/.well-known/okf.json -> fallback datamesh.json) y SQL federado
catalogo = dm.discover()
df = dm.sql("SELECT lugar_nombre, AVG(valor_ica) FROM 'air_quality:calidad_aire:mediciones' GROUP BY 1")
```

- **Partición Config vs. Estado Operacional (§18):** La configuración declarativa y anclas de confianza residen en `okf.yaml` / `trust.yaml` (o `datamesh.yaml`); la caché efímera y el registro de linaje (`OKF_PROVENANCE_OUT`) residen en `$OKF_HOME/metadata.db` / `.okf/metadata.db` (con respaldo a `$DATAMESH_HOME/metadata.db` / `.datamesh/metadata.db`) bajo invariantes SQLite WAL (`journal_mode = WAL`, `foreign_keys = ON`, `busy_timeout = 5000`).
