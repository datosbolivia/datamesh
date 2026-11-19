# DataMesh SDK

[![Status](https://img.shields.io/badge/status-active-brightgreen.svg)]()
[![Specification](https://img.shields.io/badge/spec-OKF%20v0.3-blue.svg)](specificacion_knowledge.md)
[![License](https://img.shields.io/badge/license-MIT%20with%20Attribution-green.svg)](LICENSE)
[![Engine](https://img.shields.io/badge/engine-DuckDB%20%7C%20Go-yellow.svg)]()
[![Protocol](https://img.shields.io/badge/agent-MCP%202024--11--05-purple.svg)](docs/reference/MCP_SERVER.md)

SDK Soberano y Descentralizado para el Formato de Conocimiento Abierto Federado (**OKF / ODKF v0.3**). Diseñado bajo **Arquitectura Hexagonal (Ports & Adapters)** y **Domain Driven Design (DDD)** con núcleo canónico en **Go** (`open-knowledge-format/src`, C-ABI y WASM), puertos en **Python**, **TypeScript** y **R**, motor analítico **DuckDB** y servidor **Model Context Protocol (MCP)** para agentes de Inteligencia Artificial.

Repositorio: [https://github.com/datosbolivia/datamesh.git](https://github.com/datosbolivia/datamesh.git)

---

## Características Principales (OKF / ODKF v0.3)

- **Perfil W3C YAML-LD (`@context` implícito):** Mapeo nativo 1:1 hacia vocabularios W3C (`DCAT v3`, `PROV-O`, `SKOS`, `ODRL 2.2`, `DPV`, `DQV`, `QUDT`, `dcterms`) mediante `https://openknowledgeformat.org/ns/v0.3.jsonld` (`OKF_IMPLICIT_CONTEXT` en TypeScript).
- **Traducción Biyectiva `W3C + _extras`:** Conversión sin pérdida entre `okf`, `dcat`, `ckan`, `datapackage`, `stac` y `schema-org` preservando atributos no mapeados en `_extras.<namespace>` (`datamesh.translate()`, `datamesh translate`, MCP `okf_translate_manifest`, C-ABI `DataMeshTranslateManifest`, TypeScript `translateManifest`/`translateManifestSync`, R `dm_translate`), más puente CLI `--via` para XML/binarios.
- **Despacho Multimodal de Contratos (`okf-cli` / `openapi`):** Soporte de modalidades `ResourceNature` (`tabular`, `multidimensional`, `geospatial`, `document`, `graph`, `service_api`, `model`) y ejecución gobernada (`datamesh.exec_contract()`, `datamesh exec`, MCP `okf_execute_contract`) con `argv` discretos sin shell (`OE7`) y validación `OE6` `http(s)`.
- **Gobernanza W3C ODRL 2.2 / DPV (`zero_microdata`):** Evaluación *fail-closed* con umbral predeterminado `min_group_size: 5`, bloqueando `odrl:read` crudo y SQL libre no privilegiado mientras habilita contratos parametrizados `odrl:aggregate`.
- **Confianza Ortogonal (`trust_tier` vs. `authenticity_status`):** Revisión epistémica (`unverified`, `machine-confirmed`, `human-reviewed`) desacoplada de la autenticidad criptográfica (`AuthenticityStatus`: `unsigned`, `self-signed`, `trusted-signer`, `invalid`) vía **W3C `eddsa-jcs-2022`** (RFC 8785 JCS + Ed25519 / `did:key` / `ssh-ed25519` / `did:github`).
- **Federación y Descubrimiento RFC 8615:** Sondeo prioritario de `/.well-known/okf.json` (con respaldo `/.well-known/datamesh.json`), catálogos `llms.txt` bilingües y tríadas canónicas (`"catalogo:dataset:resource"`, `okf://`, `<dataset>.<resource>@<catalog>`).
- **Motor SQL Columnar Embebido (DuckDB):** Consultas ANSI SQL completas sobre CSV, TSV, Parquet, JSON y subarchivos ZIP (`#fragment`) con alineación semántica `ValueLabel -> Concept -> SKOS`.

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
│   ├── decisions/            # ADRs formales (0001–0033)
│   └── reference/            # Arquitectura, Casos de Uso, CLI, MCP Server, DDD, SDD
├── examples/                 # Bundles canónicos FAIR Bolivia y ejemplos
├── QUICKSTART.md             # Guía práctica paso a paso
└── specificacion_knowledge.md # Especificación normativa OKF/ODKF v0.3
```

---

## Documentación Técnica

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
