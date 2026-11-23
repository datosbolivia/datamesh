from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any, Dict, List, Optional
import urllib.parse
import urllib.request

from datamesh.domain.errors import PolicyViolationError
from datamesh.domain.policy import (
    ODRL_ACTION_READ,
    compile_manifest_policies,
    compute_effective_policy,
    evaluate_action_access,
)
from datamesh.domain.w3c import (
    is_path_within_root,
    normalize_w3c_frontmatter,
    resolve_bundle_root,
    validate_remote_url_scheme,
)
from datamesh.net import open_safe_url as open_url
from datamesh.usecases.resolve_dataproduct import _hydrate_external_cli_contract

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore[assignment]

_EXECUTABLE_CLI_TYPES = {"okf-cli", "owl-cli", "cli_tool"}
_EXECUTABLE_HTTP_TYPES = {"openapi", "http", "sparql"}


def _validate_param_value(inp: Dict[str, Any], raw_val: str) -> None:
    p_name = str(inp.get("name") or "")
    p_type = str(inp.get("type") or "string").strip().lower()
    if p_type in ("", "string", "text"):
        if "\x00" in raw_val:
            raise ValueError(f"parameter '{p_name}' contains NUL byte")
        return
    if p_type in ("int", "integer"):
        try:
            int(raw_val.strip(), 10)
        except ValueError as exc:
            raise ValueError(f"parameter '{p_name}' must be an integer, got {raw_val!r}") from exc
        return
    if p_type in ("float", "number", "numeric"):
        try:
            float(raw_val.strip())
        except ValueError as exc:
            raise ValueError(f"parameter '{p_name}' must be numeric, got {raw_val!r}") from exc
        return
    if p_type in ("bool", "boolean"):
        if raw_val.strip().lower() not in ("true", "false", "1", "0", "yes", "no"):
            raise ValueError(f"parameter '{p_name}' must be a boolean, got {raw_val!r}")


def _hydrate_policy_refs(
    policy_val: Any,
    policies_list: List[Any],
    base_dir: Path,
    bundle_root: Path,
) -> tuple[Any, List[Any]]:
    """Hydrate local policy path references within bundle_root (OE7) before policy compilation."""

    def _hydrate_one(spec: Dict[str, Any]) -> Dict[str, Any]:
        out = dict(spec)
        p_type = str(out.get("type") or "").strip().lower()
        if p_type in ("opa", "rego", "xacml"):
            return out
        if out.get("inline") or (not out.get("path") and not out.get("ref")):
            return out
        ref_str = str(out.get("path") or out.get("ref") or "").strip()
        if not ref_str:
            return out
        has_scheme, scheme_err = validate_remote_url_scheme(ref_str, allow_sovereign_triad=False)
        if scheme_err:
            raise PolicyViolationError(f"OE6-INVALID-SCHEME: {scheme_err}")
        if not has_scheme:
            norm_ref = ref_str.replace("\\", "/")
            if os.path.isabs(ref_str) or norm_ref.startswith("/"):
                raise PolicyViolationError(f"OE7-PATH-TRAVERSAL: policy path '{ref_str}' must stay inside bundle root")
            cand = (base_dir / norm_ref).resolve()
            if not is_path_within_root(bundle_root, cand):
                raise PolicyViolationError(f"OE7-PATH-TRAVERSAL: policy path '{ref_str}' escapes bundle root")
            if cand.is_file():
                raw_text = cand.read_text(encoding="utf-8")
                parsed = yaml.safe_load(raw_text) if yaml is not None else json.loads(raw_text)
                if isinstance(parsed, dict):
                    out["inline"] = parsed
        return out

    hydrated_primary = policy_val
    if isinstance(policy_val, dict) and (policy_val.get("path") or policy_val.get("ref")):
        hydrated_primary = _hydrate_one(policy_val)

    hydrated_list = [_hydrate_one(p) if isinstance(p, dict) else p for p in (policies_list or [])]
    return hydrated_primary, hydrated_list


class ExecuteContractUseCase:
    """Governed multimodal contract dispatcher for OKF/ODKF v0.3 concepts.

    Executes declarative CLI contracts (``okf-cli``, ``owl-cli``, ``cli_tool``) via
    ``subprocess.run(..., shell=False)`` with OE7 bundle-root containment and HTTP/API
    contracts (``openapi``, ``http``, ``sparql``) with OE6 scheme validation, gated by
    W3C ODRL 2.2 / DPV policy (``zero_microdata`` defaults to ``min_group_size: 5``).

    References:
        OKF/ODKF v0.3 §14.3.2, §14.5 OE3/OE6/OE7, §16.2.4 (InteractionPort).
    """

    def __init__(self, resolve_dataproduct_usecase: Any) -> None:
        """Initialize dispatcher with a ResolveDataProductUseCase instance."""
        self._resolver = resolve_dataproduct_usecase

    def execute(
        self,
        target: str,
        contract_name: str = "",
        params: Optional[Dict[str, str]] = None,
        trusted_identity: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Resolve, authorize, validate, and dispatch an executable concept contract.

        Args:
            target: Concept file path, bundle directory, or canonical triad/slug.
            contract_name: Optional contract type, subcommand, or binary selector.
            params: Typed parameter values supplied by the caller.
            trusted_identity: Host-authenticated caller identity (never from untrusted JSON).

        Returns:
            Execution result dictionary containing ``contract_type``, ``action``,
            ``format``, ``exit_code``, ``output``, and ``provenance``.

        Raises:
            ValueError: Missing target, missing required/invalid parameters, or no matching contract.
            PolicyViolationError: Caller lacks ODRL permission (e.g. ``odrl:read`` on ``zero_microdata``).
            PermissionError: OE7 bundle-root traversal or OE6 disallowed URL scheme.
            FileNotFoundError: Contract CLI binary is not installed or found.
            RuntimeError: CLI execution or HTTP contract returned an error status.
        """
        clean_target = (target or "").strip()
        if not clean_target:
            raise ValueError("contract target cannot be empty")

        dp = self._resolver.execute(clean_target)
        manifest = normalize_w3c_frontmatter(dp.get("manifest") or {})
        dp_id = str(dp.get("id") or clean_target)

        base_dir = Path(clean_target).expanduser()
        if not base_dir.exists():
            base_dir = Path(dp_id).expanduser()
        if base_dir.is_file():
            base_dir = base_dir.parent
        bundle_root = resolve_bundle_root(base_dir) if base_dir.exists() else Path.cwd()

        contracts = list(manifest.get("contracts") or [])
        contract = self._select_contract(contracts, contract_name, base_dir, bundle_root)

        action = str(contract.get("action") or ODRL_ACTION_READ).strip()
        raw_policy = manifest.get("policy")
        raw_policies = list(manifest.get("policies") or [])
        if base_dir.exists():
            raw_policy, raw_policies = _hydrate_policy_refs(raw_policy, raw_policies, base_dir, bundle_root)

        gp = compile_manifest_policies(raw_policy, raw_policies)
        ident = dict(trusted_identity) if trusted_identity else {"role": "public", "trust_tier": "unverified"}
        profile = compute_effective_policy(gp, ident)

        sup_params = {str(k): str(v) for k, v in (params or {}).items()}
        inputs = contract.get("inputs") or contract.get("arguments") or []
        param_cols = [
            str(inp.get("name"))
            for inp in inputs
            if isinstance(inp, dict) and inp.get("name") and str(inp["name"]) in sup_params
        ]
        decision = evaluate_action_access(profile, action, param_cols)
        if not decision.get("allowed", False):
            raise PolicyViolationError(decision.get("reason") or "Access denied by dataset ODRL policy")

        c_type = str(contract.get("type") or "").strip().lower()
        if c_type in _EXECUTABLE_CLI_TYPES:
            return self._execute_cli(base_dir, bundle_root, contract, action, sup_params)
        if c_type in _EXECUTABLE_HTTP_TYPES:
            return self._execute_http(base_dir, bundle_root, contract, action, sup_params)
        raise ValueError(f"Contract type '{contract.get('type')}' is not executable")

    def _select_contract(
        self,
        contracts: List[Any],
        selector: str,
        base_dir: Path,
        bundle_root: Path,
    ) -> Dict[str, Any]:
        sel = (selector or "").strip().lower()
        for raw_c in contracts:
            if not isinstance(raw_c, dict):
                continue
            c = dict(raw_c)
            ct = str(c.get("type") or "").strip().lower()
            if ct not in _EXECUTABLE_CLI_TYPES and ct not in _EXECUTABLE_HTTP_TYPES:
                continue

            # Hydrate external CLI contract file if needed (with OE7 containment)
            ref_p = str(c.get("path") or "").strip()
            if ct in _EXECUTABLE_CLI_TYPES and ref_p and not c.get("binary"):
                has_scheme, scheme_err = validate_remote_url_scheme(ref_p, allow_sovereign_triad=False)
                if scheme_err:
                    raise PermissionError(f"OE6-INVALID-SCHEME: {scheme_err}")
                if not has_scheme and base_dir.exists():
                    norm_ref = ref_p.replace("\\", "/")
                    if os.path.isabs(ref_p) or norm_ref.startswith("/"):
                        raise PermissionError(f"OE7-PATH-TRAVERSAL: contract path '{ref_p}' must stay inside bundle root")
                    ext_file = (base_dir / norm_ref).resolve()
                    if not is_path_within_root(bundle_root, ext_file):
                        raise PermissionError(f"OE7-PATH-TRAVERSAL: contract path '{ref_p}' escapes bundle root")
                    if ext_file.is_file():
                        _hydrate_external_cli_contract(c, ext_file.read_text(encoding="utf-8"))

            if (
                not sel
                or ct == sel
                or str(c.get("subcommand") or "").strip().lower() == sel
                or str(c.get("binary") or "").strip().lower() == sel
                or str(c.get("name") or "").strip().lower() == sel
            ):
                return c

        raise ValueError(f"No matching executable CLI or API contract declared for selector '{selector}'")

    def _execute_cli(
        self,
        base_dir: Path,
        bundle_root: Path,
        contract: Dict[str, Any],
        action: str,
        params: Dict[str, str],
    ) -> Dict[str, Any]:
        raw_bin = str(contract.get("binary") or "").strip()
        if not raw_bin:
            raise ValueError("CLI contract is missing 'binary'")

        if "/" in raw_bin or "\\" in raw_bin:
            norm_bin = raw_bin.replace("\\", "/")
            if os.path.isabs(raw_bin) or norm_bin.startswith("/"):
                raise PermissionError(f"OE7-PATH-TRAVERSAL: contract binary '{raw_bin}' must be relative to bundle root")
            cand = (base_dir / norm_bin).resolve()
            if not is_path_within_root(bundle_root, cand):
                raise PermissionError(f"OE7-PATH-TRAVERSAL: contract binary '{raw_bin}' escapes bundle root")
            if not cand.exists():
                raise FileNotFoundError(f"Contract binary '{raw_bin}' not found at '{cand}'")
            resolved_bin = str(cand)
        else:
            resolved = shutil.which(raw_bin)
            if not resolved:
                raise FileNotFoundError(f"External contract binary '{raw_bin}' is not installed on host PATH")
            resolved_bin = resolved

        argv: List[str] = [resolved_bin]
        subcmd = str(contract.get("subcommand") or "").strip()
        if subcmd:
            argv.append(subcmd)

        pos_args: List[tuple[int, str]] = []
        for inp in contract.get("inputs") or contract.get("arguments") or []:
            if not isinstance(inp, dict):
                continue
            p_name = str(inp.get("name") or "")
            val = params.get(p_name, "")
            if not val:
                if inp.get("required"):
                    raise ValueError(f"missing required contract parameter '{p_name}'")
                continue
            _validate_param_value(inp, val)
            flag = str(inp.get("flag") or "").strip()
            p_type = str(inp.get("type") or "").strip().lower()
            if flag:
                if p_type in ("bool", "boolean"):
                    if val.strip().lower() in ("true", "1", "yes"):
                        argv.append(flag)
                else:
                    argv.extend([flag, val])
            else:
                pos_args.append((int(inp.get("position") or 0), val))

        pos_args.sort(key=lambda item: item[0])
        argv.extend(val for _, val in pos_args)

        prov_path = ""
        try:
            with tempfile.NamedTemporaryFile(prefix="okf-contract-prov-", suffix=".jsonl", delete=False) as tf:
                prov_path = tf.name

            workdir_spec = str(contract.get("workdir") or "").strip()
            cwd_str: Optional[str] = None
            if workdir_spec:
                norm_wd = workdir_spec.replace("\\", "/")
                if os.path.isabs(workdir_spec) or norm_wd.startswith("/"):
                    raise PermissionError(f"OE7-PATH-TRAVERSAL: contract workdir '{workdir_spec}' must be relative to bundle root")
                cand_wd = (base_dir / norm_wd).resolve()
                if not is_path_within_root(bundle_root, cand_wd):
                    raise PermissionError(f"OE7-PATH-TRAVERSAL: contract workdir '{workdir_spec}' escapes bundle root")
                cwd_str = str(cand_wd)

            env: Dict[str, str] = {}
            for base_key in ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TMP", "TEMP"):
                val = os.environ.get(base_key)
                if val:
                    env[base_key] = val
            env["OKF_PROVENANCE_OUT"] = prov_path

            for allow_key in contract.get("env_allowlist") or []:
                k = str(allow_key or "").strip()
                if not k:
                    continue
                upper = k.upper()
                if upper.startswith(("OKF_", "LD_", "DYLD_")):
                    continue
                val = os.environ.get(k)
                if val:
                    env[k] = val

            secret_ref = contract.get("secret_ref")
            if isinstance(secret_ref, dict):
                for target_k, spec in secret_ref.items():
                    tk = str(target_k or "").strip()
                    if not tk or tk.upper().startswith(("OKF_", "LD_", "DYLD_")):
                        continue
                    var_name = str(spec or "").strip()
                    if var_name.lower().startswith("env:"):
                        var_name = var_name[4:].strip()
                    if var_name and os.environ.get(var_name):
                        env[tk] = os.environ[var_name]
            elif isinstance(secret_ref, str) and secret_ref.strip():
                var_name = secret_ref.strip()
                if var_name.lower().startswith("env:"):
                    var_name = var_name[4:].strip()
                if var_name and os.environ.get(var_name):
                    env["OKF_CONTRACT_SECRET"] = os.environ[var_name]

            timeout_sec = max(1, int(contract.get("timeout_seconds") or 60))
            proc = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                cwd=cwd_str,
                env=env,
                timeout=timeout_sec,
                shell=False,
                check=False,
            )

            events: List[Dict[str, Any]] = []
            if prov_path and os.path.isfile(prov_path):
                with open(prov_path, "r", encoding="utf-8") as pf:
                    for line in pf:
                        ls = line.strip()
                        if not ls:
                            continue
                        try:
                            ev = json.loads(ls)
                            if isinstance(ev, dict):
                                events.append(ev)
                        except Exception:
                            continue
        finally:
            if prov_path and os.path.exists(prov_path):
                try:
                    os.remove(prov_path)
                except OSError:
                    pass

        outputs = contract.get("outputs") or contract.get("output") or {}
        out_format = str(outputs.get("format") or "text") if isinstance(outputs, dict) else "text"

        if proc.returncode != 0:
            raise RuntimeError(
                f"contract '{raw_bin}' exited with code {proc.returncode}: {proc.stderr.strip()}"
            )

        return {
            "contract_type": str(contract.get("type") or ""),
            "action": action,
            "format": out_format,
            "exit_code": proc.returncode,
            "output": proc.stdout,
            "provenance": events,
        }

    def _execute_http(
        self,
        base_dir: Path,
        bundle_root: Path,
        contract: Dict[str, Any],
        action: str,
        params: Dict[str, str],
    ) -> Dict[str, Any]:
        endpoint = str(contract.get("ref") or "").strip()
        if not endpoint:
            endpoint = str(contract.get("path") or "").strip()

        has_scheme, scheme_err = validate_remote_url_scheme(endpoint, allow_sovereign_triad=False)
        if scheme_err:
            raise ValueError(f"OE6-INVALID-SCHEME: {scheme_err}")

        # If OpenAPI contract points to a local YAML/JSON spec inside bundle_root, extract server + path
        if not has_scheme and str(contract.get("type") or "").strip().lower() == "openapi" and endpoint:
            norm_rel = endpoint.replace("\\", "/")
            if os.path.isabs(endpoint) or norm_rel.startswith("/"):
                raise PermissionError(f"OE7-PATH-TRAVERSAL: contract path '{endpoint}' must stay inside bundle root")
            spec_file = (base_dir / norm_rel).resolve()
            if not is_path_within_root(bundle_root, spec_file):
                raise PermissionError(f"OE7-PATH-TRAVERSAL: contract path '{endpoint}' escapes bundle root")
            endpoint = self._extract_openapi_endpoint(spec_file)
            has_scheme, scheme_err = validate_remote_url_scheme(endpoint, allow_sovereign_triad=False)
            if scheme_err:
                raise ValueError(f"OE6-INVALID-SCHEME: {scheme_err}")

        parsed = urllib.parse.urlsplit(endpoint)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"OE6-INVALID-SCHEME: invalid HTTP contract endpoint '{endpoint}'")

        validated_params: Dict[str, str] = {}
        body_template = str(contract.get("body_template") or "")
        method = str(contract.get("method") or ("POST" if body_template.strip() else "GET")).strip().upper()
        if method not in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"):
            raise ValueError(f"Unsupported HTTP contract method '{method}'")

        query_dict = dict(urllib.parse.parse_qsl(parsed.query, keep_blank_values=True))
        for inp in contract.get("inputs") or contract.get("arguments") or []:
            if not isinstance(inp, dict):
                continue
            p_name = str(inp.get("name") or "")
            val = params.get(p_name, "")
            if not val:
                if inp.get("required"):
                    raise ValueError(f"missing required API parameter '{p_name}'")
                continue
            _validate_param_value(inp, val)
            validated_params[p_name] = val
            if not body_template.strip():
                query_dict[p_name] = val

        req_data: Optional[bytes] = None
        if body_template.strip():
            rendered = body_template
            is_json_body = rendered.lstrip().startswith(("{", "["))
            for pk, pv in validated_params.items():
                sub_val = json.dumps(pv)[1:-1] if is_json_body else pv
                rendered = rendered.replace("{{" + pk + "}}", sub_val)
            req_data = rendered.encode("utf-8")

        final_url = urllib.parse.urlunsplit(
            (parsed.scheme, parsed.netloc, parsed.path, urllib.parse.urlencode(query_dict), parsed.fragment)
        )
        headers: Dict[str, str] = {"User-Agent": "okf-core/0.4.1 (Declarative Service Dispatcher)"}
        raw_headers = contract.get("headers") or {}
        resolved_secrets: Dict[str, str] = {}
        secret_ref = contract.get("secret_ref")
        if isinstance(secret_ref, dict):
            for hk, spec in secret_ref.items():
                var_name = str(spec or "").strip()
                if var_name.lower().startswith("env:"):
                    var_name = var_name[4:].strip()
                if var_name and os.environ.get(var_name):
                    resolved_secrets[str(hk).strip()] = os.environ[var_name]
        elif isinstance(secret_ref, str) and secret_ref.strip():
            var_name = secret_ref.strip()
            if var_name.lower().startswith("env:"):
                var_name = var_name[4:].strip()
            if var_name and os.environ.get(var_name):
                resolved_secrets["Authorization"] = f"Bearer {os.environ[var_name]}"

        if isinstance(raw_headers, dict):
            for hk, hv in raw_headers.items():
                val_str = str(hv)
                for sk, sv in resolved_secrets.items():
                    val_str = val_str.replace("{{" + sk + "}}", sv).replace("{{secret}}", sv)
                headers[str(hk)] = val_str
        for sk, sv in resolved_secrets.items():
            if sk.lower() == "authorization" and "authorization" not in {k.lower() for k in headers}:
                headers["Authorization"] = sv if " " in sv else f"Bearer {sv}"
            elif sk.lower() not in {k.lower() for k in headers}:
                headers[sk] = sv

        if req_data is not None and "content-type" not in {k.lower() for k in headers}:
            headers["Content-Type"] = "application/json" if body_template.lstrip().startswith(("{", "[")) else "text/plain; charset=utf-8"

        req = urllib.request.Request(
            final_url,
            data=req_data,
            headers=headers,
            method=method,
        )
        timeout_sec = max(1, int(contract.get("timeout_seconds") or 30))
        with open_url(req, timeout=timeout_sec) as resp:
            status_code = getattr(resp, "status", 200)
            body_bytes = resp.read(64 * 1024 * 1024)
            body_text = body_bytes.decode("utf-8", errors="replace")

        outputs = contract.get("outputs") or contract.get("output") or {}
        out_format = str(outputs.get("format") or "json") if isinstance(outputs, dict) else "json"

        if status_code >= 400:
            raise RuntimeError(f"HTTP contract returned status {status_code}")

        return {
            "contract_type": str(contract.get("type") or ""),
            "action": action,
            "format": out_format,
            "exit_code": 0,
            "output": body_text,
            "provenance": [],
        }

    def _extract_openapi_endpoint(self, spec_file: Path) -> str:
        if not spec_file.is_file():
            raise FileNotFoundError(f"OpenAPI contract file not found: {spec_file}")
        raw_text = spec_file.read_text(encoding="utf-8")
        doc = yaml.safe_load(raw_text) if yaml is not None else json.loads(raw_text)
        if not isinstance(doc, dict):
            raise ValueError("Invalid OpenAPI specification")
        servers = doc.get("servers") or []
        base_url = str(servers[0].get("url") or "").rstrip("/") if servers and isinstance(servers[0], dict) else ""
        paths = doc.get("paths") or {}
        first_path = next(iter(paths.keys()), "") if isinstance(paths, dict) else ""
        if not base_url:
            raise ValueError("OE6-INVALID-SCHEME: OpenAPI contract has no http(s) server URL")
        return f"{base_url}{first_path}"
