from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Sequence

from datamesh.domain.search import (
    SearchDocument,
    SearchHit,
    SearchQuery,
    SearchResult,
    validate_search_document,
)
from datamesh.ports.search import SearchPort


class TypesenseSearchAdapter(SearchPort):
    """Typesense REST API v1 SearchPort adapter built on stdlib urllib (zero heavy SDK deps).

    Allows operator-configured sidecar endpoints including ``http://localhost:8108``
    while enforcing OE6 ``http://`` or ``https://`` schemes and RFC-0002 L3 fail-closed rules.
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        collection: str = "okf_knowledge",
        timeout: int = 10,
    ) -> None:
        raw = str(base_url or "").strip().rstrip("/")
        parsed = urllib.parse.urlparse(raw)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(
                f"OE6-INVALID-SCHEME: Typesense base_url must use http:// or https://, got '{base_url}'"
            )
        self._base_url = raw
        self._api_key = str(api_key or "").strip()
        self._collection = (collection or "okf_knowledge").strip()
        self._timeout = max(1, int(timeout))

    @property
    def name(self) -> str:
        return "typesense"

    def _request(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        content_type: str = "",
    ) -> tuple[int, bytes]:
        headers: Dict[str, str] = {}
        if self._api_key:
            headers["X-TYPESENSE-API-KEY"] = self._api_key
        if content_type:
            headers["Content-Type"] = content_type
        req = urllib.request.Request(
            url=f"{self._base_url}{path}",
            data=body,
            headers=headers,
            method=method,
        )
        parsed_host = (urllib.parse.urlparse(self._base_url).hostname or "").lower()
        try:
            if parsed_host in ("127.0.0.1", "localhost", "::1"):
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(req, timeout=self._timeout) as resp:
                    return int(getattr(resp, "status", 200)), resp.read()
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                return int(getattr(resp, "status", 200)), resp.read()
        except urllib.error.HTTPError as err:
            return int(err.code), err.read()

    def ensure_collection(self) -> None:
        schema = {
            "name": self._collection,
            "fields": [
                {"name": "id", "type": "string"},
                {"name": "doc_kind", "type": "string", "facet": True},
                {"name": "title", "type": "string"},
                {"name": "content", "type": "string"},
                {"name": "uri", "type": "string", "optional": True},
                {"name": "domain", "type": "string", "facet": True, "optional": True},
                {"name": "nature", "type": "string", "facet": True, "optional": True},
                {"name": "access_layer", "type": "string", "facet": True},
                {"name": "tags", "type": "string[]", "facet": True, "optional": True},
                {"name": "skos_concepts", "type": "string[]", "facet": True, "optional": True},
                {"name": "references", "type": "string[]", "optional": True},
                {"name": "published_at", "type": "string", "optional": True},
            ],
        }
        status, resp_body = self._request(
            "POST",
            "/collections",
            body=json.dumps(schema).encode("utf-8"),
            content_type="application/json",
        )
        if status not in (200, 201, 409):
            raise RuntimeError(f"Typesense create collection failed (HTTP {status}): {resp_body.decode('utf-8', 'replace')}")

    def health(self) -> bool:
        try:
            status, resp_body = self._request("GET", "/health")
            if status != 200:
                return False
            data = json.loads(resp_body.decode("utf-8"))
            return bool(data.get("ok", True))
        except Exception:
            return False

    def index(self, docs: Sequence[SearchDocument | dict]) -> int:
        validated = [validate_search_document(d) for d in docs]
        if not validated:
            return 0
        ndjson = "\n".join(json.dumps(d.to_dict(), ensure_ascii=False) for d in validated).encode("utf-8")
        col_q = urllib.parse.quote(self._collection, safe="")
        status, resp_body = self._request(
            "POST",
            f"/collections/{col_q}/documents/import?action=upsert",
            body=ndjson,
            content_type="text/plain",
        )
        if not (200 <= status < 300):
            raise RuntimeError(f"Typesense import failed (HTTP {status}): {resp_body.decode('utf-8', 'replace')}")
        return len(validated)

    @staticmethod
    def _build_filter_by(q: SearchQuery) -> str:
        clauses: List[str] = [f"access_layer:=[{','.join(q.allowed_layers)}]"]
        if q.doc_kinds:
            clauses.append(f"doc_kind:=[{','.join(q.doc_kinds)}]")
        if q.domains:
            clauses.append(f"domain:=[{','.join(q.domains)}]")
        if q.natures:
            clauses.append(f"nature:=[{','.join(q.natures)}]")
        if q.tags:
            clauses.append(f"tags:=[{','.join(q.tags)}]")
        return " && ".join(clauses)

    def search(self, query: SearchQuery | str) -> SearchResult:
        q = (SearchQuery(query=query) if isinstance(query, str) else query).normalized()
        q_str = q.query.strip() or "*"
        page = (q.offset // q.limit) + 1
        params: Dict[str, str] = {
            "q": q_str,
            "query_by": ",".join(q.query_by),
            "filter_by": self._build_filter_by(q),
            "per_page": str(q.limit),
            "page": str(page),
            "num_typos": "2" if q.typo_tolerance else "0",
        }
        if q.facet_by:
            params["facet_by"] = ",".join(q.facet_by)

        col_q = urllib.parse.quote(self._collection, safe="")
        qs = urllib.parse.urlencode(params)
        status, resp_body = self._request("GET", f"/collections/{col_q}/documents/search?{qs}")
        if not (200 <= status < 300):
            raise RuntimeError(f"Typesense search failed (HTTP {status}): {resp_body.decode('utf-8', 'replace')}")

        data = json.loads(resp_body.decode("utf-8"))
        hits: List[SearchHit] = []
        for h in data.get("hits") or ():
            doc = SearchDocument.from_dict(h.get("document") or {})
            raw_hl = h.get("highlight") or {}
            hl: Dict[str, str] = {}
            for k, v in raw_hl.items():
                if isinstance(v, dict) and v.get("snippet"):
                    hl[str(k)] = str(v["snippet"])
            hits.append(
                SearchHit(
                    document=doc,
                    score=float(h.get("text_match") or 0.0),
                    highlights=hl,
                )
            )

        facets: Dict[str, Dict[str, int]] = {}
        for fc in data.get("facet_counts") or ():
            fname = str(fc.get("field_name") or "")
            if fname:
                facets[fname] = {
                    str(c.get("value") or ""): int(c.get("count") or 0)
                    for c in (fc.get("counts") or ())
                }

        return SearchResult(
            query=q.query,
            engine=self.name,
            total=int(data.get("found") or len(hits)),
            hits=tuple(hits),
            facets=facets,
            took_ms=int(data.get("search_time_ms") or 0),
        )

    def delete(self, ids: Sequence[str]) -> None:
        col_q = urllib.parse.quote(self._collection, safe="")
        for doc_id in ids:
            clean = str(doc_id).strip()
            if not clean:
                continue
            id_q = urllib.parse.quote(clean, safe="")
            status, resp_body = self._request("DELETE", f"/collections/{col_q}/documents/{id_q}")
            if status not in (200, 404):
                raise RuntimeError(
                    f"Typesense delete '{clean}' failed (HTTP {status}): {resp_body.decode('utf-8', 'replace')}"
                )
