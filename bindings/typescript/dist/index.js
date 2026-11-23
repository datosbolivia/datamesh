import { parquetMetadata, parquetRead } from "hyparquet";
export const OKF_IMPLICIT_CONTEXT = "urn:okf:ns:v0.4";
export const OKF_LOCAL_CONTEXT_PATH = "/.well-known/okf-context.jsonld";
export class PolicyViolationError extends Error {
    code;
    policy;
    constructor(message, policy = "zero_microdata", code = "OE3-POLICY-VIOLATION") {
        super(message);
        this.name = "PolicyViolationError";
        this.code = code;
        this.policy = policy;
    }
}
/**
 * Standard sovereign endpoints for OKF / ODKF v0.3 catalogs and portals.
 */
export const CANONICAL_ENDPOINTS = {
    WELL_KNOWN_OKF: "/.well-known/okf.json",
    WELL_KNOWN_DATAMESH: "/.well-known/datamesh.json",
    LLMS_TXT: "/llms.txt",
    LLM_TXT: "/llm.txt",
    LLMS_FULL_TXT: "/llms-full.txt",
    RAW: "/raw",
};
/**
 * Matches table names in FROM and JOIN clauses (quoted or unquoted).
 */
export const TABLE_REF_PATTERN = /\b(?:FROM|JOIN)\s+(?:ONLY\s+)?(?:["']([^"']+)["']|([a-zA-Z0-9_\-\.:/]+))/gi;
/**
 * Matches quoted identifiers with colons (canonical triads).
 */
export const QUOTED_COLON_PATTERN = /["']([^"':\s]+:[^"']+)["']/g;
/**
 * Matches quoted identifiers with slashes (slash-separated triads or relative paths).
 */
export const QUOTED_SLASH_PATTERN = /["']([^"'\s]+\/[^"'\s]+)["']/g;
/**
 * Sanitizes text replacing non-alphanumeric chars with underscores.
 */
export function slugify(text) {
    return text.toLowerCase().replace(/[^a-zA-Z0-9]+/g, '_').replace(/^_+|_+$/g, '');
}
/**
 * Known domains and suffixes with strict browser CORS restrictions.
 */
export const KNOWN_CORS_RESTRICTED_DOMAINS = [
    'kaggle.com',
    'docs.google.com',
    'drive.google.com',
    'sheets.googleapis.com',
    'dropbox.com',
    'onedrive.live.com',
    '1drv.ms',
    'gob.bo',
    'bo',
];
/**
 * Standard CORS proxy templates.
 */
export const DEFAULT_PROXY_PROVIDERS = {
    local: (url) => `http://localhost:8000/proxy?url=${encodeURIComponent(url)}`,
    allorigins: (url) => `https://api.allorigins.win/raw?url=${encodeURIComponent(url)}`,
    corsproxy: (url) => `https://corsproxy.io/?url=${encodeURIComponent(url)}`,
};
/**
 * Checks if a given domain or URL is CORS restricted for client browsers.
 */
export function isCorsRestrictedDomain(url, restrictedDomains = KNOWN_CORS_RESTRICTED_DOMAINS) {
    if (!url)
        return false;
    try {
        const hostname = new URL(url).hostname.toLowerCase();
        return restrictedDomains.some(d => hostname === d || hostname.endsWith(`.${d}`));
    }
    catch {
        return false;
    }
}
/**
 * Pings a proxy or server endpoint to verify connectivity.
 */
export async function pingProxy(urlOrTemplate, timeoutMs = 2500) {
    try {
        let testUrl = urlOrTemplate;
        if (testUrl === 'local' || testUrl.includes('localhost:8000')) {
            testUrl = 'http://localhost:8000/health';
        }
        else if (testUrl === 'allorigins') {
            testUrl = 'https://api.allorigins.win/raw?url=https%3A%2F%2Ficanhazip.com';
        }
        else if (testUrl === 'corsproxy') {
            testUrl = 'https://corsproxy.io/?url=https%3A%2F%2Ficanhazip.com';
        }
        else if (testUrl.includes('{url}')) {
            testUrl = testUrl.replace('{url}', encodeURIComponent('https://icanhazip.com'));
        }
        else if (testUrl.endsWith('=')) {
            testUrl = `${testUrl}${encodeURIComponent('https://icanhazip.com')}`;
        }
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), timeoutMs);
        const resp = await fetch(testUrl, { method: 'GET', signal: controller.signal }).catch((err) => {
            throw err;
        });
        clearTimeout(timer);
        return { ok: resp.ok, status: resp.status };
    }
    catch (err) {
        return { ok: false, error: err?.message || 'Connection error' };
    }
}
/**
 * Normalizes remote URLs (e.g. GitHub blob/raw links to raw.githubusercontent.com for CORS compatibility).
 */
export function normalizeResourceUrl(url) {
    if (!url)
        return url;
    const trimmed = url.trim().replace(/^['"`]|['"`]$/g, '');
    const githubBlobMatch = trimmed.match(/^https?:\/\/(?:www\.)?github\.com\/([^/]+)\/([^/]+)\/(?:blob|raw)\/([^/]+)\/(.+)$/);
    if (githubBlobMatch) {
        const [, user, repo, branch, path] = githubBlobMatch;
        return `https://raw.githubusercontent.com/${user}/${repo}/${branch}/${path}`;
    }
    return trimmed;
}
/**
 * Normalizes manifest resources by unpacking nested resources from container archives (e.g. ZIP files).
 */
export function normalizeManifestResources(rawResources) {
    if (!Array.isArray(rawResources))
        return [];
    const normalized = [];
    for (const r of rawResources) {
        if (!r || typeof r !== 'object')
            continue;
        const hasNested = Array.isArray(r.resources) && r.resources.length > 0;
        if (hasNested) {
            for (const inner of r.resources) {
                if (!inner || typeof inner !== 'object')
                    continue;
                const innerPath = inner.path || '';
                const innerFormat = (inner.format ||
                    (innerPath.endsWith('.csv') ? 'csv' :
                        innerPath.endsWith('.parquet') ? 'parquet' :
                            innerPath.endsWith('.json') ? 'json' :
                                (r.format && r.format !== 'zip' ? r.format : 'csv'))).toLowerCase();
                const innerName = inner.name ||
                    (innerPath ? innerPath.split('/').pop()?.split('\\').pop() : '') ||
                    r.name ||
                    'recurso';
                normalized.push({
                    name: innerName,
                    path: inner.path || r.path || '',
                    container_path: r.path || undefined,
                    container_mediatype: r.mediatype || 'zip',
                    format: innerFormat,
                    mediatype: inner.mediatype || (innerFormat === 'csv' ? 'text/csv' : undefined),
                    schema: inner.schema || undefined,
                    policy: inner.policy || r.policy || 'allow_all',
                    description: inner.description || r.description || undefined,
                });
            }
            // If the container itself has a name and explicit schema with fields, keep it too
            if (r.name && r.schema?.fields?.length && !normalized.some(nr => nr.name === r.name)) {
                normalized.unshift({
                    name: r.name,
                    path: r.path || '',
                    format: r.format || 'zip',
                    mediatype: r.mediatype || 'application/zip',
                    schema: r.schema,
                    policy: r.policy || 'allow_all',
                    description: r.description,
                });
            }
        }
        else {
            const rPath = r.path || '';
            const rFormat = (r.format ||
                (rPath.endsWith('.csv') ? 'csv' :
                    rPath.endsWith('.parquet') ? 'parquet' :
                        rPath.endsWith('.json') ? 'json' :
                            rPath.endsWith('.zip') ? 'zip' : 'csv')).toLowerCase();
            const rName = r.name ||
                (rPath ? rPath.split('/').pop()?.split('\\').pop() : '') ||
                'recurso';
            normalized.push({
                name: rName,
                path: rPath,
                format: rFormat,
                mediatype: r.mediatype,
                schema: r.schema,
                policy: r.policy || 'allow_all',
                description: r.description,
            });
        }
    }
    return normalized;
}
const W3C_KEY_TO_OKF_KEY = {
    "@type": "type",
    "@id": "resource",
    "dcterms:title": "title",
    "dct:title": "title",
    "http://purl.org/dc/terms/title": "title",
    "https://schema.org/name": "title",
    "schema:name": "title",
    "dcterms:description": "description",
    "dct:description": "description",
    "http://purl.org/dc/terms/description": "description",
    "https://schema.org/description": "description",
    "schema:description": "description",
    "dcterms:license": "license",
    "dct:license": "license",
    "http://purl.org/dc/terms/license": "license",
    "schema:license": "license",
    "dcat:keyword": "tags",
    "schema:keywords": "tags",
    "dcat:theme": "skos",
    "dcat:conformsTo": "contracts",
    "dcterms:conformsTo": "contracts",
    "dct:conformsTo": "contracts",
    "dcat:distribution": "resources",
    "prov:wasDerivedFrom": "sources",
    "http://www.w3.org/ns/prov#wasDerivedFrom": "sources",
    "prov:qualifiedGeneration": "generated",
    "prov:wasGeneratedBy": "generated",
    "prov:wasAttributedTo": "verified",
    "odrl:hasPolicy": "policy",
    "http://www.w3.org/ns/odrl/2/hasPolicy": "policy",
    "dqv:hasQualityMeasurement": "quality",
    "okf:staleAfter": "stale_after",
    "okf:nature": "nature",
    "okf:status": "status",
    "okf:dimensions": "dimensions",
    "okf:policies": "policies",
    "okf:semanticFields": "semantic_fields",
    "okf:signatures": "signatures",
    "okf:customFields": "custom_fields",
    "skos:exactMatch": "exact_match",
    "skos:closeMatch": "close_match",
    "skos:broader": "broader",
    "dcterms:spatial": "spatial",
    "dct:spatial": "spatial",
    "dcterms:temporal": "temporal",
    "dct:temporal": "temporal",
};
const W3C_TYPE_URI_TO_CURIE = {
    "http://www.w3.org/ns/dcat#Dataset": "dcat:Dataset",
    "http://www.w3.org/ns/dcat#DataService": "dcat:DataService",
    "http://www.w3.org/ns/dcat#Catalog": "dcat:Catalog",
    "http://www.w3.org/ns/dcat#CatalogRecord": "dcat:CatalogRecord",
    "http://www.w3.org/2004/02/skos/core#Concept": "skos:Concept",
};
/**
 * Enforces OE6 (§14.5): remote URI references MUST use http:// or https://
 * (or sovereign okf:// / odkf:// / datamesh:// triads when allowSovereignTriad is true),
 * rejecting file://, ftp://, gopher://, javascript:, and data: URIs.
 */
export function validateRemoteUrlScheme(rawRef, options) {
    const trimmed = (rawRef || "").trim();
    if (!trimmed) {
        return { hasExplicitScheme: false };
    }
    const match = trimmed.match(/^([a-zA-Z][a-zA-Z0-9+.\-]*):/);
    if (!match) {
        return { hasExplicitScheme: false };
    }
    const scheme = match[1].toLowerCase();
    const hasAuthority = trimmed.includes("://");
    const alwaysExplicit = new Set(["javascript", "data", "mailto", "file", "gopher", "ftp"]);
    if (!hasAuthority && !alwaysExplicit.has(scheme)) {
        return { hasExplicitScheme: false };
    }
    if (scheme === "http" || scheme === "https") {
        return { hasExplicitScheme: true, scheme };
    }
    if ((scheme === "okf" || scheme === "odkf" || scheme === "datamesh") && options?.allowSovereignTriad) {
        return { hasExplicitScheme: true, scheme };
    }
    throw new Error(`OE6-INVALID-SCHEME: disallowed URI scheme '${scheme}:' in '${trimmed}' (only http:// and https:// are permitted)`);
}
/**
 * Splits a UTF-8 OKF Markdown document into YAML frontmatter and Markdown body.
 * Only a standalone '---' on line 1 opens frontmatter so body horizontal rules do not corrupt splits.
 */
export function splitConceptDocument(rawContent) {
    if (!rawContent) {
        return { frontmatter: "", body: "", hasFrontmatter: false };
    }
    const normalized = rawContent.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
    const firstNL = normalized.indexOf("\n");
    if (firstNL === -1) {
        return { frontmatter: "", body: rawContent, hasFrontmatter: false };
    }
    const firstLine = normalized.slice(0, firstNL).trimEnd();
    if (firstLine !== "---") {
        return { frontmatter: "", body: rawContent, hasFrontmatter: false };
    }
    const lines = normalized.slice(firstNL + 1).split("\n");
    for (let i = 0; i < lines.length; i++) {
        if (lines[i].trimEnd() === "---") {
            return {
                frontmatter: lines.slice(0, i).join("\n"),
                body: lines.slice(i + 1).join("\n"),
                hasFrontmatter: true,
            };
        }
    }
    return { frontmatter: "", body: rawContent, hasFrontmatter: false };
}
function stripYamlInlineComment(line) {
    let quote = null;
    for (let i = 0; i < line.length; i++) {
        const ch = line[i];
        if (quote) {
            if (ch === "\\" && quote === '"') {
                i++;
            }
            else if (ch === quote) {
                quote = null;
            }
        }
        else {
            if (ch === '"' || ch === "'") {
                quote = ch;
            }
            else if (ch === "#" && (i === 0 || /\s/.test(line[i - 1]))) {
                return line.slice(0, i).trimEnd();
            }
        }
    }
    return line;
}
function splitTopLevelCommas(inner) {
    const parts = [];
    let current = "";
    let quote = null;
    let depth = 0;
    for (let i = 0; i < inner.length; i++) {
        const ch = inner[i];
        if (quote) {
            current += ch;
            if (ch === "\\" && quote === '"') {
                if (i + 1 < inner.length) {
                    current += inner[i + 1];
                    i++;
                }
            }
            else if (ch === quote) {
                quote = null;
            }
        }
        else {
            if (ch === '"' || ch === "'") {
                quote = ch;
                current += ch;
            }
            else if (ch === "[" || ch === "{") {
                depth++;
                current += ch;
            }
            else if (ch === "]" || ch === "}") {
                depth = Math.max(0, depth - 1);
                current += ch;
            }
            else if (ch === "," && depth === 0) {
                if (current.trim())
                    parts.push(current.trim());
                current = "";
            }
            else {
                current += ch;
            }
        }
    }
    if (current.trim())
        parts.push(current.trim());
    return parts;
}
function splitYamlKeyValue(text) {
    let quote = null;
    let depth = 0;
    for (let i = 0; i < text.length; i++) {
        const ch = text[i];
        if (quote) {
            if (ch === "\\" && quote === '"') {
                i++;
            }
            else if (ch === quote) {
                quote = null;
            }
        }
        else {
            if (ch === '"' || ch === "'") {
                quote = ch;
            }
            else if (ch === "[" || ch === "{") {
                depth++;
            }
            else if (ch === "]" || ch === "}") {
                depth = Math.max(0, depth - 1);
            }
            else if (ch === ":" && depth === 0) {
                const next = text[i + 1];
                if (next === undefined || next === " " || next === "\t") {
                    const rawKey = text.slice(0, i).trim();
                    const key = unquoteYamlString(rawKey);
                    const value = text.slice(i + 1).trim();
                    return { key, value };
                }
            }
        }
    }
    return null;
}
function unquoteYamlString(raw) {
    const s = raw.trim();
    if (s.length >= 2 && s.startsWith('"') && s.endsWith('"')) {
        return s
            .slice(1, -1)
            .replace(/\\"/g, '"')
            .replace(/\\n/g, "\n")
            .replace(/\\t/g, "\t")
            .replace(/\\\\/g, "\\");
    }
    if (s.length >= 2 && s.startsWith("'") && s.endsWith("'")) {
        return s.slice(1, -1).replace(/''/g, "'");
    }
    return s;
}
function parseYamlScalarOrFlow(raw) {
    const s = raw.trim();
    if (!s || s === "null" || s === "~")
        return null;
    if (s === "true")
        return true;
    if (s === "false")
        return false;
    if ((s.startsWith('"') && s.endsWith('"')) || (s.startsWith("'") && s.endsWith("'"))) {
        return unquoteYamlString(s);
    }
    if (s.startsWith("[") && s.endsWith("]")) {
        const inner = s.slice(1, -1).trim();
        if (!inner)
            return [];
        return splitTopLevelCommas(inner).map((item) => parseYamlScalarOrFlow(item));
    }
    if (s.startsWith("{") && s.endsWith("}")) {
        const inner = s.slice(1, -1).trim();
        if (!inner)
            return {};
        const out = {};
        for (const part of splitTopLevelCommas(inner)) {
            const kv = splitYamlKeyValue(part);
            if (kv) {
                out[kv.key] = kv.value === "" ? null : parseYamlScalarOrFlow(kv.value);
            }
        }
        return out;
    }
    if (/^-?\d+(?:\.\d+)?$/.test(s)) {
        const num = Number(s);
        if (!Number.isNaN(num))
            return num;
    }
    return s;
}
/**
 * Parses a YAML block (frontmatter or datapackage.yaml) into nested JS objects/arrays.
 */
export function parseYamlDocument(yamlText) {
    const rawLines = yamlText.replace(/\r\n/g, "\n").replace(/\r/g, "\n").split("\n");
    const lines = [];
    for (const rawLine of rawLines) {
        const clean = stripYamlInlineComment(rawLine).trimEnd();
        if (!clean.trim() || clean.trim().startsWith("#"))
            continue;
        const indent = clean.search(/\S/);
        lines.push({ indent, text: clean.trim() });
    }
    function parseBlock(idx, minIndent) {
        if (idx >= lines.length)
            return { value: {}, nextIdx: idx };
        const first = lines[idx];
        if (first.text === "-" || first.text.startsWith("- ")) {
            return parseSequence(idx, first.indent);
        }
        return parseMapping(idx, minIndent);
    }
    function parseSequence(startIdx, seqIndent) {
        const arr = [];
        let i = startIdx;
        while (i < lines.length) {
            const line = lines[i];
            if (line.indent < seqIndent)
                break;
            if (line.indent > seqIndent)
                break;
            if (!(line.text === "-" || line.text.startsWith("- ")))
                break;
            const afterDash = line.text === "-" ? "" : line.text.slice(2).trim();
            i++;
            if (!afterDash) {
                if (i < lines.length && lines[i].indent > seqIndent) {
                    const child = parseBlock(i, lines[i].indent);
                    arr.push(child.value);
                    i = child.nextIdx;
                }
                else {
                    arr.push(null);
                }
                continue;
            }
            const inlineKV = !afterDash.startsWith("{") && !afterDash.startsWith("[") ? splitYamlKeyValue(afterDash) : null;
            if (inlineKV) {
                const itemObj = {};
                if (inlineKV.value === "") {
                    if (i < lines.length &&
                        (lines[i].indent > seqIndent + 2 ||
                            (lines[i].indent > seqIndent && (lines[i].text === "-" || lines[i].text.startsWith("- "))))) {
                        const child = parseBlock(i, lines[i].indent);
                        itemObj[inlineKV.key] = child.value;
                        i = child.nextIdx;
                    }
                    else {
                        itemObj[inlineKV.key] = null;
                    }
                }
                else {
                    itemObj[inlineKV.key] = parseYamlScalarOrFlow(inlineKV.value);
                }
                if (i < lines.length && lines[i].indent > seqIndent) {
                    const restIndent = lines[i].indent;
                    const rest = parseMapping(i, restIndent);
                    Object.assign(itemObj, rest.value);
                    i = rest.nextIdx;
                }
                arr.push(itemObj);
            }
            else {
                arr.push(parseYamlScalarOrFlow(afterDash));
            }
        }
        return { value: arr, nextIdx: i };
    }
    function parseMapping(startIdx, mapIndent) {
        const obj = {};
        let i = startIdx;
        while (i < lines.length) {
            const line = lines[i];
            if (line.indent < mapIndent)
                break;
            if (line.indent > mapIndent) {
                i++;
                continue;
            }
            if (line.text === "-" || line.text.startsWith("- "))
                break;
            const kv = splitYamlKeyValue(line.text);
            if (!kv) {
                i++;
                continue;
            }
            i++;
            if (kv.value === "|" || kv.value === ">") {
                const blockLines = [];
                const baseIndent = i < lines.length ? lines[i].indent : mapIndent + 2;
                while (i < lines.length && lines[i].indent >= baseIndent) {
                    blockLines.push(lines[i].text);
                    i++;
                }
                obj[kv.key] = kv.value === ">" ? blockLines.join(" ") : blockLines.join("\n");
            }
            else if (kv.value === "") {
                if (i < lines.length && (lines[i].indent > mapIndent || (lines[i].indent === mapIndent && (lines[i].text === "-" || lines[i].text.startsWith("- "))))) {
                    const child = parseBlock(i, lines[i].indent);
                    obj[kv.key] = child.value;
                    i = child.nextIdx;
                }
                else {
                    obj[kv.key] = null;
                }
            }
            else {
                obj[kv.key] = parseYamlScalarOrFlow(kv.value);
            }
        }
        return { value: obj, nextIdx: i };
    }
    if (lines.length === 0)
        return {};
    const parsed = parseBlock(0, lines[0].indent);
    return parsed.value && typeof parsed.value === "object" && !Array.isArray(parsed.value) ? parsed.value : {};
}
function formatYamlScalar(val) {
    if (val === null || val === undefined)
        return "null";
    if (typeof val === "boolean" || typeof val === "number")
        return String(val);
    const str = String(val);
    if (str === "" ||
        str === "true" ||
        str === "false" ||
        str === "null" ||
        str === "~" ||
        /^-?\d+(?:\.\d+)?$/.test(str) ||
        /[:#\n\r"']/.test(str) ||
        /^[-?\[\]{}&*!|>%@`]/.test(str) ||
        str.trim() !== str) {
        return JSON.stringify(str);
    }
    return str;
}
function formatYamlKey(key) {
    if (/^[@*\-&!|>%]/.test(key) || /[\s#"'{}[\]]/.test(key)) {
        return JSON.stringify(key);
    }
    return key;
}
/**
 * Serializes a plain JS object into clean YAML suitable for OKF YAML-LD frontmatter.
 */
export function serializeYamlDocument(obj, indentLevel = 0) {
    const pad = "  ".repeat(indentLevel);
    const lines = [];
    for (const [k, v] of Object.entries(obj)) {
        if (v === undefined)
            continue;
        const keyStr = formatYamlKey(k);
        if (Array.isArray(v)) {
            if (v.length === 0) {
                lines.push(`${pad}${keyStr}: []`);
            }
            else {
                lines.push(`${pad}${keyStr}:`);
                for (const item of v) {
                    if (item && typeof item === "object" && !Array.isArray(item)) {
                        const entries = Object.entries(item).filter(([, iv]) => iv !== undefined);
                        if (entries.length === 0) {
                            lines.push(`${pad}  - {}`);
                        }
                        else {
                            const [firstK, firstV] = entries[0];
                            if (firstV && typeof firstV === "object") {
                                lines.push(`${pad}  - ${formatYamlKey(firstK)}:`);
                                lines.push(serializeYamlValue(firstV, indentLevel + 3));
                            }
                            else {
                                lines.push(`${pad}  - ${formatYamlKey(firstK)}: ${formatYamlScalar(firstV)}`);
                            }
                            for (let j = 1; j < entries.length; j++) {
                                const [rk, rv] = entries[j];
                                if (rv && typeof rv === "object") {
                                    lines.push(`${pad}    ${formatYamlKey(rk)}:`);
                                    lines.push(serializeYamlValue(rv, indentLevel + 3));
                                }
                                else {
                                    lines.push(`${pad}    ${formatYamlKey(rk)}: ${formatYamlScalar(rv)}`);
                                }
                            }
                        }
                    }
                    else {
                        lines.push(`${pad}  - ${formatYamlScalar(item)}`);
                    }
                }
            }
        }
        else if (v && typeof v === "object") {
            const keys = Object.keys(v).filter((ck) => v[ck] !== undefined);
            if (keys.length === 0) {
                lines.push(`${pad}${keyStr}: {}`);
            }
            else {
                lines.push(`${pad}${keyStr}:`);
                lines.push(serializeYamlDocument(v, indentLevel + 1));
            }
        }
        else {
            lines.push(`${pad}${keyStr}: ${formatYamlScalar(v)}`);
        }
    }
    return lines.join("\n");
}
function serializeYamlValue(val, indentLevel) {
    const pad = "  ".repeat(indentLevel);
    if (Array.isArray(val)) {
        if (val.length === 0)
            return `${pad}[]`;
        return val
            .map((item) => {
            if (item && typeof item === "object" && !Array.isArray(item)) {
                const entries = Object.entries(item).filter(([, iv]) => iv !== undefined);
                if (entries.length === 0)
                    return `${pad}- {}`;
                const [fk, fv] = entries[0];
                const out = [];
                if (fv && typeof fv === "object") {
                    out.push(`${pad}- ${formatYamlKey(fk)}:`);
                    out.push(serializeYamlValue(fv, indentLevel + 2));
                }
                else {
                    out.push(`${pad}- ${formatYamlKey(fk)}: ${formatYamlScalar(fv)}`);
                }
                for (let i = 1; i < entries.length; i++) {
                    const [rk, rv] = entries[i];
                    if (rv && typeof rv === "object") {
                        out.push(`${pad}  ${formatYamlKey(rk)}:`);
                        out.push(serializeYamlValue(rv, indentLevel + 2));
                    }
                    else {
                        out.push(`${pad}  ${formatYamlKey(rk)}: ${formatYamlScalar(rv)}`);
                    }
                }
                return out.join("\n");
            }
            return `${pad}- ${formatYamlScalar(item)}`;
        })
            .join("\n");
    }
    if (val && typeof val === "object") {
        return serializeYamlDocument(val, indentLevel);
    }
    return `${pad}${formatYamlScalar(val)}`;
}
/**
 * Normalizes explicit W3C YAML-LD CURIE/IRI keys (@type, dcat:*, dcterms:title,
 * dcterms:description, dcterms:license, prov:wasDerivedFrom, odrl:hasPolicy,
 * dqv:hasQualityMeasurement) and deprecated v0.2 aliases into canonical OKF v0.3 fields.
 */
export function normalizeW3CFrontmatter(raw) {
    if (!raw || typeof raw !== "object")
        return {};
    const out = {};
    for (const [k, v] of Object.entries(raw)) {
        if (k === "@context")
            continue;
        const mapped = W3C_KEY_TO_OKF_KEY[k.trim()];
        if (mapped) {
            if (!(mapped in raw)) {
                out[mapped] = v;
                continue;
            }
        }
        out[k] = v;
    }
    if (typeof out.type === "string") {
        const trimmedType = out.type.trim();
        if (W3C_TYPE_URI_TO_CURIE[trimmedType]) {
            out.type = W3C_TYPE_URI_TO_CURIE[trimmedType];
        }
    }
    // Normalize dcat:distribution entries mapped to resources
    if (Array.isArray(out.resources)) {
        out.resources = out.resources.map((r, idx) => {
            if (!r || typeof r !== "object")
                return r;
            if (r["dcat:accessURL"] || r["dcterms:title"] || r["dct:title"] || r["dcat:mediaType"]) {
                return {
                    name: r.name || r["dcterms:title"] || r["dct:title"] || `dist_${idx}`,
                    path: r.path || r["dcat:accessURL"] || "",
                    format: (r.format || r["dct:format"] || r["dcterms:format"] || "").toLowerCase(),
                    mediatype: r.mediatype || r["dcat:mediaType"],
                    description: r.description || r["dcterms:description"] || r["dct:description"],
                    bytes: r.bytes ?? r["dcat:byteSize"],
                    hash: r.hash || r["spdx:checksum"],
                };
            }
            return r;
        });
    }
    // Deprecated v0.2 alias: freshness.expires -> stale_after
    if (!out.stale_after && out.freshness && typeof out.freshness === "object" && out.freshness.expires) {
        out.stale_after = out.freshness.expires;
    }
    // Deprecated v0.2 alias: lineage.sources / lineage.source -> sources
    if (!out.sources && out.lineage && typeof out.lineage === "object") {
        if (out.lineage.sources !== undefined) {
            out.sources = out.lineage.sources;
        }
        else if (out.lineage.source !== undefined) {
            out.sources = out.lineage.source;
        }
    }
    // Deprecated v0.2 alias: semantic_fields[].concept_ref -> concept_id
    if (Array.isArray(out.semantic_fields)) {
        out.semantic_fields = out.semantic_fields.map((sf) => {
            if (sf && typeof sf === "object" && !sf.concept_id && sf.concept_ref) {
                return { ...sf, concept_id: sf.concept_ref };
            }
            return sf;
        });
    }
    return out;
}
/**
 * Strips SQL comments (-- and /* ... *\/) and single-quoted string literals so SQL keywords
 * inside string literals cannot spoof OE3 zero_microdata policy checks.
 */
function stripSqlCommentsAndLiterals(sql) {
    let out = "";
    const n = sql.length;
    for (let i = 0; i < n;) {
        if (sql[i] === "-" && sql[i + 1] === "-") {
            i += 2;
            while (i < n && sql[i] !== "\n")
                i++;
            out += " ";
        }
        else if (sql[i] === "/" && sql[i + 1] === "*") {
            i += 2;
            while (i + 1 < n && !(sql[i] === "*" && sql[i + 1] === "/"))
                i++;
            i = i + 1 < n ? i + 2 : n;
            out += " ";
        }
        else if (sql[i] === "'") {
            out += "''";
            i++;
            while (i < n) {
                if (sql[i] === "'") {
                    if (sql[i + 1] === "'") {
                        i += 2;
                        continue;
                    }
                    i++;
                    break;
                }
                i++;
            }
        }
        else {
            out += sql[i];
            i++;
        }
    }
    return out;
}
function normalizeOdrlToken(raw) {
    const s = (raw || "").trim().toLowerCase();
    if (s.includes("#"))
        return s.split("#").pop() || s;
    if (s.includes("/"))
        return s.split("/").pop() || s;
    if (s.includes(":"))
        return s.split(":").pop() || s;
    return s;
}
function extractPolicySummary(policyInput, policiesList) {
    const state = {
        deny: false,
        aggregateOnly: false,
        minGroupSize: 0,
        restrictedCols: [],
        unsupportedEngine: undefined,
    };
    const inspectOdrl = (doc) => {
        const nodes = Array.isArray(doc["@graph"]) ? doc["@graph"] : [doc];
        for (const node of nodes) {
            if (!node || typeof node !== "object")
                continue;
            const prohibs = [].concat(node.prohibition || [], node["odrl:prohibition"] || []);
            for (const pr of prohibs) {
                if (!pr || typeof pr !== "object")
                    continue;
                const actions = [].concat(pr.action || []).map((a) => normalizeOdrlToken(typeof a === "string" ? a : a?.["@id"] || a?.id || ""));
                const targets = [].concat(pr.target || []).map(String).filter(Boolean);
                if (actions.some((a) => a === "read" || a === "select")) {
                    if (targets.length > 0) {
                        state.restrictedCols.push(...targets);
                    }
                    else {
                        state.aggregateOnly = true;
                        state.minGroupSize = Math.max(state.minGroupSize, 5);
                    }
                }
                if (actions.some((a) => a === "use" || a === "all")) {
                    state.deny = true;
                }
            }
            const perms = [].concat(node.permission || [], node["odrl:permission"] || []);
            for (const pm of perms) {
                if (!pm || typeof pm !== "object")
                    continue;
                const constraints = [].concat(pm.constraint || []);
                for (const c of constraints) {
                    if (!c || typeof c !== "object")
                        continue;
                    const left = normalizeOdrlToken(String(c.leftOperand || ""));
                    if (left === "kanonymity" || left === "min_group_size" || left === "k-anonymity") {
                        const k = Number(c.rightOperand);
                        if (!Number.isNaN(k) && k > 0) {
                            state.minGroupSize = Math.max(state.minGroupSize, k);
                        }
                    }
                }
            }
        }
    };
    const inspectOne = (p) => {
        if (!p)
            return;
        if (typeof p === "string") {
            const norm = p.trim().toLowerCase();
            if (norm === "deny") {
                state.deny = true;
            }
            else if (norm === "zero_microdata") {
                state.aggregateOnly = true;
                state.minGroupSize = Math.max(state.minGroupSize, 5);
            }
            else if (norm.startsWith("{")) {
                try {
                    inspectOne(JSON.parse(p));
                }
                catch {
                    state.deny = true;
                }
            }
            return;
        }
        if (typeof p === "object") {
            const pType = String(p.type || "").trim().toLowerCase();
            if (pType === "opa" || pType === "rego" || pType === "xacml") {
                state.unsupportedEngine = p.type;
                return;
            }
            if (typeof p.profile === "string") {
                inspectOne(p.profile);
            }
            if (typeof p.min_group_size === "number" && p.min_group_size > 0) {
                state.minGroupSize = Math.max(state.minGroupSize, p.min_group_size);
            }
            if (Array.isArray(p.rules)) {
                for (const r of p.rules) {
                    if (!r || typeof r !== "object")
                        continue;
                    if (r.deny_access)
                        state.deny = true;
                    if (r.aggregate_only) {
                        state.aggregateOnly = true;
                        state.minGroupSize = Math.max(state.minGroupSize, Number(r.min_group_size) || 5);
                    }
                    if (Array.isArray(r.pii_columns))
                        state.restrictedCols.push(...r.pii_columns);
                    if (Array.isArray(r.hidden_columns))
                        state.restrictedCols.push(...r.hidden_columns);
                }
            }
            if (p.inline && typeof p.inline === "object") {
                inspectOdrl(p.inline);
            }
            if (p.permission || p.prohibition || p["odrl:permission"] || p["odrl:prohibition"] || p["@graph"]) {
                inspectOdrl(p);
            }
            if ((p.path || p.ref) && !p.inline && !p.rules && !p.profile) {
                state.unsupportedEngine = p.path || p.ref;
            }
        }
    };
    inspectOne(policyInput);
    if (Array.isArray(policiesList)) {
        for (const ps of policiesList)
            inspectOne(ps);
    }
    if (state.aggregateOnly) {
        state.minGroupSize = Math.max(5, state.minGroupSize);
    }
    return state;
}
/**
 * Enforces OE3 (§14.5): W3C ODRL 2.2 / DPV zero_microdata (min_group_size: 5).
 * Blocks unprivileged raw row reads (odrl:read) and unaggregated/unsafe SQL fail-closed.
 */
export function evaluatePolicyAccess(policy, sqlQuery, options) {
    const summary = extractPolicySummary(policy, options?.policies);
    const isTrustedAdmin = options?.authenticityStatus === "trusted-signer" &&
        (options?.callerRole === "admin" || options?.callerRole === "analyst");
    if (summary.unsupportedEngine) {
        return {
            allowed: false,
            policy: "zero_microdata",
            reason: `OE3-POLICY-VIOLATION: external policy '${summary.unsupportedEngine}' cannot be evaluated inline (fail-closed).`,
            aggregate_only: true,
            min_group_size: Math.max(5, summary.minGroupSize),
            requires_signature: true,
        };
    }
    if (summary.deny && options?.authenticityStatus !== "trusted-signer") {
        return {
            allowed: false,
            policy: "deny",
            reason: "OE3-POLICY-VIOLATION: Access explicitly denied by 'deny' policy.",
            aggregate_only: true,
            min_group_size: summary.minGroupSize,
            requires_signature: true,
        };
    }
    if (!summary.aggregateOnly && summary.restrictedCols.length === 0) {
        return {
            allowed: true,
            policy: "allow_all",
            aggregate_only: false,
            min_group_size: 0,
        };
    }
    if (isTrustedAdmin) {
        return {
            allowed: true,
            policy: "zero_microdata",
            aggregate_only: false,
            min_group_size: summary.minGroupSize,
        };
    }
    const effectiveMin = Math.max(5, summary.minGroupSize || 5);
    if (!sqlQuery) {
        const action = normalizeOdrlToken(options?.action || "odrl:read");
        if (summary.aggregateOnly && action !== "aggregate") {
            return {
                allowed: false,
                policy: "zero_microdata",
                reason: `OE3-POLICY-VIOLATION: Dataset governed by 'zero_microdata' (min_group_size=${effectiveMin}); unprivileged raw row reads (odrl:read) are prohibited fail-closed.`,
                aggregate_only: true,
                min_group_size: effectiveMin,
                requires_signature: true,
            };
        }
        return {
            allowed: true,
            policy: "zero_microdata",
            aggregate_only: summary.aggregateOnly,
            min_group_size: effectiveMin,
        };
    }
    const sanitized = stripSqlCommentsAndLiterals(sqlQuery).trim();
    if (/\bSELECT\s+(?:DISTINCT\s+)?\*/i.test(sanitized)) {
        return {
            allowed: false,
            policy: "zero_microdata",
            reason: "OE3-POLICY-VIOLATION: SELECT * is prohibited under zero_microdata / restricted column policies.",
            aggregate_only: true,
            min_group_size: effectiveMin,
            requires_signature: true,
        };
    }
    for (const col of summary.restrictedCols) {
        if (!col)
            continue;
        const colRe = new RegExp(`\\b${col.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`, "i");
        if (colRe.test(sanitized)) {
            return {
                allowed: false,
                policy: "zero_microdata",
                reason: `OE3-POLICY-VIOLATION: Column '${col}' is restricted/PII under dataset policy.`,
                aggregate_only: true,
                min_group_size: effectiveMin,
                requires_signature: true,
            };
        }
    }
    if (summary.aggregateOnly) {
        const hasAgg = /\b(COUNT|SUM|AVG|MIN|MAX|MEDIAN|STDDEV|VARIANCE|APPROX_COUNT_DISTINCT)\s*\(/i.test(sanitized);
        const hasGroupBy = /\bGROUP\s+BY\b/i.test(sanitized);
        if (!hasAgg && !hasGroupBy) {
            return {
                allowed: false,
                policy: "zero_microdata",
                reason: `OE3-POLICY-VIOLATION: Raw row SQL query rejected under 'zero_microdata' (min_group_size=${effectiveMin}). Statistical aggregation is required.`,
                aggregate_only: true,
                min_group_size: effectiveMin,
                requires_signature: true,
            };
        }
        if (hasGroupBy) {
            const havingMatch = sanitized.match(/\bHAVING\b([\s\S]*?)(?:\bORDER\s+BY\b|\bLIMIT\b|$)/i);
            if (!havingMatch) {
                return {
                    allowed: false,
                    policy: "zero_microdata",
                    reason: `OE3-POLICY-VIOLATION: Grouped queries under zero_microdata MUST enforce 'HAVING COUNT(*) >= ${effectiveMin}'.`,
                    aggregate_only: true,
                    min_group_size: effectiveMin,
                    requires_signature: true,
                };
            }
            const orBranches = havingMatch[1].split(/\bOR\b/i);
            const countRe = /\bCOUNT\s*\(\s*(?:\*|1|[a-zA-Z0-9_.]+)\s*\)\s*>=\s*(\d+)/i;
            for (const branch of orBranches) {
                const m = branch.match(countRe);
                if (!m) {
                    return {
                        allowed: false,
                        policy: "zero_microdata",
                        reason: `OE3-POLICY-VIOLATION: Every HAVING branch must enforce 'COUNT(*) >= ${effectiveMin}'.`,
                        aggregate_only: true,
                        min_group_size: effectiveMin,
                        requires_signature: true,
                    };
                }
                const k = parseInt(m[1], 10);
                if (k < effectiveMin) {
                    return {
                        allowed: false,
                        policy: "zero_microdata",
                        reason: `OE3-POLICY-VIOLATION: HAVING COUNT(*) >= ${k} is below required min_group_size=${effectiveMin}.`,
                        aggregate_only: true,
                        min_group_size: effectiveMin,
                        requires_signature: true,
                    };
                }
            }
        }
    }
    return {
        allowed: true,
        policy: summary.aggregateOnly ? "zero_microdata" : "allow_all",
        aggregate_only: summary.aggregateOnly,
        min_group_size: effectiveMin,
    };
}
const KNOWN_OKF_FRONTMATTER_KEYS = new Set([
    "type", "title", "description", "resource", "license", "tags", "dimensions",
    "skos", "exact_match", "close_match", "broader", "nature", "status",
    "supersedes", "superseded_by", "stale_after", "sources", "relations",
    "generated", "verified", "freshness", "contracts", "policy", "policies",
    "semantic_fields", "spatial", "temporal", "quality", "lineage", "emitter",
    "attester", "signatures", "_extras", "custom_fields", "resources",
]);
function mergeExtras(dst, ns, kv) {
    const normNs = ns.trim().toLowerCase();
    if (!normNs || !kv || Object.keys(kv).length === 0)
        return;
    if (!dst[normNs])
        dst[normNs] = {};
    Object.assign(dst[normNs], kv);
}
function detectManifestFormat(content) {
    const trimmed = content.trim();
    if (trimmed.startsWith("---"))
        return "okf";
    try {
        const raw = JSON.parse(trimmed);
        if (raw && typeof raw === "object" && !Array.isArray(raw)) {
            if ("stac_version" in raw)
                return "stac";
            if (raw["@context"] && typeof raw["@context"] === "object") {
                return "dcat";
            }
            if (typeof raw["@context"] === "string") {
                return raw["@context"].includes("schema.org") ? "schema-org" : "dcat";
            }
            if (typeof raw["@type"] === "string") {
                return raw["@type"].toLowerCase() === "dataset" ? "schema-org" : "dcat";
            }
            if ("extras" in raw || "notes" in raw || "license_id" in raw)
                return "ckan";
            if ("resources" in raw)
                return "datapackage";
        }
    }
    catch {
        // Non-JSON content
    }
    return "okf";
}
function importOKFMarkdown(content, fallbackId = "dataset") {
    const { frontmatter, body, hasFrontmatter } = splitConceptDocument(content);
    if (!hasFrontmatter) {
        throw new Error("Document lacks valid OKF YAML frontmatter delimiters '---'");
    }
    const rawMap = parseYamlDocument(frontmatter);
    const norm = normalizeW3CFrontmatter(rawMap);
    const customFields = norm.custom_fields && typeof norm.custom_fields === "object" ? { ...norm.custom_fields } : {};
    for (const [k, v] of Object.entries(norm)) {
        if (!KNOWN_OKF_FRONTMATTER_KEYS.has(k)) {
            customFields[k] = v;
        }
    }
    const extras = {};
    if (norm._extras && typeof norm._extras === "object") {
        for (const [ns, kv] of Object.entries(norm._extras)) {
            if (kv && typeof kv === "object")
                mergeExtras(extras, ns, kv);
        }
    }
    const title = String(norm.title || fallbackId || "dataset");
    const id = fallbackId && fallbackId !== "dataset" ? fallbackId : slugify(title) || "dataset";
    const resources = Array.isArray(norm.resources) ? norm.resources : [];
    const manifest = {
        type: String(norm.type || "dcat:Dataset"),
        title,
        description: norm.description,
        resource: norm.resource,
        license: norm.license,
        tags: Array.isArray(norm.tags) ? norm.tags : undefined,
        dimensions: Array.isArray(norm.dimensions) ? norm.dimensions : [],
        skos: Array.isArray(norm.skos) ? norm.skos : undefined,
        exact_match: Array.isArray(norm.exact_match) ? norm.exact_match : undefined,
        close_match: Array.isArray(norm.close_match) ? norm.close_match : undefined,
        broader: Array.isArray(norm.broader) ? norm.broader : undefined,
        nature: norm.nature,
        status: norm.status,
        supersedes: norm.supersedes,
        superseded_by: norm.superseded_by,
        stale_after: norm.stale_after,
        sources: norm.sources,
        relations: norm.relations,
        generated: norm.generated,
        verified: norm.verified,
        contracts: norm.contracts,
        policy: norm.policy,
        policies: norm.policies,
        semantic_fields: norm.semantic_fields,
        spatial: norm.spatial,
        temporal: norm.temporal,
        quality: norm.quality,
        lineage: norm.lineage && typeof norm.lineage === "object" ? norm.lineage : { version: "1.0.0" },
        signatures: norm.signatures,
        _extras: Object.keys(extras).length > 0 ? extras : undefined,
        custom_fields: Object.keys(customFields).length > 0 ? customFields : undefined,
    };
    return {
        id,
        manifest,
        description: String(norm.description || ""),
        resources,
        raw_content: body.trim(),
    };
}
function importDataPackageLike(content, sourceNS) {
    const nsKey = sourceNS === "ckan" ? "ckan" : "frictionless";
    let raw;
    try {
        raw = JSON.parse(content);
    }
    catch {
        raw = parseYamlDocument(content);
    }
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
        throw new Error(`Expected JSON/YAML object for ${sourceNS} manifest`);
    }
    const knownKeys = new Set([
        "name", "id", "title", "notes", "description", "license",
        "license_id", "version", "keywords", "tags", "resources", "extras", "custom",
    ]);
    const envelopeKnown = new Set([
        "dimensions", "skos", "spatial", "temporal", "status", "stale_after",
        "nature", "generated", "verified", "policy", "policies", "signatures",
        "emitter", "okf_custom_fields", "_extras",
    ]);
    const id = String(raw.name || raw.id || "");
    const title = String(raw.title || id || "dataset");
    const description = String(raw.description || raw.notes || "");
    const license = String(raw.license || raw.license_id || "");
    const version = String(raw.version || "");
    let tags;
    if (Array.isArray(raw.keywords)) {
        tags = raw.keywords.map(String).filter(Boolean);
    }
    else if (Array.isArray(raw.tags)) {
        tags = raw.tags
            .map((t) => (typeof t === "string" ? t : t?.name || ""))
            .filter(Boolean);
    }
    const extras = {};
    const manifest = {
        type: "dcat:Dataset",
        nature: "tabular",
        title,
        description: description || undefined,
        license: license || undefined,
        tags,
        dimensions: [],
        lineage: { version: version || "1.0.0" },
    };
    for (const envKey of ["extras", "custom"]) {
        const env = raw[envKey];
        if (env && typeof env === "object" && !Array.isArray(env)) {
            if (Array.isArray(env.dimensions))
                manifest.dimensions = env.dimensions;
            if (Array.isArray(env.skos))
                manifest.skos = env.skos;
            if (env.spatial)
                manifest.spatial = env.spatial;
            if (env.temporal)
                manifest.temporal = env.temporal;
            if (env.status)
                manifest.status = env.status;
            if (env.stale_after)
                manifest.stale_after = env.stale_after;
            if (env.nature)
                manifest.nature = env.nature;
            if (env.generated)
                manifest.generated = env.generated;
            if (Array.isArray(env.verified))
                manifest.verified = env.verified;
            if (env.policy !== undefined)
                manifest.policy = env.policy;
            if (Array.isArray(env.policies))
                manifest.policies = env.policies;
            if (Array.isArray(env.signatures))
                manifest.signatures = env.signatures;
            if (env.okf_custom_fields)
                manifest.custom_fields = env.okf_custom_fields;
            if (env._extras && typeof env._extras === "object") {
                for (const [fNs, fKv] of Object.entries(env._extras)) {
                    if (fKv && typeof fKv === "object")
                        mergeExtras(extras, fNs, fKv);
                }
            }
            for (const [ek, ev] of Object.entries(env)) {
                if (!envelopeKnown.has(ek)) {
                    mergeExtras(extras, nsKey, { [ek]: ev });
                }
            }
        }
        else if (Array.isArray(env)) {
            mergeExtras(extras, nsKey, { ckan_extras_list: env });
        }
    }
    for (const [k, v] of Object.entries(raw)) {
        if (!knownKeys.has(k)) {
            mergeExtras(extras, nsKey, { [k]: v });
        }
    }
    if (raw.notes !== undefined && raw.description === undefined) {
        mergeExtras(extras, nsKey, { notes: raw.notes });
    }
    if (raw.license_id !== undefined && raw.license === undefined) {
        mergeExtras(extras, nsKey, { license_id: raw.license_id });
    }
    if (Object.keys(extras).length > 0) {
        manifest._extras = extras;
    }
    const resources = Array.isArray(raw.resources)
        ? raw.resources.map((r, idx) => ({
            name: r.name || `resource_${idx}`,
            path: r.path || r.url || "",
            format: String(r.format || "").toLowerCase(),
            description: r.description,
            bytes: r.bytes,
            hash: r.hash || r.sha256,
        }))
        : [];
    return {
        id: id || slugify(title) || "dataset",
        manifest,
        description,
        resources,
    };
}
const OKF_DCAT_INLINE_CONTEXT = {
    "@version": 1.1,
    "@vocab": "urn:okf:ns:v0.3#",
    okf: "urn:okf:ns:v0.3#",
    dcat: "http://www.w3.org/ns/dcat#",
    dcterms: "http://purl.org/dc/terms/",
    dct: "http://purl.org/dc/terms/",
    prov: "http://www.w3.org/ns/prov#",
    skos: "http://www.w3.org/2004/02/skos/core#",
    odrl: "http://www.w3.org/ns/odrl/2/",
    dpv: "https://w3id.org/dpv#",
    dqv: "http://www.w3.org/ns/dqv#",
    qudt: "http://qudt.org/schema/qudt/",
    owl: "http://www.w3.org/2002/07/owl#",
    schema: "https://schema.org/",
    spdx: "http://spdx.org/rdf/terms#",
};
function importDCATJSON(content) {
    const raw = JSON.parse(content);
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
        throw new Error("Invalid DCAT JSON-LD object");
    }
    const known = new Set([
        "@context", "@type", "@id", "dct:title", "dcterms:title", "title",
        "dct:description", "dcterms:description", "description", "dct:license", "dcterms:license", "license",
        "dct:issued", "dct:modified", "owl:versionInfo", "dcat:keyword", "dcat:theme",
        "skos:exactMatch", "skos:closeMatch", "skos:broader", "dct:conformsTo", "dcterms:conformsTo", "dcat:conformsTo",
        "prov:wasDerivedFrom", "prov:qualifiedGeneration", "prov:wasAttributedTo",
        "odrl:hasPolicy", "okf:policies", "okf:nature", "okf:status", "okf:staleAfter",
        "okf:dimensions", "okf:semanticFields", "dct:spatial", "dct:temporal",
        "dqv:hasQualityMeasurement", "prov:wasGeneratedBy", "prov:wasGeneratedByActivity", "okf:signatures",
        "dcat:distribution", "_extras", "okf:customFields",
    ]);
    const title = String(raw["dct:title"] || raw["dcterms:title"] || raw.title || raw["@id"] || "dataset");
    const description = String(raw["dct:description"] || raw["dcterms:description"] || raw.description || "");
    const license = raw["dct:license"] || raw["dcterms:license"] || raw.license;
    const extras = {};
    if (raw._extras && typeof raw._extras === "object") {
        for (const [ns, kv] of Object.entries(raw._extras)) {
            if (kv && typeof kv === "object")
                mergeExtras(extras, ns, kv);
        }
    }
    for (const [k, v] of Object.entries(raw)) {
        if (!known.has(k)) {
            mergeExtras(extras, "dcat", { [k]: v });
        }
    }
    const dists = Array.isArray(raw["dcat:distribution"]) ? raw["dcat:distribution"] : [];
    const resources = dists.map((d, idx) => ({
        name: d["dcterms:title"] || d["dct:title"] || d.name || `dist_${idx}`,
        path: d["dcat:accessURL"] || d.accessURL || "",
        format: String(d["dct:format"] || d["dcterms:format"] || d.format || "").toLowerCase(),
        description: d["dcterms:description"] || d["dct:description"],
        bytes: d["dcat:byteSize"],
        hash: d["spdx:checksum"],
    }));
    const manifest = {
        type: String(raw["@type"] || "dcat:Dataset"),
        title,
        description: description || undefined,
        resource: raw["@id"],
        license,
        tags: raw["dcat:keyword"],
        dimensions: Array.isArray(raw["okf:dimensions"]) ? raw["okf:dimensions"] : [],
        skos: raw["dcat:theme"],
        exact_match: raw["skos:exactMatch"],
        close_match: raw["skos:closeMatch"],
        broader: raw["skos:broader"],
        contracts: raw["dct:conformsTo"] ?? raw["dcterms:conformsTo"] ?? raw["dcat:conformsTo"],
        sources: raw["prov:wasDerivedFrom"],
        generated: raw["prov:qualifiedGeneration"],
        verified: raw["prov:wasAttributedTo"],
        policy: raw["odrl:hasPolicy"],
        policies: raw["okf:policies"],
        nature: raw["okf:nature"],
        status: raw["okf:status"],
        stale_after: raw["okf:staleAfter"],
        semantic_fields: raw["okf:semanticFields"],
        spatial: raw["dct:spatial"],
        temporal: raw["dct:temporal"],
        quality: raw["dqv:hasQualityMeasurement"],
        signatures: raw["okf:signatures"],
        lineage: {
            version: raw["owl:versionInfo"] || "1.0.0",
            updated_at: raw["dct:modified"],
            transformations: raw["prov:wasGeneratedBy"] ?? raw["prov:wasGeneratedByActivity"],
        },
        _extras: Object.keys(extras).length > 0 ? extras : undefined,
        custom_fields: raw["okf:customFields"],
    };
    return {
        id: slugify(String(raw["@id"] || title)) || "dataset",
        manifest,
        description,
        resources,
    };
}
function importSTACJSON(content) {
    const raw = JSON.parse(content);
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
        throw new Error("Invalid STAC JSON object");
    }
    const props = raw.properties && typeof raw.properties === "object" ? raw.properties : {};
    const id = String(raw.id || "");
    const title = String(raw.title || props.title || id || "dataset");
    const description = String(raw.description || props.description || "");
    const license = raw.license || props.license;
    const extras = {};
    if (raw._extras && typeof raw._extras === "object") {
        for (const [ns, kv] of Object.entries(raw._extras)) {
            if (kv && typeof kv === "object")
                mergeExtras(extras, ns, kv);
        }
    }
    const stacProps = {};
    for (const [pk, pv] of Object.entries(props)) {
        if (!["title", "description", "license", "datetime", "start_datetime", "end_datetime"].includes(pk)) {
            stacProps[pk] = pv;
        }
    }
    if (Object.keys(stacProps).length > 0) {
        mergeExtras(extras, "stac", { properties: stacProps });
    }
    for (const [k, v] of Object.entries(raw)) {
        if (!["id", "title", "description", "license", "bbox", "properties", "assets", "_extras"].includes(k)) {
            mergeExtras(extras, "stac", { [k]: v });
        }
    }
    const resources = [];
    if (raw.assets && typeof raw.assets === "object") {
        for (const [assetName, assetVal] of Object.entries(raw.assets)) {
            if (!assetVal || typeof assetVal !== "object")
                continue;
            const a = assetVal;
            resources.push({
                name: assetName,
                path: a.href || "",
                format: a.type || "",
                description: a.title || a.description,
            });
        }
    }
    const dt = props.datetime || props.start_datetime;
    const manifest = {
        type: "dcat:Dataset",
        nature: "geospatial",
        title,
        description: description || undefined,
        license,
        dimensions: [],
        spatial: Array.isArray(raw.bbox) && raw.bbox.length >= 4 ? { bbox: raw.bbox } : undefined,
        temporal: dt ? { start: dt, end: props.end_datetime || dt } : undefined,
        lineage: { version: "1.0.0" },
        _extras: Object.keys(extras).length > 0 ? extras : undefined,
    };
    return {
        id: id || slugify(title) || "dataset",
        manifest,
        description,
        resources,
    };
}
function importSchemaOrgJSON(content) {
    const raw = JSON.parse(content);
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
        throw new Error("Invalid Schema.org JSON-LD object");
    }
    const title = String(raw.name || raw.headline || raw["@id"] || "dataset");
    const description = String(raw.description || "");
    const known = new Set([
        "@context", "@type", "@id", "url", "name", "headline",
        "description", "license", "keywords", "distribution", "_extras",
    ]);
    const extras = {};
    if (raw._extras && typeof raw._extras === "object") {
        for (const [ns, kv] of Object.entries(raw._extras)) {
            if (kv && typeof kv === "object")
                mergeExtras(extras, ns, kv);
        }
    }
    for (const [k, v] of Object.entries(raw)) {
        if (!known.has(k)) {
            mergeExtras(extras, "schema_org", { [k]: v });
        }
    }
    let tags;
    if (Array.isArray(raw.keywords)) {
        tags = raw.keywords.map(String).filter(Boolean);
    }
    else if (typeof raw.keywords === "string" && raw.keywords.trim()) {
        tags = raw.keywords.split(",").map((s) => s.trim()).filter(Boolean);
    }
    const resources = Array.isArray(raw.distribution)
        ? raw.distribution.map((d, idx) => ({
            name: d.name || `dist_${idx}`,
            path: d.contentUrl || d.url || "",
            format: d.encodingFormat || "",
            description: d.description,
        }))
        : [];
    return {
        id: slugify(String(raw["@id"] || title)) || "dataset",
        manifest: {
            type: "dcat:Dataset",
            title,
            description: description || undefined,
            resource: raw["@id"] || raw.url,
            license: raw.license,
            tags,
            dimensions: [],
            lineage: { version: "1.0.0" },
            _extras: Object.keys(extras).length > 0 ? extras : undefined,
        },
        description,
        resources,
    };
}
function exportOKFMarkdown(dp) {
    const mf = { ...dp.manifest };
    if (!mf.description && dp.description)
        mf.description = dp.description;
    const fmObj = {};
    const orderedKeys = [
        "type", "nature", "title", "description", "resource", "license", "tags",
        "dimensions", "skos", "exact_match", "close_match", "broader", "status",
        "supersedes", "superseded_by", "stale_after", "sources", "relations",
        "generated", "verified", "contracts", "policy", "policies",
        "semantic_fields", "spatial", "temporal", "quality", "lineage", "signatures",
    ];
    for (const k of orderedKeys) {
        const val = mf[k];
        if (val !== undefined && val !== null) {
            if (Array.isArray(val) && val.length === 0 && k !== "dimensions")
                continue;
            fmObj[k] = val;
        }
    }
    if (dp.resources && dp.resources.length > 0) {
        fmObj.resources = dp.resources;
    }
    if (mf._extras && Object.keys(mf._extras).length > 0) {
        fmObj._extras = mf._extras;
    }
    if (mf.custom_fields && typeof mf.custom_fields === "object") {
        for (const [ck, cv] of Object.entries(mf.custom_fields)) {
            if (!(ck in fmObj))
                fmObj[ck] = cv;
        }
    }
    const fmYaml = serializeYamlDocument(fmObj);
    const body = dp.raw_content && dp.raw_content.trim()
        ? dp.raw_content.trim()
        : `# ${mf.title || dp.id}\n\n${dp.description || mf.description || ""}`.trim();
    return `---\n${fmYaml}\n---\n\n${body}\n`;
}
function exportDCATJSON(dp) {
    const mf = dp.manifest;
    let dcatType = String(mf.type || "").trim();
    if (!dcatType || dcatType.toLowerCase() === "dataset")
        dcatType = "dcat:Dataset";
    else if (dcatType.toLowerCase() === "service")
        dcatType = "dcat:DataService";
    const desc = dp.description || mf.description;
    const keywords = mf.tags?.length ? mf.tags : mf.dimensions?.length ? mf.dimensions : undefined;
    const theme = mf.skos?.length ? mf.skos : mf.dimensions?.length ? mf.dimensions : undefined;
    const out = {
        "@context": OKF_DCAT_INLINE_CONTEXT,
        "@type": dcatType,
        "@id": mf.resource || dp.id || undefined,
        "dct:title": mf.title,
        "dct:description": desc || undefined,
        "dct:license": mf.license || undefined,
        "dct:modified": mf.lineage?.updated_at || undefined,
        "owl:versionInfo": mf.lineage?.version || undefined,
        "dcat:keyword": keywords,
        "dcat:theme": theme,
        "skos:exactMatch": mf.exact_match,
        "skos:closeMatch": mf.close_match,
        "skos:broader": mf.broader,
        "dct:conformsTo": mf.contracts,
        "prov:wasDerivedFrom": mf.sources,
        "prov:qualifiedGeneration": mf.generated,
        "prov:wasAttributedTo": mf.verified,
        "odrl:hasPolicy": mf.policy,
        "okf:policies": mf.policies,
        "okf:nature": mf.nature,
        "okf:status": mf.status,
        "okf:staleAfter": mf.stale_after,
        "okf:dimensions": mf.dimensions?.length ? mf.dimensions : undefined,
        "okf:semanticFields": mf.semantic_fields,
        "dct:spatial": mf.spatial,
        "dct:temporal": mf.temporal,
        "dqv:hasQualityMeasurement": mf.quality,
        "prov:wasGeneratedBy": mf.lineage?.transformations,
        "okf:signatures": mf.signatures,
        "okf:customFields": mf.custom_fields,
    };
    if (dp.resources?.length) {
        out["dcat:distribution"] = dp.resources.map((r) => {
            const dist = {
                "@type": "dcat:Distribution",
                "dcterms:title": r.name,
            };
            if (r.description)
                dist["dcterms:description"] = r.description;
            if (r.format)
                dist["dct:format"] = String(r.format).toLowerCase();
            if (r.path)
                dist["dcat:accessURL"] = r.path;
            if (r.bytes !== undefined)
                dist["dcat:byteSize"] = r.bytes;
            if (r.hash)
                dist["spdx:checksum"] = r.hash;
            return dist;
        });
    }
    if (mf._extras?.dcat) {
        for (const [k, v] of Object.entries(mf._extras.dcat)) {
            if (out[k] === undefined)
                out[k] = v;
        }
    }
    const remainingExtras = {};
    if (mf._extras) {
        for (const [ns, kv] of Object.entries(mf._extras)) {
            if (ns !== "dcat" && kv && Object.keys(kv).length > 0) {
                remainingExtras[ns] = kv;
            }
        }
    }
    if (Object.keys(remainingExtras).length > 0) {
        out._extras = remainingExtras;
    }
    for (const k of Object.keys(out)) {
        if (out[k] === undefined)
            delete out[k];
    }
    return JSON.stringify(out, null, 2);
}
function exportDataPackageLike(dp, targetNS) {
    const mf = dp.manifest;
    const nsExtras = mf._extras?.[targetNS] || {};
    const name = String(nsExtras.name || dp.id || slugify(mf.title || "dataset"));
    const out = {
        name,
        resources: (dp.resources || []).map((r) => {
            const res = { name: r.name, path: r.path };
            if (r.format)
                res.format = String(r.format).toLowerCase();
            if (r.description)
                res.description = r.description;
            if (r.bytes !== undefined)
                res.bytes = r.bytes;
            if (r.hash)
                res.hash = r.hash;
            return res;
        }),
    };
    if (mf.title)
        out.title = mf.title;
    const desc = dp.description || mf.description;
    if (desc)
        out.description = desc;
    if (mf.license)
        out.license = mf.license;
    if (mf.lineage?.version)
        out.version = mf.lineage.version;
    if (mf.tags?.length)
        out.keywords = mf.tags;
    for (const [k, v] of Object.entries(nsExtras)) {
        out[k] = v;
    }
    const envelope = {};
    if (mf.dimensions?.length)
        envelope.dimensions = mf.dimensions;
    if (mf.skos?.length)
        envelope.skos = mf.skos;
    if (mf.spatial)
        envelope.spatial = mf.spatial;
    if (mf.temporal)
        envelope.temporal = mf.temporal;
    if (mf.status)
        envelope.status = mf.status;
    if (mf.stale_after)
        envelope.stale_after = mf.stale_after;
    if (mf.nature)
        envelope.nature = mf.nature;
    if (mf.generated)
        envelope.generated = mf.generated;
    if (mf.verified?.length)
        envelope.verified = mf.verified;
    if (mf.policy !== undefined)
        envelope.policy = mf.policy;
    if (mf.policies?.length)
        envelope.policies = mf.policies;
    if (mf.signatures?.length)
        envelope.signatures = mf.signatures;
    if (mf.custom_fields && Object.keys(mf.custom_fields).length > 0) {
        envelope.okf_custom_fields = mf.custom_fields;
    }
    const foreignExtras = {};
    if (mf._extras) {
        for (const [ns, kv] of Object.entries(mf._extras)) {
            if (ns !== targetNS && kv && Object.keys(kv).length > 0) {
                foreignExtras[ns] = kv;
            }
        }
    }
    if (Object.keys(foreignExtras).length > 0) {
        envelope._extras = foreignExtras;
    }
    out[targetNS === "ckan" ? "extras" : "custom"] = envelope;
    return JSON.stringify(out, null, 2);
}
function exportSTACJSON(dp) {
    const mf = dp.manifest;
    const out = {
        stac_version: "1.0.0",
        type: "Feature",
        id: dp.id || slugify(mf.title || "dataset"),
    };
    if (mf.spatial?.bbox && mf.spatial.bbox.length >= 4) {
        out.bbox = mf.spatial.bbox;
    }
    const props = { title: mf.title };
    const desc = dp.description || mf.description;
    if (desc)
        props.description = desc;
    if (mf.license)
        props.license = mf.license;
    props.datetime = mf.temporal?.start || null;
    const stacExtras = mf._extras?.stac;
    if (stacExtras) {
        for (const [k, v] of Object.entries(stacExtras)) {
            if (k === "properties" && v && typeof v === "object") {
                Object.assign(props, v);
            }
            else {
                out[k] = v;
            }
        }
    }
    const otherExtras = {};
    if (mf._extras) {
        for (const [ns, kv] of Object.entries(mf._extras)) {
            if (ns !== "stac" && kv && Object.keys(kv).length > 0)
                otherExtras[ns] = kv;
        }
    }
    if (Object.keys(otherExtras).length > 0)
        out._extras = otherExtras;
    out.properties = props;
    const assets = {};
    for (const r of dp.resources || []) {
        const asset = { href: r.path };
        if (r.format)
            asset.type = r.format;
        if (r.description)
            asset.description = r.description;
        assets[r.name] = asset;
    }
    out.assets = assets;
    return JSON.stringify(out, null, 2);
}
function exportSchemaOrgJSON(dp) {
    const mf = dp.manifest;
    const out = {
        "@context": "https://schema.org/",
        "@type": "Dataset",
        name: mf.title,
    };
    const id = mf.resource || dp.id;
    if (id)
        out["@id"] = id;
    const desc = dp.description || mf.description;
    if (desc)
        out.description = desc;
    if (mf.license)
        out.license = mf.license;
    if (mf.tags?.length)
        out.keywords = mf.tags;
    if (mf._extras?.schema_org) {
        Object.assign(out, mf._extras.schema_org);
    }
    const otherExtras = {};
    if (mf._extras) {
        for (const [ns, kv] of Object.entries(mf._extras)) {
            if (ns !== "schema_org" && kv && Object.keys(kv).length > 0)
                otherExtras[ns] = kv;
        }
    }
    if (Object.keys(otherExtras).length > 0)
        out._extras = otherExtras;
    if (dp.resources?.length) {
        out.distribution = dp.resources.map((r) => {
            const dist = {
                "@type": "DataDownload",
                name: r.name,
                contentUrl: r.path,
            };
            if (r.format)
                dist.encodingFormat = r.format;
            if (r.description)
                dist.description = r.description;
            return dist;
        });
    }
    return JSON.stringify(out, null, 2);
}
function normalizeFormatName(fmt) {
    const norm = (fmt || "").trim().toLowerCase();
    if (["okf", "okf-markdown", "md", "markdown"].includes(norm))
        return "okf";
    if (["dcat", "w3c", "w3c-jsonld", "jsonld"].includes(norm))
        return "dcat";
    if (norm === "ckan")
        return "ckan";
    if (["datapackage", "frictionless"].includes(norm))
        return "datapackage";
    if (norm === "stac")
        return "stac";
    if (["schema-org", "schema.org", "schema"].includes(norm))
        return "schema-org";
    return norm;
}
function translateManifestPureTS(content, targetFormat, sourceFormat = "auto") {
    const srcRaw = (sourceFormat || "auto").trim().toLowerCase();
    const src = srcRaw === "" || srcRaw === "auto" ? detectManifestFormat(content) : normalizeFormatName(srcRaw);
    const tgt = normalizeFormatName(targetFormat);
    let dp;
    switch (src) {
        case "okf":
            dp = importOKFMarkdown(content);
            break;
        case "dcat":
            dp = importDCATJSON(content);
            break;
        case "ckan":
            dp = importDataPackageLike(content, "ckan");
            break;
        case "datapackage":
            dp = importDataPackageLike(content, "datapackage");
            break;
        case "stac":
            dp = importSTACJSON(content);
            break;
        case "schema-org":
            dp = importSchemaOrgJSON(content);
            break;
        default:
            throw new Error(`Unsupported source format '${sourceFormat}'`);
    }
    switch (tgt) {
        case "okf":
            return exportOKFMarkdown(dp);
        case "dcat":
            return exportDCATJSON(dp);
        case "ckan":
            return exportDataPackageLike(dp, "ckan");
        case "datapackage":
            return exportDataPackageLike(dp, "frictionless");
        case "stac":
            return exportSTACJSON(dp);
        case "schema-org":
            return exportSchemaOrgJSON(dp);
        default:
            throw new Error(`Unsupported target format '${targetFormat}'`);
    }
}
/**
 * Synchronously performs bijective metadata manifest translation across
 * `okf`, `dcat`, `ckan`, `datapackage`, `stac`, and `schema-org`, preserving `_extras`.
 * Delegates to synchronous `(globalThis as any).OKF?.translate` / `DataMesh?.translate` if available.
 */
export function translateManifestSync(content, targetFormat, sourceFormat = "auto") {
    const wasmRuntime = globalThis.OKF || globalThis.DataMesh;
    if (wasmRuntime && typeof wasmRuntime.translate === "function") {
        try {
            const maybeResult = wasmRuntime.translate(content, targetFormat, sourceFormat);
            if (typeof maybeResult === "string") {
                return maybeResult;
            }
        }
        catch {
            // Fall back to pure-TS translator
        }
    }
    return translateManifestPureTS(content, targetFormat, sourceFormat);
}
/**
 * Performs bijective metadata manifest translation across
 * `okf`, `dcat`, `ckan`, `datapackage`, `stac`, and `schema-org`, preserving `_extras`.
 * Delegates to `(globalThis as any).OKF?.translate` or `(globalThis as any).DataMesh?.translate`
 * when the Go WASM runtime is loaded, with pure-TS fallback.
 */
export async function translateManifest(content, targetFormat, sourceFormat = "auto") {
    const wasmRuntime = globalThis.OKF || globalThis.DataMesh;
    if (wasmRuntime && typeof wasmRuntime.translate === "function") {
        try {
            const out = await wasmRuntime.translate(content, targetFormat, sourceFormat);
            if (typeof out === "string" && out.length > 0) {
                return out;
            }
        }
        catch {
            // Fall back to pure-TS translator
        }
    }
    return translateManifestPureTS(content, targetFormat, sourceFormat);
}
/**
 * Parses a DataPackage manifest from raw JSON or YAML content.
 * Accepts an optional custom YAML parser callback (e.g. js-yaml) or falls back to
 * JSON parsing and pure-TS YAML parser.
 */
export function parseDataPackageManifest(rawContent, options) {
    if (!rawContent || typeof rawContent !== 'string')
        return null;
    const trimmed = rawContent.trim();
    if (!trimmed)
        return null;
    const toPackage = (rawObj) => {
        const parsed = normalizeW3CFrontmatter(rawObj);
        return {
            name: parsed.name,
            title: parsed.title,
            description: parsed.description,
            spatial: parsed.spatial,
            temporal: parsed.temporal,
            quality: parsed.quality,
            resources: normalizeManifestResources(parsed.resources),
        };
    };
    // 1. JSON parsing
    if (trimmed.startsWith('{') || (options?.filePath && options.filePath.endsWith('.json'))) {
        try {
            const parsed = JSON.parse(trimmed);
            if (parsed && typeof parsed === 'object') {
                return toPackage(parsed);
            }
        }
        catch {
            // Fall through to other parsers
        }
    }
    // 2. Custom YAML parser if injected (e.g. yaml.load in Node or browser)
    if (options?.yamlParser) {
        try {
            const parsed = options.yamlParser(trimmed);
            if (parsed && typeof parsed === 'object') {
                return toPackage(parsed);
            }
        }
        catch {
            // Fall through to built-in YAML parser
        }
    }
    // 3. Built-in YAML parser with lightweight scanner fallback
    try {
        const parsedYaml = parseYamlDocument(trimmed);
        if (parsedYaml && Object.keys(parsedYaml).length > 0) {
            return {
                ...toPackage(parsedYaml),
                resources: Array.isArray(parsedYaml.resources)
                    ? normalizeManifestResources(parsedYaml.resources)
                    : parseSimpleYamlResources(trimmed).map((r) => ({ name: r.name || '', path: r.path || '' })),
            };
        }
        const scannedResources = parseSimpleYamlResources(trimmed);
        const titleMatch = trimmed.match(/^title:\s*(.+)$/m);
        const nameMatch = trimmed.match(/^name:\s*(.+)$/m);
        const descMatch = trimmed.match(/^description:\s*(.+)$/m);
        return {
            name: nameMatch ? nameMatch[1].trim().replace(/^['"]|['"]$/g, '') : undefined,
            title: titleMatch ? titleMatch[1].trim().replace(/^['"]|['"]$/g, '') : undefined,
            description: descMatch ? descMatch[1].trim().replace(/^['"]|['"]$/g, '') : undefined,
            resources: scannedResources.map((r) => ({
                name: r.name || '',
                path: r.path || '',
            })),
        };
    }
    catch {
        return null;
    }
}
/**
 * Lightweight scanner extracting resource definitions from datapackage.yaml/yml text.
 */
export function parseSimpleYamlResources(text) {
    const resources = [];
    const lines = text.split('\n');
    let inResources = false;
    let currentRes = null;
    for (const rawLine of lines) {
        const line = rawLine.trim();
        if (!line || line.startsWith('#'))
            continue;
        if (/^resources:\s*$/.test(line) || /^resources:/.test(line)) {
            inResources = true;
            continue;
        }
        if (inResources) {
            if (/^[a-zA-Z0-9_-]+:/.test(line) && !line.startsWith('-') && !rawLine.startsWith(' ') && !rawLine.startsWith('\t')) {
                if (currentRes) {
                    resources.push(currentRes);
                    currentRes = null;
                }
                break;
            }
            if (line.startsWith('-')) {
                if (currentRes) {
                    resources.push(currentRes);
                }
                currentRes = {};
                const content = line.replace(/^-\s*/, '').trim();
                const colonIdx = content.indexOf(':');
                if (colonIdx > 0) {
                    const key = content.substring(0, colonIdx).trim();
                    const val = content.substring(colonIdx + 1).trim().replace(/^['"]|['"]$/g, '');
                    if (key === 'name')
                        currentRes.name = val;
                    else if (key === 'path')
                        currentRes.path = val;
                }
            }
            else if (currentRes) {
                const colonIdx = line.indexOf(':');
                if (colonIdx > 0) {
                    const key = line.substring(0, colonIdx).trim();
                    const val = line.substring(colonIdx + 1).trim().replace(/^['"]|['"]$/g, '');
                    if (key === 'name')
                        currentRes.name = val;
                    else if (key === 'path')
                        currentRes.path = val;
                }
            }
        }
    }
    if (currentRes) {
        resources.push(currentRes);
    }
    return resources;
}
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
export function parseCanonicalUri(raw) {
    let trimmed = raw.trim().replace(/^['"`]|['"`]$/g, '');
    if (!trimmed)
        return null;
    let fragment;
    if (trimmed.includes("#")) {
        const hashIdx = trimmed.indexOf("#");
        const fragPart = trimmed.substring(hashIdx + 1).trim();
        if (fragPart)
            fragment = fragPart;
        trimmed = trimmed.substring(0, hashIdx).trim();
    }
    // 1. datamesh://, odkf://, or okf:// scheme
    if (trimmed.startsWith("datamesh://") || trimmed.startsWith("odkf://") || trimmed.startsWith("okf://")) {
        const rawClean = trimmed.split("://")[1].split("?")[0];
        const parts = rawClean.split("/").map((p) => p.trim()).filter(Boolean);
        if (parts.length >= 3) {
            const cat = parts[parts.length - 3];
            const ds = parts[parts.length - 2];
            const resRaw = parts[parts.length - 1].split(":")[0];
            return { catalog: cat, dataset: ds, resource: resRaw, ...(fragment ? { fragment } : {}) };
        }
        else if (parts.length === 2) {
            const resRaw = parts[1].split(":")[0];
            return { dataset: parts[0], resource: resRaw, ...(fragment ? { fragment } : {}) };
        }
        return null;
    }
    // 2. HTTP/HTTPS or file URLs (e.g. https://.../datasets/cartera-creditos/creditos.csv)
    if (trimmed.startsWith("http://") || trimmed.startsWith("https://") || trimmed.startsWith("file://")) {
        const cleanUrl = trimmed.split("?")[0].replace(/\/+$/, '');
        const urlParts = cleanUrl.split("/").filter(Boolean);
        if (urlParts.length >= 2) {
            const ds = urlParts[urlParts.length - 2];
            const resRaw = urlParts[urlParts.length - 1];
            const res = resRaw.includes(".") ? resRaw.substring(0, resRaw.lastIndexOf(".")) : resRaw;
            if (ds && res) {
                return { dataset: ds, resource: res, ...(fragment ? { fragment } : {}) };
            }
        }
    }
    // 3. Sovereign DNS reverse-lookup notation: <dataset>.<resource>@<catalog>
    if (trimmed.includes("@") && !trimmed.includes(":") && !trimmed.includes("/")) {
        const [left, cat] = trimmed.split("@");
        if (left && cat && left.includes(".")) {
            const dotIdx = left.indexOf(".");
            const ds = left.substring(0, dotIdx).trim();
            const res = left.substring(dotIdx + 1).trim();
            if (ds && res && cat.trim()) {
                return { catalog: cat.trim(), dataset: ds, resource: res, ...(fragment ? { fragment } : {}) };
            }
        }
    }
    // 4. Colon-separated format ('cat:ds:res' or 'ds:res')
    if (trimmed.includes(":") && !trimmed.startsWith("http://") && !trimmed.startsWith("https://") && !trimmed.startsWith("file://")) {
        const parts = trimmed.split(":");
        if (parts.length === 3) {
            const cat = parts[0].trim();
            const ds = parts[1].trim();
            const res = parts[2].trim();
            if (ds && res) {
                return { catalog: cat || undefined, dataset: ds, resource: res, ...(fragment ? { fragment } : {}) };
            }
        }
        else if (parts.length === 2) {
            const ds = parts[0].trim();
            const res = parts[1].trim();
            if (ds && res) {
                return { dataset: ds, resource: res, ...(fragment ? { fragment } : {}) };
            }
        }
    }
    // 5. Slash-separated format ('cat/ds/res' or 'ds/res')
    if (trimmed.includes("/")) {
        const parts = trimmed.split("/").map((p) => p.trim()).filter(Boolean);
        if (parts.length === 3) {
            return { catalog: parts[0], dataset: parts[1], resource: parts[2], ...(fragment ? { fragment } : {}) };
        }
        else if (parts.length === 2) {
            return { dataset: parts[0], resource: parts[1], ...(fragment ? { fragment } : {}) };
        }
    }
    return null;
}
/**
 * Resolves semantic correspondences between Dataset A's ValueLabels and Dataset B's ValueLabels
 * via their linked Concepts and SKOS anchors (shared external ontology URI or direct cross-dataset concept link).
 */
export function resolveConceptCorrespondences(sourceLabels, targetLabels, conceptCatalog = {}) {
    const nodes = { ...conceptCatalog };
    const enrich = (vls) => {
        for (const vl of vls) {
            const cid = (vl.concept_id || "").trim();
            if (!cid)
                continue;
            const ex = nodes[cid] || { concept_id: cid };
            nodes[cid] = {
                concept_id: cid,
                pref_label: ex.pref_label || vl.pref_label,
                notation: ex.notation || vl.notation,
                alt_labels: Array.from(new Set([...(ex.alt_labels || []), ...(vl.alt_labels || [])])),
                skos: ex.skos || [],
                exact_match: Array.from(new Set([...(ex.exact_match || []), ...(vl.exact_match || [])])),
                close_match: Array.from(new Set([...(ex.close_match || []), ...(vl.close_match || [])])),
                broader: Array.from(new Set([...(ex.broader || []), ...(vl.broader || [])])),
            };
        }
    };
    enrich(sourceLabels);
    enrich(targetLabels);
    const matchNodes = (a, b) => {
        if (a.concept_id && a.concept_id === b.concept_id) {
            return { shared: a.concept_id, predicate: "direct_concept_ref" };
        }
        if ((a.exact_match || []).includes(b.concept_id) || (a.skos || []).includes(b.concept_id)) {
            return { shared: b.concept_id, predicate: "direct_concept_ref" };
        }
        if ((b.exact_match || []).includes(a.concept_id) || (b.skos || []).includes(a.concept_id)) {
            return { shared: a.concept_id, predicate: "direct_concept_ref" };
        }
        for (const u of [...(a.exact_match || []), ...(a.skos || [])]) {
            if ((b.exact_match || []).includes(u) || ((a.exact_match || []).includes(u) && (b.skos || []).includes(u))) {
                return { shared: u, predicate: "skos:exactMatch" };
            }
        }
        for (const u of a.skos || []) {
            if ((b.skos || []).includes(u)) {
                return { shared: u, predicate: "skos_anchor" };
            }
        }
        const allB = new Set([...(b.exact_match || []), ...(b.skos || []), ...(b.close_match || [])]);
        for (const u of [...(a.exact_match || []), ...(a.skos || []), ...(a.close_match || [])]) {
            if (allB.has(u)) {
                return { shared: u, predicate: "skos:closeMatch" };
            }
        }
        return null;
    };
    const out = [];
    for (const s of sourceLabels) {
        const sCid = (s.concept_id || "").trim();
        if (!sCid || !nodes[sCid])
            continue;
        for (const t of targetLabels) {
            const tCid = (t.concept_id || "").trim();
            if (!tCid || !nodes[tCid])
                continue;
            const m = matchNodes(nodes[sCid], nodes[tCid]);
            if (m) {
                out.push({
                    source_value: s.raw_value,
                    source_concept_id: sCid,
                    target_value: t.raw_value,
                    target_concept_id: tCid,
                    shared_anchor_uri: m.shared,
                    match_predicate: m.predicate,
                });
            }
        }
    }
    return out.sort((x, y) => x.source_value.localeCompare(y.source_value) || x.target_value.localeCompare(y.target_value));
}
/**
 * Formats a ResourceTriad into canonical 'dataset:resource' or 'catalog:dataset:resource' string.
 */
export function toCanonicalTriad(triad) {
    if (triad.catalog) {
        return `${triad.catalog}:${triad.dataset}:${triad.resource}`;
    }
    return `${triad.dataset}:${triad.resource}`;
}
/**
 * Formats a ResourceTriad into sovereign 'datamesh://...' URI.
 */
export function toCanonicalUri(triad) {
    if (triad.catalog) {
        return `datamesh://${triad.catalog}/${triad.dataset}/${triad.resource}`;
    }
    return `datamesh://${triad.dataset}/${triad.resource}`;
}
/**
 * Returns the default catalog endpoint.
 * In a web browser, resolves to the current host's /llms.txt.
 * In headless/Node environments, defaults to the canonical Datos Bolivia catalog.
 */
export function getDefaultCatalogUrl() {
    if (typeof window !== "undefined" && window.location?.origin) {
        return `${window.location.origin}/llms.txt`;
    }
    return "https://datosbolivia.github.io/llms.txt";
}
/**
 * Parses raw CSV/TSV text into column headers and rows, safely respecting quotes and multiline values.
 */
export function parseCsv(text, delimiter) {
    const clean = text.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
    if (!clean.trim()) {
        return { columns: [], rows: [] };
    }
    const delim = delimiter || (clean.split("\n")[0].includes("\t") ? "\t" : ",");
    const rows = [];
    let currentRow = [];
    let currentField = "";
    let inQuotes = false;
    for (let i = 0; i < clean.length; i++) {
        const char = clean[i];
        const nextChar = clean[i + 1];
        if (char === '"') {
            if (inQuotes && nextChar === '"') {
                currentField += '"';
                i++;
            }
            else {
                inQuotes = !inQuotes;
            }
        }
        else if (char === delim && !inQuotes) {
            currentRow.push(currentField.trim());
            currentField = "";
        }
        else if (char === "\n" && !inQuotes) {
            currentRow.push(currentField.trim());
            if (currentRow.some((f) => f.length > 0)) {
                rows.push(currentRow);
            }
            currentRow = [];
            currentField = "";
        }
        else {
            currentField += char;
        }
    }
    if (currentField || currentRow.length > 0) {
        currentRow.push(currentField.trim());
        if (currentRow.some((f) => f.length > 0)) {
            rows.push(currentRow);
        }
    }
    if (rows.length === 0) {
        return { columns: [], rows: [] };
    }
    return {
        columns: rows[0],
        rows: rows.slice(1),
    };
}
/**
 * Checks whether an ArrayBuffer or Uint8Array contains Apache Parquet magic header 'PAR1'.
 */
export function isParquetBuffer(buffer) {
    if (!buffer)
        return false;
    const uint8 = buffer instanceof Uint8Array ? buffer : new Uint8Array(buffer);
    if (uint8.byteLength < 4)
        return false;
    return uint8[0] === 0x50 && uint8[1] === 0x41 && uint8[2] === 0x52 && uint8[3] === 0x31;
}
/**
 * Normalizes a raw cell value from a Parquet file to a standardized string representation.
 */
export function normalizeParquetValue(val) {
    if (val === null || val === undefined)
        return "";
    if (val instanceof Date) {
        return isNaN(val.getTime()) ? "" : val.toISOString().slice(0, 10);
    }
    if (typeof val === "bigint" || typeof val === "number" || typeof val === "boolean") {
        return String(val);
    }
    if (typeof val === "object") {
        try {
            return JSON.stringify(val);
        }
        catch {
            return String(val);
        }
    }
    return String(val).trim();
}
/**
 * Parses raw Apache Parquet binary data into column headers and string matrix rows.
 * Uses hyparquet engine.
 */
export async function parseParquet(buffer, options) {
    const arrayBuffer = (buffer instanceof Uint8Array
        ? buffer.buffer.slice(buffer.byteOffset, buffer.byteOffset + buffer.byteLength)
        : buffer);
    const meta = parquetMetadata(arrayBuffer);
    const totalCount = Number(meta.num_rows) || 0;
    let schemaCols = [];
    if (meta.schema && Array.isArray(meta.schema)) {
        schemaCols = meta.schema
            .filter((s) => s.num_children === undefined && s.name)
            .map((s) => s.name);
    }
    const requestedCols = options?.columns && options.columns.length > 0 ? options.columns : undefined;
    let readRows = [];
    await parquetRead({
        file: arrayBuffer,
        columns: requestedCols,
        rowStart: options?.rowStart,
        rowEnd: options?.rowEnd,
        rowFormat: "object",
        onComplete: (data) => {
            readRows = data || [];
        },
    });
    let columns = requestedCols || schemaCols;
    if (columns.length === 0 && readRows.length > 0) {
        columns = Object.keys(readRows[0]);
    }
    const rows = readRows.map((item) => {
        if (Array.isArray(item)) {
            return item.map(normalizeParquetValue);
        }
        if (item && typeof item === "object") {
            return columns.map((c) => normalizeParquetValue(item[c]));
        }
        return [normalizeParquetValue(item)];
    });
    return {
        columns,
        rows,
        total_count: totalCount,
    };
}
/**
 * Parses tabular content (either CSV text or Parquet buffer) into columns and rows.
 */
export async function parseTabular(data, hintFormatOrUrl) {
    if (typeof data === "string") {
        return parseCsv(data);
    }
    if (isParquetBuffer(data) || (hintFormatOrUrl && hintFormatOrUrl.toLowerCase().endsWith(".parquet"))) {
        return parseParquet(data);
    }
    const decoder = new TextDecoder("utf-8");
    return parseCsv(decoder.decode(data));
}
/**
 * DuckDB WASM Client Engine for Browser execution.
 * Lazily loads DuckDB-WASM via dynamic import and executes full ANSI SQL.
 */
export class DuckDBBrowserEngine {
    db = null;
    conn = null;
    initPromise = null;
    registeredViews = new Set();
    async init() {
        if (this.conn)
            return true;
        if (this.initPromise)
            return this.initPromise;
        this.initPromise = (async () => {
            if (typeof window === "undefined") {
                return false;
            }
            try {
                const duckdbUrl = "https://cdn.jsdelivr.net/npm/@duckdb/duckdb-wasm@1.28.0/+esm";
                const duckdb = await (Function("url", "return import(url)")(duckdbUrl));
                const JSDELIVR_BUNDLES = duckdb.getJsDelivrBundles();
                const bundle = await duckdb.selectBundle(JSDELIVR_BUNDLES);
                const workerBlob = new Blob([`importScripts("${bundle.mainWorker}");`], { type: "text/javascript" });
                const workerUrl = URL.createObjectURL(workerBlob);
                const worker = new Worker(workerUrl);
                const logger = new duckdb.ConsoleLogger();
                const db = new duckdb.AsyncDuckDB(logger, worker);
                await db.instantiate(bundle.mainModule, bundle.pthreadWorker);
                URL.revokeObjectURL(workerUrl);
                this.db = db;
                this.conn = await db.connect();
                return true;
            }
            catch (err) {
                console.warn("[DataMeshClient] DuckDB-WASM unavailable, falling back to in-memory engine:", err);
                this.db = null;
                this.conn = null;
                return false;
            }
        })();
        return this.initPromise;
    }
    async executeSql(sqlQuery, fileRegistrations) {
        const ready = await this.init();
        if (!ready || !this.conn)
            return null;
        try {
            if (fileRegistrations && this.db) {
                for (const [name, contentOrUrl] of Object.entries(fileRegistrations)) {
                    try {
                        if (contentOrUrl.startsWith("http://") || contentOrUrl.startsWith("https://") || contentOrUrl.startsWith("/")) {
                            await this.db.registerFileURL(name, contentOrUrl, 4, false);
                        }
                        else {
                            await this.db.registerFileText(name, contentOrUrl);
                        }
                        // Register views under name and slugified identifier
                        if (!this.registeredViews.has(name)) {
                            try {
                                await this.conn.query(`CREATE OR REPLACE VIEW "${name}" AS SELECT * FROM '${name}'`);
                                this.registeredViews.add(name);
                                const slugName = slugify(name);
                                if (slugName && !this.registeredViews.has(slugName)) {
                                    await this.conn.query(`CREATE OR REPLACE VIEW "${slugName}" AS SELECT * FROM '${name}'`);
                                    this.registeredViews.add(slugName);
                                }
                            }
                            catch {
                                // view creation fallback
                            }
                        }
                    }
                    catch {
                        // view registration retry
                    }
                }
            }
            const arrowTable = await this.conn.query(sqlQuery);
            const columns = arrowTable.schema.fields.map((f) => f.name);
            const rows = [];
            for (let i = 0; i < arrowTable.numRows; i++) {
                const row = [];
                for (const col of columns) {
                    const val = arrowTable.getChild(col)?.get(i);
                    row.push(val !== null && val !== undefined ? String(val) : "");
                }
                rows.push(row);
            }
            return {
                columns,
                rows,
                row_count: rows.length,
                total_count: rows.length,
                engine: "duckdb-wasm",
            };
        }
        catch (err) {
            console.warn("[DataMeshClient] DuckDB query error, falling back:", err);
            return null;
        }
    }
}
/**
 * DataMesh Sovereign Client SDK in TypeScript.
 * Provides client-side catalog federation, direct HTTP tabular streaming, and in-memory/DuckDB SQL querying.
 */
export class DataMeshClient {
    catalogUrls;
    engine;
    proxyUrl;
    duckdbEngine;
    catalogCache = null;
    defaultDataset;
    defaultResources;
    constructor(options = {}) {
        if (Array.isArray(options)) {
            this.catalogUrls = options.length > 0 ? options : [getDefaultCatalogUrl()];
            this.engine = "duckdb";
        }
        else {
            this.catalogUrls = options.catalogUrls && options.catalogUrls.length > 0
                ? options.catalogUrls
                : [getDefaultCatalogUrl()];
            this.engine = options.engine || "duckdb";
            this.proxyUrl = options.proxyUrl;
            this.defaultDataset = options.defaultDataset;
            this.defaultResources = options.defaultResources;
        }
        this.duckdbEngine = new DuckDBBrowserEngine();
    }
    /**
     * Sets or updates the active CORS proxy URL or template.
     * e.g. "https://api.allorigins.win/raw?url={url}" or "https://corsproxy.io/?url={url}"
     */
    setProxy(proxyUrl) {
        this.proxyUrl = proxyUrl;
    }
    /**
     * Formats a target URL through the configured proxy. Enforces OE6 scheme guard.
     */
    formatProxiedUrl(targetUrl, customProxy) {
        const proxy = customProxy || this.proxyUrl;
        if (!proxy || !targetUrl)
            return targetUrl;
        if (!targetUrl.startsWith("/") || targetUrl.startsWith("//")) {
            validateRemoteUrlScheme(targetUrl);
        }
        if (proxy.includes('{url}')) {
            return proxy.replace('{url}', encodeURIComponent(targetUrl));
        }
        if (proxy.endsWith('=') || proxy.endsWith('?url=')) {
            return `${proxy}${encodeURIComponent(targetUrl)}`;
        }
        const sep = proxy.includes('?') ? '&' : '?';
        return `${proxy}${sep}url=${encodeURIComponent(targetUrl)}`;
    }
    /**
     * Probes RFC 8615 well-known capability discovery at `/.well-known/okf.json` first,
     * falling back to `/.well-known/datamesh.json`. Enforces OE6 URL scheme guard.
     */
    async discoverWellKnown(targetUrl) {
        validateRemoteUrlScheme(targetUrl);
        let parsedUrl;
        try {
            parsedUrl = new URL(targetUrl);
        }
        catch {
            return null;
        }
        const origin = parsedUrl.origin;
        let basePath = parsedUrl.pathname.replace(/\/+$/, "");
        if (/\.(txt|md|yaml|yml|json)$/i.test(basePath)) {
            const lastSlash = basePath.lastIndexOf("/");
            basePath = lastSlash > 0 ? basePath.slice(0, lastSlash) : "";
        }
        const candidates = [];
        if (basePath && basePath !== "/") {
            candidates.push(`${origin}${basePath}${CANONICAL_ENDPOINTS.WELL_KNOWN_OKF}`);
            candidates.push(`${origin}${basePath}${CANONICAL_ENDPOINTS.WELL_KNOWN_DATAMESH}`);
        }
        candidates.push(`${origin}${CANONICAL_ENDPOINTS.WELL_KNOWN_OKF}`);
        candidates.push(`${origin}${CANONICAL_ENDPOINTS.WELL_KNOWN_DATAMESH}`);
        const seen = new Set();
        for (const candidate of candidates) {
            if (seen.has(candidate))
                continue;
            seen.add(candidate);
            try {
                const resp = await fetch(candidate, { method: "GET" });
                if (resp.ok) {
                    const data = await resp.json();
                    if (data && typeof data === "object" && (data.catalog || data.schema_version || data.capabilities)) {
                        return data;
                    }
                }
            }
            catch {
                // Continue fallback chain
            }
        }
        return null;
    }
    /**
     * Resolves any canonical triad ('ds:res', 'cat:ds:res'), sovereign URI ('datamesh://...'),
     * or direct URL into a physical fetchable URL. Enforces OE6 scheme guard.
     */
    async resolveResource(uriOrTriad, context) {
        const resolved = await this.resolveResourceWithPolicy(uriOrTriad, context);
        return resolved.url;
    }
    async resolveResourceWithPolicy(uriOrTriad, context) {
        const trimmed = uriOrTriad.trim().replace(/^['"`]|['"`]$/g, '');
        validateRemoteUrlScheme(trimmed, { allowSovereignTriad: true });
        const ctxPolicy = context?.policy ?? context?.manifest?.policy;
        const ctxPolicies = context?.policies ?? context?.manifest?.policies;
        if (trimmed.startsWith("http://") || trimmed.startsWith("https://")) {
            return { url: normalizeResourceUrl(trimmed), policy: ctxPolicy, policies: ctxPolicies };
        }
        if (trimmed.startsWith("/") && !trimmed.startsWith("//")) {
            return { url: normalizeResourceUrl(trimmed), policy: ctxPolicy, policies: ctxPolicies };
        }
        const activeResources = context?.resources || this.defaultResources;
        const activeDataset = context?.dataset || context?.slug || this.defaultDataset;
        // Check if matching resource is present in scoped resources
        if (activeResources && activeResources.length > 0) {
            const cleanTarget = trimmed.toLowerCase();
            const matched = activeResources.find((r) => {
                const rName = String(r.name || "").toLowerCase();
                const rPath = String(r.path || "").toLowerCase();
                return (rName === cleanTarget ||
                    slugify(rName) === slugify(cleanTarget) ||
                    rPath === cleanTarget ||
                    rPath.endsWith(`/${cleanTarget}`) ||
                    rPath.endsWith(`\\${cleanTarget}`));
            });
            if (matched && matched.path) {
                const normPath = normalizeResourceUrl(matched.path);
                if (!normPath.startsWith("/")) {
                    validateRemoteUrlScheme(normPath);
                }
                return {
                    url: normPath,
                    policy: matched.policy ?? ctxPolicy,
                    policies: ctxPolicies,
                };
            }
        }
        let parsed = parseCanonicalUri(trimmed);
        if (!parsed && activeDataset && !trimmed.includes(':') && !trimmed.includes('/')) {
            parsed = { dataset: activeDataset, resource: trimmed };
        }
        if (!parsed) {
            const fallbackUrl = normalizeResourceUrl(trimmed);
            if (!fallbackUrl.startsWith("/")) {
                validateRemoteUrlScheme(fallbackUrl);
            }
            return { url: fallbackUrl, policy: ctxPolicy, policies: ctxPolicies };
        }
        const { dataset, resource } = parsed;
        const cleanDs = dataset.toLowerCase();
        const cleanRes = resource.toLowerCase();
        const resSlug = slugify(resource);
        // 1. Discover catalog entries
        const cat = await this.discover();
        const matchedEntry = cat.entries.find((e) => {
            const u = e.uri.toLowerCase();
            const r = (e.resolved_url || "").toLowerCase();
            const t = e.title.toLowerCase();
            return u.includes(cleanDs) || r.includes(cleanDs) || t === cleanDs || slugify(t) === slugify(cleanDs);
        });
        if (matchedEntry && matchedEntry.resolved_url) {
            const baseDir = matchedEntry.resolved_url.substring(0, matchedEntry.resolved_url.lastIndexOf('/'));
            let discoveredPolicy = ctxPolicy;
            let discoveredPolicies = ctxPolicies;
            // Inspect node index.md policy if resolved_url points to markdown concept
            if (discoveredPolicy === undefined && /\.md$/i.test(matchedEntry.resolved_url)) {
                try {
                    const mdResp = await fetch(matchedEntry.resolved_url);
                    if (mdResp.ok) {
                        const mdText = await mdResp.text();
                        if (splitConceptDocument(mdText).hasFrontmatter) {
                            const dp = importOKFMarkdown(mdText, dataset);
                            if (dp.manifest.policy !== undefined)
                                discoveredPolicy = dp.manifest.policy;
                            if (dp.manifest.policies)
                                discoveredPolicies = dp.manifest.policies;
                        }
                    }
                }
                catch {
                    // Ignore optional metadata fetch error
                }
            }
            // 2. Try fetching datapackage (json or yaml/yml) at baseDir
            const dpCandidates = [
                `${baseDir}/datapackage.json`,
                `${baseDir}/datapackage.yaml`,
                `${baseDir}/datapackage.yml`
            ];
            for (const dpUrl of dpCandidates) {
                try {
                    const resp = await fetch(dpUrl);
                    if (resp.ok) {
                        let resList = [];
                        let pkgObj = null;
                        if (dpUrl.endsWith('.json')) {
                            pkgObj = await resp.json();
                        }
                        else {
                            const text = await resp.text();
                            pkgObj = parseYamlDocument(text);
                            if (!pkgObj?.resources) {
                                resList = parseSimpleYamlResources(text);
                            }
                        }
                        if (pkgObj) {
                            if (discoveredPolicy === undefined && pkgObj.policy !== undefined) {
                                discoveredPolicy = pkgObj.policy;
                            }
                            if (!discoveredPolicies && Array.isArray(pkgObj.policies)) {
                                discoveredPolicies = pkgObj.policies;
                            }
                            if (Array.isArray(pkgObj.resources)) {
                                resList = pkgObj.resources;
                            }
                        }
                        if (resList.length > 0) {
                            const foundRes = resList.find((r) => {
                                const rName = String(r.name || "").toLowerCase();
                                return rName === cleanRes || slugify(rName) === resSlug || rName.includes(resSlug);
                            });
                            if (foundRes && foundRes.path) {
                                const normPath = normalizeResourceUrl(foundRes.path);
                                const finalPolicy = foundRes.policy ?? discoveredPolicy;
                                if (normPath.startsWith("http://") || normPath.startsWith("https://")) {
                                    return { url: normPath, policy: finalPolicy, policies: discoveredPolicies };
                                }
                                validateRemoteUrlScheme(normPath);
                                return {
                                    url: new URL(normPath, `${baseDir}/`).toString(),
                                    policy: finalPolicy,
                                    policies: discoveredPolicies,
                                };
                            }
                        }
                    }
                }
                catch (err) {
                    if (err?.message?.includes("OE6-INVALID-SCHEME"))
                        throw err;
                }
            }
            // 3. Fallback to direct file inside node directory
            return { url: `${baseDir}/${resource}.csv`, policy: discoveredPolicy, policies: discoveredPolicies };
        }
        const fallbackUrl = normalizeResourceUrl(trimmed);
        if (!fallbackUrl.startsWith("/")) {
            validateRemoteUrlScheme(fallbackUrl);
        }
        return { url: fallbackUrl, policy: ctxPolicy, policies: ctxPolicies };
    }
    /**
     * Discovers sovereign data products across configured federated catalogs or a specified endpoint.
     * Leverages Go Core WASM runtime (window.DataMesh) when loaded, with pure JS fallback.
     */
    async discover(url) {
        if (typeof window !== "undefined" && window.DataMesh?.discover) {
            try {
                const cat = await window.DataMesh.discover(url || "");
                if (cat && cat.entries)
                    return cat;
            }
            catch {
                // Fallback to pure TS client
            }
        }
        const targets = url ? [url] : this.catalogUrls;
        if (!url && this.catalogCache && targets.length === this.catalogUrls.length) {
            return this.catalogCache;
        }
        if (targets.length === 1) {
            const single = await this.fetchSingleCatalog(targets[0]);
            if (!url)
                this.catalogCache = single;
            return single;
        }
        const combinedEntries = [];
        const sourceCatalogs = [];
        const seen = new Set();
        await Promise.all(targets.map(async (target) => {
            try {
                const cat = await this.fetchSingleCatalog(target);
                sourceCatalogs.push(target);
                for (const entry of cat.entries) {
                    entry.catalog_source = target;
                    const key = entry.resolved_url || entry.title;
                    if (!seen.has(key)) {
                        seen.add(key);
                        combinedEntries.push(entry);
                    }
                }
            }
            catch {
                // resilient discovery: keep remaining catalogs
            }
        }));
        const result = {
            title: "DataMesh Federated Catalog",
            description: "Aggregated decentralized sovereign data products",
            source_catalogs: sourceCatalogs,
            entries: combinedEntries,
        };
        if (!url)
            this.catalogCache = result;
        return result;
    }
    /**
     * Searches entries across sovereign catalogs matching title, description, or domain.
     * Leverages Go Core WASM runtime (window.DataMesh) when loaded, with pure JS fallback.
     */
    async search(keyword, url) {
        if (typeof window !== "undefined" && window.DataMesh?.search) {
            try {
                const entries = await window.DataMesh.search(keyword, url || "");
                if (entries && Array.isArray(entries))
                    return entries;
            }
            catch {
                // Fallback
            }
        }
        const cat = await this.discover(url);
        const kw = keyword.toLowerCase();
        return cat.entries.filter((e) => e.title.toLowerCase().includes(kw) ||
            e.description.toLowerCase().includes(kw) ||
            e.domain.toLowerCase().includes(kw));
    }
    /**
     * Resolves an OKF v0.3 Data Product manifest, description, and resources from a node URI or URL.
     * Leverages Go Core WASM runtime (window.DataMesh) when loaded, with pure JS fallback.
     */
    async get(uriOrUrl) {
        if (typeof window !== "undefined" && (window.DataMesh?.get || window.DataMesh?.resolve)) {
            try {
                const fn = window.DataMesh.get || window.DataMesh.resolve;
                const dp = await fn(uriOrUrl);
                if (dp && dp.manifest)
                    return dp;
            }
            catch {
                // Fallback
            }
        }
        const trimmed = uriOrUrl.trim().replace(/^['"`]|['"`]$/g, '');
        validateRemoteUrlScheme(trimmed, { allowSovereignTriad: true });
        let targetUrl = trimmed;
        // Check if it's already a direct HTTP URL to index.md or a directory
        if (!targetUrl.startsWith("http://") && !targetUrl.startsWith("https://")) {
            const parsed = parseCanonicalUri(trimmed);
            const ds = parsed ? parsed.dataset : trimmed.split(":")[0];
            const cat = await this.discover();
            const matched = cat.entries.find((e) => {
                const u = e.uri.toLowerCase();
                const r = (e.resolved_url || "").toLowerCase();
                const t = e.title.toLowerCase();
                return u.includes(ds.toLowerCase()) || r.includes(ds.toLowerCase()) || t === ds.toLowerCase();
            });
            if (matched && matched.resolved_url) {
                targetUrl = matched.resolved_url;
            }
        }
        if (targetUrl.endsWith('/')) {
            targetUrl += 'index.md';
        }
        else if (!targetUrl.endsWith('.md') && !targetUrl.endsWith('.yaml') && !targetUrl.endsWith('.json')) {
            targetUrl += '/index.md';
        }
        validateRemoteUrlScheme(targetUrl);
        if (this.proxyUrl) {
            targetUrl = this.formatProxiedUrl(targetUrl);
        }
        const resp = await fetch(targetUrl);
        if (!resp.ok) {
            throw new Error(`Failed to resolve Data Product from '${targetUrl}': HTTP ${resp.status}`);
        }
        const text = await resp.text();
        let manifest = {
            type: "dataset",
            title: trimmed,
            dimensions: [],
            lineage: { version: "1.0.0" }
        };
        let description = "";
        let resources;
        if (splitConceptDocument(text).hasFrontmatter) {
            const parsedDP = importOKFMarkdown(text, trimmed);
            manifest = parsedDP.manifest;
            if (!manifest.title)
                manifest.title = trimmed;
            description = parsedDP.raw_content || parsedDP.description || "";
            if (parsedDP.resources.length > 0) {
                resources = normalizeManifestResources(parsedDP.resources);
            }
        }
        else {
            description = text;
        }
        return {
            id: trimmed,
            manifest,
            description,
            ...(resources ? { resources } : {}),
            ...(manifest._extras ? { _extras: manifest._extras } : {}),
            raw_content: text
        };
    }
    /**
     * Fetches and queries a tabular resource directly from the browser/client.
     * Supports canonical triad URIs (e.g. 'dataset:resource') or direct HTTP URLs.
     * Enforces OE6 URL scheme guard and OE3 zero_microdata raw-read blocking fail-closed.
     */
    async query(req, context) {
        if (!req.resource_uri) {
            throw new Error("QueryRequest requires a 'resource_uri'");
        }
        const { url: resolvedTarget, policy: resolvedPolicy, policies: resolvedPolicies } = await this.resolveResourceWithPolicy(req.resource_uri, context);
        const effectivePolicy = req.policy ?? resolvedPolicy;
        const effectivePolicies = req.policies ?? resolvedPolicies;
        const policyEval = evaluatePolicyAccess(effectivePolicy, undefined, {
            policies: effectivePolicies,
            action: "odrl:read",
        });
        if (!policyEval.allowed) {
            throw new PolicyViolationError(policyEval.reason || "OE3-POLICY-VIOLATION: raw row query rejected by policy", policyEval.policy);
        }
        if (typeof window !== "undefined" && window.DataMesh?.query) {
            try {
                const qRes = await window.DataMesh.query(req.resource_uri, JSON.stringify(req));
                if (qRes && qRes.columns)
                    return qRes;
            }
            catch {
                // Fallback
            }
        }
        let resolvedUrl = resolvedTarget;
        if (req.proxy_url || this.proxyUrl) {
            resolvedUrl = this.formatProxiedUrl(resolvedUrl, req.proxy_url);
        }
        if (!resolvedUrl.startsWith("/")) {
            validateRemoteUrlScheme(resolvedUrl);
        }
        const res = await fetch(resolvedUrl);
        if (!res.ok) {
            throw new Error(`Failed to fetch tabular resource from '${resolvedUrl}' (resolved from '${req.resource_uri}'): HTTP ${res.status}`);
        }
        const arrayBuffer = await res.arrayBuffer();
        const isParquet = isParquetBuffer(arrayBuffer) || resolvedUrl.toLowerCase().endsWith(".parquet");
        let parsed;
        let engineUsed = "in-memory";
        if (isParquet) {
            engineUsed = "hyparquet";
            parsed = await parseParquet(arrayBuffer);
        }
        else {
            const decoder = new TextDecoder("utf-8");
            const text = decoder.decode(arrayBuffer);
            parsed = parseCsv(text);
        }
        const result = this.queryTable(parsed, { ...req, policy: effectivePolicy, policies: effectivePolicies });
        result.engine = engineUsed;
        return result;
    }
    /**
     * Runs in-memory filtering, keyword search, sorting, and pagination on parsed tabular data.
     */
    queryTable(table, req) {
        const policyEval = evaluatePolicyAccess(req.policy ?? table.policy, undefined, {
            policies: req.policies ?? table.policies,
            action: "odrl:read",
        });
        if (!policyEval.allowed) {
            throw new PolicyViolationError(policyEval.reason || "OE3-POLICY-VIOLATION: raw row read rejected by policy", policyEval.policy);
        }
        return this.runTableFilterQuery(table, req);
    }
    runTableFilterQuery(table, req) {
        const { columns, rows } = table;
        const colMap = {};
        columns.forEach((col, idx) => {
            colMap[col.toLowerCase()] = idx;
        });
        let filtered = [...rows];
        // 1. Column equality filters
        if (req.filters) {
            for (const [k, v] of Object.entries(req.filters)) {
                const idx = colMap[k.toLowerCase().trim()];
                if (idx !== undefined) {
                    const target = v.toLowerCase().trim();
                    filtered = filtered.filter((row) => (row[idx] || "").toLowerCase().trim() === target);
                }
            }
        }
        // 2. Global keyword search
        if (req.search) {
            const q = req.search.toLowerCase().trim();
            filtered = filtered.filter((row) => row.some((cell) => (cell || "").toLowerCase().includes(q)));
        }
        // 3. Column sorting
        if (req.sort_by) {
            const sortIdx = colMap[req.sort_by.toLowerCase().trim()];
            if (sortIdx !== undefined) {
                const direction = req.sort_direction === "desc" ? -1 : 1;
                filtered.sort((a, b) => {
                    const valA = a[sortIdx] || "";
                    const valB = b[sortIdx] || "";
                    const numA = parseFloat(valA);
                    const numB = parseFloat(valB);
                    if (!isNaN(numA) && !isNaN(numB)) {
                        return (numA - numB) * direction;
                    }
                    return valA.localeCompare(valB, undefined, { numeric: true }) * direction;
                });
            }
        }
        const totalCount = filtered.length;
        const offset = req.offset && req.offset > 0 ? req.offset : 0;
        const limit = req.limit && req.limit > 0 ? req.limit : totalCount;
        const pagedRows = filtered.slice(offset, offset + limit);
        return {
            columns,
            rows: pagedRows,
            row_count: pagedRows.length,
            total_count: totalCount,
            engine: "in-memory",
        };
    }
    /**
     * Executes SQL against a remote resource, in-memory table, or canonical triad references.
     * Enforces OE6 URL scheme guard and OE3 zero_microdata k-anonymity (min_group_size >= 5).
     */
    async sql(sqlQuery, sourceOrOptions, tableAlias = "resource", options) {
        const enforceSqlPolicy = (pol, pols) => {
            const evalRes = evaluatePolicyAccess(pol ?? options?.policy, sqlQuery, {
                policies: pols ?? options?.policies,
                callerRole: options?.callerRole,
                authenticityStatus: options?.authenticityStatus,
            });
            if (!evalRes.allowed) {
                throw new PolicyViolationError(evalRes.reason || "OE3-POLICY-VIOLATION: SQL query rejected by dataset policy", evalRes.policy);
            }
        };
        // 1. Direct table object passed
        if (sourceOrOptions && typeof sourceOrOptions === "object" && "columns" in sourceOrOptions) {
            const tbl = sourceOrOptions;
            enforceSqlPolicy(tbl.policy, tbl.policies);
            return this.executeWithDirectSource(sqlQuery, tbl, tableAlias);
        }
        // 2. Direct single URL string passed with table alias
        if (typeof sourceOrOptions === "string") {
            if (!sourceOrOptions.startsWith("/") || sourceOrOptions.startsWith("//")) {
                validateRemoteUrlScheme(sourceOrOptions, { allowSovereignTriad: true });
            }
            if (sourceOrOptions.startsWith("http://") ||
                sourceOrOptions.startsWith("https://") ||
                (sourceOrOptions.startsWith("/") && !sourceOrOptions.startsWith("//"))) {
                enforceSqlPolicy();
                return this.executeWithDirectSource(sqlQuery, sourceOrOptions, tableAlias);
            }
        }
        const tableMapping = sourceOrOptions && typeof sourceOrOptions === "object" && !("columns" in sourceOrOptions)
            ? sourceOrOptions
            : {};
        // 3. Extract table references from SQL query
        const tableRefs = [];
        const fromMatches = Array.from(sqlQuery.matchAll(TABLE_REF_PATTERN));
        for (const m of fromMatches) {
            const ref = (m[1] || m[2] || "").trim();
            if (ref && !tableRefs.includes(ref)) {
                tableRefs.push(ref);
            }
        }
        const quotedMatches = Array.from(sqlQuery.matchAll(QUOTED_COLON_PATTERN));
        for (const m of quotedMatches) {
            const ref = (m[1] || "").trim();
            if (ref && !tableRefs.includes(ref)) {
                tableRefs.push(ref);
            }
        }
        const quotedSlashMatches = Array.from(sqlQuery.matchAll(QUOTED_SLASH_PATTERN));
        for (const m of quotedSlashMatches) {
            const ref = (m[1] || "").trim();
            if (ref && !tableRefs.includes(ref)) {
                tableRefs.push(ref);
            }
        }
        // 4. Resolve physical URLs and discovered policies for each table reference
        const resolvedTableUrls = {};
        let discoveredPolicy = options?.policy;
        let discoveredPolicies = options?.policies;
        for (const ref of tableRefs) {
            if (tableMapping[ref]) {
                const mappedTarget = tableMapping[ref];
                if (!mappedTarget.startsWith("/")) {
                    validateRemoteUrlScheme(mappedTarget);
                }
                resolvedTableUrls[ref] = mappedTarget;
            }
            else {
                const resolved = await this.resolveResourceWithPolicy(ref);
                resolvedTableUrls[ref] = resolved.url;
                if (discoveredPolicy === undefined && resolved.policy !== undefined) {
                    discoveredPolicy = resolved.policy;
                }
                if (!discoveredPolicies && resolved.policies) {
                    discoveredPolicies = resolved.policies;
                }
            }
        }
        enforceSqlPolicy(discoveredPolicy, discoveredPolicies);
        // 5. DuckDB Execution
        if (this.engine === "duckdb") {
            const fileRegistrations = {};
            for (const [ref, url] of Object.entries(resolvedTableUrls)) {
                fileRegistrations[ref] = url;
                const clean = slugify(ref);
                if (clean)
                    fileRegistrations[clean] = url;
            }
            const duckResult = await this.duckdbEngine.executeSql(sqlQuery, fileRegistrations);
            if (duckResult) {
                return duckResult;
            }
        }
        // 6. In-Memory Execution fallback (single table query)
        const primaryRef = tableRefs[0];
        const primaryUrl = primaryRef ? resolvedTableUrls[primaryRef] : Object.values(tableMapping)[0];
        if (!primaryUrl) {
            throw new Error(`Could not resolve any table reference from SQL query: ${sqlQuery}`);
        }
        if (!primaryUrl.startsWith("/")) {
            validateRemoteUrlScheme(primaryUrl);
        }
        const res = await fetch(primaryUrl);
        if (!res.ok) {
            throw new Error(`Failed to fetch tabular resource from '${primaryUrl}': HTTP ${res.status}`);
        }
        const arrayBuffer = await res.arrayBuffer();
        let table;
        if (isParquetBuffer(arrayBuffer) || primaryUrl.toLowerCase().endsWith(".parquet")) {
            table = await parseParquet(arrayBuffer);
        }
        else {
            const decoder = new TextDecoder("utf-8");
            table = parseCsv(decoder.decode(arrayBuffer));
        }
        return this.queryTableWithSql(table, sqlQuery);
    }
    async executeWithDirectSource(sqlQuery, source, tableAlias) {
        if (this.engine === "duckdb") {
            let dataContent;
            if (typeof source === "string") {
                dataContent = normalizeResourceUrl(source);
            }
            else {
                let csvStr = source.columns.map((c) => `"${c.replace(/"/g, '""')}"`).join(",") + "\n";
                source.rows.forEach((r) => {
                    csvStr += r.map((c) => `"${(c || "").replace(/"/g, '""')}"`).join(",") + "\n";
                });
                dataContent = csvStr;
            }
            const fileRegistrations = {
                [tableAlias]: dataContent,
                resource: dataContent,
            };
            const sAlias = slugify(tableAlias);
            if (sAlias)
                fileRegistrations[sAlias] = dataContent;
            const fromMatches = Array.from(sqlQuery.matchAll(TABLE_REF_PATTERN));
            for (const m of fromMatches) {
                const ref = (m[1] || m[2] || "").trim();
                if (ref) {
                    fileRegistrations[ref] = dataContent;
                    const s = slugify(ref);
                    if (s)
                        fileRegistrations[s] = dataContent;
                }
            }
            const quotedMatches = Array.from(sqlQuery.matchAll(QUOTED_COLON_PATTERN));
            for (const m of quotedMatches) {
                const ref = (m[1] || "").trim();
                if (ref) {
                    fileRegistrations[ref] = dataContent;
                    const s = slugify(ref);
                    if (s)
                        fileRegistrations[s] = dataContent;
                }
            }
            const duckResult = await this.duckdbEngine.executeSql(sqlQuery, fileRegistrations);
            if (duckResult) {
                return duckResult;
            }
        }
        let table;
        if (typeof source === "string") {
            const res = await fetch(source);
            if (!res.ok) {
                throw new Error(`Failed to fetch tabular resource: HTTP ${res.status}`);
            }
            const arrayBuffer = await res.arrayBuffer();
            if (isParquetBuffer(arrayBuffer) || source.toLowerCase().endsWith(".parquet")) {
                table = await parseParquet(arrayBuffer);
            }
            else {
                const decoder = new TextDecoder("utf-8");
                table = parseCsv(decoder.decode(arrayBuffer));
            }
        }
        else {
            table = source;
        }
        return this.queryTableWithSql(table, sqlQuery);
    }
    queryTableWithSql(table, sqlQuery) {
        const policyEval = evaluatePolicyAccess(table.policy, sqlQuery, {
            policies: table.policies,
        });
        if (!policyEval.allowed) {
            throw new PolicyViolationError(policyEval.reason || "OE3-POLICY-VIOLATION: SQL query rejected by dataset policy", policyEval.policy);
        }
        const normalizedSql = sqlQuery.trim();
        // Extract LIMIT and OFFSET
        let limit;
        let offset;
        const limitMatch = normalizedSql.match(/\bLIMIT\s+(\d+)(?:\s+OFFSET\s+(\d+))?/i);
        if (limitMatch) {
            limit = parseInt(limitMatch[1], 10);
            if (limitMatch[2]) {
                offset = parseInt(limitMatch[2], 10);
            }
        }
        // Extract ORDER BY
        let sortBy;
        let sortDir = "asc";
        const orderMatch = normalizedSql.match(/\bORDER\s+BY\s+([a-zA-Z0-9_]+)(?:\s+(ASC|DESC))?/i);
        if (orderMatch) {
            sortBy = orderMatch[1];
            if (orderMatch[2] && orderMatch[2].toUpperCase() === "DESC") {
                sortDir = "desc";
            }
        }
        // Extract WHERE filters
        const filters = {};
        let search;
        const whereMatch = normalizedSql.match(/\bWHERE\s+([\s\S]+?)(?:\s+GROUP\s+BY|\s+ORDER\s+BY|\s+LIMIT|$)/i);
        if (whereMatch) {
            const whereClause = whereMatch[1].trim();
            const eqMatches = whereClause.matchAll(/([a-zA-Z0-9_]+)\s*=\s*['"]?([^'"\s]+)['"]?/gi);
            for (const m of eqMatches) {
                filters[m[1]] = m[2];
            }
            const likeMatch = whereClause.match(/([a-zA-Z0-9_]+)\s+LIKE\s+['"]%?([^%'"\s]+)%?['"]/i);
            if (likeMatch) {
                search = likeMatch[2];
            }
        }
        const selectMatch = normalizedSql.match(/^SELECT\s+([\s\S]+?)\s+FROM/i);
        const groupByMatch = normalizedSql.match(/\bGROUP\s+BY\s+([\s\S]+?)(?:\s+HAVING|\s+ORDER\s+BY|\s+LIMIT|$)/i);
        const hasAgg = selectMatch ? /\b(COUNT|SUM|AVG|MIN|MAX)\s*\(/i.test(selectMatch[1]) : false;
        // Handle aggregate / GROUP BY queries in pure-TS in-memory fallback
        if (selectMatch && (groupByMatch || hasAgg)) {
            const filteredRes = this.runTableFilterQuery(table, { filters, search });
            const colMap = {};
            filteredRes.columns.forEach((c, idx) => {
                colMap[c.toLowerCase()] = idx;
            });
            const groupCols = groupByMatch
                ? groupByMatch[1]
                    .split(",")
                    .map((c) => c.trim().replace(/^['"`]|['"`]$/g, ""))
                    .filter(Boolean)
                : [];
            const groupIndices = groupCols.map((gc) => colMap[gc.toLowerCase()]);
            const groups = new Map();
            for (const row of filteredRes.rows) {
                const key = groupIndices.map((idx) => (idx !== undefined ? row[idx] || "" : "")).join("\u0000");
                const bucket = groups.get(key);
                if (bucket)
                    bucket.push(row);
                else
                    groups.set(key, [row]);
            }
            const havingMatch = normalizedSql.match(/\bHAVING\s+([\s\S]+?)(?:\s+ORDER\s+BY|\s+LIMIT|$)/i);
            let minCountHaving = null;
            if (havingMatch) {
                const hm = havingMatch[1].match(/\bCOUNT\s*\(\s*(?:\*|1|[a-zA-Z0-9_.]+)\s*\)\s*>=\s*(\d+)/i);
                if (hm)
                    minCountHaving = parseInt(hm[1], 10);
            }
            const selectItems = splitTopLevelCommas(selectMatch[1]);
            const outCols = [];
            const evalExprs = [];
            for (const rawItem of selectItems) {
                const asParts = rawItem.split(/\s+AS\s+/i);
                const expr = asParts[0].trim();
                const alias = (asParts[1] || expr).trim().replace(/^['"`]|['"`]$/g, "");
                outCols.push(alias);
                const aggMatch = expr.match(/^(COUNT|SUM|AVG|MIN|MAX)\s*\(\s*([^)]+)\s*\)$/i);
                if (aggMatch) {
                    const fn = aggMatch[1].toUpperCase();
                    const arg = aggMatch[2].trim().replace(/^['"`]|['"`]$/g, "");
                    evalExprs.push((grpRows) => {
                        if (fn === "COUNT") {
                            if (arg === "*" || arg === "1")
                                return String(grpRows.length);
                            const idx = colMap[arg.toLowerCase()];
                            return String(idx === undefined ? 0 : grpRows.filter((r) => (r[idx] || "") !== "").length);
                        }
                        const idx = colMap[arg.toLowerCase()];
                        if (idx === undefined)
                            return "0";
                        const nums = grpRows.map((r) => parseFloat(r[idx])).filter((n) => !Number.isNaN(n));
                        if (nums.length === 0)
                            return "0";
                        if (fn === "SUM")
                            return String(nums.reduce((a, b) => a + b, 0));
                        if (fn === "AVG")
                            return String(nums.reduce((a, b) => a + b, 0) / nums.length);
                        if (fn === "MIN")
                            return String(Math.min(...nums));
                        return String(Math.max(...nums));
                    });
                }
                else {
                    const cleanCol = expr.replace(/^['"`]|['"`]$/g, "").toLowerCase();
                    const idx = colMap[cleanCol];
                    evalExprs.push((grpRows) => (idx !== undefined && grpRows[0] ? grpRows[0][idx] || "" : ""));
                }
            }
            const aggRows = [];
            for (const grpRows of groups.values()) {
                if (minCountHaving !== null && grpRows.length < minCountHaving) {
                    continue;
                }
                aggRows.push(evalExprs.map((fn) => fn(grpRows)));
            }
            return this.runTableFilterQuery({ columns: outCols, rows: aggRows }, {
                sort_by: sortBy,
                sort_direction: sortDir,
                limit,
                offset,
            });
        }
        const queryRes = this.runTableFilterQuery(table, {
            filters,
            search,
            sort_by: sortBy,
            sort_direction: sortDir,
            limit,
            offset,
        });
        // Extract SELECT column projections
        if (selectMatch && !selectMatch[1].includes("*")) {
            const requestedCols = selectMatch[1]
                .split(",")
                .map((c) => c.trim().replace(/^['"`]|['"`]$/g, ""))
                .filter(Boolean);
            const colIndices = [];
            const outCols = [];
            requestedCols.forEach((reqCol) => {
                const cleanCol = reqCol.split(/\s+AS\s+/i)[0].trim().toLowerCase();
                const alias = (reqCol.split(/\s+AS\s+/i)[1] || reqCol).trim();
                const foundIdx = queryRes.columns.findIndex((c) => c.toLowerCase() === cleanCol);
                if (foundIdx >= 0) {
                    colIndices.push(foundIdx);
                    outCols.push(alias);
                }
            });
            if (colIndices.length > 0) {
                const projectedRows = queryRes.rows.map((r) => colIndices.map((idx) => r[idx] || ""));
                return {
                    columns: outCols,
                    rows: projectedRows,
                    row_count: projectedRows.length,
                    total_count: queryRes.total_count,
                    engine: "in-memory",
                };
            }
        }
        return queryRes;
    }
    async fetchSingleCatalog(target) {
        validateRemoteUrlScheme(target);
        let catalogTarget = target;
        if (!/\.(txt|md|yaml|yml|json)$/i.test(target.split("?")[0])) {
            const wk = await this.discoverWellKnown(target);
            if (wk?.catalog?.catalog_url) {
                validateRemoteUrlScheme(wk.catalog.catalog_url);
                catalogTarget = wk.catalog.catalog_url;
            }
            else {
                catalogTarget = `${target.replace(/\/+$/, "")}${CANONICAL_ENDPOINTS.LLMS_TXT}`;
            }
        }
        const res = await fetch(catalogTarget);
        if (!res.ok) {
            throw new Error(`Failed to fetch catalog: HTTP ${res.status}`);
        }
        const text = await res.text();
        return this.parseLLMSTxt(text, catalogTarget);
    }
    parseLLMSTxt(content, sourceUrl) {
        const lines = content.split("\n");
        let title = "";
        let description = "";
        const entries = [];
        const entryRegex = /^-\s*\[(.*?)\]\((.*?)\)(?::\s*(.*))?$/;
        const domainRegex = /\(Dominio:\s*([^)]*?)(?:\.|\)|Recursos:)/;
        for (const rawLine of lines) {
            const line = rawLine.trim();
            if (!line)
                continue;
            if (line.startsWith("# ") && !title) {
                title = line.substring(2).trim();
                continue;
            }
            if (line.startsWith("> ") && !description) {
                description = line.substring(2).trim();
                continue;
            }
            const match = entryRegex.exec(line);
            if (match) {
                const itemTitle = match[1].trim();
                const rawUri = match[2].trim();
                const descText = match[3] ? match[3].trim() : "";
                let resolvedUrl = rawUri;
                try {
                    resolvedUrl = new URL(rawUri, sourceUrl).toString();
                }
                catch {
                    resolvedUrl = rawUri;
                }
                let domainName = "";
                const dMatch = domainRegex.exec(descText);
                if (dMatch) {
                    domainName = dMatch[1].trim();
                }
                const cleanDesc = descText.split("(Dominio:")[0].trim();
                entries.push({
                    title: itemTitle,
                    uri: rawUri,
                    resolved_url: resolvedUrl,
                    description: cleanDesc,
                    domain: domainName,
                    catalog_source: sourceUrl,
                });
            }
        }
        return {
            title,
            description,
            source_url: sourceUrl,
            entries,
        };
    }
    async validate(target) {
        if (typeof window !== "undefined" && window.DataMesh?.validate) {
            try {
                return await window.DataMesh.validate(target);
            }
            catch (e) {
                console.warn("WASM validate failed, falling back to JS", e);
            }
        }
        const issues = [];
        if (splitConceptDocument(target).hasFrontmatter) {
            try {
                const dp = importOKFMarkdown(target);
                if (!dp.manifest.type || !String(dp.manifest.type).trim()) {
                    issues.push({ code: "PE2-MISSING-TYPE", severity: "ERROR", message: "Missing required frontmatter 'type'" });
                }
                const checkRef = (val, label, allowTriad) => {
                    if (typeof val !== "string" || !val.trim())
                        return;
                    try {
                        validateRemoteUrlScheme(val, { allowSovereignTriad: allowTriad });
                    }
                    catch (err) {
                        issues.push({ code: "OE6-INVALID-SCHEME", severity: "ERROR", message: `${label}: ${err.message}` });
                    }
                };
                if (Array.isArray(dp.manifest.sources)) {
                    dp.manifest.sources.forEach((s, idx) => {
                        if (typeof s === "string")
                            checkRef(s, `sources[${idx}]`, true);
                        else if (s && typeof s === "object")
                            checkRef(s.resource || s.url || s.ref, `sources[${idx}]`, true);
                    });
                }
                if (Array.isArray(dp.manifest.skos)) {
                    dp.manifest.skos.forEach((s, idx) => checkRef(s, `skos[${idx}]`, false));
                }
                if (Array.isArray(dp.manifest.contracts)) {
                    dp.manifest.contracts.forEach((c, idx) => {
                        checkRef(c?.path, `contracts[${idx}].path`, false);
                        checkRef(c?.ref, `contracts[${idx}].ref`, true);
                    });
                }
            }
            catch (err) {
                issues.push({ code: "PE1-YAML-INVALID", severity: "ERROR", message: err.message });
            }
            const errCount = issues.filter((i) => i.severity === "ERROR").length;
            return {
                valid: errCount === 0,
                target: "inline-okf-concept",
                total_errors: errCount,
                total_warnings: issues.filter((i) => i.severity === "WARNING").length,
                issues,
            };
        }
        const clean = target.trim().replace(/^["']|["']$/g, "");
        try {
            validateRemoteUrlScheme(clean, { allowSovereignTriad: true });
        }
        catch (err) {
            return {
                valid: false,
                target,
                total_errors: 1,
                total_warnings: 0,
                issues: [{ code: "OE6-INVALID-SCHEME", severity: "ERROR", message: err.message }],
            };
        }
        const hashParts = clean.split("#");
        const basePart = hashParts[0];
        const fragPart = hashParts[1];
        if (fragPart && (fragPart.startsWith("/") || fragPart.split(/[\\/]/).includes(".."))) {
            return {
                valid: false,
                target,
                total_errors: 1,
                total_warnings: 0,
                issues: [{ code: "OE7-PATH-TRAVERSAL", severity: "ERROR", message: `Invalid #fragment traversal in '${target}'` }],
            };
        }
        const isTriad = /^(?:[a-zA-Z0-9_\-\.]+[:/][a-zA-Z0-9_\-\. ]+([:/][a-zA-Z0-9_\-\. ]+)?|(?:"[^"]+"|[a-zA-Z0-9_\-\.]+)\.[a-zA-Z0-9_\-\.]+@[a-zA-Z0-9_\-\.]+|(?:okf|odkf|datamesh):\/\/[a-zA-Z0-9_\-\./]+|https?:\/\/[^\s#]+)$/.test(basePart);
        return {
            valid: isTriad,
            target,
            total_errors: isTriad ? 0 : 1,
            total_warnings: 0,
            issues: isTriad ? [] : [{ code: "RULE-08-TRIAD-SYNTAX", severity: "ERROR", message: `Invalid syntax for triad '${target}'` }],
        };
    }
    /**
     * Bijectively translates a manifest across OKF Markdown, W3C DCAT, CKAN, DataPackage, STAC, and Schema.org.
     */
    async translate(content, targetFormat, sourceFormat = "auto") {
        return translateManifest(content, targetFormat, sourceFormat);
    }
}
/**
 * Universal hook / factory function for initializing DataMesh client in web applications.
 */
export function useDataMesh(options) {
    return new DataMeshClient(options);
}
export const datamesh = new DataMeshClient();
// Standalone 1-line unified functions matching Python dm.discover, dm.search, dm.get, dm.query, dm.sql, dm.validate
export const discover = (url) => datamesh.discover(url);
export const discoverWellKnown = (targetUrl) => datamesh.discoverWellKnown(targetUrl);
export const search = (keyword, url) => datamesh.search(keyword, url);
export const get = (uriOrUrl) => datamesh.get(uriOrUrl);
export const query = (req, context) => datamesh.query(req, context);
export const sql = (sqlQuery, sourceOrOptions, tableAlias, options) => datamesh.sql(sqlQuery, sourceOrOptions, tableAlias, options);
export const validate = (target) => datamesh.validate(target);
/**
 * Standard client for interacting with DataMesh MCP / JSON-RPC servers.
 */
export class DataMeshMcpClient {
    serverUrl;
    timeoutMs;
    headers;
    requestId = 1;
    constructor(config) {
        this.serverUrl = config?.serverUrl || 'http://localhost:8000/mcp';
        this.timeoutMs = config?.timeoutMs || 30000;
        this.headers = {
            'Content-Type': 'application/json',
            'Accept': 'application/json, text/event-stream',
            ...(config?.headers || {}),
        };
    }
    setServerUrl(url) {
        this.serverUrl = url;
    }
    async ping() {
        try {
            const controller = new AbortController();
            const id = setTimeout(() => controller.abort(), 3000);
            const res = await fetch(`${this.serverUrl.replace(/\/mcp$/, '')}/health`, {
                method: 'GET',
                signal: controller.signal,
            }).catch(() => null);
            clearTimeout(id);
            if (res && res.ok)
                return true;
            const rpcRes = await this.callRpc('ping', {}, 3000).catch(() => null);
            return Boolean(rpcRes);
        }
        catch {
            return false;
        }
    }
    async callRpc(method, params = {}, customTimeout) {
        const id = this.requestId++;
        const payload = {
            jsonrpc: '2.0',
            id,
            method,
            params,
        };
        const controller = new AbortController();
        const timeout = customTimeout || this.timeoutMs;
        const timer = setTimeout(() => controller.abort(), timeout);
        try {
            const res = await fetch(this.serverUrl, {
                method: 'POST',
                headers: this.headers,
                body: JSON.stringify(payload),
                signal: controller.signal,
            });
            clearTimeout(timer);
            if (!res.ok) {
                throw new Error(`MCP backend HTTP ${res.status}: ${res.statusText}`);
            }
            const json = await res.json();
            if (json.error) {
                throw new Error(json.error.message || `MCP Error ${json.error.code}`);
            }
            return json.result;
        }
        catch (err) {
            clearTimeout(timer);
            if (err.name === 'AbortError') {
                throw new Error(`Timeout connecting to backend/MCP server (${timeout}ms)`);
            }
            throw err;
        }
    }
    async callTool(name, args = {}) {
        const rpcResult = await this.callRpc('tools/call', {
            name,
            arguments: args,
        });
        if (rpcResult?.isError) {
            const errMsg = rpcResult.content?.map((c) => c.text).filter(Boolean).join('\n') || 'Error in MCP tool call';
            throw new Error(errMsg);
        }
        if (Array.isArray(rpcResult?.content) && rpcResult.content.length > 0) {
            const first = rpcResult.content[0];
            if (first.type === 'text') {
                try {
                    return JSON.parse(first.text);
                }
                catch {
                    return first.text;
                }
            }
            if (first.data !== undefined) {
                return first.data;
            }
        }
        return rpcResult;
    }
    async querySql(sql, options) {
        return this.callTool('datamesh_sql_query', {
            sql_query: sql,
            ...options,
        });
    }
    async readResource(resourceUriOrUrl) {
        return this.callTool('read_resource', {
            uri: resourceUriOrUrl,
        });
    }
    async translateManifest(content, targetFormat, sourceFormat = "auto") {
        const res = await this.callTool('okf_translate_manifest', {
            content,
            target_format: targetFormat,
            source_format: sourceFormat,
        });
        return typeof res === "string" ? res : JSON.stringify(res, null, 2);
    }
    async listTools() {
        const res = await this.callRpc('tools/list', {});
        return res?.tools || [];
    }
}
export const datameshMcp = new DataMeshMcpClient();
export * from "./lineage.js";
export * from "./search.js";
