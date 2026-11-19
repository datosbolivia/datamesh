import test from "node:test";
import assert from "node:assert/strict";
import {
  OKF_IMPLICIT_CONTEXT,
  CANONICAL_ENDPOINTS,
  DataMeshClient,
  PolicyViolationError,
  evaluatePolicyAccess,
  normalizeW3CFrontmatter,
  translateManifest,
  translateManifestSync,
  validateRemoteUrlScheme,
} from "../dist/index.js";

test("exports OKF v0.3 constants and endpoints", () => {
  assert.equal(OKF_IMPLICIT_CONTEXT, "https://openknowledgeformat.org/ns/v0.3.jsonld");
  assert.equal(CANONICAL_ENDPOINTS.WELL_KNOWN_OKF, "/.well-known/okf.json");
  assert.equal(CANONICAL_ENDPOINTS.WELL_KNOWN_DATAMESH, "/.well-known/datamesh.json");
});

test("normalizes W3C YAML-LD CURIE keys preserving unknown custom keys", () => {
  const normalized = normalizeW3CFrontmatter({
    "@context": OKF_IMPLICIT_CONTEXT,
    "@type": "dcat:Dataset",
    "dcterms:title": "Catálogo Hidrológico",
    "dcterms:description": "Series oficiales",
    "dcterms:license": "CC-BY-4.0",
    "prov:wasDerivedFrom": ["https://senamhi.gob.bo/raw.csv"],
    "odrl:hasPolicy": { profile: "zero_microdata", min_group_size: 5 },
    "dqv:hasQualityMeasurement": { status: "verified", completeness: 0.99 },
    "dcat:keyword": ["agua", "hidrologia"],
    custom_producer_key: "preserved_value",
  });

  assert.equal(normalized["@context"], undefined);
  assert.equal(normalized.type, "dcat:Dataset");
  assert.equal(normalized.title, "Catálogo Hidrológico");
  assert.equal(normalized.description, "Series oficiales");
  assert.equal(normalized.license, "CC-BY-4.0");
  assert.deepEqual(normalized.sources, ["https://senamhi.gob.bo/raw.csv"]);
  assert.deepEqual(normalized.policy, { profile: "zero_microdata", min_group_size: 5 });
  assert.deepEqual(normalized.quality, { status: "verified", completeness: 0.99 });
  assert.deepEqual(normalized.tags, ["agua", "hidrologia"]);
  assert.equal(normalized.custom_producer_key, "preserved_value");
});

test("bijective translation across ckan -> okf -> dcat -> ckan preserves _extras", async () => {
  const ckanInput = JSON.stringify({
    name: "censo-2024",
    title: "Censo de Población 2024",
    description: "Resultados oficiales INE",
    license_id: "CC-BY-4.0",
    private: false,
    organization_id: "ine-bolivia",
    maintainer_email: "datos@ine.gob.bo",
    keywords: ["demografia", "censo"],
    resources: [
      { name: "poblacion", url: "https://ine.gob.bo/pob.parquet", format: "PARQUET", bytes: 4096 },
    ],
  });

  const okfMd = translateManifestSync(ckanInput, "okf", "ckan");
  assert.match(okfMd, /_extras:/);
  assert.match(okfMd, /organization_id: ine-bolivia/);

  const dcatJson = await translateManifest(okfMd, "dcat", "okf");
  const dcatObj = JSON.parse(dcatJson);
  assert.equal(dcatObj["@type"], "dcat:Dataset");
  assert.equal(dcatObj._extras?.ckan?.organization_id, "ine-bolivia");

  const ckanRoundTrip = JSON.parse(translateManifestSync(dcatJson, "ckan", "dcat"));
  assert.equal(ckanRoundTrip.organization_id, "ine-bolivia");
  assert.equal(ckanRoundTrip.maintainer_email, "datos@ine.gob.bo");
  assert.equal(ckanRoundTrip.private, false);

  const dpJson = JSON.parse(translateManifestSync(okfMd, "datapackage", "okf"));
  assert.equal(dpJson.custom?._extras?.ckan?.organization_id, "ine-bolivia");

  const schemaJson = JSON.parse(translateManifestSync(okfMd, "schema-org", "okf"));
  assert.equal(schemaJson["@type"], "Dataset");
  assert.equal(schemaJson._extras?.ckan?.organization_id, "ine-bolivia");
});

test("bijective translation STAC <-> OKF preserves geospatial nature and extension props", () => {
  const stacInput = JSON.stringify({
    stac_version: "1.0.0",
    type: "Feature",
    id: "sentinel2-lapaz",
    bbox: [-68.2, -16.6, -68.0, -16.4],
    properties: {
      title: "Sentinel-2 La Paz",
      datetime: "2026-05-01T12:00:00Z",
      "eo:cloud_cover": 8.5,
      "proj:epsg": 32719,
    },
    assets: {
      visual: { href: "https://geo.gob.bo/s2.tif", type: "image/tiff" },
    },
  });

  const okfMd = translateManifestSync(stacInput, "okf", "auto");
  assert.match(okfMd, /nature: geospatial/);
  const stacRoundTrip = JSON.parse(translateManifestSync(okfMd, "stac", "okf"));
  assert.equal(stacRoundTrip.properties["eo:cloud_cover"], 8.5);
  assert.equal(stacRoundTrip.properties["proj:epsg"], 32719);
});

test("translateManifest delegates to globalThis.OKF.translate when WASM runtime is loaded", async () => {
  const prevOKF = globalThis.OKF;
  try {
    globalThis.OKF = {
      translate: async (content, targetFormat, sourceFormat) =>
        `wasm:${sourceFormat}->${targetFormat}:${content.length}`,
    };
    const out = await translateManifest("{}", "dcat", "ckan");
    assert.equal(out, "wasm:ckan->dcat:2");
  } finally {
    if (prevOKF === undefined) delete globalThis.OKF;
    else globalThis.OKF = prevOKF;
  }
});

test("OE6 blocks file://, ftp://, gopher:// schemes and allows http(s):// and bare triads", () => {
  assert.doesNotThrow(() => validateRemoteUrlScheme("https://datosbolivia.org/llms.txt"));
  assert.doesNotThrow(() => validateRemoteUrlScheme("http://localhost:8000/llms.txt"));
  assert.doesNotThrow(() => validateRemoteUrlScheme("bolivia:censo:votos", { allowSovereignTriad: true }));
  assert.throws(() => validateRemoteUrlScheme("file:///etc/passwd"), /OE6-INVALID-SCHEME/);
  assert.throws(() => validateRemoteUrlScheme("ftp://example.com/data.csv"), /OE6-INVALID-SCHEME/);
  assert.throws(() => validateRemoteUrlScheme("gopher://example.com/1"), /OE6-INVALID-SCHEME/);
});

test("OE3 enforces zero_microdata min_group_size >= 5 and blocks raw reads fail-closed", async () => {
  const client = new DataMeshClient({ engine: "in-memory" });
  const table = {
    columns: ["departamento", "salario"],
    rows: [
      ["La Paz", "100"],
      ["La Paz", "200"],
      ["La Paz", "300"],
      ["La Paz", "400"],
      ["La Paz", "500"],
      ["Oruro", "150"],
    ],
    policy: "zero_microdata",
  };

  assert.throws(
    () => client.queryTable(table, {}),
    (err) => err instanceof PolicyViolationError && /OE3-POLICY-VIOLATION/.test(err.message)
  );

  await assert.rejects(
    () => client.sql("SELECT * FROM resource", table),
    PolicyViolationError
  );
  await assert.rejects(
    () => client.sql("SELECT departamento, COUNT(*) FROM resource GROUP BY departamento", table),
    PolicyViolationError
  );
  await assert.rejects(
    () => client.sql("SELECT departamento, COUNT(*) FROM resource GROUP BY departamento HAVING COUNT(*) >= 3", table),
    PolicyViolationError
  );
  await assert.rejects(
    () => client.sql("SELECT departamento, COUNT(*) FROM resource GROUP BY departamento HAVING COUNT(*) >= 5 OR 1=1", table),
    PolicyViolationError
  );
  await assert.rejects(
    () => client.sql("SELECT * FROM resource WHERE departamento = 'COUNT(*) GROUP BY x HAVING COUNT(*) >= 5'", table),
    PolicyViolationError
  );

  const aggRes = await client.sql(
    "SELECT departamento, COUNT(*) AS n FROM resource GROUP BY departamento HAVING COUNT(*) >= 5",
    table
  );
  assert.deepEqual(aggRes.columns, ["departamento", "n"]);
  assert.deepEqual(aggRes.rows, [["La Paz", "5"]]);

  const evalSmall = evaluatePolicyAccess({ profile: "zero_microdata", min_group_size: 2 });
  assert.equal(evalSmall.allowed, false);
  assert.equal(evalSmall.min_group_size, 5);
});

test("discoverWellKnown probes /.well-known/okf.json first with fallback to /.well-known/datamesh.json", async () => {
  const origFetch = globalThis.fetch;
  const requested = [];
  try {
    globalThis.fetch = async (url) => {
      const sUrl = String(url);
      requested.push(sUrl);
      if (sUrl.endsWith("/.well-known/okf.json")) {
        return new Response("Not Found", { status: 404 });
      }
      if (sUrl.endsWith("/.well-known/datamesh.json")) {
        return new Response(
          JSON.stringify({
            schema_version: "0.3.0",
            "@context": OKF_IMPLICIT_CONTEXT,
            catalog: { name: "fallback", type: "okf", catalog_url: "https://node.example/llms.txt" },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response("Not Found", { status: 404 });
    };

    const client = new DataMeshClient();
    const wk = await client.discoverWellKnown("https://node.example/llms.txt");
    assert.equal(requested[0], "https://node.example/.well-known/okf.json");
    assert.equal(requested[1], "https://node.example/.well-known/datamesh.json");
    assert.equal(wk?.schema_version, "0.3.0");
  } finally {
    globalThis.fetch = origFetch;
  }
});
