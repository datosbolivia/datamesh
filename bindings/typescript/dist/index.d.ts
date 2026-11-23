export declare const OKF_IMPLICIT_CONTEXT = "urn:okf:ns:v0.4";
export declare const OKF_LOCAL_CONTEXT_PATH = "/.well-known/okf-context.jsonld";
export type AuthenticityStatus = "unsigned" | "self-signed" | "trusted-signer" | "invalid";
export type ResourceNature = "tabular" | "multidimensional" | "geospatial" | "document" | "graph" | "service_api" | "model";
export interface ResourceTriad {
    catalog?: string;
    dataset: string;
    resource: string;
    fragment?: string;
}
export interface ValueLabelConceptEntry {
    raw_value: string;
    concept_id: string;
    pref_label?: string;
    alt_labels?: string[];
    notation?: string;
    exact_match?: string[];
    close_match?: string[];
    broader?: string[];
    related?: string[];
}
export interface ConceptNodeSKOS {
    concept_id: string;
    pref_label?: string;
    alt_labels?: string[];
    notation?: string;
    skos?: string[];
    exact_match?: string[];
    close_match?: string[];
    broader?: string[];
}
export interface ConceptCorrespondence {
    source_value: string;
    source_concept_id: string;
    target_value: string;
    target_concept_id: string;
    shared_anchor_uri: string;
    match_predicate: string;
}
export interface PolicySpec {
    type?: string;
    profile?: string;
    min_group_size?: number;
    path?: string;
    ref?: string;
    rules?: Array<Record<string, any>>;
    inline?: Record<string, any>;
}
export interface PolicyEvaluationResult {
    allowed: boolean;
    policy: string;
    reason?: string;
    aggregate_only: boolean;
    min_group_size: number;
    requires_signature?: boolean;
}
export declare class PolicyViolationError extends Error {
    readonly code: string;
    readonly policy: string;
    constructor(message: string, policy?: string, code?: string);
}
export interface SemanticFieldMapping {
    field_name: string;
    concept_id?: string;
    concept_ref?: string;
    rdf_type?: string;
    unit?: string;
    aggregation_behavior?: string;
    value_mapping?: Record<string, string>;
    value_labels?: ValueLabelConceptEntry[];
}
export interface Signature {
    signer?: string;
    scheme?: string;
    public_key?: string;
    key_id?: string;
    algorithm?: string;
    signature: string;
    signed_at?: string;
}
export interface WellKnownDiscovery {
    schema_version?: string;
    "@context"?: string;
    catalog?: {
        name?: string;
        title?: string;
        description?: string;
        type?: string;
        catalog_url?: string;
        api_endpoint?: string;
        version?: string;
        maintainer?: string;
    };
    auth?: {
        type?: string;
        required?: boolean;
        [key: string]: any;
    };
    capabilities?: Record<string, boolean>;
    [key: string]: any;
}
export interface AttestationVerdict {
    verdict: "verified" | "refuted" | "error";
    canonical_query_hash?: string;
    checked_at: string;
    reason?: string;
}
export interface CatalogEntry {
    title: string;
    uri: string;
    resolved_url: string;
    description: string;
    domain: string;
    resources?: string[];
    catalog_source?: string;
}
export interface Catalog {
    title: string;
    description: string;
    source_url?: string;
    source_catalogs?: string[];
    entries: CatalogEntry[];
}
export interface ResourceField {
    name: string;
    type: string;
    description?: string;
    format?: string;
    constraints?: Record<string, any>;
    concept?: string;
    value_mapping?: Record<string, string>;
    categories?: Record<string, string> | Array<{
        value: string;
        concept?: string;
        id?: string;
    }>;
}
export interface SpatialCoverage {
    country?: string;
    regions?: string[];
    bbox?: [number, number, number, number];
    geometry?: Record<string, any>;
    granularity?: "country" | "region" | "municipality" | "point" | string;
}
export interface TemporalCoverage {
    start?: string;
    end?: string;
    frequency?: "daily" | "weekly" | "monthly" | "annual" | "irregular" | "streaming" | string;
    timezone?: string;
}
export interface QualityProfile {
    status?: "raw" | "curated" | "verified" | "official" | string;
    completeness?: number;
    row_count?: number;
    checks?: Array<{
        rule: string;
        field?: string;
        [key: string]: any;
    }>;
}
export interface DataResource {
    name: string;
    path: string;
    format?: string;
    mediatype?: string;
    schema?: {
        fields?: ResourceField[];
    };
    policy?: string;
    description?: string;
    container_path?: string;
    container_mediatype?: string;
    resources?: DataResource[];
}
export interface DataPackage {
    name?: string;
    title?: string;
    description?: string;
    spatial?: SpatialCoverage;
    temporal?: TemporalCoverage;
    quality?: QualityProfile;
    resources: DataResource[];
}
export interface CLIInputParam {
    name: string;
    flag?: string;
    position?: number;
    type?: string;
    concept?: string;
    required?: boolean;
    description?: string;
}
export interface CLIOutputSpec {
    format?: string;
    concept?: string;
    description?: string;
}
export interface Contract {
    type: string;
    path?: string;
    ref?: string;
    binary?: string;
    subcommand?: string;
    action?: string;
    inputs?: Array<CLIInputParam | Record<string, any>>;
    outputs?: CLIOutputSpec | Record<string, any>;
    inline?: Record<string, any>;
}
export interface EpistemicActor {
    by: string;
    at?: string;
    role?: string;
    verdict?: "verified" | "refuted" | "pending" | string;
    trust_tier?: "unverified" | "machine-confirmed" | "human-reviewed" | string;
    signature?: Record<string, any>;
    metadata?: Record<string, any>;
}
export interface Manifest {
    type: string;
    title: string;
    description?: string;
    resource?: string;
    license?: string;
    tags?: string[];
    dimensions: string[];
    skos?: string[];
    exact_match?: string[];
    close_match?: string[];
    broader?: string[];
    nature?: ResourceNature | string;
    status?: "draft" | "proposed" | "active" | "stable" | "verified" | "refuted" | "deprecated" | "retired" | "superseded" | string;
    supersedes?: string;
    superseded_by?: string;
    stale_after?: string;
    sources?: any[];
    relations?: Array<Record<string, any>>;
    generated?: Record<string, any>;
    verified?: Array<Record<string, any>>;
    freshness?: Record<string, any>;
    contracts?: Contract[];
    policy?: string | PolicySpec | Record<string, any>;
    policies?: PolicySpec[];
    semantic_fields?: SemanticFieldMapping[];
    spatial?: SpatialCoverage;
    temporal?: TemporalCoverage;
    quality?: QualityProfile;
    lineage: {
        sources?: string[];
        version: string;
        updated_at?: string;
        ref?: string;
        emitter?: EpistemicActor;
        attester?: EpistemicActor;
        transformations?: Array<Record<string, any>>;
    };
    emitter?: EpistemicActor;
    attester?: EpistemicActor;
    signatures?: Signature[];
    authenticity_status?: AuthenticityStatus;
    _extras?: Record<string, Record<string, any>>;
    custom_fields?: Record<string, any>;
}
export interface DataProduct {
    id: string;
    manifest: Manifest;
    description: string;
    resources?: DataResource[];
    raw_content?: string;
    _extras?: Record<string, Record<string, any>>;
}
export interface ValidationIssue {
    code: string;
    severity: "ERROR" | "WARNING" | "INFO";
    message: string;
    path?: string;
    line?: number;
}
export interface ValidationReport {
    valid: boolean;
    target: string;
    total_errors: number;
    total_warnings: number;
    issues: ValidationIssue[];
}
export interface QueryRequest {
    resource_uri?: string;
    filters?: Record<string, string>;
    search?: string;
    sort_by?: string;
    sort_direction?: "asc" | "desc";
    limit?: number;
    offset?: number;
    proxy_url?: string;
    policy?: string | PolicySpec | Record<string, any>;
    policies?: PolicySpec[];
}
export interface QueryResult {
    columns: string[];
    rows: string[][];
    row_count: number;
    total_count: number;
    engine?: string;
}
export type ExecutionEngine = "duckdb" | "in-memory" | "hyparquet";
export interface DatasetContext {
    dataset?: string;
    slug?: string;
    policy?: string | PolicySpec | Record<string, any>;
    policies?: PolicySpec[];
    manifest?: Manifest;
    resources?: Array<{
        name?: string;
        path?: string;
        policy?: string | PolicySpec | Record<string, any>;
        [key: string]: any;
    }>;
}
export interface DataMeshClientOptions {
    catalogUrls?: string[];
    engine?: ExecutionEngine;
    proxyUrl?: string;
    defaultDataset?: string;
    defaultResources?: Array<{
        name?: string;
        path?: string;
        [key: string]: any;
    }>;
}
/**
 * Standard sovereign endpoints for OKF / ODKF v0.3 catalogs and portals.
 */
export declare const CANONICAL_ENDPOINTS: {
    readonly WELL_KNOWN_OKF: "/.well-known/okf.json";
    readonly WELL_KNOWN_DATAMESH: "/.well-known/datamesh.json";
    readonly LLMS_TXT: "/llms.txt";
    readonly LLM_TXT: "/llm.txt";
    readonly LLMS_FULL_TXT: "/llms-full.txt";
    readonly RAW: "/raw";
};
/**
 * Matches table names in FROM and JOIN clauses (quoted or unquoted).
 */
export declare const TABLE_REF_PATTERN: RegExp;
/**
 * Matches quoted identifiers with colons (canonical triads).
 */
export declare const QUOTED_COLON_PATTERN: RegExp;
/**
 * Matches quoted identifiers with slashes (slash-separated triads or relative paths).
 */
export declare const QUOTED_SLASH_PATTERN: RegExp;
/**
 * Sanitizes text replacing non-alphanumeric chars with underscores.
 */
export declare function slugify(text: string): string;
/**
 * Known domains and suffixes with strict browser CORS restrictions.
 */
export declare const KNOWN_CORS_RESTRICTED_DOMAINS: string[];
/**
 * Standard CORS proxy templates.
 */
export declare const DEFAULT_PROXY_PROVIDERS: Record<string, (url: string) => string>;
/**
 * Checks if a given domain or URL is CORS restricted for client browsers.
 */
export declare function isCorsRestrictedDomain(url: string, restrictedDomains?: string[]): boolean;
/**
 * Pings a proxy or server endpoint to verify connectivity.
 */
export declare function pingProxy(urlOrTemplate: string, timeoutMs?: number): Promise<{
    ok: boolean;
    status?: number;
    error?: string;
}>;
/**
 * Normalizes remote URLs (e.g. GitHub blob/raw links to raw.githubusercontent.com for CORS compatibility).
 */
export declare function normalizeResourceUrl(url: string): string;
/**
 * Normalizes manifest resources by unpacking nested resources from container archives (e.g. ZIP files).
 */
export declare function normalizeManifestResources(rawResources: any[]): DataResource[];
/**
 * Enforces OE6 (§14.5): remote URI references MUST use http:// or https://
 * (or sovereign okf:// / odkf:// / datamesh:// triads when allowSovereignTriad is true),
 * rejecting file://, ftp://, gopher://, javascript:, and data: URIs.
 */
export declare function validateRemoteUrlScheme(rawRef: string, options?: {
    allowSovereignTriad?: boolean;
}): {
    hasExplicitScheme: boolean;
    scheme?: string;
};
/**
 * Splits a UTF-8 OKF Markdown document into YAML frontmatter and Markdown body.
 * Only a standalone '---' on line 1 opens frontmatter so body horizontal rules do not corrupt splits.
 */
export declare function splitConceptDocument(rawContent: string): {
    frontmatter: string;
    body: string;
    hasFrontmatter: boolean;
};
/**
 * Parses a YAML block (frontmatter or datapackage.yaml) into nested JS objects/arrays.
 */
export declare function parseYamlDocument(yamlText: string): Record<string, any>;
/**
 * Serializes a plain JS object into clean YAML suitable for OKF YAML-LD frontmatter.
 */
export declare function serializeYamlDocument(obj: Record<string, any>, indentLevel?: number): string;
/**
 * Normalizes explicit W3C YAML-LD CURIE/IRI keys (@type, dcat:*, dcterms:title,
 * dcterms:description, dcterms:license, prov:wasDerivedFrom, odrl:hasPolicy,
 * dqv:hasQualityMeasurement) and deprecated v0.2 aliases into canonical OKF v0.3 fields.
 */
export declare function normalizeW3CFrontmatter(raw: Record<string, any>): Record<string, any>;
/**
 * Enforces OE3 (§14.5): W3C ODRL 2.2 / DPV zero_microdata (min_group_size: 5).
 * Blocks unprivileged raw row reads (odrl:read) and unaggregated/unsafe SQL fail-closed.
 */
export declare function evaluatePolicyAccess(policy: string | PolicySpec | Record<string, any> | undefined | null, sqlQuery?: string, options?: {
    policies?: PolicySpec[];
    action?: "odrl:read" | "odrl:aggregate" | string;
    callerRole?: string;
    authenticityStatus?: AuthenticityStatus;
}): PolicyEvaluationResult;
/**
 * Synchronously performs bijective metadata manifest translation across
 * `okf`, `dcat`, `ckan`, `datapackage`, `stac`, and `schema-org`, preserving `_extras`.
 * Delegates to synchronous `(globalThis as any).OKF?.translate` / `DataMesh?.translate` if available.
 */
export declare function translateManifestSync(content: string, targetFormat: string, sourceFormat?: string): string;
/**
 * Performs bijective metadata manifest translation across
 * `okf`, `dcat`, `ckan`, `datapackage`, `stac`, and `schema-org`, preserving `_extras`.
 * Delegates to `(globalThis as any).OKF?.translate` or `(globalThis as any).DataMesh?.translate`
 * when the Go WASM runtime is loaded, with pure-TS fallback.
 */
export declare function translateManifest(content: string, targetFormat: string, sourceFormat?: string): Promise<string>;
/**
 * Parses a DataPackage manifest from raw JSON or YAML content.
 * Accepts an optional custom YAML parser callback (e.g. js-yaml) or falls back to
 * JSON parsing and pure-TS YAML parser.
 */
export declare function parseDataPackageManifest(rawContent: string, options?: {
    yamlParser?: (content: string) => any;
    filePath?: string;
}): DataPackage | null;
/**
 * Lightweight scanner extracting resource definitions from datapackage.yaml/yml text.
 */
export declare function parseSimpleYamlResources(text: string): Array<{
    name?: string;
    path?: string;
}>;
/**
 * Parses any canonical triad, datamesh:// URI, URL, or table identifier into a structured ResourceTriad.
 * Supports:
 * - 'catalogo:dataset:resource' (3 parts)
 * - 'dataset:resource' (2 parts)
 * - 'catalogo/dataset/recurso' (3 parts)
 * - 'dataset/recurso' (2 parts)
 * - 'https://.../datasets/cartera-creditos/creditos.csv'
 * - 'datamesh://catalogo/dataset/resource'
 * - 'datamesh://dataset/resource'
 */
export declare function parseCanonicalUri(raw: string): ResourceTriad | null;
/**
 * Resolves semantic correspondences between Dataset A's ValueLabels and Dataset B's ValueLabels
 * via their linked Concepts and SKOS anchors (shared external ontology URI or direct cross-dataset concept link).
 */
export declare function resolveConceptCorrespondences(sourceLabels: ValueLabelConceptEntry[], targetLabels: ValueLabelConceptEntry[], conceptCatalog?: Record<string, ConceptNodeSKOS>): ConceptCorrespondence[];
/**
 * Formats a ResourceTriad into canonical 'dataset:resource' or 'catalog:dataset:resource' string.
 */
export declare function toCanonicalTriad(triad: ResourceTriad): string;
/**
 * Formats a ResourceTriad into sovereign 'datamesh://...' URI.
 */
export declare function toCanonicalUri(triad: ResourceTriad): string;
/**
 * Returns the default catalog endpoint.
 * In a web browser, resolves to the current host's /llms.txt.
 * In headless/Node environments, defaults to the canonical Datos Bolivia catalog.
 */
export declare function getDefaultCatalogUrl(): string;
/**
 * Parses raw CSV/TSV text into column headers and rows, safely respecting quotes and multiline values.
 */
export declare function parseCsv(text: string, delimiter?: string): {
    columns: string[];
    rows: string[][];
};
/**
 * Checks whether an ArrayBuffer or Uint8Array contains Apache Parquet magic header 'PAR1'.
 */
export declare function isParquetBuffer(buffer: ArrayBuffer | Uint8Array): boolean;
/**
 * Normalizes a raw cell value from a Parquet file to a standardized string representation.
 */
export declare function normalizeParquetValue(val: any): string;
/**
 * Parses raw Apache Parquet binary data into column headers and string matrix rows.
 * Uses hyparquet engine.
 */
export declare function parseParquet(buffer: ArrayBuffer | Uint8Array, options?: {
    columns?: string[];
    rowStart?: number;
    rowEnd?: number;
}): Promise<{
    columns: string[];
    rows: string[][];
    total_count: number;
}>;
/**
 * Parses tabular content (either CSV text or Parquet buffer) into columns and rows.
 */
export declare function parseTabular(data: string | ArrayBuffer | Uint8Array, hintFormatOrUrl?: string): Promise<{
    columns: string[];
    rows: string[][];
    total_count?: number;
}>;
/**
 * DuckDB WASM Client Engine for Browser execution.
 * Lazily loads DuckDB-WASM via dynamic import and executes full ANSI SQL.
 */
export declare class DuckDBBrowserEngine {
    private db;
    private conn;
    private initPromise;
    private registeredViews;
    init(): Promise<boolean>;
    executeSql(sqlQuery: string, fileRegistrations?: Record<string, string>): Promise<QueryResult | null>;
}
/**
 * DataMesh Sovereign Client SDK in TypeScript.
 * Provides client-side catalog federation, direct HTTP tabular streaming, and in-memory/DuckDB SQL querying.
 */
export declare class DataMeshClient {
    private catalogUrls;
    engine: ExecutionEngine;
    proxyUrl?: string;
    private duckdbEngine;
    private catalogCache;
    defaultDataset?: string;
    defaultResources?: Array<{
        name?: string;
        path?: string;
        [key: string]: any;
    }>;
    constructor(options?: DataMeshClientOptions | string[]);
    /**
     * Sets or updates the active CORS proxy URL or template.
     * e.g. "https://api.allorigins.win/raw?url={url}" or "https://corsproxy.io/?url={url}"
     */
    setProxy(proxyUrl?: string): void;
    /**
     * Formats a target URL through the configured proxy. Enforces OE6 scheme guard.
     */
    formatProxiedUrl(targetUrl: string, customProxy?: string): string;
    /**
     * Probes RFC 8615 well-known capability discovery at `/.well-known/okf.json` first,
     * falling back to `/.well-known/datamesh.json`. Enforces OE6 URL scheme guard.
     */
    discoverWellKnown(targetUrl: string): Promise<WellKnownDiscovery | null>;
    /**
     * Resolves any canonical triad ('ds:res', 'cat:ds:res'), sovereign URI ('datamesh://...'),
     * or direct URL into a physical fetchable URL. Enforces OE6 scheme guard.
     */
    resolveResource(uriOrTriad: string, context?: DatasetContext): Promise<string>;
    private resolveResourceWithPolicy;
    /**
     * Discovers sovereign data products across configured federated catalogs or a specified endpoint.
     * Leverages Go Core WASM runtime (window.DataMesh) when loaded, with pure JS fallback.
     */
    discover(url?: string): Promise<Catalog>;
    /**
     * Searches entries across sovereign catalogs matching title, description, or domain.
     * Leverages Go Core WASM runtime (window.DataMesh) when loaded, with pure JS fallback.
     */
    search(keyword: string, url?: string): Promise<CatalogEntry[]>;
    /**
     * Resolves an OKF v0.3 Data Product manifest, description, and resources from a node URI or URL.
     * Leverages Go Core WASM runtime (window.DataMesh) when loaded, with pure JS fallback.
     */
    get(uriOrUrl: string): Promise<DataProduct>;
    /**
     * Fetches and queries a tabular resource directly from the browser/client.
     * Supports canonical triad URIs (e.g. 'dataset:resource') or direct HTTP URLs.
     * Enforces OE6 URL scheme guard and OE3 zero_microdata raw-read blocking fail-closed.
     */
    query(req: QueryRequest, context?: DatasetContext): Promise<QueryResult>;
    /**
     * Runs in-memory filtering, keyword search, sorting, and pagination on parsed tabular data.
     */
    queryTable(table: {
        columns: string[];
        rows: string[][];
        policy?: any;
        policies?: PolicySpec[];
    }, req: Omit<QueryRequest, "resource_uri">): QueryResult;
    private runTableFilterQuery;
    /**
     * Executes SQL against a remote resource, in-memory table, or canonical triad references.
     * Enforces OE6 URL scheme guard and OE3 zero_microdata k-anonymity (min_group_size >= 5).
     */
    sql(sqlQuery: string, sourceOrOptions?: string | {
        columns: string[];
        rows: string[][];
        policy?: any;
        policies?: PolicySpec[];
    } | Record<string, string>, tableAlias?: string, options?: {
        policy?: string | PolicySpec | Record<string, any>;
        policies?: PolicySpec[];
        callerRole?: string;
        authenticityStatus?: AuthenticityStatus;
    }): Promise<QueryResult>;
    private executeWithDirectSource;
    private queryTableWithSql;
    private fetchSingleCatalog;
    private parseLLMSTxt;
    validate(target: string): Promise<ValidationReport>;
    /**
     * Bijectively translates a manifest across OKF Markdown, W3C DCAT, CKAN, DataPackage, STAC, and Schema.org.
     */
    translate(content: string, targetFormat: string, sourceFormat?: string): Promise<string>;
}
/**
 * Universal hook / factory function for initializing DataMesh client in web applications.
 */
export declare function useDataMesh(options?: DataMeshClientOptions): DataMeshClient;
export declare const datamesh: DataMeshClient;
export declare const discover: (url?: string) => Promise<Catalog>;
export declare const discoverWellKnown: (targetUrl: string) => Promise<WellKnownDiscovery | null>;
export declare const search: (keyword: string, url?: string) => Promise<CatalogEntry[]>;
export declare const get: (uriOrUrl: string) => Promise<DataProduct>;
export declare const query: (req: QueryRequest, context?: DatasetContext) => Promise<QueryResult>;
export declare const sql: (sqlQuery: string, sourceOrOptions?: string | {
    columns: string[];
    rows: string[][];
    policy?: any;
    policies?: PolicySpec[];
} | Record<string, string>, tableAlias?: string, options?: {
    policy?: string | PolicySpec | Record<string, any>;
    policies?: PolicySpec[];
    callerRole?: string;
    authenticityStatus?: AuthenticityStatus;
}) => Promise<QueryResult>;
export declare const validate: (target: string) => Promise<ValidationReport>;
/**
 * Configuration options for DataMesh MCP Client.
 */
export interface McpServerConfig {
    serverUrl: string;
    timeoutMs?: number;
    headers?: Record<string, string>;
}
/**
 * Standard client for interacting with DataMesh MCP / JSON-RPC servers.
 */
export declare class DataMeshMcpClient {
    private serverUrl;
    private timeoutMs;
    private headers;
    private requestId;
    constructor(config?: Partial<McpServerConfig>);
    setServerUrl(url: string): void;
    ping(): Promise<boolean>;
    callRpc(method: string, params?: Record<string, any>, customTimeout?: number): Promise<any>;
    callTool<T = any>(name: string, args?: Record<string, any>): Promise<T>;
    querySql(sql: string, options?: {
        catalog?: string;
        dataset?: string;
        resource?: string;
    }): Promise<{
        columns: string[];
        rows: any[][];
        row_count: number;
    }>;
    readResource(resourceUriOrUrl: string): Promise<{
        uri: string;
        content: string;
        mime_type?: string;
    }>;
    translateManifest(content: string, targetFormat: string, sourceFormat?: string): Promise<string>;
    listTools(): Promise<Array<{
        name: string;
        description?: string;
        inputSchema?: any;
    }>>;
}
export declare const datameshMcp: DataMeshMcpClient;
export * from "./lineage.js";
export * from "./search.js";
