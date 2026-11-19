# Referencia Técnica de Interfaces CLI: DataMesh SDK

DataMesh SDK cuenta con interfaces de línea de comandos alineadas con la arquitectura hexagonal y la especificación **OKF / ODKF v0.3**:

1. **Python CLI (`python3 -m datamesh.cli` o `datamesh`)**: Orientado a ciencia de datos, DuckDB, traducción biyectiva `W3C + _extras`, ejecución de contratos (`exec`) y servidor MCP.
2. **Go Core CLI (`datamesh` / `okf` compilados desde `open-knowledge-format/src/`)**: Rendimiento nativo sin CGO (`gopkg.in/yaml.v3` únicamente), ideal para contenedores, validación (`okf validate`), diff SemVer (`okf diff`) y atestación (`okf attest`).

---

## 1. Comandos Principales (Python y Go CLI)

### 1.1 `catalog [url]`
Descubre y parsea catálogos soberanos federados en formato `llms.txt` (inglés y español).
- **Sin argumento:** Descubre concurrentemente todos los catálogos configurados en `catalogs` / `DATAMESH_CATALOGS` (por defecto `https://datosbolivia.github.io/llms.txt`).
- **Con argumento `url`:** Consulta únicamente el catálogo especificado.

```bash
datamesh catalog
python3 -m datamesh.cli catalog https://datosbolivia.github.io/llms.txt
```

---

### 1.2 `search <keyword> [url]`
Busca Data Products a través de los catálogos soberanos coincidentes en título, descripción o dominio (búsqueda insensible a tildes y multi-token).

```bash
datamesh search elecciones
python3 -m datamesh.cli search creditos https://datosbolivia.github.io/llms.txt
```

---

### 1.3 `get <uri_or_url>`
Resuelve y valida un Data Product **OKF / ODKF v0.3** (YAML-LD con `@context` implícito `https://openknowledgeformat.org/ns/v0.3.jsonld`) a partir de su URI, slug o URL HTTP directa a `index.md`.

```bash
datamesh get https://datosbolivia.github.io/raw/nodes/elecciones-bolivia/index.md
python3 -m datamesh.cli get https://datosbolivia.github.io/raw/nodes/elecciones-bolivia/index.md
```

**Salida (JSON):**
```json
{
  "id": "https://datosbolivia.github.io/raw/nodes/elecciones-bolivia/index.md",
  "manifest": {
    "type": "dcat:Dataset",
    "nature": "tabular",
    "title": "Atlas Electoral y Elecciones Generales de Bolivia (1979-2025)",
    "dimensions": ["año", "departamento", "circunscripcion", "partido"],
    "contracts": [
      {
        "type": "datapackage",
        "path": "./datapackage.yaml"
      }
    ],
    "sources": [
      {
        "resource": "https://github.com/datosbolivia/elecciones2025"
      }
    ]
  },
  "description": "# Atlas Electoral y Elecciones Generales de Bolivia..."
}
```

---

### 1.4 `translate <input> [--to FMT] [--from FMT] [--via BIN]` *(OKF v0.3)*
Traduce biyectivamente manifiestos entre estándares preservando atributos no mapeados en `_extras.<namespace>` y claves raíz inline (`W3C + _extras`):
- **Formatos nativos:** `okf`, `dcat` (W3C DCAT v3 JSON-LD), `ckan`, `datapackage` (Frictionless v1/v2), `stac`, `schema-org`.
- **`--from`:** Formato origen (`auto` por defecto).
- **`--to`:** Formato destino (`dcat` por defecto).
- **`--via`:** Plugin CLI externo opcional que intercambia JSON-LD W3C + `_extras` vía `stdin`/`stdout` (para formatos XML/binarios como `ISO 19115`, `SDMX`, `DDI` o `Parquet`).

```bash
# Convertir nodo OKF Markdown a W3C DCAT v3 JSON-LD
datamesh translate ./examples/bundles/air_quality_bolivia/index.md --to dcat

# Convertir desde CKAN JSON a OKF preservando atributos en _extras.ckan
python3 -m datamesh.cli translate ./ckan_pkg.json --from ckan --to okf

# Invocar plugin externo de traducción XML/binaria (sin shell)
datamesh translate ./iso_19115.xml --via okf-iso19115-bridge --to dcat
```

---

### 1.5 `exec <target> [--contract NAME] [--param k=v]` *(OKF v0.3)*
Ejecuta de forma segura un contrato declarativo multimodal (`okf-cli`, `owl-cli`, `cli_tool`, `openapi`, `http`, `sparql`) definido en un concepto OKF, evaluando políticas **W3C ODRL 2.2 / DPV** (`OE3`):
- **Seguridad `OE7` y `shell=False`:** Los contratos CLI pasan parámetros tipados mediante `argv` discretos sin interpolación en shell (`sh -c`) y validan contención dentro de la raíz del bundle para binarios relativos.
- **Seguridad `OE6`:** Los contratos HTTP/OpenAPI/SPARQL validan esquema `http://` o `https://`.
- **Política `zero_microdata`:** Rechaza *fail-closed* contratos `odrl:read` para identidades no privilegiadas y habilita contratos parametrizados marcados `odrl:aggregate` ($k \ge 5$).

```bash
# Ejecutar contrato okf-cli con parámetros tipados
datamesh exec ./examples/bundles/cndc_despacho_electrico/index.md --contract okf-cli --param fecha=2026-05-01

# Ejecutar por tríada canónica
python3 -m datamesh.cli exec "censo:poblacion:index" --contract okf-cli --param anio=2024
```

---

### 1.6 `query <resource_uri> [--filter key=value] [--limit N]`
Ejecuta consultas tabulares simples en memoria sobre recursos CSV/TSV locales o remotos bajo control `zero_microdata` (`OE3`) y esquema `http(s)` (`OE6`).

```bash
datamesh query ./testdata/mock_data_elecciones.csv --filter departamento="La Paz" --limit 10
python3 -m datamesh.cli query https://example.org/sample.csv --filter partido="MAS"
```

---

### 1.7 `sql "<ANSI_SQL_QUERY>" [--engine duckdb|inmem|go]`
Ejecuta consultas **ANSI SQL completas** con DuckDB (o el subconjunto seguro en Go/InMem), referenciando tablas mediante la **tríada canónica** `"catalogo:dataset:resource"`, normalizando CSV, TSV, Parquet, JSON y `#fragment` en ZIP bajo gobernanza ODRL 2.2 / DPV (`zero_microdata`, `min_group_size: 5`).

```bash
python3 -m datamesh.cli sql "
SELECT departamento, SUM(votos_validos) AS total_votos
FROM 'bolivia:elecciones:votos'
GROUP BY departamento
ORDER BY total_votos DESC"
```

---

### 1.8 `discover <url>`
Sondea capacidades de un catálogo soberano consultando prioritariamente **`/.well-known/okf.json`** (con respaldo **`/.well-known/datamesh.json`**) y detección heurística CKAN / `llms.txt`.

```bash
datamesh discover https://datos.gob.bo
```

---

### 1.9 `harvest-ckan <url> [--query Q] [--limit N] [--out-dir DIR]`
Cosecha datasets de un portal CKAN Action API v3 y reconstruye paquetes OKF/ODKF v0.3 (`datapackage.yaml` e `index.md` con preservación en `_extras.ckan`).

```bash
datamesh harvest-ckan https://datos.gob.bo --query censo --limit 10 --out-dir ./cosecha
```

---

### 1.10 `publish`, `align`, `package-create`, `package-link`, `package-explain`
Comandos Python para ciclo de vida de paquetes y semántica:

```bash
# Publicar bundle OKF v0.3 a plataformas destino (local, portal, kaggle)
datamesh publish ./examples/bundles/air_quality_bolivia --dest ./dist/air_quality

# Extraer mapeos semánticos de un datapackage (concept_id / rdf_type / unit)
datamesh align ./examples/bundles/air_quality_bolivia/datapackage.json

# Crear datapackage.yaml infiriendo esquemas CSV/Parquet/ZIP
datamesh package-create mi-dataset --file ./datos.csv --title "Mi Dataset"

# Enlazar columna y valores categóricos a conceptos SKOS
datamesh package-link ./datapackage.yaml --resource datos --column depto --concept concepts/depto.md

# Generar documentos de concepto SKOS OKF v0.3
datamesh package-explain ./datapackage.yaml --out-dir concepts
```

---

### 1.11 `lineage [target] [--dir DIR] [--format ascii|mermaid|json] [--catalog URL]`
Inspecciona la proveniencia de datos y el grafo de derivación DAG (`sources`, `lineage.transformations`).

```bash
datamesh lineage dataset-curated --format ascii
datamesh lineage --format mermaid
```

---

### 1.12 `run <script_or_notebook> [--target TRIAD] [--param k=v] [--json]`
Ejecuta scripts Python o notebooks `.ipynb` capturando eventos JSONL en `OKF_PROVENANCE_OUT` y registrando el linaje en `metadata.db` (ADR 0032).

```bash
datamesh run ./etl_clean.py --target bolivia:censo:limpio --param anio=2024 --json
```

---

### 1.13 `mcp-serve` y `serve [--host 127.0.0.1] [--port 8000]`
- **`datamesh mcp-serve`:** Inicia el servidor Model Context Protocol (MCP) JSON-RPC 2.0 sobre `stdio`.
- **`datamesh serve`:** Inicia el servidor HTTP REST, `GET /.well-known/okf.json`, `GET /.well-known/datamesh.json`, proxy CORS anti-SSRF (`OE6`) y endpoint `/mcp`.

```bash
python3 -m datamesh.cli mcp-serve
python3 -m datamesh.cli serve --host 127.0.0.1 --port 8000
```

---

## 2. Comandos Adicionales del Binario Go Core (`okf` / `datamesh` Go)

El binario compilado desde `open-knowledge-format/src/` expone además comandos nativos de autoría, auditoría y verificación criptográfica:

- **`okf validate <target>` / `datamesh validate <target>`:** Valida reglas `PE1`–`PE5`, `OE1`–`OE7`, `RULE-01`–`RULE-12` y firmas `eddsa-jcs-2022` (`authenticity_status`).
- **`okf diff <bundle_v1> <bundle_v2>`:** Clasifica evolución de esquema según SemVer 2.0.0 (`PATCH`, `MINOR`, `MAJOR`).
- **`okf attest <concept.md> --sql <query> | --receipt <json>`:** Emite el veredicto JSON estático `AttestationVerdict` (`NormalizeSQLCanonical`).
- **`okf config` / `datamesh config`:** Imprime la configuración activa sanitizada.
