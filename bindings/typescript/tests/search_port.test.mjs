import assert from "node:assert/strict";
import test from "node:test";
import {
  InMemSearchAdapter,
  L3IndexingProhibitedError,
  TypesenseSearchAdapter,
} from "../dist/index.js";

test("InMemSearchAdapter indexes laws/news/KG, folds Spanish accents, tolerates typos, and blocks L3", async () => {
  const adapter = new InMemSearchAdapter();
  await assert.rejects(
    () => adapter.index([{ id: "l3-secret", title: "Nominal L3", access_layer: "L3" }]),
    L3IndexingProhibitedError
  );

  const count = await adapter.index([
    {
      id: "ley-164",
      doc_kind: "law",
      title: "Ley N.° 164 de Firma Digital",
      content: "Respaldada por la Constitución Política del Estado.",
      domain: "Legal",
      access_layer: "L0",
      tags: ["firmadigital", "adsib"],
    },
    {
      id: "informe-l2",
      doc_kind: "document",
      title: "Auditoría Constitución L2",
      content: "Solo LoA-2",
      domain: "Legal",
      access_layer: "L2",
    },
  ]);
  assert.equal(count, 2);

  // Default L0 hides L2 document
  const res = await adapter.search({ query: "constitucion", facet_by: ["doc_kind"] });
  assert.equal(res.total, 1);
  assert.equal(res.hits[0].document.id, "ley-164");
  assert.equal(res.facets.doc_kind.law, 1);

  // Typo tolerance
  const typo = await adapter.search("firmadigitl");
  assert.equal(typo.total, 1);
});

test("TypesenseSearchAdapter sends REST v1 requests and rejects L3 before network call", async () => {
  const calls = [];
  const mockFetch = async (url, init = {}) => {
    calls.push({ url: String(url), method: init.method || "GET", headers: init.headers || {}, body: init.body });
    if (String(url).endsWith("/health")) {
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    }
    if (String(url).includes("/documents/search")) {
      return new Response(
        JSON.stringify({
          found: 1,
          search_time_ms: 4,
          hits: [{ document: { id: "ley-164", doc_kind: "law", title: "Ley 164", access_layer: "L0" }, text_match: 77 }],
          facet_counts: [{ field_name: "doc_kind", counts: [{ value: "law", count: 1 }] }],
        }),
        { status: 200 }
      );
    }
    return new Response(JSON.stringify({ success: true }), { status: 200 });
  };

  const ts = new TypesenseSearchAdapter({
    baseUrl: "http://localhost:8108",
    apiKey: "ts-test-key",
    fetchFn: mockFetch,
  });

  await assert.rejects(
    () => ts.index([{ id: "l3", title: "Secret", access_layer: "L3" }]),
    L3IndexingProhibitedError
  );
  assert.equal(calls.length, 0);

  assert.equal(await ts.health(), true);
  assert.equal(calls[0].headers["X-TYPESENSE-API-KEY"], "ts-test-key");

  await ts.index([{ id: "ley-164", doc_kind: "law", title: "Ley 164", content: "AGETIC", access_layer: "L0" }]);
  const res = await ts.search({ query: "ley", doc_kinds: ["law"], facet_by: ["doc_kind"] });
  assert.equal(res.engine, "typesense");
  assert.equal(res.total, 1);
  assert.equal(res.facets.doc_kind.law, 1);
  assert.ok(decodeURIComponent(calls[2].url).includes("access_layer:=[L0]"));
});
