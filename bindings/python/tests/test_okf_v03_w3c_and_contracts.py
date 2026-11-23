from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import stat
import struct
import sys
import unittest.mock as mock

import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

import datamesh as dm
from datamesh.adapters.catalog.well_known import WellKnownResolverAdapter
from datamesh.adapters.go_bridge import GoCoreBridge
from datamesh.core import DataMeshRuntime
from datamesh.domain.crypto import (
    canonicalize_jcs,
    compute_concept_signing_digest,
    derive_trust_tier,
    encode_did_key_ed25519,
    evaluate_authenticity_status,
)
from datamesh.domain.errors import PolicyViolationError
from datamesh.domain.models import SemanticFieldMapping
from datamesh.domain.w3c import OKF_IMPLICIT_CONTEXT, normalize_w3c_frontmatter
from datamesh.mcp_server import handle_jsonrpc


def _format_openssh_ed25519_pubkey(raw_pub: bytes, comment: str = "test@okf") -> str:
    wire = (
        struct.pack(">I", 11)
        + b"ssh-ed25519"
        + struct.pack(">I", len(raw_pub))
        + raw_pub
    )
    return f"ssh-ed25519 {base64.b64encode(wire).decode('ascii')} {comment}"


def _build_signed_concept_markdown(
    frontmatter: dict,
    body: str,
    private_key: Ed25519PrivateKey,
    key_format: str = "did:key",
    signer: str = "publisher@okf",
) -> tuple[str, bytes]:
    raw_pub = private_key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    unsigned_yaml = yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=True)
    unsigned_doc = f"---\n{unsigned_yaml}---\n\n{body}\n"
    digest, _ = compute_concept_signing_digest(unsigned_doc)
    sig_bytes = private_key.sign(digest)

    if key_format == "did:key":
        pub_repr = encode_did_key_ed25519(raw_pub)
    elif key_format == "ssh-ed25519":
        pub_repr = _format_openssh_ed25519_pubkey(raw_pub)
    else:
        pub_repr = raw_pub.hex()

    signed_fm = dict(frontmatter)
    signed_fm["signatures"] = [
        {
            "signer": signer,
            "algorithm": "ed25519",
            "public_key": pub_repr,
            "signature": base64.b64encode(sig_bytes).decode("ascii"),
            "timestamp": "2026-11-18T00:00:00Z",
        }
    ]
    signed_yaml = yaml.safe_dump(signed_fm, sort_keys=False, allow_unicode=True)
    return f"---\n{signed_yaml}---\n\n{body}\n", raw_pub


def test_go_bridge_loads_fresh_v03_artifact_and_translates():
    bridge = GoCoreBridge()
    assert bridge.available is True
    assert bridge._lib is not None
    assert "open-knowledge-format" in os.path.realpath(bridge._lib._name)

    manifest = """---
id: censo-demo
title: Censo Demografico Demo
description: Dataset de prueba v0.3
publisher: INE Bolivia
license: CC-BY-4.0
tags:
  - censo
  - demografia
custom_sovereign_tag: okf-v03-custom
---

# Censo Demografico Demo
"""
    dcat_res = bridge.translate_manifest(manifest, source_format="okf", target_format="dcat")
    assert dcat_res is not None
    assert dcat_res["target_format"] == "dcat"
    dcat_doc = json.loads(dcat_res["output"])
    assert dcat_doc.get("@type") == "dcat:Dataset"
    assert dcat_doc.get("dct:title") == "Censo Demografico Demo"


@pytest.mark.parametrize("use_go_bridge", [True, False])
def test_translate_bijective_round_trip_go_and_pure_python(monkeypatch, tmp_path, use_go_bridge):
    if not use_go_bridge:
        monkeypatch.setenv("DATAMESH_LIB_PATH", "/nonexistent/libdatamesh.so")
    else:
        monkeypatch.delenv("DATAMESH_LIB_PATH", raising=False)

    runtime = DataMeshRuntime()
    if not use_go_bridge:
        assert runtime._bridge.available is False

    manifest_file = tmp_path / "index.md"
    manifest_file.write_text(
        """---
id: rin-reservas
title: Reservas Internacionales Netas
description: Serie diaria de reservas internacionales
publisher: Banco Central de Bolivia
license: CC-BY-4.0
tags:
  - economia
  - rin
spatial:
  country: Bolivia
temporal:
  start: "2020-01-01"
  end: "2026-12-31"
dimensions:
  - economia
bo:programa: MEFP-2026
custom_metric: 42
---

# Reservas Internacionales Netas
""",
        encoding="utf-8",
    )

    dcat_out = runtime.translate(manifest_file, to="dcat", from_format="okf")
    dcat_doc = json.loads(dcat_out)
    assert dcat_doc["dct:title"] == "Reservas Internacionales Netas"
    assert isinstance(dcat_doc.get("@context"), dict)
    assert dcat_doc["@context"].get("dcat") == "http://www.w3.org/ns/dcat#"

    ckan_out = runtime.translate(dcat_out, to="ckan", from_format="dcat")
    ckan_doc = json.loads(ckan_out)
    assert ckan_doc["title"] == "Reservas Internacionales Netas"

    dp_out = runtime.translate(ckan_out, to="datapackage", from_format="ckan")
    dp_doc = json.loads(dp_out)
    assert dp_doc["title"] == "Reservas Internacionales Netas"

    okf_roundtrip = runtime.translate(dp_out, to="okf", from_format="datapackage")
    assert "Reservas Internacionales Netas" in okf_roundtrip
    assert "MEFP-2026" in okf_roundtrip
    assert "42" in okf_roundtrip

    stac_out = runtime.translate(manifest_file, to="stac", from_format="okf")
    assert "stac_version" in json.loads(stac_out)
    schema_out = runtime.translate(manifest_file, to="schema-org", from_format="okf")
    assert json.loads(schema_out).get("@type") == "Dataset"


def test_translate_via_cli_plugin_discrete_argv_no_shell(tmp_path):
    plugin = tmp_path / "okf-translator-mock.py"
    plugin.write_text(
        """#!/usr/bin/env python3
import json
import sys

doc = json.loads(sys.stdin.read())
extras = dict(doc.get("_extras") or {})
extras["plugin_argv"] = sys.argv[1:]
doc["_extras"] = extras
sys.stdout.write(json.dumps(doc))
""",
        encoding="utf-8",
    )
    plugin.chmod(plugin.stat().st_mode | stat.S_IEXEC)

    okf_src = """---
id: plugin-test
title: Plugin Test Dataset
---

Body text
"""
    out = dm.translate(okf_src, to="dcat", from_format="okf", via=str(plugin))
    parsed = json.loads(out)
    assert parsed["_extras"]["plugin_argv"] == ["--from", "okf", "--to", "dcat"]

    with pytest.raises(FileNotFoundError):
        dm.translate(okf_src, to="dcat", via=f"{plugin};echo INJECTED")


def test_exec_contract_cli_okf_cli_and_provenance_capture(tmp_path):
    bundle_dir = tmp_path / "gov-bundle"
    scripts_dir = bundle_dir / "scripts"
    scripts_dir.mkdir(parents=True)

    tool = scripts_dir / "aggregate_tool.py"
    tool.write_text(
        """#!/usr/bin/env python3
import argparse
import json
import os
import sys

parser = argparse.ArgumentParser()
parser.add_argument("--region", required=True)
args = parser.parse_args()

prov_file = os.environ.get("OKF_PROVENANCE_OUT")
if prov_file:
    with open(prov_file, "a", encoding="utf-8") as pf:
        pf.write(json.dumps({"event": "contract_run", "region": args.region}) + "\\n")

sys.stdout.write(json.dumps({"region": args.region, "total": 125}))
""",
        encoding="utf-8",
    )
    tool.chmod(tool.stat().st_mode | stat.S_IEXEC)

    (bundle_dir / "index.md").write_text(
        """---
id: bo:stats:regional
title: Regional Statistics
contracts:
  - name: region_summary
    type: okf-cli
    binary: scripts/aggregate_tool.py
    action: odrl:aggregate
    inputs:
      - name: region
        type: string
        flag: --region
        required: true
    outputs:
      format: json
---

# Regional Statistics
""",
        encoding="utf-8",
    )

    res = dm.exec_contract(
        str(bundle_dir),
        contract_name="region_summary",
        params={"region": "La Paz;id"},
    )
    assert res["exit_code"] == 0
    assert res["contract_type"] == "okf-cli"
    payload = json.loads(res["output"])
    assert payload == {"region": "La Paz;id", "total": 125}
    assert res["provenance"] == [{"event": "contract_run", "region": "La Paz;id"}]


def test_exec_contract_oe7_path_traversal_blocked(tmp_path):
    outside_bin = tmp_path / "outside.sh"
    outside_bin.write_text("#!/bin/sh\necho PWN\n", encoding="utf-8")
    outside_bin.chmod(outside_bin.stat().st_mode | stat.S_IEXEC)

    bundle_dir = tmp_path / "bundle-oe7"
    bundle_dir.mkdir()
    (bundle_dir / "index.md").write_text(
        """---
id: bo:test:oe7
title: OE7 Test
contracts:
  - name: bad_cli
    type: okf-cli
    binary: ../outside.sh
  - name: bad_ext_contract
    type: owl-cli
    path: ../escape.yml
  - name: bad_openapi
    type: openapi
    path: ../secret.yaml
---

# OE7 Test
""",
        encoding="utf-8",
    )

    for cname in ("bad_cli", "bad_ext_contract", "bad_openapi"):
        with pytest.raises(PermissionError, match="OE7"):
            dm.exec_contract(str(bundle_dir), contract_name=cname)


def test_exec_contract_openapi_http_and_oe6_scheme_validation(tmp_path):
    bundle_dir = tmp_path / "api-bundle"
    bundle_dir.mkdir()
    (bundle_dir / "openapi.yaml").write_text(
        yaml.safe_dump(
            {
                "openapi": "3.0.3",
                "servers": [{"url": "https://api.example.gob.bo/v1"}],
                "paths": {"/reserves": {"get": {"summary": "Reserves"}}},
            }
        ),
        encoding="utf-8",
    )
    (bundle_dir / "index.md").write_text(
        """---
id: bo:api:reserves
title: API Reserves
contracts:
  - name: reserves_api
    type: openapi
    path: openapi.yaml
    inputs:
      - name: year
        type: integer
        required: true
  - name: bad_scheme_http
    type: http
    ref: file:///etc/passwd
  - name: bad_scheme_ftp
    type: http
    ref: ftp://example.com/feed
---

# API Reserves
""",
        encoding="utf-8",
    )

    fake_resp = mock.MagicMock()
    fake_resp.status = 200
    fake_resp.read.return_value = b'{"year": 2026, "rin_usd_m": 1950}'
    fake_resp.__enter__.return_value = fake_resp
    fake_resp.__exit__.return_value = False

    with mock.patch("datamesh.usecases.exec_contract.open_url", return_value=fake_resp) as m_open:
        res = dm.exec_contract(str(bundle_dir), contract_name="reserves_api", params={"year": "2026"})
        assert res["exit_code"] == 0
        assert res["contract_type"] == "openapi"
        assert json.loads(res["output"])["year"] == 2026
        called_req = m_open.call_args.args[0]
        assert called_req.full_url == "https://api.example.gob.bo/v1/reserves?year=2026"

    for bad_contract in ("bad_scheme_http", "bad_scheme_ftp"):
        with pytest.raises(ValueError, match="OE6"):
            dm.exec_contract(str(bundle_dir), contract_name=bad_contract)


def test_exec_contract_odrl_policy_fail_closed_zero_microdata(tmp_path):
    bundle_dir = tmp_path / "odrl-bundle"
    bundle_dir.mkdir()
    (bundle_dir / "index.md").write_text(
        """---
id: bo:censo:protected
title: Protected Census
policy: zero_microdata
contracts:
  - name: raw_dump
    type: okf-cli
    binary: python3
    action: odrl:read
    inputs:
      - name: code
        type: string
        flag: -c
  - name: agg_summary
    type: okf-cli
    binary: python3
    action: odrl:aggregate
    inputs:
      - name: code
        type: string
        flag: -c
---

# Protected Census
""",
        encoding="utf-8",
    )

    with pytest.raises(PolicyViolationError, match="zero_microdata"):
        dm.exec_contract(
            str(bundle_dir),
            contract_name="raw_dump",
            params={"code": "print('raw')"},
        )

    res = dm.exec_contract(
        str(bundle_dir),
        contract_name="agg_summary",
        params={"code": "print('aggregate_ok')"},
    )
    assert res["exit_code"] == 0
    assert "aggregate_ok" in res["output"]


def test_well_known_probes_okf_json_before_datamesh_json():
    adapter = WellKnownResolverAdapter(timeout=3)
    requested_urls: list[str] = []

    def fake_urlopen(req, timeout=3):
        url = req.full_url
        requested_urls.append(url)
        resp = mock.MagicMock()
        resp.status = 200
        resp.read.return_value = json.dumps(
            {
                "schema_version": "0.3.0",
                "catalog": {
                    "name": "okf-cat",
                    "title": "OKF Catalog",
                    "type": "catalog",
                    "catalog_url": "https://data.gob.bo/llms.txt",
                },
                "auth": {"type": "none", "required": False},
                "capabilities": ["sql", "translate", "exec"],
            }
        ).encode("utf-8")
        resp.__enter__.return_value = resp
        resp.__exit__.return_value = False
        return resp

    with mock.patch("datamesh.adapters.catalog.well_known.urllib.request.urlopen", side_effect=fake_urlopen):
        disc = adapter.fetch_well_known("https://data.gob.bo")

    assert disc is not None
    assert disc.catalog.name == "okf-cat"
    assert requested_urls[0] == "https://data.gob.bo/.well-known/okf.json"
    assert len(requested_urls) == 1

    # Verify fallback to /.well-known/datamesh.json when /.well-known/okf.json returns 404
    fallback_urls: list[str] = []

    def fake_urlopen_fallback(req, timeout=3):
        url = req.full_url
        fallback_urls.append(url)
        if url.endswith("/.well-known/okf.json"):
            raise RuntimeError("404 Not Found")
        resp = mock.MagicMock()
        resp.status = 200
        resp.read.return_value = json.dumps(
            {
                "schema_version": "0.2.0",
                "catalog": {
                    "name": "legacy-cat",
                    "title": "Legacy Catalog",
                    "type": "catalog",
                    "catalog_url": "https://legacy.gob.bo/llms.txt",
                },
                "auth": {"type": "none", "required": False},
                "capabilities": ["sql"],
            }
        ).encode("utf-8")
        resp.__enter__.return_value = resp
        resp.__exit__.return_value = False
        return resp

    with mock.patch("datamesh.adapters.catalog.well_known.urllib.request.urlopen", side_effect=fake_urlopen_fallback):
        disc2 = adapter.fetch_well_known("https://legacy.gob.bo")

    assert disc2 is not None
    assert disc2.catalog.name == "legacy-cat"
    assert fallback_urls[:2] == [
        "https://legacy.gob.bo/.well-known/okf.json",
        "https://legacy.gob.bo/.well-known/datamesh.json",
    ]


def test_w3c_yamlld_curie_normalization_and_concept_aliases(tmp_path):
    raw_fm = {
        "@id": "bo:economia:ipc",
        "@type": "dcat:Dataset",
        "dcterms:title": "Indice de Precios",
        "dcterms:description": "IPC mensual",
        "dcterms:publisher": "INE",
        "dcterms:license": "CC-BY-4.0",
        "prov:wasDerivedFrom": ["bo:ine:canasta"],
    }
    norm = normalize_w3c_frontmatter(raw_fm)
    assert norm["resource"] == "bo:economia:ipc"
    assert norm["type"] == "dcat:Dataset"
    assert norm["title"] == "Indice de Precios"
    assert norm["publisher"] == "INE"
    assert norm["sources"] == ["bo:ine:canasta"]

    bundle = tmp_path / "ipc-bundle"
    bundle.mkdir()
    (bundle / "index.md").write_text(
        f"---\n{yaml.safe_dump(raw_fm, sort_keys=False)}---\n\nIPC Body\n",
        encoding="utf-8",
    )
    dp = dm.get(str(bundle))
    assert dp["context"] == OKF_IMPLICIT_CONTEXT
    assert dp["title"] == "Indice de Precios"
    assert "bo:ine:canasta" in (
        dp["manifest"].get("sources")
        or dp["manifest"].get("lineage", {}).get("sources")
        or []
    )

    f_canonical = SemanticFieldMapping.from_dict(
        {"name": "precio", "concept_id": "bo:c:ipc", "rdf_type": "qudt:QuantityValue"}
    )
    assert f_canonical.concept_id == "bo:c:ipc"
    assert f_canonical.concept_ref == "bo:c:ipc"
    assert f_canonical.rdf_type == "qudt:QuantityValue"

    f_legacy = SemanticFieldMapping.from_dict({"name": "precio", "concept_ref": "bo:c:legacy"})
    assert f_legacy.concept_id == "bo:c:legacy"
    assert f_legacy.concept_ref == "bo:c:legacy"


def test_orthogonal_trust_tier_and_ed25519_authenticity_did_key_and_openssh(tmp_path):
    priv = Ed25519PrivateKey.generate()
    body = "# Signed Concept\n\nNormative definition."

    # 1. Unsigned + no verified => unverified + unsigned
    assert derive_trust_tier({"id": "c1"}) == "unverified"
    unsigned_md = "---\nid: c1\ntitle: Unsigned\n---\n\n" + body + "\n"
    st_unsigned, errs_unsigned = evaluate_authenticity_status(unsigned_md)
    assert st_unsigned == "unsigned"
    assert errs_unsigned == []

    # 2. Valid did:key signature without verified => unverified + self-signed (trusted when anchor matches)
    did_md, raw_pub = _build_signed_concept_markdown(
        {"id": "c2", "title": "Signed Only"},
        body,
        priv,
        key_format="did:key",
    )
    assert derive_trust_tier({"id": "c2"}) == "unverified"
    st_self, errs_self = evaluate_authenticity_status(did_md)
    assert st_self == "self-signed"
    assert errs_self == []
    st_trusted_did, errs_trusted_did = evaluate_authenticity_status(
        did_md,
        trusted_keys=[encode_did_key_ed25519(raw_pub)],
    )
    assert st_trusted_did == "trusted-signer"
    assert errs_trusted_did == []

    # 3. Valid ssh-ed25519 signature + machine verified => machine-confirmed + trusted-signer
    ssh_fm = {
        "id": "c3",
        "title": "Machine Confirmed",
        "verified": [{"by": "ai:validator", "at": "2026-11-18T00:00:00Z"}],
    }
    ssh_md, _ = _build_signed_concept_markdown(
        ssh_fm,
        body,
        priv,
        key_format="ssh-ed25519",
    )
    assert derive_trust_tier(ssh_fm) == "machine-confirmed"
    st_ssh, errs_ssh = evaluate_authenticity_status(
        ssh_md,
        trusted_keys=[_format_openssh_ed25519_pubkey(raw_pub)],
    )
    assert st_ssh == "trusted-signer"
    assert errs_ssh == []

    # 4. Human-reviewed + tampered body => human-reviewed + invalid (strict orthogonality)
    human_fm = {
        "id": "c4",
        "title": "Human Reviewed Tampered",
        "verified": [{"by": "human:a.chirinos"}],
    }
    tampered_md, _ = _build_signed_concept_markdown(human_fm, body, priv, key_format="did:key")
    tampered_md = tampered_md.replace("Normative definition.", "Tampered definition.")
    assert derive_trust_tier(human_fm) == "human-reviewed"
    st_bad, errs_bad = evaluate_authenticity_status(tampered_md)
    assert st_bad == "invalid"
    assert len(errs_bad) == 1

    # 5. Canonical RFC 8785 JCS deterministic ordering + bundle get exposure
    assert canonicalize_jcs({"b": 1, "a": 2}) == b'{"a":2,"b":1}'
    bundle = tmp_path / "signed-bundle"
    bundle.mkdir()
    (bundle / "index.md").write_text(did_md, encoding="utf-8")
    dp = dm.get(str(bundle))
    assert dp["trust_tier"] == "unverified"
    assert dp["authenticity_status"] in ("self-signed", "trusted-signer")


def test_cli_translate_and_exec_subcommands(monkeypatch, tmp_path, capsys):
    src = tmp_path / "sample.md"
    src.write_text("---\nid: cli-ds\ntitle: CLI Dataset\n---\n\nBody\n", encoding="utf-8")

    monkeypatch.setattr(sys, "argv", ["datamesh", "translate", str(src), "--to", "dcat"])
    from datamesh import cli as dm_cli

    dm_cli.main()
    captured = capsys.readouterr().out
    assert json.loads(captured)["dct:title"] == "CLI Dataset"

    exec_bundle = tmp_path / "cli-exec-bundle"
    exec_bundle.mkdir()
    (exec_bundle / "index.md").write_text(
        """---
id: cli-exec
title: CLI Exec
contracts:
  - name: echo_py
    type: okf-cli
    binary: python3
    action: odrl:aggregate
    inputs:
      - name: code
        type: string
        flag: -c
        required: true
---

Body
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["datamesh", "exec", str(exec_bundle), "--contract", "echo_py", "--param", "code=print('cli_ok')"],
    )
    dm_cli.main()
    exec_out = json.loads(capsys.readouterr().out)
    assert exec_out["exit_code"] == 0
    assert "cli_ok" in exec_out["output"]


def test_mcp_okf_translate_and_execute_contract():
    list_resp = handle_jsonrpc({"jsonrpc": "2.0", "id": 100, "method": "tools/list", "params": {}})
    tools_by_name = {t["name"]: t for t in list_resp["result"]["tools"]}
    assert "okf_translate_manifest" in tools_by_name
    assert "okf_execute_contract" in tools_by_name

    tr_schema = tools_by_name["okf_translate_manifest"]["inputSchema"]
    assert "target_format" in tr_schema["properties"]
    assert "source_format" in tr_schema["properties"]
    assert tr_schema["required"] == ["content", "target_format"]

    # Primary Go/TS/docs contract parameters: target_format & source_format
    tr_resp = handle_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 101,
            "method": "tools/call",
            "params": {
                "name": "okf_translate_manifest",
                "arguments": {
                    "content": "---\nid: mcp-ds\ntitle: MCP Translated\n---\n\nBody\n",
                    "source_format": "okf",
                    "target_format": "dcat",
                },
            },
        }
    )
    assert tr_resp["result"].get("isError") is False
    tr_payload = json.loads(tr_resp["result"]["content"][0]["text"])
    assert tr_payload["source_format"] == "okf"
    assert tr_payload["target_format"] == "dcat"
    assert json.loads(tr_payload["output"])["dct:title"] == "MCP Translated"

    # Legacy alias parameters: to & from_format still accepted
    tr_alias_resp = handle_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 1010,
            "method": "tools/call",
            "params": {
                "name": "okf_translate_manifest",
                "arguments": {
                    "content": "---\nid: mcp-ds\ntitle: MCP Alias\n---\n\nBody\n",
                    "from_format": "okf",
                    "to": "ckan",
                },
            },
        }
    )
    assert tr_alias_resp["result"].get("isError") is False
    alias_payload = json.loads(tr_alias_resp["result"]["content"][0]["text"])
    assert alias_payload["target_format"] == "ckan"
    assert json.loads(alias_payload["output"])["title"] == "MCP Alias"

    # Reject forbidden local file ref in both tools
    bad_tr = handle_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 102,
            "method": "tools/call",
            "params": {"name": "okf_translate_manifest", "arguments": {"content": "/etc/passwd"}},
        }
    )
    assert bad_tr["result"]["isError"] is True

    bad_exec = handle_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 103,
            "method": "tools/call",
            "params": {"name": "okf_execute_contract", "arguments": {"target": "file:///etc/passwd"}},
        }
    )
    assert bad_exec["result"]["isError"] is True

    with mock.patch("datamesh.mcp_server.dm.exec_contract", return_value={"exit_code": 0, "output": "ok"}) as m_exec:
        ok_exec = handle_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 104,
                "method": "tools/call",
                "params": {
                    "name": "okf_execute_contract",
                    "arguments": {
                        "target": "bo:demo:ds",
                        "contract_name": "summary",
                        "params": {"year": "2026"},
                    },
                },
            }
        )
    assert ok_exec["result"].get("isError") is False
    m_exec.assert_called_once_with("bo:demo:ds", contract_name="summary", params={"year": "2026"})
