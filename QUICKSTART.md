# Guía de Inicio Rápido (Quickstart) — DataMesh SDK

Bienvenido a **DataMesh SDK**, la infraestructura abierta y soberana para consultar, traducir y ejecutar datos abiertos (**OKF / ODKF v0.3**) con soporte para múltiples catálogos descentralizados, perfil W3C YAML-LD (`https://openknowledgeformat.org/ns/v0.3.jsonld`), motor SQL en memoria (**DuckDB**), gobernanza **W3C ODRL 2.2 / DPV** (`zero_microdata`, `min_group_size: 5`) y servidor **Model Context Protocol (MCP)** para agentes de Inteligencia Artificial.

Repositorio oficial: [https://github.com/datosbolivia/datamesh.git](https://github.com/datosbolivia/datamesh.git)

---

## 1. Instalación

### 1.1 Clonar el Repositorio
```bash
git clone https://github.com/datosbolivia/datamesh.git
cd datamesh
```

### 1.2 Opción A: Python SDK y CLI (Recomendado para Ciencia de Datos y MCP)
Requiere Python 3.10+:

```bash
# Instalación en modo desarrollo
pip install -e bindings/python

# O instalación directa desde Git
pip install git+https://github.com/datosbolivia/datamesh.git#subdirectory=bindings/python
```

Verificar la instalación:
```bash
datamesh --help
```

### 1.3 Opción B: Go Core CLI y Artefactos FFI/WASM (`open-knowledge-format`)
Requiere Go 1.22+ desde el repositorio hermano `open-knowledge-format/src`:

```bash
cd ../open-knowledge-format/src
go build -o ../bin/okf ./cmd/okf
go build -o ../bin/datamesh ./adapters/inbound/cli
go build -buildmode=c-shared -o ../bin/libdatamesh.so ./adapters/inbound/cshared
GOOS=js GOARCH=wasm go build -o ../bin/datamesh.wasm ./adapters/inbound/wasm
```

### 1.4 Opción C: TypeScript / Navegador Web / Node CLI
Para entornos frontend, dashboards sin backend o ejecución de pasarela Node:

```bash
cd bindings/typescript
npm install
npm run build
```

---

## 2. Configuración

El SDK no requiere configuración obligatoria para empezar; utiliza por defecto el catálogo soberano de Bolivia: `https://datosbolivia.github.io/llms.txt`.

### 2.1 Variables de Entorno
```bash
# Catálogo único
export DATAMESH_CATALOG_URL="https://datosbolivia.github.io/llms.txt"

# O múltiples catálogos federados (Descentralizado)
export DATAMESH_CATALOGS="https://datosbolivia.github.io/llms.txt,https://custom-dataspace.org/llms.txt"

# Parámetros base
export DATAMESH_STORAGE_PATH="./.datamesh/cache"
export DATAMESH_TIMEOUT="30"
export DATAMESH_LOG_LEVEL="info"

# Configuración específica de adaptadores: DATAMESH__{ADAPTADOR}_{VARIABLE}
export DATAMESH__KAGGLE_KEY="tu_clave_api"
export DATAMESH__GITHUB_TOKEN="ghp_tu_token"
```

### 2.2 Archivo de Configuración (`datamesh.json` o `datamesh.yaml`)
Crea un archivo `datamesh.yaml` (u `okf.yaml`) en la raíz de tu proyecto:

```yaml
# Catálogo base por defecto
catalog_url: https://datosbolivia.github.io/llms.txt

# Catálogos federados descentralizados
catalogs:
  - https://datosbolivia.github.io/llms.txt
  - https://custom-dataspace.org/llms.txt

storage_path: .datamesh/cache
timeout: 30
log_level: info

adapters:
  kaggle:
    key: tu_clave_kaggle
  github:
    token: tu_token_github
```

---

## 3. Uso desde la Línea de Comandos (CLI)

### 3.1 Descubrir Catálogos Soberanos y Endpoints Well-Known
Sondea `/.well-known/okf.json` (con respaldo `/.well-known/datamesh.json`) o descarga catálogos `llms.txt` concurrentemente:

```bash
# Descubrir todos los catálogos federados
datamesh catalog

# Descubrir un catálogo específico o capacidades de un portal
datamesh catalog https://datosbolivia.github.io/llms.txt
datamesh discover https://datos.gob.bo
```

### 3.2 Buscar Productos de Datos
Filtra por palabra clave en título, descripción o dominio temático (insensible a tildes):

```bash
datamesh search elecciones
datamesh search "calidad del aire"
```

### 3.3 Inspeccionar un Data Product (OKF / ODKF v0.3)
Obtén y valida el manifiesto W3C YAML-LD, dimensiones, contratos y linaje de un nodo:

```bash
datamesh get https://datosbolivia.github.io/raw/nodes/elecciones-bolivia/index.md
```

### 3.4 Traducción Biyectiva Multi-Estándar (`datamesh translate`)
Convierte manifiestos entre `okf`, `dcat` (W3C JSON-LD), `ckan`, `datapackage` (Frictionless), `stac` y `schema-org` preservando campos propios en `_extras`:

```bash
# Exportar nodo OKF Markdown a W3C DCAT v3 JSON-LD
datamesh translate ./examples/bundles/air_quality_bolivia/index.md --to dcat

# Reconstruir CKAN desde DCAT preservando _extras.ckan
datamesh translate dcat_export.json --from dcat --to ckan
```

### 3.5 Ejecutar Contratos Multimodales (`datamesh exec`)
Despacha contratos declarativos `okf-cli` / `owl-cli` u `openapi` / `http` / `sparql` bajo evaluación de política W3C ODRL 2.2 / DPV:

```bash
datamesh exec censo:poblacion:index --contract okf-cli --param anio=2024
```

### 3.6 Consultas Tabulares Simples y SQL ANSI con DuckDB
Filtra recursos CSV/TSV o ejecuta SQL completo con tríadas canónicas (`"catalogo:dataset:resource"`):

```bash
# Consulta tabular simple
datamesh query ./testdata/mock_data_elecciones.csv --filter departamento="La Paz" --limit 5

# Agregación SQL con DuckDB
datamesh sql "
SELECT departamento, SUM(votos_validos) as total_votos
FROM 'testdata/mock_data_elecciones.csv'
GROUP BY departamento
ORDER BY total_votos DESC"
```

---

## 4. Uso como Librería Python (Fachada de 1 Línea)

```python
import datamesh as dm

# 1. Descubrimiento federado y de endpoint (/.well-known/okf.json -> fallback datamesh.json)
catalogo = dm.discover()
endpoint = dm.discover_endpoint("https://datosbolivia.github.io")

# 2. Búsqueda semántica / por palabra clave
resultados = dm.search("elecciones")
for r in resultados:
    print(f"- {r['title']} ({r['domain']}) -> {r['resolved_url']}")

# 3. Inspección de metadatos OKF v0.3
nodo = dm.get("https://datosbolivia.github.io/raw/nodes/elecciones-bolivia/index.md")
print(f"Tipo: {nodo['manifest']['type']}, Dimensiones: {nodo['manifest'].get('dimensions')}")

# 4. Traducción biyectiva W3C + _extras y despacho de contratos multimodales
dcat_jsonld = dm.translate("./examples/bundles/air_quality_bolivia/index.md", to="dcat")
contrato_out = dm.exec_contract("./examples/bundles/cndc_despacho_electrico/index.md", params={"fecha": "2026-05-01"})

# 5. Consulta ANSI SQL con DuckDB y Tríadas Canónicas
resultado = dm.sql(
    "SELECT departamento, SUM(votos_validos) AS total_votos FROM 'bolivia:elecciones:votos' GROUP BY departamento",
    table_mapping={"bolivia:elecciones:votos": "testdata/mock_data_elecciones.csv"},
)
print("Columnas:", resultado["columns"])
print("Filas:", resultado["rows"])
```

---

## 5. Configurar el Servidor MCP para Agentes de IA

DataMesh incluye un servidor **Model Context Protocol (MCP)** nativo sobre `stdio`, permitiendo a herramientas como **Claude Desktop**, **Cursor**, **Antigravity**, **Cline** u otros agentes interactuar con datos federados, traducir manifiestos y despachar contratos gobernados por ODRL 2.2.

### 5.1 Iniciar el Servidor Manualmente
```bash
datamesh mcp-serve
```

### 5.2 Configuración en Claude Desktop o Cursor
Agrega el servidor en tu archivo `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "datamesh": {
      "command": "datamesh",
      "args": ["mcp-serve"],
      "env": {
        "DATAMESH_CATALOGS": "https://datosbolivia.github.io/llms.txt"
      }
    }
  }
}
```

### 5.3 Herramientas Disponibles en el Agente

| Herramienta MCP | Descripción |
|---|---|
| `datamesh_discover_catalogs` | Descubre datasets en catálogos soberanos federados o específicos. |
| `datamesh_search_catalog` | Busca por palabra clave en título, descripción o dominio. |
| `datamesh_get_dataproduct` | Lee manifiesto OKF v0.3, contrato sintetizado, dimensiones y linaje de un nodo. |
| `datamesh_query_resource` | Filtra datos tabulares simples (CSV/TSV) respetando `zero_microdata` y `OE6`. |
| `datamesh_sql_query` | Ejecuta consultas ANSI SQL completas con DuckDB usando tríadas `"catalogo:dataset:resource"`. |
| `datamesh_discover_endpoint` | Sondea `/.well-known/okf.json` (con fallback `/.well-known/datamesh.json`) y CKAN. |
| `okf_translate_manifest` | Traduce manifiestos bijectivamente (`okf`, `dcat`, `ckan`, `datapackage`, `stac`, `schema-org`) preservando `_extras`. |
| `okf_execute_contract` | Ejecuta contratos declarativos (`okf-cli`, `openapi`, `sparql`) bajo gobernanza ODRL 2.2 / DPV. |

---

## 6. Documentación Adicional

- [Arquitectura Hexagonal y Puertos](docs/reference/ARQUITECTURA.md)
- [Casos de Uso Formales](docs/reference/CASOS_DE_USO.md)
- [Referencia Completa de Comandos CLI](docs/reference/CLI.md)
- [Especificación Técnica del Servidor MCP](docs/reference/MCP_SERVER.md)
- [ADRs de Decisiones de Diseño](docs/decisions/)
