# DataMesh SDK

[![Status](https://img.shields.io/badge/status-active-brightgreen.svg)]()
[![Specification](https://img.shields.io/badge/spec-OKF%20v0.4-blue.svg)](specificacion_knowledge.md)
[![Version](https://img.shields.io/badge/version-0.4.1-informational.svg)](CHANGELOG.md)
[![License](https://img.shields.io/badge/license-MIT%20with%20Attribution-green.svg)](LICENSE)
[![Engine](https://img.shields.io/badge/engine-DuckDB%20%7C%20Go-yellow.svg)]()
[![Protocol](https://img.shields.io/badge/agent-MCP%202025--03--26-purple.svg)](docs/reference/MCP_SERVER.md)

SDK Soberano y Descentralizado para el Formato de Conocimiento Abierto Federado (**OKF / ODKF v0.4 — v0.4.1**). Diseñado bajo **Arquitectura Hexagonal (Ports & Adapters)** y **Domain Driven Design (DDD)** con núcleo canónico en **Go** (`open-knowledge-format/src`, C-ABI y WASM), puertos en **Python**, **TypeScript** y **R**, motor analítico **DuckDB** con validación AST, persistencia **SQLite WAL** y servidor **Model Context Protocol (MCP `2025-03-26`)** para agentes de Inteligencia Artificial.

Repositorio: [https://github.com/datosbolivia/datamesh.git](https://github.com/datosbolivia/datamesh.git) · [CHANGELOG](CHANGELOG.md)

---

## Características Principales (OKF / ODKF v0.4.1)

- **Perfil W3C YAML-LD (`@context` `urn:okf:ns:v0.4`):** Mapeo nativo 1:1 hacia vocabularios W3C (`DCAT v3`, `PROV-O`, `SKOS`, `ODRL 2.2`, `DPV`, `DQV`, `QUDT`, `dcterms`) con compatibilidad retroactiva `urn:okf:ns:v0.3` y negociación `Accept: application/ld+json` en `/api/catalog`.
- **Protocolo por Capas RFC-0002 (`L0`–`L3`) y DPoP (`v0.4.1`):** Paso 1 (`POST /okf/v1/grants`) con anti-replay de nonces y `cnf_jkt` RFC 7638; Paso 2 con prueba EdDSA `DPoP` (RFC 9449), `Content-Digest` (RFC 9530) y persistencia en `SQLiteGovernanceStore` (SQLite WAL: nonces, grants, `jti`, `audit_events`, `audit_escrow` HKDF-SHA256 RFC 5869).
- **Motor SQL Columnar Sandboxed (DuckDB + Validador AST `json_serialize_sql`):** `datamesh/domain/sql_ast.py` y `DuckDBQueryEngine.execute_sql_sandboxed()` bloquean multi-sentencias, DDL/`ATTACH`/`COPY`/`PIVOT`/`QUALIFY`/`COLUMNS()`, funciones de tabla externas, columnas ocultas y `COUNT(DISTINCT)` sobre claves restringidas en conexiones `:memory:` bloqueadas (`enable_external_access=false`, `lock_configuration=true`).
- **Buscador Hexagonal `SearchPort` (ADR-0034):** Indexación y búsqueda multi-idioma (`Typesense`, `SQLite FTS5`, adaptador en memoria) en Python, TypeScript y R excluyendo capa `L3`.
- **Traducción Biyectiva `W3C + _extras` y Contratos Endurecidos (`okf-cli` / `openapi`):** Conversión sin pérdida (`okf`, `dcat`, `ckan`, `datapackage`, `stac`, `schema-org`) y ejecución segura con env limpio (`env_allowlist`, `secret_ref`), `workdir` contenido (`OE7`), `open_safe_url` anti-SSRF y timeout explícito.
- **MCP Streamable HTTP `2025-03-26` + `stdio`:** Sesiones aisladas por `Mcp-Session-Id`, `GET /mcp` SSE, `DELETE /mcp`, guard `Origin`, `okf.context_isolation` para `L3` y metadatos `_meta.okf_conformant_request` / `_meta.okf_policy_challenge`.
- **Federación y Descubrimiento RFC 8615:** Sondeo prioritario de `/.well-known/okf.json` (`schema_version: "0.4.1"`, `auth.type: "layered"`, `endpoints.attest: "/api/attest"`), catálogos `llms.txt` bilingües y tríadas canónicas.

---

## Inicio Rápido

Consulta la guía completa paso a paso en [**QUICKSTART.md**](QUICKSTART.md).

### Instalación Rápida (Python)
```bash
pip install git+https://github.com/datosbolivia/datamesh.git#subdirectory=bindings/python
```

### Consultas, Traducción Biyectiva y Contratos en 1 Línea
```python
import datamesh as dm

# Descubrir datasets disponibles en la federación (/.well-known/okf.json -> llms.txt)
catalogo = dm.discover()

# Ejecutar consulta ANSI SQL con tríadas canónicas
df = dm.sql("SELECT departamento, SUM(votos_validos) FROM 'bolivia:elecciones:votos' GROUP BY departamento")

# Traducir manifiesto bijectivamente preservando _extras
dcat_jsonld = dm.translate("./examples/bundles/air_quality_bolivia/index.md", to="dcat")

# Ejecutar un contrato multimodal declarado (okf-cli / openapi) bajo política ODRL 2.2
resultado = dm.exec_contract("bolivia:censo:poblacion", contract_name="okf-cli", params={"anio": "2024"})
```

### CLI y Servidor MCP para Agentes
```bash
datamesh translate ./examples/bundles/air_quality_bolivia/index.md --to dcat
datamesh exec censo:poblacion:index --contract okf-cli --param anio=2024
datamesh mcp-serve
```

---

## Estructura del Proyecto

```text
datamesh-sdk/
├── bin/                      # CLI Node.js (`bin/datamesh.js`, HTTP/MCP + guardias SSRF OE6)
├── bindings/
│   ├── python/               # Librería Python, CLI (`datamesh`), DuckDB y servidor MCP
│   ├── typescript/           # Cliente isomórfico browser/WASM/Node en TypeScript
│   └── r/                    # Cliente SDK en R (`dm_*`, `datamesh_*`)
├── docs/
│   ├── decisions/            # ADRs formales (0001–0034, incluye SearchPort ADR-0034)
│   └── reference/            # Arquitectura, Casos de Uso, CLI, MCP Server, DDD, SDD
├── examples/                 # Bundles canónicos FAIR Bolivia y ejemplos
├── QUICKSTART.md             # Guía práctica paso a paso
└── specificacion_knowledge.md # Especificación normativa OKF/ODKF v0.3
```

---

## Documentación Técnica

- [Registro de Cambios (CHANGELOG.md)](CHANGELOG.md)
- [Guía de Inicio Rápido (QUICKSTART.md)](QUICKSTART.md)
- [Especificación Normativa OKF/ODKF v0.3 (specificacion_knowledge.md)](specificacion_knowledge.md)
- [Políticas de Contribución y Colaboración (CONTRIBUTING.md)](CONTRIBUTING.md)
- [Política y Guía de Despliegue (DEPLOYMENT.md)](DEPLOYMENT.md)
- [Diseño Guiado por Especificación - SDD (SPECIFICATION_DRIVEN_DESIGN.md)](docs/reference/SPECIFICATION_DRIVEN_DESIGN.md)
- [Arquitectura Hexagonal (ARQUITECTURA.md)](docs/reference/ARQUITECTURA.md)
- [Modelo de Dominio y DDD (MODELO_DE_DOMINIO.md)](docs/reference/MODELO_DE_DOMINIO.md)
- [Bundles Canónicos FAIR Bolivia (examples/bundles/)](examples/bundles/)
- [Estándar Normativo Upstream (open-knowledge-format)](https://github.com/datosbolivia/open-knowledge-format)
- [Casos de Uso del SDK (CASOS_DE_USO.md)](docs/reference/CASOS_DE_USO.md)
- [Referencia de Comandos CLI (CLI.md)](docs/reference/CLI.md)
- [Servidor Model Context Protocol (MCP_SERVER.md)](docs/reference/MCP_SERVER.md)
- [Registro de Decisiones Arquitectónicas (ADRs)](docs/decisions/)

---

## Licencia

Distribuido bajo la Licencia **MIT con Requisito de Atribución**.

Las empresas y particulares tienen total libertad de uso comercial, privado, modificación y distribución, sujeto a incluir el aviso de copyright original y la debida **referencia/atribución a Datos Bolivia** y a este repositorio ([https://github.com/datosbolivia/datamesh.git](https://github.com/datosbolivia/datamesh.git)). Consulta el archivo [`LICENSE`](LICENSE) para más detalles.
