from __future__ import annotations

import json
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

import datamesh as dm
from datamesh.adapters.search import (
    InMemSearchAdapter,
    SQLiteFTS5SearchAdapter,
    TypesenseSearchAdapter,
)
from datamesh.domain.search import (
    L3IndexingProhibitedError,
    SearchDocument,
    SearchQuery,
    extract_documents_from_bundle,
)


def _sample_docs():
    return [
        SearchDocument(
            id="ley-164",
            doc_kind="law",
            title="Ley N.° 164 de Telecomunicaciones y Firma Digital",
            content="Garantiza la validez jurídica de la firma digital y certificados bajo la Constitución.",
            domain="Legal",
            nature="document",
            access_layer="L0",
            tags=("firmadigital", "telecomunicaciones", "adsib"),
            skos_concepts=("skos:bo_ley164",),
            published_at="2011-08-08",
        ),
        SearchDocument(
            id="noticia-crl-2026",
            doc_kind="news",
            title="AGETIC publica listas CRL actualizadas para firmadigital.bo",
            content="Repositorios CRL se actualizan cada 15 minutos según DS 5519.",
            domain="Gobierno Digital",
            nature="document",
            access_layer="L0",
            tags=("agetic", "crl", "ocsp"),
            published_at="2026-03-01",
        ),
        SearchDocument(
            id="dataset-censo",
            doc_kind="dataset",
            title="Censo Nacional de Población y Vivienda",
            content="Indicadores municipales del Estado Plurinacional.",
            domain="Demografía",
            nature="tabular",
            access_layer="L0",
            tags=("censo", "ine"),
            skos_concepts=("skos:municipio",),
        ),
        SearchDocument(
            id="informe-l2",
            doc_kind="document",
            title="Informe Técnico L2 sobre Constitución y Auditoría",
            content="Requiere PolicyGrant LoA-2.",
            domain="Legal",
            access_layer="L2",
        ),
    ]


@pytest.mark.parametrize("adapter_factory", [InMemSearchAdapter, lambda: SQLiteFTS5SearchAdapter(":memory:")])
def test_search_adapters_laws_news_kg_facets_and_layer_isolation(adapter_factory):
    adapter = adapter_factory()

    # L3 must fail closed without indexing
    with pytest.raises(L3IndexingProhibitedError):
        adapter.index([SearchDocument(id="padron-l3", title="Padrón L3", access_layer="L3")])

    assert adapter.health() is True
    assert adapter.index(_sample_docs()) == 4

    # Accent-insensitive query & default L0-only visibility (informe-l2 must stay hidden)
    res = adapter.search(SearchQuery(query="constitucion", facet_by=("doc_kind", "domain")))
    assert res.total == 1
    assert res.hits[0].document.id == "ley-164"
    assert res.facets["doc_kind"]["law"] == 1

    # Punctuation / hyphen safety in FTS5 & InMem (FTS5 must not crash on quotes/hyphens/symbols)
    hyphen_res = adapter.search('Ley N.° "164" -firma')
    assert hyphen_res.total >= 1

    # L0 + L2 explicit scope reveals L2 document
    l2_res = adapter.search(
        SearchQuery(query="constitucion", allowed_layers=("L0", "L2"), facet_by=("access_layer",))
    )
    assert l2_res.total == 2
    assert l2_res.facets["access_layer"]["L2"] == 1

    # Delete removes entry
    adapter.delete(["noticia-crl-2026"])
    all_l0 = adapter.search("*")
    assert all_l0.total == 2


def test_inmem_search_typo_tolerance():
    adapter = InMemSearchAdapter()
    adapter.index(_sample_docs())
    res = adapter.search("firmadigitl")
    assert res.total >= 1
    assert any(h.document.id == "ley-164" for h in res.hits)


def test_extract_documents_from_bundle_skips_l3():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "ds5519.md").write_text(
            "---\ntype: law\ntitle: Decreto Supremo 5519\ntags:\n  - agetic\n  - firmadigital\n---\nReglamento CRL.",
            encoding="utf-8",
        )
        (root / "padron_l3.md").write_text(
            "---\ntype: dataset\ntitle: Padrón L3\naccess_layer: L3\n---\nDatos nominales.",
            encoding="utf-8",
        )
        docs = extract_documents_from_bundle(root)
        assert len(docs) == 1
        assert docs[0].id == "ds5519.md"
        assert docs[0].doc_kind == "law"


def test_typesense_search_adapter_rest_contract():
    recorded = {"api_key": "", "import_body": "", "filter_by": "", "delete_path": ""}

    class _MockTypesenseHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            recorded["api_key"] = self.headers.get("X-TYPESENSE-API-KEY", "")
            parsed = urlparse(self.path)
            if parsed.path == "/health":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"ok":true}')
                return
            if parsed.path.endswith("/documents/search"):
                qs = parse_qs(parsed.query)
                recorded["filter_by"] = (qs.get("filter_by") or [""])[0]
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                payload = {
                    "found": 1,
                    "search_time_ms": 2,
                    "hits": [
                        {
                            "document": {
                                "id": "ley-164",
                                "doc_kind": "law",
                                "title": "Ley N.° 164",
                                "content": "Firma digital Bolivia",
                                "access_layer": "L0",
                            },
                            "text_match": 88.0,
                            "highlight": {"title": {"snippet": "<mark>Ley</mark> N.° 164"}},
                        }
                    ],
                    "facet_counts": [{"field_name": "doc_kind", "counts": [{"value": "law", "count": 1}]}],
                }
                self.wfile.write(json.dumps(payload).encode("utf-8"))
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            recorded["api_key"] = self.headers.get("X-TYPESENSE-API-KEY", "")
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length).decode("utf-8")
            if self.path == "/collections":
                self.send_response(201)
                self.end_headers()
                self.wfile.write(b'{"name":"okf_knowledge"}')
                return
            if "/documents/import" in self.path:
                recorded["import_body"] = body
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"success":true}')
                return
            self.send_response(404)
            self.end_headers()

        def do_DELETE(self):
            recorded["delete_path"] = self.path
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"id":"ley-164"}')

    srv = HTTPServer(("127.0.0.1", 0), _MockTypesenseHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        ts = TypesenseSearchAdapter(base_url=f"http://127.0.0.1:{port}", api_key="ts-secret")
        assert ts.health() is True
        assert recorded["api_key"] == "ts-secret"

        with pytest.raises(L3IndexingProhibitedError):
            ts.index([SearchDocument(id="secret", title="L3", access_layer="L3")])
        assert recorded["import_body"] == ""

        ts.ensure_collection()
        assert ts.index([_sample_docs()[0]]) == 1
        assert '"id": "ley-164"' in recorded["import_body"]

        res = ts.search(SearchQuery(query="ley 164", doc_kinds=("law",), facet_by=("doc_kind",)))
        assert "access_layer:=[L0]" in recorded["filter_by"]
        assert "doc_kind:=[law]" in recorded["filter_by"]
        assert res.engine == "typesense"
        assert res.total == 1
        assert res.hits[0].document.id == "ley-164"
        assert res.facets["doc_kind"]["law"] == 1

        ts.delete(["ley-164"])
        assert recorded["delete_path"].endswith("/documents/ley-164")
    finally:
        srv.shutdown()
        srv.server_close()


def test_datamesh_facade_search_knowledge_switchable_adapter():
    orig = dm.get_search_adapter()
    try:
        inmem = InMemSearchAdapter()
        dm.set_search_adapter(inmem)
        dm.index_documents(_sample_docs())
        res = dm.search_knowledge("agetic", doc_kinds=["news"], facet_by=["domain"])
        assert res.total == 1
        assert res.hits[0].document.id == "noticia-crl-2026"
        assert res.facets["domain"]["Gobierno Digital"] == 1
    finally:
        dm.set_search_adapter(orig)
