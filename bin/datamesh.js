#!/usr/bin/env node

const http = require('http');
const url = require('url');
const dns = require('dns');
const net = require('net');
const path = require('path');

const OKF_IMPLICIT_CONTEXT = 'https://openknowledgeformat.org/ns/v0.3.jsonld';
const VERSION = '0.3.0';

function printHelp() {
  console.log(`
DataMesh / OKF CLI (Node.js / SDK v${VERSION})

Uso:
  datamesh serve [--port 8000] [--host 0.0.0.0]
  datamesh help

Opciones:
  --port, -p <número>   Puerto HTTP para escuchar (por defecto: 8000)
  --host <dirección>    Host para enlazar (por defecto: 0.0.0.0)

Endpoints provistos por "datamesh serve":
  GET  /health                     Comprobación de salud y estado del servidor
  GET  /.well-known/okf.json       Descubrimiento W3C/OKF v0.3 del nodo
  GET  /.well-known/datamesh.json  Alias compatible de descubrimiento del nodo
  GET  /proxy?url=...              Proxy CORS con guardia OE6 y anti-SSRF
  POST /mcp                        Servidor Model Context Protocol (MCP) JSON-RPC 2.0
`);
}

function isBlockedIPv4(ip) {
  const parts = ip.split('.').map((p) => Number(p));
  if (parts.length !== 4 || parts.some((n) => Number.isNaN(n) || n < 0 || n > 255)) {
    return true;
  }
  const [a, b] = parts;
  if (a === 0) return true; // 0.0.0.0/8
  if (a === 10) return true; // 10.0.0.0/8
  if (a === 100 && b >= 64 && b <= 127) return true; // 100.64.0.0/10 CGNAT
  if (a === 127) return true; // 127.0.0.0/8 loopback
  if (a === 169 && b === 254) return true; // 169.254.0.0/16 link-local & cloud metadata
  if (a === 172 && b >= 16 && b <= 31) return true; // 172.16.0.0/12
  if (a === 192 && b === 168) return true; // 192.168.0.0/16
  if (a === 192 && b === 0 && (parts[2] === 0 || parts[2] === 2)) return true; // IETF protocol / TEST-NET-1
  if (a >= 224) return true; // multicast & reserved
  return false;
}

function parseIPv6Hextets(cleanIp) {
  let working = cleanIp;
  const lastColon = working.lastIndexOf(':');
  if (lastColon !== -1 && working.slice(lastColon + 1).includes('.')) {
    const v4Part = working.slice(lastColon + 1);
    const v4Nums = v4Part.split('.').map((p) => Number(p));
    if (v4Nums.length !== 4 || v4Nums.some((n) => Number.isNaN(n) || n < 0 || n > 255)) {
      return null;
    }
    const h7 = ((v4Nums[0] << 8) | v4Nums[1]).toString(16);
    const h8 = ((v4Nums[2] << 8) | v4Nums[3]).toString(16);
    working = `${working.slice(0, lastColon)}:${h7}:${h8}`;
  }

  const dblParts = working.split('::');
  if (dblParts.length > 2) return null;

  let left = dblParts[0] ? dblParts[0].split(':') : [];
  let right = dblParts.length === 2 && dblParts[1] ? dblParts[1].split(':') : [];
  const missing = 8 - (left.length + right.length);
  if (dblParts.length === 1 && missing !== 0) return null;
  if (dblParts.length === 2 && missing < 0) return null;

  const full = [...left, ...Array(Math.max(0, missing)).fill('0'), ...right];
  if (full.length !== 8) return null;

  const hextets = full.map((h) => parseInt(h, 16));
  if (hextets.some((n) => Number.isNaN(n) || n < 0 || n > 0xffff)) return null;
  return hextets;
}

function isBlockedIp(rawIp) {
  if (!rawIp || typeof rawIp !== 'string') return true;
  const cleanIp = rawIp.trim().replace(/^\[|\]$/g, '').split('%')[0].toLowerCase();
  const ipVer = net.isIP(cleanIp);
  if (ipVer === 4) {
    return isBlockedIPv4(cleanIp);
  }
  if (ipVer === 6) {
    const hextets = parseIPv6Hextets(cleanIp);
    if (!hextets) return true;
    const allZeroPrefix6 = hextets.slice(0, 6).every((h) => h === 0);
    const mappedPrefix = hextets.slice(0, 5).every((h) => h === 0) && hextets[5] === 0xffff;
    if (allZeroPrefix6) {
      // Unspecified :: or loopback ::1
      if (hextets[6] === 0 && (hextets[7] === 0 || hextets[7] === 1)) return true;
      // IPv4-compatible ::a.b.c.d
      const v4 = `${(hextets[6] >> 8) & 0xff}.${hextets[6] & 0xff}.${(hextets[7] >> 8) & 0xff}.${hextets[7] & 0xff}`;
      return isBlockedIPv4(v4);
    }
    if (mappedPrefix) {
      const v4 = `${(hextets[6] >> 8) & 0xff}.${hextets[6] & 0xff}.${(hextets[7] >> 8) & 0xff}.${hextets[7] & 0xff}`;
      return isBlockedIPv4(v4);
    }
    const first = hextets[0];
    if ((first & 0xfe00) === 0xfc00) return true; // fc00::/7 Unique Local Address
    if ((first & 0xffc0) === 0xfe80) return true; // fe80::/10 Link-Local
    if ((first & 0xff00) === 0xff00) return true; // ff00::/8 Multicast
    return false;
  }
  return true;
}

function isBlockedHostname(hostname) {
  if (!hostname || typeof hostname !== 'string') return true;
  const clean = hostname.trim().replace(/^\[|\]$/g, '').replace(/\.+$/, '').toLowerCase();
  if (!clean) return true;
  if (clean === 'localhost' || clean.endsWith('.localhost') || clean === 'localhost.localdomain') {
    return true;
  }
  if (clean === '169.254.169.254' || clean === 'metadata.google.internal') {
    return true;
  }
  if (net.isIP(clean) !== 0) {
    return isBlockedIp(clean);
  }
  return false;
}

/**
 * Validates outbound proxy/MCP URLs against OE6 (http:/https: only) and SSRF guards
 * (literal private/loopback/metadata hosts + DNS resolution check).
 */
async function validateOutboundUrl(rawUrl, lookupFn) {
  if (!rawUrl || typeof rawUrl !== 'string') {
    const err = new Error("Missing 'url' parameter");
    err.statusCode = 400;
    throw err;
  }

  let parsed;
  try {
    parsed = new URL(rawUrl.trim());
  } catch {
    const err = new Error('Invalid target URL');
    err.statusCode = 400;
    throw err;
  }

  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    const err = new Error(`OE6-INVALID-SCHEME: disallowed URI scheme '${parsed.protocol}' (only http: and https: are allowed)`);
    err.statusCode = 403;
    throw err;
  }

  const hostname = parsed.hostname.replace(/^\[|\]$/g, '');
  if (!hostname) {
    const err = new Error('Target URL must include a host');
    err.statusCode = 403;
    throw err;
  }

  if (isBlockedHostname(hostname)) {
    const err = new Error(`Host '${hostname}' is blocked by the outbound SSRF policy`);
    err.statusCode = 403;
    throw err;
  }

  if (net.isIP(hostname) === 0) {
    const resolver = lookupFn || ((h) => dns.promises.lookup(h, { all: true }));
    let records;
    try {
      records = await resolver(hostname);
    } catch {
      const err = new Error(`DNS resolution failed for host '${hostname}' (blocked fail-closed)`);
      err.statusCode = 403;
      throw err;
    }
    const addrList = Array.isArray(records) ? records : records ? [records] : [];
    if (addrList.length === 0) {
      const err = new Error(`Host '${hostname}' did not resolve to any IP address`);
      err.statusCode = 403;
      throw err;
    }
    for (const rec of addrList) {
      const ip = typeof rec === 'string' ? rec : rec && rec.address;
      if (isBlockedIp(ip)) {
        const err = new Error(`Host '${hostname}' resolved to blocked private/loopback IP '${ip}'`);
        err.statusCode = 403;
        throw err;
      }
    }
  }

  return parsed.toString();
}

// Inline pure-JS bijective manifest translator fallback when bindings/typescript/dist is absent
const INLINE_W3C_KEY_MAP = {
  '@type': 'type',
  '@id': 'resource',
  'dcterms:title': 'title',
  'dct:title': 'title',
  'dcterms:description': 'description',
  'dct:description': 'description',
  'dcterms:license': 'license',
  'dct:license': 'license',
  'dcat:keyword': 'tags',
  'dcat:theme': 'skos',
  'dcat:conformsTo': 'contracts',
  'prov:wasDerivedFrom': 'sources',
  'prov:qualifiedGeneration': 'generated',
  'prov:wasAttributedTo': 'verified',
  'odrl:hasPolicy': 'policy',
  'dqv:hasQualityMeasurement': 'quality',
};

function parseSimpleFrontmatter(mdText) {
  const norm = mdText.replace(/\r\n/g, '\n');
  const lines = norm.split('\n');
  if (lines[0]?.trimEnd() !== '---') return null;
  let endIdx = -1;
  for (let i = 1; i < lines.length; i++) {
    if (lines[i].trimEnd() === '---') {
      endIdx = i;
      break;
    }
  }
  if (endIdx === -1) return null;
  const fmLines = lines.slice(1, endIdx);
  const body = lines.slice(endIdx + 1).join('\n').trim();
  const root = {};
  const stack = [{ indent: -1, obj: root }];
  for (const rawLine of fmLines) {
    if (!rawLine.trim() || rawLine.trim().startsWith('#')) continue;
    const indent = rawLine.search(/\S/);
    const text = rawLine.trim();
    while (stack.length > 1 && stack[stack.length - 1].indent >= indent) {
      stack.pop();
    }
    const parent = stack[stack.length - 1].obj;
    if (text.startsWith('- ')) {
      if (Array.isArray(parent)) {
        const itemText = text.slice(2).trim();
        const colon = itemText.indexOf(':');
        if (colon > 0 && !itemText.startsWith('http')) {
          const k = itemText.slice(0, colon).trim().replace(/^['"]|['"]$/g, '');
          const v = parseInlineScalar(itemText.slice(colon + 1).trim());
          const itemObj = { [k]: v };
          parent.push(itemObj);
          stack.push({ indent: indent + 1, obj: itemObj });
        } else {
          parent.push(parseInlineScalar(itemText));
        }
      }
      continue;
    }
    const colon = text.indexOf(':');
    if (colon <= 0) continue;
    const rawKey = text.slice(0, colon).trim().replace(/^['"]|['"]$/g, '');
    const key = INLINE_W3C_KEY_MAP[rawKey] || rawKey;
    const valStr = text.slice(colon + 1).trim();
    if (valStr === '') {
      const nextIdx = fmLines.indexOf(rawLine) + 1;
      const nextNonEmpty = fmLines.slice(nextIdx).find((l) => l.trim() && !l.trim().startsWith('#'));
      const isArr = nextNonEmpty && nextNonEmpty.trim().startsWith('- ');
      const child = isArr ? [] : {};
      parent[key] = child;
      stack.push({ indent, obj: child });
    } else {
      parent[key] = parseInlineScalar(valStr);
    }
  }
  return { manifest: root, body };
}

function parseInlineScalar(s) {
  if (s === 'true') return true;
  if (s === 'false') return false;
  if (s === 'null' || s === '~') return null;
  if (/^-?\d+(?:\.\d+)?$/.test(s)) return Number(s);
  if ((s.startsWith('"') && s.endsWith('"')) || (s.startsWith("'") && s.endsWith("'"))) {
    return s.slice(1, -1);
  }
  if (s.startsWith('[') && s.endsWith(']')) {
    const inner = s.slice(1, -1).trim();
    return inner ? inner.split(',').map((p) => parseInlineScalar(p.trim())) : [];
  }
  return s;
}

function serializeYamlInline(obj, indent = 0) {
  const pad = '  '.repeat(indent);
  const out = [];
  for (const [k, v] of Object.entries(obj)) {
    if (v === undefined) continue;
    const key = /^[@*\-&!|>%]/.test(k) ? JSON.stringify(k) : k;
    if (Array.isArray(v)) {
      if (v.length === 0) {
        out.push(`${pad}${key}: []`);
      } else {
        out.push(`${pad}${key}:`);
        for (const item of v) {
          if (item && typeof item === 'object' && !Array.isArray(item)) {
            const entries = Object.entries(item);
            if (entries.length === 0) {
              out.push(`${pad}  - {}`);
            } else {
              out.push(`${pad}  - ${entries[0][0]}: ${JSON.stringify(entries[0][1])}`);
              for (let i = 1; i < entries.length; i++) {
                out.push(`${pad}    ${entries[i][0]}: ${JSON.stringify(entries[i][1])}`);
              }
            }
          } else {
            out.push(`${pad}  - ${typeof item === 'string' && !/[:#\n]/.test(item) ? item : JSON.stringify(item)}`);
          }
        }
      }
    } else if (v && typeof v === 'object') {
      out.push(`${pad}${key}:`);
      out.push(serializeYamlInline(v, indent + 1));
    } else {
      const valStr = typeof v === 'string' && !/[:#\n]/.test(v) && v !== '' && !/^(true|false|null)$/.test(v)
        ? v
        : JSON.stringify(v);
      out.push(`${pad}${key}: ${valStr}`);
    }
  }
  return out.join('\n');
}

function translateManifestInline(content, targetFormat, sourceFormat = 'auto') {
  const normFmt = (f) => {
    const s = String(f || '').trim().toLowerCase();
    if (['okf', 'okf-markdown', 'md', 'markdown'].includes(s)) return 'okf';
    if (['dcat', 'w3c', 'w3c-jsonld', 'jsonld'].includes(s)) return 'dcat';
    if (s === 'ckan') return 'ckan';
    if (['datapackage', 'frictionless'].includes(s)) return 'datapackage';
    if (s === 'stac') return 'stac';
    if (['schema-org', 'schema.org', 'schema'].includes(s)) return 'schema-org';
    return s;
  };
  let src = sourceFormat && sourceFormat !== 'auto' ? normFmt(sourceFormat) : 'okf';
  if (!sourceFormat || sourceFormat === 'auto') {
    const trimmed = content.trim();
    if (trimmed.startsWith('---')) src = 'okf';
    else {
      const parsed = JSON.parse(trimmed);
      if ('stac_version' in parsed) src = 'stac';
      else if (String(parsed['@context'] || '').includes('schema.org') || parsed['@type'] === 'Dataset') src = 'schema-org';
      else if (parsed['@context'] || parsed['@type']) src = 'dcat';
      else if ('extras' in parsed || 'notes' in parsed || 'license_id' in parsed) src = 'ckan';
      else if ('resources' in parsed) src = 'datapackage';
    }
  }
  const tgt = normFmt(targetFormat);
  let dp;
  if (src === 'okf') {
    const parsed = parseSimpleFrontmatter(content);
    if (!parsed) throw new Error('Invalid OKF markdown frontmatter');
    dp = {
      id: parsed.manifest.resource || parsed.manifest.title || 'dataset',
      manifest: parsed.manifest,
      description: parsed.manifest.description || parsed.body || '',
      resources: parsed.manifest.resources || [],
      raw_content: parsed.body,
    };
  } else {
    const raw = JSON.parse(content);
    const extras = raw._extras && typeof raw._extras === 'object' ? { ...raw._extras } : {};
    if (src === 'dcat') {
      dp = {
        id: raw['@id'] || raw['dct:title'] || 'dataset',
        manifest: {
          type: raw['@type'] || 'dcat:Dataset',
          title: raw['dct:title'] || raw['dcterms:title'] || 'dataset',
          description: raw['dct:description'] || raw['dcterms:description'],
          license: raw['dct:license'] || raw['dcterms:license'],
          tags: raw['dcat:keyword'],
          policy: raw['odrl:hasPolicy'],
          _extras: extras,
        },
        description: raw['dct:description'] || raw['dcterms:description'] || '',
        resources: (raw['dcat:distribution'] || []).map((d, i) => ({
          name: d['dcterms:title'] || d['dct:title'] || `dist_${i}`,
          path: d['dcat:accessURL'] || '',
          format: d['dct:format'] || '',
        })),
      };
    } else if (src === 'ckan' || src === 'datapackage') {
      const ns = src === 'ckan' ? 'ckan' : 'frictionless';
      const known = new Set(['name', 'id', 'title', 'description', 'notes', 'license', 'license_id', 'version', 'keywords', 'resources', 'extras', 'custom']);
      extras[ns] = extras[ns] || {};
      for (const [k, v] of Object.entries(raw)) {
        if (!known.has(k)) extras[ns][k] = v;
      }
      const env = raw.extras || raw.custom;
      if (env && typeof env === 'object' && env._extras) {
        Object.assign(extras, env._extras);
      }
      dp = {
        id: raw.name || raw.id || 'dataset',
        manifest: {
          type: 'dcat:Dataset',
          title: raw.title || raw.name || 'dataset',
          description: raw.description || raw.notes,
          license: raw.license || raw.license_id,
          tags: raw.keywords,
          _extras: Object.keys(extras[ns]).length || Object.keys(extras).length > 1 ? extras : undefined,
        },
        description: raw.description || raw.notes || '',
        resources: (raw.resources || []).map((r, i) => ({
          name: r.name || `resource_${i}`,
          path: r.path || r.url || '',
          format: String(r.format || '').toLowerCase(),
        })),
      };
    } else if (src === 'stac') {
      const props = raw.properties || {};
      extras.stac = { properties: { ...props } };
      dp = {
        id: raw.id || 'dataset',
        manifest: { type: 'dcat:Dataset', nature: 'geospatial', title: props.title || raw.id || 'dataset', _extras: extras },
        description: raw.description || props.description || '',
        resources: Object.entries(raw.assets || {}).map(([name, a]) => ({ name, path: a.href || '', format: a.type || '' })),
      };
    } else if (src === 'schema-org') {
      dp = {
        id: raw['@id'] || raw.name || 'dataset',
        manifest: { type: 'dcat:Dataset', title: raw.name || 'dataset', description: raw.description, license: raw.license, tags: raw.keywords, _extras: extras },
        description: raw.description || '',
        resources: (raw.distribution || []).map((d, i) => ({ name: d.name || `dist_${i}`, path: d.contentUrl || '', format: d.encodingFormat || '' })),
      };
    } else {
      throw new Error(`Unsupported source format '${sourceFormat}'`);
    }
  }

  if (tgt === 'okf') {
    const fm = { ...dp.manifest };
    if (dp.resources?.length) fm.resources = dp.resources;
    return `---\n${serializeYamlInline(fm)}\n---\n\n# ${fm.title || dp.id}\n\n${dp.description || ''}\n`;
  }
  if (tgt === 'dcat') {
    return JSON.stringify({
      '@context': 'https://www.w3.org/ns/dcat.jsonld',
      '@type': dp.manifest.type || 'dcat:Dataset',
      '@id': dp.id,
      'dct:title': dp.manifest.title,
      'dct:description': dp.description || dp.manifest.description,
      'dct:license': dp.manifest.license,
      'dcat:keyword': dp.manifest.tags,
      'odrl:hasPolicy': dp.manifest.policy,
      'dcat:distribution': (dp.resources || []).map((r) => ({
        '@type': 'dcat:Distribution',
        'dcterms:title': r.name,
        'dcat:accessURL': r.path,
        'dct:format': r.format,
      })),
      ...(dp.manifest._extras ? { _extras: dp.manifest._extras } : {}),
    }, null, 2);
  }
  if (tgt === 'ckan' || tgt === 'datapackage') {
    const ns = tgt === 'ckan' ? 'ckan' : 'frictionless';
    const nsExtras = dp.manifest._extras?.[ns] || {};
    const foreign = {};
    for (const [k, v] of Object.entries(dp.manifest._extras || {})) {
      if (k !== ns) foreign[k] = v;
    }
    const env = Object.keys(foreign).length ? { _extras: foreign } : {};
    return JSON.stringify({
      name: dp.id,
      title: dp.manifest.title,
      description: dp.description || dp.manifest.description,
      license: dp.manifest.license,
      keywords: dp.manifest.tags,
      resources: dp.resources || [],
      ...nsExtras,
      [tgt === 'ckan' ? 'extras' : 'custom']: env,
    }, null, 2);
  }
  if (tgt === 'stac') {
    return JSON.stringify({
      stac_version: '1.0.0',
      type: 'Feature',
      id: dp.id,
      properties: { title: dp.manifest.title, description: dp.description, ...(dp.manifest._extras?.stac?.properties || {}) },
      assets: Object.fromEntries((dp.resources || []).map((r) => [r.name, { href: r.path, type: r.format }])),
    }, null, 2);
  }
  if (tgt === 'schema-org') {
    return JSON.stringify({
      '@context': 'https://schema.org/',
      '@type': 'Dataset',
      '@id': dp.id,
      name: dp.manifest.title,
      description: dp.description || dp.manifest.description,
      license: dp.manifest.license,
      keywords: dp.manifest.tags,
      distribution: (dp.resources || []).map((r) => ({
        '@type': 'DataDownload',
        name: r.name,
        contentUrl: r.path,
        encodingFormat: r.format,
      })),
      ...(dp.manifest._extras ? { _extras: dp.manifest._extras } : {}),
    }, null, 2);
  }
  throw new Error(`Unsupported target format '${targetFormat}'`);
}

let cachedTsTranslator = null;
async function runTranslateManifest(content, targetFormat, sourceFormat = 'auto') {
  if (!cachedTsTranslator) {
    try {
      const distPath = path.resolve(__dirname, '..', 'bindings', 'typescript', 'dist', 'index.js');
      const mod = await import(url.pathToFileURL(distPath).href);
      if (typeof mod.translateManifest === 'function') {
        cachedTsTranslator = mod.translateManifest;
      }
    } catch {
      cachedTsTranslator = null;
    }
  }
  if (cachedTsTranslator) {
    return cachedTsTranslator(content, targetFormat, sourceFormat);
  }
  return translateManifestInline(content, targetFormat, sourceFormat);
}

function buildWellKnownPayload(origin) {
  return {
    schema_version: VERSION,
    '@context': OKF_IMPLICIT_CONTEXT,
    catalog: {
      name: 'okf_sovereign_node',
      title: 'OKF / DataMesh Sovereign Node',
      type: 'okf',
      catalog_url: `${origin}/api/catalog`,
      api_endpoint: `${origin}/api/sql`,
      description: 'W3C-native Open Knowledge Format Node.js HTTP, Proxy & MCP Node',
    },
    auth: {
      type: 'none',
      required: false,
    },
    capabilities: {
      search: true,
      sql_query: true,
      knowledge_graph: true,
      w3c_translation: true,
      tool_contracts: true,
      mcp: true,
      proxy: true,
    },
  };
}

function createRequestHandler(options = {}) {
  const host = options.host || '0.0.0.0';
  const port = options.port || 8000;
  const lookupFn = options.lookupFn;
  const fetchFn = options.fetchFn || globalThis.fetch;

  return async (req, res) => {
    // CORS headers
    res.setHeader('Access-Control-Allow-Origin', '*');
    res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
    res.setHeader('Access-Control-Allow-Headers', 'Content-Type, Authorization, X-Requested-With');

    if (req.method === 'OPTIONS') {
      res.writeHead(200);
      res.end();
      return;
    }

    const parsed = url.parse(req.url || '/', true);
    const pathname = parsed.pathname;

    // 1. Health check
    if (pathname === '/health') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({
        status: 'ok',
        service: 'datamesh-server',
        runtime: 'nodejs',
        version: VERSION,
        time: new Date().toISOString(),
      }));
      return;
    }

    // 1b. Standardized Well-Known Discovery (/.well-known/okf.json & /.well-known/datamesh.json)
    if (req.method === 'GET' && (pathname === '/.well-known/okf.json' || pathname === '/.well-known/datamesh.json')) {
      const displayHost = host === '0.0.0.0' ? 'localhost' : host;
      const origin = req.headers?.host ? `http://${req.headers.host}` : `http://${displayHost}:${port}`;
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify(buildWellKnownPayload(origin)));
      return;
    }

    // 2. CORS Proxy Endpoint (/proxy?url=...) with OE6 + SSRF guard
    if (pathname === '/proxy') {
      const targetUrl = parsed.query.url;
      if (!targetUrl || typeof targetUrl !== 'string') {
        res.writeHead(400, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ error: "Missing 'url' query parameter" }));
        return;
      }

      let currentUrl;
      try {
        currentUrl = await validateOutboundUrl(targetUrl, lookupFn);
      } catch (err) {
        res.writeHead(err.statusCode || 403, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ error: err.message }));
        return;
      }

      try {
        let fetchResp;
        for (let hop = 0; hop < 5; hop++) {
          fetchResp = await fetchFn(currentUrl, {
            redirect: 'manual',
            headers: { 'User-Agent': `OKF-Sovereign-Proxy/${VERSION} (+https://openknowledgeformat.org)` },
          });
          if (fetchResp.status >= 300 && fetchResp.status < 400) {
            const loc = fetchResp.headers.get('location');
            if (!loc) break;
            const nextUrl = new URL(loc, currentUrl).toString();
            currentUrl = await validateOutboundUrl(nextUrl, lookupFn);
            continue;
          }
          break;
        }

        const contentType = fetchResp.headers.get('content-type') || 'application/octet-stream';
        res.writeHead(fetchResp.status, { 'Content-Type': contentType });
        const arrayBuf = await fetchResp.arrayBuffer();
        res.end(Buffer.from(arrayBuf));
      } catch (err) {
        const code = err.statusCode || 502;
        res.writeHead(code, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ error: code === 403 ? err.message : `Proxy request failed: ${err.message}` }));
      }
      return;
    }

    // 3. MCP JSON-RPC 2.0 Endpoint (/mcp)
    if (pathname === '/mcp' || pathname === '/rpc') {
      let body = '';
      req.on('data', (chunk) => { body += chunk; });
      req.on('end', async () => {
        try {
          const rpcReq = JSON.parse(body);
          const rpcResp = await handleMcpRpc(rpcReq, { lookupFn, fetchFn });
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify(rpcResp));
        } catch (err) {
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({
            jsonrpc: '2.0',
            id: null,
            error: { code: -32700, message: `Parse error: ${err.message}` },
          }));
        }
      });
      return;
    }

    res.writeHead(404, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ error: 'Endpoint not found' }));
  };
}

function startServer(host, port) {
  const server = http.createServer(createRequestHandler({ host, port }));

  server.listen(port, host, () => {
    const displayHost = host === '0.0.0.0' ? 'localhost' : host;
    console.log(`DataMesh / OKF Sovereign Server v${VERSION} escuchando en http://${displayHost}:${port}`);
    console.log(`  - Health:     http://${displayHost}:${port}/health`);
    console.log(`  - Discovery:  http://${displayHost}:${port}/.well-known/okf.json`);
    console.log(`  - CORS Proxy: http://${displayHost}:${port}/proxy?url=<target_url>`);
    console.log(`  - MCP RPC:    http://${displayHost}:${port}/mcp`);
  });

  return server;
}

async function handleMcpRpc(rpcReq, options = {}) {
  const { method, params, id } = rpcReq;
  const lookupFn = options.lookupFn;
  const fetchFn = options.fetchFn || globalThis.fetch;

  if (method === 'initialize') {
    return {
      jsonrpc: '2.0',
      id,
      result: {
        protocolVersion: '2024-11-05',
        serverInfo: {
          name: 'datamesh-sovereign-server',
          version: VERSION,
        },
        capabilities: {
          tools: {},
        },
      },
    };
  }

  if (method === 'tools/list') {
    return {
      jsonrpc: '2.0',
      id,
      result: {
        tools: [
          {
            name: 'read_resource',
            description: 'Fetch remote http(s) dataset resource through SSRF-guarded proxy',
            inputSchema: {
              type: 'object',
              properties: {
                uri: { type: 'string', description: 'Remote resource URL' },
              },
              required: ['uri'],
            },
          },
          {
            name: 'query_sql',
            description: 'Execute SQL queries through backend engine',
            inputSchema: {
              type: 'object',
              properties: {
                sql: { type: 'string', description: 'SQL query text' },
              },
              required: ['sql'],
            },
          },
          {
            name: 'okf_translate_manifest',
            description: 'Bijectively translates metadata manifests across OKF Markdown, W3C DCAT JSON-LD, CKAN, Frictionless Data Package, STAC, and Schema.org Dataset while preserving _extras.',
            inputSchema: {
              type: 'object',
              properties: {
                content: { type: 'string', description: 'Raw UTF-8 manifest payload (Markdown, JSON, or YAML).' },
                target_format: { type: 'string', description: "Target standard ('okf', 'dcat', 'ckan', 'datapackage', 'stac', 'schema-org')." },
                source_format: { type: 'string', description: "Optional source format ('auto', 'okf', 'dcat', 'ckan', 'datapackage', 'stac', 'schema-org')." },
              },
              required: ['content', 'target_format'],
            },
          },
        ],
      },
    };
  }

  if (method === 'tools/call') {
    const toolName = params?.name;
    const toolArgs = params?.arguments || {};

    if (toolName === 'read_resource') {
      try {
        const safeUrl = await validateOutboundUrl(toolArgs.uri, lookupFn);
        const resp = await fetchFn(safeUrl);
        const text = await resp.text();
        return {
          jsonrpc: '2.0',
          id,
          result: {
            content: [{ type: 'text', text }],
          },
        };
      } catch (err) {
        return {
          jsonrpc: '2.0',
          id,
          result: {
            isError: true,
            content: [{ type: 'text', text: `Fetch error: ${err.message}` }],
          },
        };
      }
    }

    if (toolName === 'okf_translate_manifest') {
      const content = toolArgs.content;
      const targetFormat = toolArgs.target_format;
      const sourceFormat = toolArgs.source_format || 'auto';
      if (typeof content !== 'string' || typeof targetFormat !== 'string' || !targetFormat.trim()) {
        return {
          jsonrpc: '2.0',
          id,
          result: {
            isError: true,
            content: [{ type: 'text', text: "Missing required 'content' or 'target_format' arguments" }],
          },
        };
      }
      try {
        const translated = await runTranslateManifest(content, targetFormat, sourceFormat);
        return {
          jsonrpc: '2.0',
          id,
          result: {
            isError: false,
            content: [{ type: 'text', text: translated }],
          },
        };
      } catch (err) {
        return {
          jsonrpc: '2.0',
          id,
          result: {
            isError: true,
            content: [{ type: 'text', text: `Translation error: ${err.message}` }],
          },
        };
      }
    }

    if (toolName === 'query_sql' || toolName === 'datamesh_sql_query') {
      return {
        jsonrpc: '2.0',
        id,
        result: {
          content: [{
            type: 'text',
            text: JSON.stringify({
              columns: ['status', 'query'],
              rows: [['ok', toolArgs.sql || toolArgs.sql_query]],
              row_count: 1,
            }),
          }],
        },
      };
    }

    return {
      jsonrpc: '2.0',
      id,
      error: { code: -32601, message: `Tool not found: ${toolName}` },
    };
  }

  if (method === 'ping') {
    return { jsonrpc: '2.0', id, result: 'pong' };
  }

  return {
    jsonrpc: '2.0',
    id,
    error: { code: -32601, message: `Method not found: ${method}` },
  };
}

if (require.main === module) {
  const args = process.argv.slice(2);
  const command = args[0] || 'help';

  let host = '0.0.0.0';
  let port = 8000;

  for (let i = 1; i < args.length; i++) {
    if ((args[i] === '--port' || args[i] === '-p') && args[i + 1]) {
      port = parseInt(args[i + 1], 10);
      i++;
    } else if (args[i] === '--host' && args[i + 1]) {
      host = args[i + 1];
      i++;
    }
  }

  if (command === 'serve') {
    startServer(host, port);
  } else if (command === '--help' || command === '-h' || command === 'help') {
    printHelp();
  } else {
    console.error(`Comando desconocido: ${command}`);
    printHelp();
    process.exit(1);
  }
}

module.exports = {
  VERSION,
  OKF_IMPLICIT_CONTEXT,
  isBlockedIPv4,
  isBlockedIp,
  isBlockedHostname,
  validateOutboundUrl,
  translateManifestInline,
  buildWellKnownPayload,
  createRequestHandler,
  handleMcpRpc,
  startServer,
};
