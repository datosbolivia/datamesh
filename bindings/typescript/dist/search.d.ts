export declare class L3IndexingProhibitedError extends Error {
    readonly code = "L3_INDEXING_PROHIBITED";
    constructor(message: string);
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
export declare function normalizeSearchText(text: string): string;
export declare class InMemSearchAdapter implements SearchPort {
    readonly name = "inmem";
    private readonly docs;
    health(): Promise<boolean>;
    index(docs: SearchDocument[]): Promise<number>;
    delete(ids: string[]): Promise<void>;
    search(rawQuery: SearchQuery | string): Promise<SearchResult>;
}
export interface TypesenseSearchConfig {
    baseUrl: string;
    apiKey: string;
    collection?: string;
    fetchFn?: typeof globalThis.fetch;
}
export declare class TypesenseSearchAdapter implements SearchPort {
    readonly name = "typesense";
    private readonly baseUrl;
    private readonly apiKey;
    private readonly collection;
    private readonly fetchFn;
    constructor(config: TypesenseSearchConfig);
    private headers;
    ensureCollection(): Promise<void>;
    health(): Promise<boolean>;
    index(docs: SearchDocument[]): Promise<number>;
    search(rawQuery: SearchQuery | string): Promise<SearchResult>;
    delete(ids: string[]): Promise<void>;
}
