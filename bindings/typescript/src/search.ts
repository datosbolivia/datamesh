export class L3IndexingProhibitedError extends Error {
  public readonly code = "L3_INDEXING_PROHIBITED";

  constructor(message: string) {
    super(message);
    this.name = "L3IndexingProhibitedError";
  }
}

export interface SearchDocument {
  id: string;
  doc_kind?: string;
  title: string;
  content?: string;
  uri?: string;
  domain?: string;
  nature?: string;
  access_layer?: "L0" | "L1" | "L2" | "L3" | string;
  tags?: string[];
  skos_concepts?: string[];
  references?: string[];
  published_at?: string;
  metadata?: Record<string, any>;
}

export interface SearchQuery {
  query: string;
  query_by?: string[];
  doc_kinds?: string[];
  domains?: string[];
  natures?: string[];
  tags?: string[];
  allowed_layers?: string[];
  facet_by?: string[];
  limit?: number;
  offset?: number;
  typo_tolerance?: boolean;
}

export interface SearchHit {
  document: SearchDocument;
  score: number;
  highlights?: Record<string, string>;
}

export interface SearchResult {
  query: string;
  engine: string;
  total: number;
  hits: SearchHit[];
  facets: Record<string, Record<string, number>>;
  took_ms: number;
}

export interface SearchPort {
  readonly name: string;
  index(docs: SearchDocument[]): Promise<number>;
  search(query: SearchQuery | string): Promise<SearchResult>;
  delete(ids: string[]): Promise<void>;
  health(): Promise<boolean>;
}

export function normalizeSearchText(text: string): string {
  if (!text) return "";
  return String(text)
    .toLowerCase()
    .trim()
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "");
}

function editDistanceLevenshtein(a: string, b: string): number {
  if (a === b) return 0;
  if (!a.length) return b.length;
  if (!b.length) return a.length;
  let prev = Array.from({ length: b.length + 1 }, (_, j) => j);
  for (let i = 1; i <= a.length; i++) {
    const curr = [i];
    for (let j = 1; j <= b.length; j++) {
      const cost = a[i - 1] === b[j - 1] ? 0 : 1;
      curr.push(Math.min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost));
    }
    prev = curr;
  }
  return prev[b.length];
}

function validateAndNormalizeDocument(raw: SearchDocument): SearchDocument {
  const id = String(raw?.id || "").trim();
  if (!id) {
    throw new Error("SearchDocument.id cannot be empty");
  }
  const layer = String(raw.access_layer || "L0").trim().toUpperCase();
  if (!["L0", "L1", "L2", "L3"].includes(layer)) {
    throw new Error(`Unknown access_layer '${raw.access_layer}' on document '${id}'`);
  }
  if (layer === "L3") {
    throw new L3IndexingProhibitedError(
      `L3_INDEXING_PROHIBITED: document '${id}' declares access_layer=L3 and cannot be indexed into shared search engines.`
    );
  }
  return {
    ...raw,
    id,
    doc_kind: String(raw.doc_kind || "document").trim().toLowerCase() || "document",
    title: String(raw.title || ""),
    content: String(raw.content || ""),
    access_layer: layer,
    tags: Array.isArray(raw.tags) ? raw.tags.map(String) : [],
    skos_concepts: Array.isArray(raw.skos_concepts) ? raw.skos_concepts.map(String) : [],
    references: Array.isArray(raw.references) ? raw.references.map(String) : [],
  };
}

function normalizeQuery(input: SearchQuery | string): Required<SearchQuery> {
  const q: SearchQuery = typeof input === "string" ? { query: input } : input;
  const rawLayers = Array.isArray(q.allowed_layers) && q.allowed_layers.length > 0 ? q.allowed_layers : ["L0"];
  const cleanLayers = rawLayers
    .map((l) => String(l).trim().toUpperCase())
    .filter((l) => l && l !== "L3");
  return {
    query: q.query ?? "*",
    query_by: q.query_by && q.query_by.length > 0 ? q.query_by : ["title", "content", "tags", "skos_concepts", "domain"],
    doc_kinds: q.doc_kinds || [],
    domains: q.domains || [],
    natures: q.natures || [],
    tags: q.tags || [],
    allowed_layers: cleanLayers.length > 0 ? cleanLayers : ["L0"],
    facet_by: q.facet_by || [],
    limit: q.limit && q.limit > 0 ? Math.min(q.limit, 200) : 20,
    offset: q.offset && q.offset > 0 ? q.offset : 0,
    typo_tolerance: q.typo_tolerance !== undefined ? q.typo_tolerance : true,
  };
}

function scoreField(tok: string, text: string | undefined, weight: number, typo: boolean): number {
  const norm = normalizeSearchText(text || "");
  if (!norm) return 0;
  if (norm.includes(tok)) return weight;
  if (!typo || tok.length < 4) return 0;
  for (const word of norm.split(/[^a-z0-9]+/)) {
    if (word.length >= 4 && Math.abs(word.length - tok.length) <= 1 && editDistanceLevenshtein(tok, word) <= 1) {
      return weight * 0.6;
    }
  }
  return 0;
}

export class InMemSearchAdapter implements SearchPort {
  public readonly name = "inmem";
  private readonly docs = new Map<string, SearchDocument>();

  async health(): Promise<boolean> {
    return true;
  }

  async index(docs: SearchDocument[]): Promise<number> {
    const validated = docs.map(validateAndNormalizeDocument);
    for (const d of validated) {
      this.docs.set(d.id, d);
    }
    return validated.length;
  }

  async delete(ids: string[]): Promise<void> {
    for (const id of ids) {
      this.docs.delete(String(id).trim());
    }
  }

  async search(rawQuery: SearchQuery | string): Promise<SearchResult> {
    const t0 = Date.now();
    const q = normalizeQuery(rawQuery);
    const qStr = q.query.trim();
    const matchAll = qStr === "" || qStr === "*";
    const tokens = matchAll ? [] : normalizeSearchText(qStr).split(/\s+/).filter(Boolean);
    const fields = new Set(q.query_by.map((f) => f.trim().toLowerCase()));

    const allowedLayers = new Set(q.allowed_layers.map(normalizeSearchText));
    const docKinds = new Set(q.doc_kinds.map(normalizeSearchText));
    const domains = new Set(q.domains.map(normalizeSearchText));
    const natures = new Set(q.natures.map(normalizeSearchText));
    const filterTags = new Set(q.tags.map(normalizeSearchText));

    const facets: Record<string, Record<string, number>> = {};
    const hits: SearchHit[] = [];

    for (const doc of this.docs.values()) {
      if (!allowedLayers.has(normalizeSearchText(doc.access_layer || "L0"))) continue;
      if (docKinds.size > 0 && !docKinds.has(normalizeSearchText(doc.doc_kind || ""))) continue;
      if (domains.size > 0 && !domains.has(normalizeSearchText(doc.domain || ""))) continue;
      if (natures.size > 0 && !natures.has(normalizeSearchText(doc.nature || ""))) continue;
      if (filterTags.size > 0) {
        const docTags = (doc.tags || []).map(normalizeSearchText);
        if (!docTags.some((t) => filterTags.has(t))) continue;
      }

      let score = 1;
      if (!matchAll) {
        score = 0;
        const tagsJoined = (doc.tags || []).join(" ");
        const skosJoined = (doc.skos_concepts || []).join(" ");
        const refsJoined = (doc.references || []).join(" ");
        let ok = true;
        for (const tok of tokens) {
          let tokScore = 0;
          if (fields.has("title")) tokScore += scoreField(tok, doc.title, 3, q.typo_tolerance);
          if (fields.has("tags")) tokScore += scoreField(tok, tagsJoined, 2, q.typo_tolerance);
          if (fields.has("skos_concepts")) tokScore += scoreField(tok, skosJoined, 2, q.typo_tolerance);
          if (fields.has("domain")) tokScore += scoreField(tok, doc.domain, 1.5, q.typo_tolerance);
          if (fields.has("content")) tokScore += scoreField(tok, doc.content, 1, q.typo_tolerance);
          if (fields.has("references")) tokScore += scoreField(tok, refsJoined, 1, q.typo_tolerance);
          if (tokScore <= 0) {
            ok = false;
            break;
          }
          score += tokScore;
        }
        if (!ok) continue;
      }

      for (const f of q.facet_by) {
        const key = f.trim().toLowerCase();
        facets[key] = facets[key] || {};
        if (key === "tags" || key === "skos_concepts") {
          for (const val of (doc[key] || []) as string[]) {
            if (val) facets[key][val] = (facets[key][val] || 0) + 1;
          }
        } else {
          const val = String((doc as any)[key] || "");
          if (val) facets[key][val] = (facets[key][val] || 0) + 1;
        }
      }

      hits.push({
        document: doc,
        score,
        highlights: {
          ...(doc.title ? { title: doc.title } : {}),
          ...(doc.content ? { content: doc.content.slice(0, 180) } : {}),
        },
      });
    }

    hits.sort((a, b) => (b.score !== a.score ? b.score - a.score : a.document.id.localeCompare(b.document.id)));
    return {
      query: q.query,
      engine: this.name,
      total: hits.length,
      hits: hits.slice(q.offset, q.offset + q.limit),
      facets,
      took_ms: Date.now() - t0,
    };
  }
}

export interface TypesenseSearchConfig {
  baseUrl: string;
  apiKey: string;
  collection?: string;
  fetchFn?: typeof globalThis.fetch;
}

export class TypesenseSearchAdapter implements SearchPort {
  public readonly name = "typesense";
  private readonly baseUrl: string;
  private readonly apiKey: string;
  private readonly collection: string;
  private readonly fetchFn: typeof globalThis.fetch;

  constructor(config: TypesenseSearchConfig) {
    const raw = String(config.baseUrl || "").trim().replace(/\/+$/, "");
    let parsed: URL;
    try {
      parsed = new URL(raw);
    } catch {
      throw new Error(`OE6-INVALID-SCHEME: invalid Typesense URL '${config.baseUrl}'`);
    }
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      throw new Error(`OE6-INVALID-SCHEME: Typesense baseUrl must be http:// or https://`);
    }
    this.baseUrl = raw;
    this.apiKey = String(config.apiKey || "").trim();
    this.collection = (config.collection || "okf_knowledge").trim();
    this.fetchFn = config.fetchFn || globalThis.fetch.bind(globalThis);
  }

  private headers(contentType?: string): Record<string, string> {
    const h: Record<string, string> = {};
    if (this.apiKey) h["X-TYPESENSE-API-KEY"] = this.apiKey;
    if (contentType) h["Content-Type"] = contentType;
    return h;
  }

  async ensureCollection(): Promise<void> {
    const schema = {
      name: this.collection,
      fields: [
        { name: "id", type: "string" },
        { name: "doc_kind", type: "string", facet: true },
        { name: "title", type: "string" },
        { name: "content", type: "string" },
        { name: "uri", type: "string", optional: true },
        { name: "domain", type: "string", facet: true, optional: true },
        { name: "nature", type: "string", facet: true, optional: true },
        { name: "access_layer", type: "string", facet: true },
        { name: "tags", type: "string[]", facet: true, optional: true },
        { name: "skos_concepts", type: "string[]", facet: true, optional: true },
        { name: "references", type: "string[]", optional: true },
        { name: "published_at", type: "string", optional: true },
      ],
    };
    const res = await this.fetchFn(`${this.baseUrl}/collections`, {
      method: "POST",
      headers: this.headers("application/json"),
      body: JSON.stringify(schema),
    });
    if (!res.ok && res.status !== 409) {
      throw new Error(`Typesense ensureCollection failed (HTTP ${res.status})`);
    }
  }

  async health(): Promise<boolean> {
    try {
      const res = await this.fetchFn(`${this.baseUrl}/health`, {
        method: "GET",
        headers: this.headers(),
      });
      if (!res.ok) return false;
      const body = (await res.json()) as { ok?: boolean };
      return body.ok !== false;
    } catch {
      return false;
    }
  }

  async index(docs: SearchDocument[]): Promise<number> {
    const validated = docs.map(validateAndNormalizeDocument);
    if (validated.length === 0) return 0;
    const ndjson = validated.map((d) => JSON.stringify(d)).join("\n");
    const col = encodeURIComponent(this.collection);
    const res = await this.fetchFn(`${this.baseUrl}/collections/${col}/documents/import?action=upsert`, {
      method: "POST",
      headers: this.headers("text/plain"),
      body: ndjson,
    });
    if (!res.ok) {
      throw new Error(`Typesense import failed (HTTP ${res.status})`);
    }
    return validated.length;
  }

  async search(rawQuery: SearchQuery | string): Promise<SearchResult> {
    const q = normalizeQuery(rawQuery);
    const filters = [`access_layer:=[${q.allowed_layers.join(",")}]`];
    if (q.doc_kinds.length > 0) filters.push(`doc_kind:=[${q.doc_kinds.join(",")}]`);
    if (q.domains.length > 0) filters.push(`domain:=[${q.domains.join(",")}]`);
    if (q.natures.length > 0) filters.push(`nature:=[${q.natures.join(",")}]`);
    if (q.tags.length > 0) filters.push(`tags:=[${q.tags.join(",")}]`);

    const params = new URLSearchParams({
      q: q.query.trim() || "*",
      query_by: q.query_by.join(","),
      filter_by: filters.join(" && "),
      per_page: String(q.limit),
      page: String(Math.floor(q.offset / q.limit) + 1),
      num_typos: q.typo_tolerance ? "2" : "0",
    });
    if (q.facet_by.length > 0) params.set("facet_by", q.facet_by.join(","));

    const col = encodeURIComponent(this.collection);
    const res = await this.fetchFn(`${this.baseUrl}/collections/${col}/documents/search?${params.toString()}`, {
      method: "GET",
      headers: this.headers(),
    });
    if (!res.ok) {
      throw new Error(`Typesense search failed (HTTP ${res.status})`);
    }
    const payload = (await res.json()) as any;
    const facets: Record<string, Record<string, number>> = {};
    for (const fc of payload.facet_counts || []) {
      const counts: Record<string, number> = {};
      for (const c of fc.counts || []) {
        counts[String(c.value || "")] = Number(c.count || 0);
      }
      facets[String(fc.field_name || "")] = counts;
    }
    const hits: SearchHit[] = (payload.hits || []).map((h: any) => {
      const hl: Record<string, string> = {};
      for (const [k, v] of Object.entries<any>(h.highlight || {})) {
        if (v?.snippet) hl[k] = String(v.snippet);
      }
      return {
        document: h.document as SearchDocument,
        score: Number(h.text_match || 0),
        highlights: hl,
      };
    });
    return {
      query: q.query,
      engine: this.name,
      total: Number(payload.found ?? hits.length),
      hits,
      facets,
      took_ms: Number(payload.search_time_ms || 0),
    };
  }

  async delete(ids: string[]): Promise<void> {
    const col = encodeURIComponent(this.collection);
    for (const id of ids) {
      const clean = String(id).trim();
      if (!clean) continue;
      const res = await this.fetchFn(
        `${this.baseUrl}/collections/${col}/documents/${encodeURIComponent(clean)}`,
        { method: "DELETE", headers: this.headers() }
      );
      if (!res.ok && res.status !== 404) {
        throw new Error(`Typesense delete failed (HTTP ${res.status})`);
      }
    }
  }
}
