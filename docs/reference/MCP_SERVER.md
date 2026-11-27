# Especificación del Servidor Model Context Protocol (MCP) para Agentes de IA

El módulo [`datamesh.mcp_server`](../../bindings/python/datamesh/mcp_server.py) (vía `datamesh mcp-serve` / `datamesh serve` en `ThreadingHTTPServer`) y la pasarela HTTP/MCP de Go Core (`okf serve`) implementan **Model Context Protocol (MCP) `2025-03-26`** mediante transporte `stdio` y **Streamable HTTP `/mcp`** (`Mcp-Session-Id`, `GET /mcp` SSE, `DELETE /mcp` `204`, validación de `Origin`, `ping -> {}`).

Permite que cualquier agente o asistente de IA descubra, inspeccione, traduzca, consulte y ejecute contratos gobernados sobre productos de datos **OKF / ODKF v0.4 (`v0.4.1`)** sin alucinaciones y bajo políticas **W3C ODRL 2.2 / DPV** y aislamiento de contexto **RFC-0002** (`okf.context_isolation` en `L3`, `_meta.okf_conformant_request` / `_meta.okf_policy_challenge` / `_meta.okf_receipt`).

---

## 1. Configuración del Servidor en Agentes

### Configuración en Claude Desktop o Cursor (`claude_desktop_config.json`):
```json
{
  "mcpServers": {
    "datamesh": {
      "command": "python3",
      "args": ["-m", "datamesh.cli", "mcp-serve"],
      "env": {
        "DATAMESH_CATALOGS": "https://datosbolivia.github.io/llms.txt,https://custom-portal.org/llms.txt"
      }
    }
  }
}
```

---

## 2. Herramientas Expuestas (Tools Catalog)

### 2.1 Descubrimiento, Consulta y Grafo Semántico

| Nombre de Herramienta | Parámetros | Descripción |
|---|---|---|
| `datamesh_discover_catalogs` | `catalog_url` *(opcional)* | Descubre y lista Data Products a través de los catálogos soberanos federados o una URL específica (`llms.txt`). |
| `datamesh_search_catalog` | `keyword` *(requerido)*, `catalog_url` *(opcional)* | Busca Data Products por palabra clave (multi-token, insensible a tildes) en título, descripción o dominio. |
| `datamesh_resolve_context` | `query` *(requerido)*, `catalog_url` *(opcional)* | Sintetiza un Mapa de Contexto Semántico de 4 secciones (SKOS/OWL, tríadas SQL, OpenAPI/CLI y sugerencia de `JOIN`). |
| `datamesh_get_dataproduct` | `uri` *(requerido)*, `include_code_blocks` *(opcional)*, `insecure` *(opcional)* | Resuelve y devuelve el manifiesto W3C YAML-LD **OKF v0.3**, tabla de contrato sintetizada, dimensiones y linaje. |
| `datamesh_read_concept_body` | `uri` *(requerido)*, `include_code_blocks` *(opcional)* | Lee el cuerpo Markdown operacional y contratos sintetizados de un concepto o dataset. |
| `datamesh_get_knowledge_graph` | `catalog_url` *(opcional)* | Extrae el Grafo de Conocimiento Semántico Universal (`dataset`, `resource`, `service`, `cli_tool`, `concept`). |
| `datamesh_query_resource` | `resource_uri` *(requerido)*, `filters` *(opcional)*, `limit` *(opcional)*, `insecure` *(opcional)* | Ejecuta consultas tabulares sobre CSV/TSV aplicando `OE6` (`http(s)`) y bloqueo `zero_microdata` (`OE3`). |
| `datamesh_sql_query` *(alias `query_sql`)* | `sql_query` *(requerido)*, `insecure` *(opcional)* | Ejecuta ANSI SQL con DuckDB usando tríadas `"catalogo:dataset:resource"` bajo gobernanza ODRL 2.2 (`min_group_size: 5`). |
| `read_resource` | `uri` *(requerido)*, `insecure` *(opcional)* | Recupera un recurso remoto `http(s)` o tríada aplicando guardias anti-SSRF (`OE6`) y extracción segura `#fragment` (`OE7`). |
| `datamesh_discover_endpoint` | `url` *(requerido)* | Sondea **`/.well-known/okf.json`** primero, con respaldo `/.well-known/datamesh.json`, CKAN y `llms.txt`. |
| `datamesh_get_lineage` | `dataset_id` *(opcional)*, `catalog_url` *(opcional)* | Inspecciona proveniencia aguas arriba/abajo y grafo DAG de transformaciones. |
| `datamesh_handshake` | `did`, `public_key`, `challenge`, `signature`, `dataset_policy` *(opcionales)* | Valida identidad OpenSSH / `did:github` / `did:key` (`eddsa-jcs-2022`) y retorna `EffectivePolicyProfile` ODRL 2.2/DPV. |

### 2.2 Traducción Biyectiva y Despacho de Contratos (OKF / ODKF v0.3)

| Nombre de Herramienta | Parámetros | Descripción |
|---|---|---|
| **`okf_translate_manifest`** | `content` *(requerido)*, `target_format` *(requerido)*, `source_format` *(opcional, default `"auto"`)* | Traduce biyectivamente manifiestos entre `okf`, `dcat` (W3C JSON-LD), `ckan`, `datapackage`, `stac` y `schema-org` preservando atributos no mapeados en `_extras`. |
| **`okf_execute_contract`** | `target` *(requerido)*, `contract_name` *(opcional)*, `params` *(opcional, objeto clave-valor)* | Ejecuta un contrato declarativo multimodal (`okf-cli`, `owl-cli`, `openapi`, `http`, `sparql`) validando tipos de entrada, contención `OE7` (`shell=False`), esquema `OE6` y política ODRL `zero_microdata` (`odrl:read` vs `odrl:aggregate`). |

> [!NOTE]
> El servidor HTTP/MCP de Go (`okf serve -bundle <dir>`) proyecta además dinámicamente cada contrato y `Attested Computation` del bundle como herramientas tipadas **`okf_exec_<slug>`** dentro de `tools/list`.

---

## 3. Guardrails Antialucinación y Seguridad Embebidos

El servidor MCP inyecta instrucciones normativas en `initialize` para forzar 5 guardrails inquebrantables:

1. **Fundamentación Estricta:** Responder únicamente con los datos contenidos en `rows` o `data` del resultado de la herramienta. Jamás inventar números, fechas o columnas.
2. **Cita Obligatoria de Procedencia:** Citar siempre la tríada canónica (`catalogo:dataset:resource`).
3. **Transparencia ante Nulos:** Si una consulta devuelve 0 filas o `NULL`, declarar explícitamente que no se encontraron registros coincidentes.
4. **Verificación de Esquema:** Comprobar nombres de columnas con `datamesh_get_dataproduct` o `LIMIT 1` antes de construir consultas SQL complejas.
5. **Separación de Hechos vs. Hipótesis:** Distinguir claramente los registros obtenidos de las interpretaciones.

Adicionalmente, las herramientas respetan **enfoque fail-closed** ante violaciones de política `zero_microdata` (`OE3` / HTTP `403`), rechazan URIs no `http(s)` y rutas locales arbitrarias (`OE6` / anti-SSRF), y jamás confían en identidades JSON autodeclaradas.

---

## 4. Plantillas de Prompts para Agentes (`prompts`)

- **`grounded_sql_analysis`**: Exige verificar el esquema antes de ejecutar SQL y basar la conclusión estrictamente en los registros obtenidos.
- **`dataset_provenance_audit`**: Realiza una auditoría de integridad, contratos sintácticos, dimensiones y presencia de valores nulos.

---

## 5. Ejemplos de Interacción JSON-RPC 2.0

### 5.1 Inicialización (`2025-03-26`):
```json
--> {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"capabilities": {"experimental": {"okf": {"context_isolation": true}}}}}
<-- {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-03-26", "serverInfo": {"name": "okf-sovereign-server", "version": "0.4.1"}, "capabilities": {"tools": {}, "experimental": {"okf": {"context_isolation": true}}}}}
```

### 5.2 Invocación de Traducción Biyectiva (`okf_translate_manifest`):
```json
--> {
  "jsonrpc": "2.0",
  "id": 2,
  "method": "tools/call",
  "params": {
    "name": "okf_translate_manifest",
    "arguments": {
      "content": "---\ntype: dcat:Dataset\ntitle: Calidad del Aire\n_extras:\n  ckan:\n    organization_id: datos-bolivia\n---\n",
      "source_format": "okf",
      "target_format": "dcat"
    }
  }
}
```

### 5.3 Invocación de Despacho de Contrato (`okf_execute_contract`):
```json
--> {
  "jsonrpc": "2.0",
  "id": 3,
  "method": "tools/call",
  "params": {
    "name": "okf_execute_contract",
    "arguments": {
      "target": "censo:poblacion:index",
      "contract_name": "okf-cli",
      "params": {
        "departamento": "La Paz"
      }
    }
  }
}
```
