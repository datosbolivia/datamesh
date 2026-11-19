# Modelo de Dominio y Diseño Estratégico (Domain-Driven Design)

Este documento formaliza el modelo de dominio del **DataMesh SDK** bajo la metodología **Domain-Driven Design (DDD)** establecida por Eric Evans. Define el Lenguaje Ubicuo, los Límites de Contexto (Bounded Contexts), el Mapa de Contextos (Context Map), los Agregados, Entidades, Objetos de Valor (Value Objects), Eventos de Dominio y la Destilación Estratégica del Núcleo conforme a **OKF / ODKF v0.3** (`open-knowledge-format/SPEC.md` y **ADR 0033**).

---

## 1. Declaración de Visión del Dominio (Domain Vision Statement)

El **Core Domain** de DataMesh SDK es la **Federación Soberana Descentralizada, Traducción Biyectiva W3C y Resolución de Conocimiento Abierto (OKF/ODKF v0.3)**.

A diferencia de los data lakes monolíticos centralizados o almacenes analíticos propietarios, DataMesh SDK permite que cualquier organización, portal gubernamental, repositorio Git o portal CKAN publique datos multimodales soberanos documentados bajo **W3C YAML-LD** (`@context` implícito `https://openknowledgeformat.org/ns/v0.3.jsonld`), traduciendo bijectivamente entre estándares externos vía **`W3C + _extras`**, aplicando gobernanza **W3C ODRL 2.2 / DPV** (`zero_microdata` con `min_group_size: 5`), verificando autenticidad criptográfica `eddsa-jcs-2022` ortogonal al `trust_tier`, y ejecutando consultas SQL federadas o contratos multimodales (`okf-cli`, `openapi`, `sparql`) sin infraestructura central.

---

## 2. Lenguaje Ubicuo (Ubiquitous Language)

El siguiente glosario establece los términos estrictos compartidos entre los expertos del dominio, la especificación normativa OKF/ODKF v0.3 y el código del SDK:

| Término Ubicuo | Definición de Negocio | Representación en Código (Go / Python / TS / R) |
| :--- | :--- | :--- |
| **Data Product** (Producto de Datos) | Agregado raíz que representa una unidad autónoma y gobernada de datos, metadatos W3C YAML-LD, paradatos, contratos y trazabilidad. | `domain.DataProduct`, `domain.Manifest` |
| **Resource Nature** (Modalidad) | Taxonomía operacional del recurso: `tabular`, `multidimensional`, `geospatial`, `document`, `graph`, `service_api`, `model`. | `Manifest.Nature` / TS `ResourceNature` |
| **Implicit `@context`** | Contexto JSON-LD/YAML-LD implícito `https://openknowledgeformat.org/ns/v0.3.jsonld` que mapea claves cortas a IRIs W3C (`dcterms`, `dcat`, `prov`, `skos`, `odrl`, `dpv`, `dqv`, `qudt`). | `OKFImplicitContextURI` / TS `OKF_IMPLICIT_CONTEXT` |
| **Bijective `_extras` Envelope** | Contenedor con espacio de nombres `_extras.<ns>` + claves raíz inline que preserva atributos no W3C sin pérdida en rondas $S_1 \leftrightarrow \text{OKF} \leftrightarrow S_2$. | `Manifest.Extras`, `DataMeshTranslateManifest`, `translate`, `translateManifest`, `translateManifestSync`, `dm_translate` |
| **Canonical Triad** (Tríada Canónica) | Dirección universal soberana para identificar cualquier recurso o servicio en las 5 formas canónicas (`[catalogo:]dataset:recurso`, `okf://`, `<ds>.<res>@<cat>`, `#fragment`). | `domain.ResourceTriad` |
| **Sovereign Catalog** (Catálogo Soberano) | Colección federada y autónoma de productos de datos indexados mediante `llms.txt` bilingüe o APIs de descubrimiento. | `domain.Catalog` / `WellKnownDiscovery` |
| **Syntactic & Operational Contract** | Especificación ejecutable de estructura o herramienta/servicio (`datapackage`, `openapi`, `okf-cli`, `cwl`, `sparql`) con `action` ODRL (`odrl:read`, `odrl:aggregate`). | `domain.Contract`, `exec_contract` |
| **Semantic Mapping** (Mapeo Semántico) | Vinculación explícita de columnas y `ValueLabel` a `concept_id`, `rdf_type` (`concept_ref` legado), anclajes SKOS/Wikidata y unidades UCUM/QUDT. | `domain.SemanticFieldMapping`, `ConceptNodeSKOS` |
| **Governance Profile (`EffectivePolicyProfile`)** | Evaluación ODRL 2.2 / DPV compilada desde `policy`/`policies` (`zero_microdata` con `min_group_size: 5`, `deny`, `allow_all`). | `domain.PolicySpec`, `EffectivePolicyProfile` |
| **Orthogonal Trust & Authenticity** | Separación estricta entre `trust_tier` epistémico (`unverified`, `machine-confirmed`, `human-reviewed`) y `authenticity_status` criptográfico (`unsigned`, `self-signed`, `trusted-signer`, `invalid` vía `eddsa-jcs-2022`). | `domain.AuthenticityStatus` / TS `AuthenticityStatus` |
| **Well-Known Discovery** | Protocolo RFC 8615 de anuncio de capacidades y autenticación sondando `/.well-known/okf.json` primero con respaldo `/.well-known/datamesh.json`. | `domain.WellKnownDiscovery`, `discover_endpoint` |

---

## 3. Destilación Estratégica (Strategic Design)

Para enfocar el máximo esfuerzo de ingeniería y rigor en el valor diferenciador, el sistema clasifica sus subdominios:

```mermaid
quadrantChart
    title Matriz de Destilación Estratégica de Subdominios (v0.3)
    x-axis Baja Diferenciación Competitiva --> Alta Diferenciación Competitiva
    y-axis Baja Complejidad del Dominio --> Alta Complejidad del Dominio
    quadrant-1 Subdominio Núcleo Core Domain
    quadrant-2 Inversión Selectiva
    quadrant-3 Subdominio Genérico Generic
    quadrant-4 Subdominio de Soporte Supporting
    "Federación Multicatálogo & Tríadas": [0.85, 0.88]
    "W3C YAML-LD, _extras & ODRL/JCS v0.3": [0.88, 0.85]
    "Despacho Multimodal okf-cli / OpenAPI": [0.75, 0.72]
    "Reconstrucción & Ingesta CKAN": [0.60, 0.55]
    "Autenticación (Keycloak, OAuth2, APIKey)": [0.20, 0.35]
    "Almacenamiento en Caché Local & HTTP IO": [0.15, 0.25]
    "Motor Analítico DuckDB / In-Memory SQL": [0.30, 0.70]
```

### Clasificación de Subdominios:
1. **Core Domain (Núcleo):**
   - **Federación Soberana y Resolución de Tríadas Canónicas:** Resolución de las 5 formas canónicas y `#fragment` sin acoplamiento central.
   - **Meta-Estándar W3C YAML-LD (`_extras`), Gobernanza ODRL 2.2/DPV y Autenticidad `eddsa-jcs-2022`:** Traducción biyectiva, evaluación `zero_microdata` (`min_group_size: 5`) y verificación criptográfica ortogonal.
   - **Despacho Multimodal de Contratos (`InteractionPort`):** Ejecución segura (`shell=False`, `OE6`, `OE7`) sobre activos `ResourceNature`.
2. **Supporting Subdomains (Soporte):**
   - **Harvester de Catálogos Legados (CKAN):** Adaptación hacia OKF v0.3 preservando `_extras.ckan`.
   - **Publicador Multiplataforma:** Generación de artefactos para Git, Kaggle y portales web.
3. **Generic Subdomains (Genéricos):**
   - **Autenticación y Seguridad de Transporte:** Keycloak, OAuth2, TLS y guardias SSRF (`OE6`).
   - **Motor de Consultas SQL:** Delegado a DuckDB o subconjunto honesto en memoria.
   - **Caché y Estado Operacional SQLite:** `$OKF_HOME/metadata.db` / `$DATAMESH_HOME/metadata.db` (ADR 0032).

---

## 4. Bounded Contexts y Mapa de Contextos (Context Map)

El sistema se divide estrictamente en 5 Bounded Contexts con fronteras lingüísticas y modelos aislados:

```mermaid
flowchart TB
    subgraph DiscoveryContext["1. Contexto de Descubrimiento y Federación"]
        CatAggregate["Catalog (Aggregate Root)"]
        CatEntry["CatalogEntry (Value Object)"]
        WKDoc["WellKnownDiscovery (/.well-known/okf.json)"]
    end

    subgraph ProductContext["2. Contexto de Producto W3C YAML-LD & Contratos"]
        DPAggregate["DataProduct (Aggregate Root)"]
        ManifestVO["Manifest (W3C + _extras + ResourceNature)"]
        ContractVO["Contract (datapackage / okf-cli / openapi)"]
        TranslatorSvc["FormatTranslator (W3C + _extras)"]
    end

    subgraph AnalyticalContext["3. Contexto Analítico & Despacho Multimodal"]
        TriadVO["ResourceTriad (Value Object)"]
        QRequest["QueryRequest / ContractExecutionRequest"]
        QResult["QueryResult / ExecutionResult"]
    end

    subgraph HarvestingContext["4. Contexto de Ingesta & Adaptación Externa"]
        CKANPkg["CKANPackage (Entity)"]
        CKANRes["CKANResource (Value Object)"]
        HarvResult["HarvestResult (Aggregate)"]
    end

    subgraph SecurityContext["5. Contexto de Gobernanza ODRL y Autenticidad"]
        PolicyProfile["EffectivePolicyProfile (ODRL/DPV min_group_size:5)"]
        AuthStatus["AuthenticityStatus (eddsa-jcs-2022)"]
        SecSig["Signature (did:key / ssh-ed25519)"]
    end

    DiscoveryContext -- "Upstream (OHS/PL)" --> AnalyticalContext
    ProductContext -- "Upstream (Shared Kernel: Triad)" --> AnalyticalContext
    HarvestingContext -- "Anti-Corruption Layer (ACL)" --> ProductContext
    SecurityContext -- "Enforces (OE3 / Authenticity)" --> AnalyticalContext
    SecurityContext -- "Verifies (eddsa-jcs-2022)" --> ProductContext
```

### Patrones de Relación en el Context Map:
- **Product Context → Analytical Context (Shared Kernel):** Comparten `ResourceTriad` y `Contract` para consultas SQL o despacho `exec_contract` / `okf_execute_contract`.
- **Harvesting Context → Product Context (Anti-Corruption Layer - ACL):** `HarvestCKANUseCase` y `CKANClientAdapter` traducen CKAN hacia `DataProduct` OKF v0.3 preservando los campos propietarios dentro de `_extras.ckan`.
- **Security Context → Analytical/Product Context:** `EvaluateActionAccess` e `VerifyConceptSignatures` aplican gobernanza ODRL `zero_microdata` (`min_group_size: 5`) y calculan `AuthenticityStatus` sin contaminar `trust_tier`.

---

## 5. Tácticas de Dominio: Agregados, Entidades y Objetos de Valor

### 5.1. Aggregate: `DataProduct`
- **Root Entity:** `domain.DataProduct`
- **Invariantes v0.3:**
  1. `Manifest.Type` debe ser una cadena no vacía; el vocabulario es abierto (`dcat:Dataset`, `dcat:DataService`, `Attested Computation`, etc., sin rechazar tipos desconocidos per SPEC §11).
  2. El frontmatter normaliza CURIEs W3C mediante `@context` implícito y preserva claves desconocidas inline (`CustomFields`) y `_extras.<namespace>` (`Extras`) sin pérdida.
  3. `Signature` jamás persiste un booleano `verified`; la autenticidad se computa únicamente en runtime (`AuthenticityStatus`).
  4. `Contracts` declaran `type` y `path`/`ref` (`OE6`/`OE7`) o `binary`/`inputs` tipados para `okf-cli`.
- **Métodos de Negocio:**
  - `Validate() error`: Verifica invariantes estructurales antes de persistir o procesar el nodo.
  - `ToDCATJSON()`, `ToCKANDataPackageJSON()`, `ToFrictionlessDataPackageJSON()`: Traducción biyectiva `W3C + _extras`.

### 5.2. Value Object: `ResourceTriad`
- **Inmutabilidad:** Totalmente inmutable una vez instanciado.
- **Atributos:** `Catalog` (opcional), `Dataset`, `Resource`, `Fragment` (RFC 3986).
- **Comportamiento Autónomo:**
  - `String()`: Representación canónica `[catalog:]dataset:resource`.
  - `FullURI()`: URI soberana `okf://[catalog/]dataset/resource`.
  - `ToSQLIdentifier()`: Genera identificadores limpios y libres de colisiones para motores SQL.
  - Soporta las 5 formas canónicas incluyendo puntos citados en DNS inverso (`"censo.2024".votos@bolivia`).

### 5.3. Aggregate: `Catalog`
- **Root Entity:** `domain.Catalog`
- **Invariantes:**
  1. `SourceURL` debe cumplir `OE6` (`http://`, `https://` o archivo local explícito en disco; prohibido `file://` en endpoints remotos).
  2. No admite entradas duplicadas para la misma URL de Data Product resuelta.
- **Métodos de Negocio:**
  - `FindByKeyword(kw string) []CatalogEntry`: Búsqueda multi-token insensible a tildes.
  - `FindByDomain(domain string) []CatalogEntry`: Filtrado categórico.

---

## 6. Eventos de Dominio (Domain Events)

| Evento | Cuándo Ocurre | Datos Clave (Payload) | Receptores / Efecto |
| :--- | :--- | :--- | :--- |
| `CatalogDiscovered` | Al concluir la lectura bilingüe y deduplicación de un catálogo federado. | `CatalogURL`, `EntryCount`, `DiscoveredAt` | Actualiza índice de descubrimiento y `dns_cache`. |
| `DataProductResolved` | Al parsear y validar un nodo OKF/ODKF v0.3 (YAML-LD + `_extras`). | `ProductID`, `ManifestType`, `Nature`, `ResourceCount` | Registra el nodo en catálogo local y caché. |
| `ManifestTranslated` | Al ejecutar traducción biyectiva `W3C + _extras` entre estándares. | `SourceFormat`, `TargetFormat`, `ExtrasNamespaces` | Emite salida JSON-LD / CKAN / STAC / Frictionless / OKF. |
| `ContractExecuted` | Al despachar un contrato `okf-cli` / `openapi` bajo ODRL 2.2 (`exec_contract`). | `Target`, `ContractType`, `Action`, `ExitCode` | Retorna resultado y registra evento en `OKF_PROVENANCE_OUT`. |
| `AuthenticityEvaluated` | Al verificar `signatures[]` con `eddsa-jcs-2022` (RFC 8785 JCS + Ed25519). | `KeyID`, `Algorithm`, `AuthenticityStatus` | Asigna estado ortogonal a `trust_tier` sin mutar el archivo. |
| `CKANPackageHarvested`| Al convertir un dataset CKAN a bundle OKF v0.3 con `_extras.ckan`. | `PackageID`, `Triad`, `ResourceFormats` | Genera `datapackage.yaml` e `index.md`. |

---

## 7. Capa Anticorrupción (ACL) para Integraciones Externas

```text
 [ Sistema Externo ]               [ Capa Anticorrupción (ACL) ]              [ Dominio DataMesh v0.3 ]
 
 CKAN / STAC / DCAT /  -------->   W3C + _extras Translator /               DataProduct Aggregate
 Frictionless / Schema             CKANClientAdapter                        - W3C YAML-LD Canónico
                                   - Mapea campos W3C (DCAT/PROV/ODRL)      - _extras.<ns> sin pérdida
                                   - Aísla extras propietarios en _extras   - Invariantes PE1-PE5 / OE1-OE7
                                   - Normaliza SemanticField (concept_id)
```

---

## 8. Diagnóstico y Evaluación del Modelo (DDD Scorecard)

| Criterio Diagnóstico | Cumplimiento | Evidencia en el Código |
| :--- | :---: | :--- |
| **1. Lenguaje Ubicuo en Código** | **Sí (1/1)** | Clases y tipos alineados con `SPEC.md` v0.3: `DataProduct`, `ResourceTriad`, `ResourceNature`, `AuthenticityStatus`, `EffectivePolicyProfile`, `WellKnownDiscovery`. |
| **2. Límites de Contexto Explícitos** | **Sí (1/1)** | Separación estricta entre Descubrimiento, Producto/Traducción, Analítica/Contratos, Ingesta ACL y Gobernanza/Autenticidad. |
| **3. Agregados Pequeños y Consistentes**| **Sí (1/1)** | `DataProduct` y `Catalog` mantienen fronteras transaccionales claras; relaciones por URI/Tríada o `ConceptID`. |
| **4. Objetos con Comportamiento** | **Sí (1/1)** | `DataProduct.Validate()`, `ToDCATJSON()`, `EvaluateActionAccess()`, `VerifyConceptSignatures()`, `NormalizeW3CFrontmatterMap()`. |
| **5. Capa Anticorrupción (ACL)** | **Sí (1/1)** | `TranslateManifestBytes`, `CKANClientAdapter` y `WellKnownResolverAdapter` aíslan el núcleo de esquemas heterogéneos preservando `_extras`. |
| **6. Identificación de Core Domain** | **Sí (1/1)** | Foco absoluto en W3C YAML-LD, traducción biyectiva, gobernanza ODRL 2.2 (`min_group_size: 5`) y despacho seguro de contratos. |
| **7. Modelo Rico en Core Domain** | **Sí (1/1)** | Verificación JCS + `did:key`/`ssh-ed25519`, correspondencias SKOS sin `closeMatch` transitivo y extracción segura `#fragment` (`OE7`). |
