# Guía de Implementación Guiada por Especificación (Specification-Driven Design - SDD)
## DataMesh Core SDK: Arquitectura de Referencia, Implementación de Puertos y Contratos OKF/ODKF v0.3

> **Autoridad Normativa Upstream:** [`open-knowledge-format/SPEC.md`](/home/andreschirinos/Proyectos/open-knowledge-format/SPEC.md) y [`open-knowledge-format/docs/SPECIFICATION_DRIVEN_DESIGN.md`](/home/andreschirinos/Proyectos/open-knowledge-format/docs/SPECIFICATION_DRIVEN_DESIGN.md)  
> **ADRs de Referencia:** [`ADR 0028`](file:///home/andreschirinos/Proyectos/datamesh-sdk/docs/decisions/0028-upstream-open-knowledge-format-normative-dependency.md) y [`ADR 0033: Adopción de OKF/ODKF v0.3`](file:///home/andreschirinos/Proyectos/datamesh-sdk/docs/decisions/0033-okf-v03-w3c-yamlld-bijective-translation-odrl-and-contract-dispatch.md)  
> **Fecha:** Noviembre 2026  
> **Estado:** Aprobado para Implementación (v0.3)

---

## 1. El Paradigma SDD en DataMesh SDK

DataMesh SDK es la **implementación de referencia de nivel de producción** del estándar Open Knowledge Format (**OKF/ODKF v0.3**). En este repositorio, el código fuente no inventa semántica ni formatos; cada módulo, puerto y adaptador constituye la materialización de los contratos definidos en la especificación normativa upstream (`@context` implícito `https://openknowledgeformat.org/ns/v0.3.jsonld`, traducción biyectiva `W3C + _extras`, gobernanza W3C ODRL 2.2/DPV y despacho multimodal).

```mermaid
flowchart LR
    subgraph SPEC["open-knowledge-format (SPEC.md v0.3)"]
        PORTS["Puertos Abstractos (Interfaces)"]
        YAML["W3C YAML-LD + _extras"]
        INVARIANTS["Invariantes PE1-PE5 / OE1-OE7"]
    end

    subgraph ENGINE["datamesh-sdk"]
        CORE["Go Core Reference Runtime (C-ABI / WASM)"]
        PY["Python Composition Root + DuckDB"]
        BINDINGS["TypeScript (WASM/TS) & R (C-ABI) + Node CLI"]
    end

    PORTS ==>|"Implementa"| CORE
    YAML ==>|"Normaliza"| PY
    INVARIANTS ==>|"Aplica (Fail-Closed)"| BINDINGS
```

---

## 2. Mapa de Implementación de Puertos Abstractos (OKF / ODKF v0.3)

Conforme a la Sección 16 de `open-knowledge-format/SPEC.md`, la siguiente tabla detalla la correspondencia entre los puertos abstractos, Go Core (`open-knowledge-format/src/`) y los bindings de `datamesh-sdk`:

| Puerto Normativo | Interfaz / Superficie SDK | Implementación Go Core (`open-knowledge-format/src/`) | Adaptadores Concretos y Bindings |
| :--- | :--- | :--- | :--- |
| **`StoragePort`** | `datamesh.ports.storage.StoragePort` | `ports/outbound/storage.go` | `LocalFileAdapter`, `HttpRangeAdapter`, `S3StorageAdapter` |
| **`StoragePort (Zip)`** | `ZipExtractorAdapter` | `domain/bundle_graph.go` (`ExtractZIPMember`) | `extract_zip_tabular_resource` (con protección Zip Slip `OE7` y soporte `#fragment` RFC 3986) |
| **`CatalogResolverPort`** | `WellKnownResolverPort`, `CKANClientPort` | `domain/catalog.go` (`ParseLLMSTxtCatalog`) | `LLMSTxtCatalogFetcher`, `WellKnownResolverAdapter` (`/.well-known/okf.json` -> `datamesh.json`), `CKANClientAdapter` |
| **`DataProductResolverPort`** | `ResolveDataProductUseCase` | `domain/w3c_context.go`, `adapters/outbound/manifests/` | `OKFMarkdownParser` (`@context` implícito W3C YAML-LD), `UnifiedMetadataReader` |
| **`QueryEnginePort`** | `datamesh.ports.engine.QueryEnginePort` | `ports/outbound/query.go`, `domain/policy.go` | `DuckDBQueryEngine`, `InMemTabularQueryEngine`, `GoCoreQueryEngine` (gobernados por ODRL 2.2 `zero_microdata`, `min_group_size: 5`) |
| **`InteractionPort`** | `datamesh.exec_contract`, CLI `datamesh exec`, MCP `okf_execute_contract` | `ports/inbound/interact.go` (`InteractionServicePort`), `usecases/interact_and_translate.go` | Ejecución `okf-cli`/`owl-cli` (`argv`, `shell=False`, `OE7`) y `openapi`/`http`/`sparql` (`OE6`) |
| **`FormatTranslatorPort`** | Python `datamesh.translate`, TS `translateManifest` / `translateManifestSync` / `OKF_IMPLICIT_CONTEXT`, R `dm_translate`, MCP `okf_translate_manifest` | `ports/inbound/interact.go` (`TranslationServicePort`), `domain/knowledge_export.go`, `cshared/exports.go` (`DataMeshTranslateManifest`), `wasm/main_wasm.go` | Traductores bidireccionales `W3C + _extras` (`okf`, `dcat`, `ckan`, `datapackage`, `stac`, `schema-org`) y puente CLI `--via` |
| **`TrustVerifierPort`** | `datamesh_handshake`, validación `eddsa-jcs-2022` | `domain/crypto.go` (`CanonicalizeJCS`, `VerifyConceptSignatures`, `ParseDIDKeyEd25519`) | Verificación Ed25519 (`did:key`, `ssh-ed25519`, `did:github`, hex) -> `AuthenticityStatus` ortogonal a `trust_tier` |

### Mapeo Transversal de Símbolos Públicos v0.3

- **Python (`datamesh`):** `translate`, `exec_contract` (junto a `discover`, `search`, `get`, `query`, `sql`, `validate`, `publish`, `align_semantics`, `resolve_concept_correspondences`, `generate_cross_dataset_join_sql`, `diff_bundles`, `attest_computation`, `discover_endpoint`, `harvest_ckan`).
- **Python CLI:** `datamesh translate`, `datamesh exec`.
- **MCP:** `okf_translate_manifest`, `okf_execute_contract`.
- **C-ABI (`libdatamesh.so`):** `DataMeshTranslateManifest`.
- **TypeScript:** `translateManifest`, `translateManifestSync`, `OKF_IMPLICIT_CONTEXT`, `AuthenticityStatus`, `ResourceNature`.
- **R:** `dm_translate`.

---

## 3. Guía Paso a Paso para Implementar Nuevos Adaptadores

Cualquier nuevo conector o adaptador de infraestructura debe construirse respetando las fronteras hexagonales y los invariantes `OE1`–`OE7`:

### 3.1 Implementación de un Nuevo Storage Adapter
Para dar soporte a un nuevo protocolo de almacenamiento (e.g., IPFS Bitswap o Azure Blob Storage):

1. **Crear archivo del adaptador:** Ubicarlo en `datamesh/adapters/storage/<nombre>_storage.py`.
2. **Implementar el contrato del puerto:**
   ```python
   from __future__ import annotations
   from datamesh.ports.storage import StoragePort

   class CustomStorageAdapter(StoragePort):
       """Adaptador de almacenamiento conforme al SDD de OKF/ODKF v0.3."""

       def read(self, uri: str) -> bytes:
           if not uri.startswith("custom://"):
               raise ValueError(f"URI no soportada por este adaptador: {uri}")
           ...

       def range_read(self, uri: str, offset: int, length: int) -> bytes:
           # Invariante SDD: lectura estricta por rangos RFC 7233
           ...

       def stat(self, uri: str) -> dict:
           # Retorna longitud, hash SHA-256 y fecha
           ...
   ```
3. **Registrar en el Composition Root:** Añadir el cableado en `datamesh/core.py` sin introducir lógica de negocio ni bypass de `OE6`/`OE7`.
4. **Escribir pruebas herméticas:** Añadir tests unitarios offline en `bindings/python/tests/`.

---

## 4. Taxonomía Estricta de Errores y Excepciones

Para cumplir con RFC 7807 y garantizar interoperabilidad *fail-closed* entre Go, Python, TypeScript, R y HTTP/MCP:

| Código / Invariante SDD | Excepción en Python | Equivalente Go Core | Causa Raíz |
| :--- | :--- | :--- | :--- |
| `ERR_OKF_NOT_FOUND` | `FileNotFoundError` / `DataMeshError` | `ErrResourceNotFound` | El recurso, dataset o catálogo no existe en la URI provista. |
| `ERR_OKF_POLICY_VIOLATION` (`OE3`) | `PermissionError` / `ValueError` | `ErrPolicyViolation` (`HTTP 403`) | Consulta SQL cruda, `odrl:read` o acceso no privilegiado viola `zero_microdata` (`min_group_size: 5`) o `deny`. |
| `ERR_OKF_URL_SCHEME` (`OE6`) | `ValueError` / `PermissionError` | `OE6` URL Scheme Guard | URI remota usa esquema distinto a `http://` o `https://` (`file://`, `ftp://`, `gopher://`) o apunta a host privado SSRF. |
| `ERR_OKF_PATH_TRAVERSAL` (`OE7`) | `ValueError` | `OE7-PATH-TRAVERSAL` | Ruta relativa de contrato, `binary` o `#fragment` ZIP intenta escapar de la raíz del bundle (`..` o `/` inicial). |
| `ERR_OKF_CRYPTO_FAILED` | `ValueError` | `ErrInvalidDIDKey` / `AuthInvalid` | Firma Ed25519 / `did:key` / `ssh-ed25519` inválida frente al digest `SHA-256(JCS + "\n" + body)`. |
| `ERR_OKF_NO_EXACT_MATCH` | `ValueError` | `ErrNoExactCorrespondences` | `generate_cross_dataset_join_sql` halla cero correspondencias exactas tras excluir `skos:closeMatch`. |
| `ERR_OKF_TOOL_MISSING` | `FileNotFoundError` | `ErrToolNotInstalled` / `ErrContractNotFound` | Binario `okf-cli` no encontrado en `PATH` o contrato solicitado ausente. |

---

## 5. Arquitectura del Motor Analítico DuckDB, Contratos y Zero-Copy Pipeline

El SDK combina el motor columnar **DuckDB / Apache Arrow** con despacho seguro de contratos declarativos bajo gobernanza W3C ODRL 2.2 / DPV:

```mermaid
sequenceDiagram
    autonumber
    actor User as Usuario / Agente MCP
    participant SDK as datamesh.sql() / exec_contract()
    participant ODRL as Evaluador ODRL 2.2 / DPV
    participant Zip as ZipExtractor (OE7)
    participant Engine as DuckDB / okf-cli (argv)

    User->>SDK: dm.sql(...) o dm.exec_contract(...)
    SDK->>ODRL: Evaluar EffectivePolicyProfile (zero_microdata min_group_size=5)
    alt Acción odrl:read no privilegiada en zero_microdata
        ODRL-->>User: ErrPolicyViolation (Fail-Closed / HTTP 403)
    else Permitido o contrato odrl:aggregate
        opt Recurso ZIP con #fragment
            SDK->>Zip: ExtractZIPMember (OE7 sin Zip Slip, límite 64 MiB)
            Zip-->>SDK: Ruta local segura
        end
        SDK->>Engine: Ejecutar SQL en DuckDB o binario con argv discretos (shell=False)
        Engine-->>User: Resultado estructurado con proveniencia
    end
```

---

## 6. Verificación de Conformidad con la Suite de Pruebas

El cumplimiento de los requisitos del SDD y la integridad referencial entre documentación y API exportada se valida en Pytest, Node/TypeScript y Go:

```bash
# Auditoría completa de integridad de referencia (símbolos __all__ y subcomandos CLI)
python3 -m pytest -q bindings/python/tests/test_reference_integrity.py

# Suite completa Python (incluyendo bundles bolivianos y conformidad OKF v0.3)
python3 -m pytest -q bindings/python/tests

# Compilación TypeScript y verificación sintáctica de CLI Node
npm --prefix bindings/typescript run build
node --check bin/datamesh.js
```

---

## 7. Evolución y Hoja de Ruta

Con la adopción de **OKF/ODKF v0.3 (ADR 0033)** ya quedan materializados en el runtime el exportador WebAssembly con traducción biyectiva (`OKF.translate` / `DataMesh.translate`), el símbolo C-ABI `DataMeshTranslateManifest`, el perfil W3C YAML-LD, la gobernanza ODRL 2.2/DPV (`zero_microdata` con `min_group_size: 5`), las firmas `eddsa-jcs-2022` y el despacho multimodal `okf-cli` / `openapi`. Los próximos pasos se concentran en:

1. **Streaming RFC 7233 Puro sobre ZIP Remotos:** Lectura de directorio central vía HTTP Range sin volcado temporal en disco para archivos multi-gigabyte.
2. **Enrutamiento Kademlia DHT Activo (`level-2-sovereign`):** Descubrimiento P2P completo de registros `SOA`, `CAT`, `RES` y `SRV` para direcciones `<dataset>.<resource>@<catalog>`.
