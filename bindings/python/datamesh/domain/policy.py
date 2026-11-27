from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from datamesh.domain.errors import PolicyViolationError, UnenforceablePolicyConstraintError

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore[assignment]

ODRL_ACTION_READ = "odrl:read"
ODRL_ACTION_AGGREGATE = "odrl:aggregate"
ODRL_ACTION_USE = "odrl:use"
DEFAULT_ZERO_MICRODATA_MIN_GROUP_SIZE = 5

_AGGREGATE_FUNC_RE = re.compile(
    r"\b(COUNT|SUM|AVG|MIN|MAX|MEDIAN|STDDEV|VARIANCE|APPROX_COUNT_DISTINCT)\s*\(",
    re.IGNORECASE,
)
_GROUP_BY_RE = re.compile(r"\bGROUP\s+BY\b", re.IGNORECASE)
_SELECT_STAR_RE = re.compile(r"\bSELECT\s+(?:DISTINCT\s+)?\*", re.IGNORECASE)
_HAVING_RE = re.compile(r"\bHAVING\b", re.IGNORECASE)
_OR_SPLIT_RE = re.compile(r"\bOR\b", re.IGNORECASE)
_HAVING_COUNT_RE = re.compile(r"\bCOUNT\s*\(\s*(?:\*|1|[a-zA-Z0-9_\.]+)\s*\)\s*>=\s*(\d+)", re.IGNORECASE)


def strip_sql_comments_and_string_literals(sql: str) -> str:
    """Strip SQL comments and single-quoted string contents so literals cannot spoof policy checks.

    Args:
        sql: Raw SQL query string.

    Returns:
        Sanitized SQL text preserving syntax structure outside comments and string literals.

    References:
        OKF/ODKF v0.3 §14.5 OE3.
    """
    out: List[str] = []
    n = len(sql)
    i = 0
    while i < n:
        if i + 1 < n and sql[i] == "-" and sql[i + 1] == "-":
            i += 2
            while i < n and sql[i] != "\n":
                i += 1
            out.append(" ")
            continue
        if i + 1 < n and sql[i] == "/" and sql[i + 1] == "*":
            i += 2
            while i + 1 < n and not (sql[i] == "*" and sql[i + 1] == "/"):
                i += 1
            i = i + 2 if i + 1 < n else n
            out.append(" ")
            continue
        if sql[i] == "'":
            out.append("''")
            i += 1
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        out.append(sql[i])
        i += 1
    return "".join(out)


def normalize_odrl_token(raw: str) -> str:
    """Strip W3C ODRL / DPV / OKF vocabulary prefixes and lowercase the local token."""
    clean = (raw or "").strip()
    for prefix in (
        "http://www.w3.org/ns/odrl/2/",
        "https://www.w3.org/ns/odrl/2/",
        "https://w3id.org/dpv#",
        "urn:okf:ns:v0.4#",
        "urn:okf:ns:v0.3#",
        "https://raw.githubusercontent.com/open-knowledge-format/open-knowledge-format/main/ns/v0.3.jsonld#",
        "https://openknowledgeformat.org/ns/v0.3#",
        "odrl:",
        "dpv:",
        "okf:",
    ):
        if clean.lower().startswith(prefix.lower()):
            clean = clean[len(prefix) :]
            break
    return clean.lower()


def _as_dict_list(val: Any) -> List[Dict[str, Any]]:
    if isinstance(val, dict):
        return [val]
    if isinstance(val, list):
        return [item for item in val if isinstance(item, dict)]
    return []


def _extract_odrl_actions(val: Any) -> List[str]:
    if isinstance(val, str):
        return [val]
    if isinstance(val, dict):
        aid = val.get("@id") or val.get("rdf:value") or val.get("value")
        return [str(aid)] if aid else []
    if isinstance(val, list):
        out: List[str] = []
        for item in val:
            out.extend(_extract_odrl_actions(item))
        return out
    return []


def _extract_odrl_strings(val: Any) -> List[str]:
    if isinstance(val, str):
        s = val.strip()
        return [s] if s else []
    if isinstance(val, list):
        out: List[str] = []
        for item in val:
            out.extend(_extract_odrl_strings(item))
        return out
    return []


def _append_unique(existing: List[str], items: Sequence[str]) -> List[str]:
    seen = set(existing)
    for item in items:
        clean = str(item).strip()
        if clean and clean not in seen:
            existing.append(clean)
            seen.add(clean)
    return existing


def _extract_odrl_constraints(rule: Dict[str, Any], raw_constraints: Any) -> None:
    allowed_ops = {"", "eq", "gteq", "gt", "isanyof", "ispartof", "isallof"}
    for c in _as_dict_list(raw_constraints):
        if c.get("and") is not None:
            _extract_odrl_constraints(rule, c["and"])
        if c.get("or") is not None or c.get("xone") is not None:
            raise UnenforceablePolicyConstraintError(
                "Disjunctive ODRL logical constraints ('or'/'xone') are not enforceable locally."
            )
        op_raw = str(c.get("operator") or "").strip()
        op = normalize_odrl_token(op_raw)
        if op not in allowed_ops:
            raise UnenforceablePolicyConstraintError(
                f"Unsupported ODRL constraint operator '{op_raw}'."
            )
        left_raw = str(c.get("leftOperand") or "").strip()
        left = normalize_odrl_token(left_raw)
        right = c.get("rightOperand")
        if not left:
            continue
        if left in ("kanonymity", "mingroupsize", "min_group_size", "count"):
            try:
                k = int(float(right))
            except (TypeError, ValueError):
                k = 0
            if k > int(rule.get("min_group_size", 0) or 0):
                rule["min_group_size"] = k
        elif left in ("differentialprivacy", "epsilon"):
            try:
                eps = float(right)
            except (TypeError, ValueError):
                eps = 0.0
            if eps > 0:
                raise UnenforceablePolicyConstraintError(
                    f"Differential privacy constraint ('{left_raw}'={eps}) requires dedicated DP budget ledger engine."
                )
        elif left in ("personaldata", "piicolumns", "pii_columns"):
            rule["pii_columns"] = _append_unique(list(rule.get("pii_columns") or []), _extract_odrl_strings(right))
        elif left in ("hiddencolumns", "hidden_columns"):
            rule["hidden_columns"] = _append_unique(
                list(rule.get("hidden_columns") or []), _extract_odrl_strings(right)
            )
        elif left in ("hashedcolumns", "hashed_columns"):
            rule["hashed_columns"] = _append_unique(
                list(rule.get("hashed_columns") or []), _extract_odrl_strings(right)
            )
        elif left in ("rowfilter", "row_filter", "rowfilters"):
            rule["row_filters"] = _append_unique(list(rule.get("row_filters") or []), _extract_odrl_strings(right))
        elif left in ("role", "trusttier", "trust_tier"):
            rule["applies_to"] = _append_unique(list(rule.get("applies_to") or []), _extract_odrl_strings(right))
        else:
            raise UnenforceablePolicyConstraintError(
                f"Unsupported ODRL/DPV leftOperand '{left_raw}'."
            )


def parse_odrl_to_granular_policy(raw_doc: Any) -> Dict[str, Any]:
    """Compile a polymorphic W3C ODRL 2.2 / DPV JSON-LD or YAML policy into GranularPolicy IR.

    Supports ``@graph``, ``Set``/``Offer``/``Agreement``, singleton or array
    ``permission``/``prohibition``/``constraint``, and IRI/CURIE operands.

    Args:
        raw_doc: Dictionary or JSON/YAML string/bytes representing an ODRL policy.

    Returns:
        Normalized GranularPolicy dictionary with ``name`` and ``rules``.

    Raises:
        ValueError: Input is not a valid ODRL/DPV document.

    References:
        W3C ODRL 2.2; W3C DPV; OKF/ODKF v0.3 §14.2, §14.5 OE3.
    """
    root: Any = raw_doc
    if isinstance(raw_doc, (bytes, bytearray)):
        raw_doc = raw_doc.decode("utf-8", errors="replace")
    if isinstance(raw_doc, str):
        if yaml is not None:
            root = yaml.safe_load(raw_doc)
        else:
            root = json.loads(raw_doc)

    if not isinstance(root, dict):
        raise ValueError("ODRL policy must be an object")

    odrl_keys = ("permission", "prohibition", "odrl:permission", "odrl:prohibition", "@type", "@graph")
    if not any(k in root for k in odrl_keys):
        raise ValueError("not an ODRL document")

    policy_nodes = [root]
    if isinstance(root.get("@graph"), list):
        policy_nodes = [node for node in root["@graph"] if isinstance(node, dict)]

    gp_name = str(root.get("uid") or root.get("@id") or "odrl_policy")
    rules: List[Dict[str, Any]] = []

    for p_node in policy_nodes:
        p_target = str(p_node.get("target") or "").strip()

        for idx, pr in enumerate(_as_dict_list(p_node.get("prohibition")) + _as_dict_list(p_node.get("odrl:prohibition"))):
            assignees = _extract_odrl_strings(pr.get("assignee")) or ["public", "unverified"]
            rule: Dict[str, Any] = {
                "id": str(pr.get("uid") or f"odrl_prohibition_{idx}"),
                "applies_to": assignees,
                "description": "W3C ODRL prohibition rule",
            }
            actions = _extract_odrl_actions(pr.get("action"))
            targets = _extract_odrl_strings(pr.get("target"))
            _extract_odrl_constraints(rule, pr.get("constraint"))

            prohibits_read = any(normalize_odrl_token(a) in ("read", "select") for a in actions)
            prohibits_all = any(normalize_odrl_token(a) in ("use", "all") for a in actions)
            is_ds_target = any(t == p_target or "://" in t or ":" in t for t in targets)

            if targets and not is_ds_target:
                rule["hidden_columns"] = _append_unique(list(rule.get("hidden_columns") or []), targets)
            elif prohibits_all:
                rule["deny_access"] = True
            elif prohibits_read:
                rule["aggregate_only"] = True
                if not rule.get("min_group_size"):
                    rule["min_group_size"] = DEFAULT_ZERO_MICRODATA_MIN_GROUP_SIZE

            rules.append(rule)

        for idx, pm in enumerate(_as_dict_list(p_node.get("permission")) + _as_dict_list(p_node.get("odrl:permission"))):
            assignees = _extract_odrl_strings(pm.get("assignee")) or ["public", "unverified"]
            rule = {
                "id": str(pm.get("uid") or f"odrl_permission_{idx}"),
                "applies_to": assignees,
                "description": "W3C ODRL permission constraints",
            }
            for a in _extract_odrl_actions(pm.get("action")):
                if normalize_odrl_token(a) == "aggregate":
                    rule["aggregate_only"] = True
            _extract_odrl_constraints(rule, pm.get("constraint"))

            for d in _as_dict_list(pm.get("duty")) + _as_dict_list(pm.get("odrl:duty")):
                for da in _extract_odrl_actions(d.get("action")):
                    if normalize_odrl_token(da) in ("anonymize", "pseudonymise"):
                        rule["hashed_columns"] = _append_unique(
                            list(rule.get("hashed_columns") or []), _extract_odrl_strings(d.get("target"))
                        )

            if (
                rule.get("aggregate_only")
                or rule.get("min_group_size")
                or rule.get("pii_columns")
                or rule.get("hidden_columns")
                or rule.get("hashed_columns")
                or rule.get("row_filters")
            ):
                rules.append(rule)

    return {"name": gp_name, "rules": rules}


def parse_granular_policy(policy: Any) -> Dict[str, Any]:
    """Normalize shorthand, GranularPolicy dict/JSON, or W3C ODRL/DPV docs into GranularPolicy IR.

    Note: ``zero_microdata`` always defaults to ``min_group_size: 5``.

    Args:
        policy: Shorthand string, JSON/YAML text, or dictionary.

    Returns:
        Canonical GranularPolicy dictionary ``{"name": ..., "rules": [...]}``.

    References:
        OKF/ODKF v0.3 §14.1, §14.2, §14.5 OE3.
    """
    if isinstance(policy, dict):
        if "rules" in policy and isinstance(policy["rules"], list):
            return policy
        try:
            return parse_odrl_to_granular_policy(policy)
        except ValueError:
            pass
        if "profile" in policy or "type" in policy or "inline" in policy:
            return compile_manifest_policies(None, [policy])
        return {"name": str(policy.get("name") or "allow_all"), "rules": []}

    raw_str = str(policy or "").strip()
    if raw_str.startswith("{") or "permission:" in raw_str or "prohibition:" in raw_str:
        try:
            gp = parse_odrl_to_granular_policy(raw_str)
            if gp.get("rules") or gp.get("name"):
                return gp
        except Exception:
            pass
        try:
            loaded = json.loads(raw_str)
            if isinstance(loaded, dict) and ("rules" in loaded or "name" in loaded):
                return {"name": str(loaded.get("name") or ""), "rules": list(loaded.get("rules") or [])}
        except Exception:
            pass

    norm = raw_str.lower()
    if norm == "zero_microdata":
        return {
            "name": "zero_microdata",
            "rules": [
                {
                    "id": "rule_zero_microdata",
                    "description": "Zero-microdata protection (W3C ODRL/DPV): raw row access prohibited; k-anonymity min_group_size=5",
                    "applies_to": ["public", "unverified"],
                    "aggregate_only": True,
                    "min_group_size": DEFAULT_ZERO_MICRODATA_MIN_GROUP_SIZE,
                }
            ],
        }
    if norm == "deny":
        return {
            "name": "deny",
            "rules": [
                {
                    "id": "rule_deny_access",
                    "description": "General dataset access restriction",
                    "applies_to": ["public", "unverified", "analyst"],
                    "deny_access": True,
                }
            ],
        }
    if norm in ("", "allow_all"):
        return {"name": "allow_all", "rules": []}
    raise UnenforceablePolicyConstraintError(f"Unknown or unsupported policy profile '{raw_str}'.")


def compile_manifest_policies(primary: Any, specs: Optional[Sequence[Any]] = None) -> Dict[str, Any]:
    """Compile manifest ``policy`` and ``policies[]`` into one GranularPolicy (most-restrictive-wins).

    Fails closed with ``PolicyViolationError`` when external engines (``opa``, ``rego``,
    ``xacml``) or unhydrated external policy ``path``/``ref`` references are encountered.

    Args:
        primary: Top-level ``policy`` field (string, PolicySpec dict, or ODRL dict).
        specs: Optional list of ``policies[]`` PolicySpec dicts.

    Returns:
        Combined GranularPolicy dictionary.

    Raises:
        PolicyViolationError: On external policy engines or unhydrated policy references.

    References:
        OKF/ODKF v0.3 §14.2, §14.5 OE3.
    """
    combined_rules: List[Dict[str, Any]] = []
    all_specs: List[Dict[str, Any]] = []

    if primary is not None:
        if isinstance(primary, str):
            combined_rules.extend(parse_granular_policy(primary).get("rules", []))
        elif isinstance(primary, list):
            all_specs.extend(s for s in primary if isinstance(s, dict))
        elif isinstance(primary, dict):
            try:
                odrl_gp = parse_odrl_to_granular_policy(primary)
                if odrl_gp.get("rules"):
                    combined_rules.extend(odrl_gp["rules"])
                else:
                    all_specs.append(primary)
            except ValueError:
                if "rules" in primary and isinstance(primary["rules"], list):
                    combined_rules.extend(primary["rules"])
                else:
                    all_specs.append(primary)

    for s in specs or ():
        if isinstance(s, dict):
            all_specs.append(s)

    for ps in all_specs:
        p_type = str(ps.get("type") or "").strip().lower()
        if p_type not in ("", "okf_builtin", "odrl", "dpv"):
            raise UnenforceablePolicyConstraintError(
                f"external or unsupported policy engine '{ps.get('type')}' requires dedicated external evaluator"
            )
        profile_name = str(ps.get("profile") or "").strip()
        if profile_name:
            gp = parse_granular_policy(profile_name)
            min_k = int(ps.get("min_group_size") or 0)
            for rule in gp.get("rules", []):
                r_copy = dict(rule)
                if min_k > int(r_copy.get("min_group_size") or 0):
                    r_copy["min_group_size"] = min_k
                combined_rules.append(r_copy)
        if isinstance(ps.get("rules"), list) and ps["rules"]:
            for r in ps["rules"]:
                if isinstance(r, dict):
                    if float(r.get("epsilon") or 0) > 0:
                        raise UnenforceablePolicyConstraintError(
                            f"rule '{r.get('id', '')}' declares differential privacy epsilon without DP ledger engine"
                        )
                    combined_rules.append(r)
        if isinstance(ps.get("inline"), dict) and ps["inline"]:
            try:
                odrl_gp = parse_odrl_to_granular_policy(ps["inline"])
                combined_rules.extend(odrl_gp.get("rules", []))
            except UnenforceablePolicyConstraintError:
                raise
            except ValueError as inline_err:
                if isinstance(ps["inline"].get("rules"), list):
                    combined_rules.extend(ps["inline"]["rules"])
                else:
                    raise UnenforceablePolicyConstraintError(
                        f"unenforceable inline policy payload: {inline_err}"
                    ) from inline_err
        if (ps.get("path") or ps.get("ref")) and not ps.get("inline") and not ps.get("rules") and not profile_name:
            raise UnenforceablePolicyConstraintError(
                f"external policy '{ps.get('path') or ps.get('ref')}' could not be resolved"
            )

    return {"name": "combined_manifest_policy", "rules": combined_rules}


def compute_effective_policy(policy: Any, identity: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Evaluate which policy rules apply to the given caller identity.

    Args:
        policy: GranularPolicy dict, shorthand string, or ODRL document.
        identity: Caller identity dict (defaults to unverified public).

    Returns:
        EffectivePolicyProfile dictionary.

    References:
        OKF/ODKF v0.3 §14.5 OE3.
    """
    identity = identity or {}
    user_did = str(identity.get("id") or "")
    role = str(identity.get("role") or "public").strip().lower()
    trust_tier = str(identity.get("trust_tier") or "unverified").strip().lower()
    is_admin = role == "admin"
    is_privileged = is_admin or role == "analyst" or trust_tier in ("official", "human-reviewed")

    profile: Dict[str, Any] = {
        "user_did": user_did,
        "role": role,
        "trust_tier": trust_tier,
        "allowed": True,
        "reason": "",
        "aggregate_only": False,
        "min_group_size": 0,
        "epsilon": 0.0,
        "pii_columns": [],
        "hidden_columns": [],
        "hashed_columns": [],
        "row_filters": [],
        "active_rule_ids": [],
    }

    gp = parse_granular_policy(policy)
    for rule in gp.get("rules", []):
        if not isinstance(rule, dict):
            continue
        applies_to = [str(t).strip().lower() for t in (rule.get("applies_to") or [])]
        if not applies_to:
            applies = True
        else:
            applies = any(target in ("all", "*", role, trust_tier) for target in applies_to)
        if not applies:
            continue

        rule_id = str(rule.get("id") or "")
        if rule_id:
            profile["active_rule_ids"].append(rule_id)

        if rule.get("deny_access") and not is_admin:
            profile["allowed"] = False
            profile["reason"] = f"Access denied by rule '{rule_id}': {rule.get('description', '')}"
            return profile

        rule_agg = bool(rule.get("aggregate_only"))
        if rule_agg and not is_privileged:
            profile["aggregate_only"] = True

        if not is_admin:
            r_min_k = int(rule.get("min_group_size") or 0)
            if rule_agg and not is_privileged:
                if r_min_k > profile["min_group_size"]:
                    profile["min_group_size"] = r_min_k
            elif not rule_agg and r_min_k > profile["min_group_size"]:
                profile["min_group_size"] = r_min_k

            r_eps = float(rule.get("epsilon") or 0.0)
            if r_eps > 0 and (profile["epsilon"] == 0.0 or r_eps < profile["epsilon"]):
                profile["epsilon"] = r_eps

            profile["pii_columns"] = _append_unique(profile["pii_columns"], rule.get("pii_columns") or [])
            profile["hidden_columns"] = _append_unique(profile["hidden_columns"], rule.get("hidden_columns") or [])
            profile["hashed_columns"] = _append_unique(profile["hashed_columns"], rule.get("hashed_columns") or [])
            profile["row_filters"] = _append_unique(profile["row_filters"], rule.get("row_filters") or [])

    return profile


def evaluate_action_access(
    profile: Dict[str, Any],
    action: str = ODRL_ACTION_READ,
    requested_cols: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Enforce W3C ODRL 2.2 / DPV action governance (``odrl:read`` vs ``odrl:aggregate``).

    On ``zero_microdata`` (``aggregate_only=True``), unprivileged ``odrl:read`` fails
    closed while sanctioned ``odrl:aggregate`` operations are permitted provided no
    hidden or PII columns are targeted.

    Args:
        profile: EffectivePolicyProfile produced by ``compute_effective_policy``.
        action: ODRL action string (defaults to ``odrl:read``).
        requested_cols: Optional column/parameter names touched by the operation.

    Returns:
        PolicyDecision dict with ``allowed``, ``policy``, ``reason``, ``granted_permissions``.

    References:
        OKF/ODKF v0.3 §14.3.2, §14.5 OE3.
    """
    if not profile.get("allowed", True):
        return {
            "allowed": False,
            "policy": "deny",
            "reason": profile.get("reason") or "Access denied by policy.",
            "granted_permissions": [],
        }

    norm_action = normalize_odrl_token(action or ODRL_ACTION_READ)
    req_cols = list(requested_cols or ())
    restricted_cols = _append_unique(list(profile.get("hidden_columns") or []), profile.get("pii_columns") or [])

    if restricted_cols:
        if not req_cols and norm_action == "read":
            return {
                "allowed": False,
                "policy": "deny",
                "reason": (
                    f"Unprojected read rejected: dataset restricts columns {restricted_cols}; "
                    "specify allowed columns or invoke a sanctioned contract."
                ),
                "granted_permissions": [],
            }
        for col in req_cols:
            for rc in restricted_cols:
                if col.strip().lower() == rc.strip().lower():
                    return {
                        "allowed": False,
                        "policy": "deny",
                        "reason": f"Access rejected: column '{rc}' is restricted/PII under dataset policy.",
                        "granted_permissions": [],
                    }

    if profile.get("aggregate_only") and norm_action != "aggregate":
        return {
            "allowed": False,
            "policy": "zero_microdata",
            "reason": (
                "Dataset governed by 'zero_microdata' (W3C ODRL/DPV): unprivileged raw row reads "
                "and unverified free-text SQL are prohibited. Invoke a sanctioned parameterized "
                "contract (Attested Computation / okf-cli with action 'odrl:aggregate') or "
                "authenticate via trusted credentials."
            ),
            "granted_permissions": [],
            "requires_signature": True,
        }

    if profile.get("aggregate_only"):
        return {
            "allowed": True,
            "policy": "zero_microdata",
            "granted_permissions": ["read_aggregate"],
        }

    return {
        "allowed": True,
        "policy": "allow_all",
        "granted_permissions": ["read_aggregate", "read_raw"],
    }


def evaluate_query_with_profile(profile: Dict[str, Any], sql_query: str) -> Dict[str, Any]:
    """Validate whether an SQL query complies with an EffectivePolicyProfile.

    Enforces hidden/PII column suppression, ``zero_microdata`` aggregate-only mode,
    and k-anonymity ``HAVING COUNT(*) >= min_group_size`` across every OR branch.

    Args:
        profile: EffectivePolicyProfile dictionary.
        sql_query: Raw SQL statement string.

    Returns:
        PolicyDecision dictionary.

    References:
        OKF/ODKF v0.3 §14.5 OE3.
    """
    if not profile.get("allowed", True):
        return {
            "allowed": False,
            "policy": "deny",
            "reason": profile.get("reason") or "Access denied by policy.",
            "granted_permissions": [],
        }

    sanitized = strip_sql_comments_and_string_literals(sql_query).strip()
    restricted_cols = _append_unique(list(profile.get("hidden_columns") or []), profile.get("pii_columns") or [])

    if restricted_cols and _SELECT_STAR_RE.search(sanitized):
        return {
            "allowed": False,
            "policy": "deny",
            "reason": "Query rejected: SELECT * is prohibited when hidden or PII columns are configured.",
            "granted_permissions": [],
        }
    for col in restricted_cols:
        if re.search(r"\b" + re.escape(col) + r"\b", sanitized, re.IGNORECASE):
            return {
                "allowed": False,
                "policy": "deny",
                "reason": f"Query rejected: Column '{col}' is hidden/restricted or marked as PII for your identity tier.",
                "granted_permissions": [],
            }

    if profile.get("aggregate_only"):
        window_re = re.compile(r"\bOVER\s*\(", re.IGNORECASE)
        leak_agg_re = re.compile(
            r"\b(STRING_AGG|GROUP_CONCAT|ARRAY_AGG|LIST|LISTAGG|JSON_GROUP_ARRAY|JSON_AGG|FIRST|LAST|ANY_VALUE|ARG_MIN|ARG_MAX)\s*\(",
            re.IGNORECASE,
        )
        subq_cte_re = re.compile(r"(?:^\s*WITH\b|\(\s*SELECT\b|\bUNION\b)", re.IGNORECASE)
        has_star = bool(_SELECT_STAR_RE.search(sanitized))
        has_agg = bool(_AGGREGATE_FUNC_RE.search(sanitized))
        has_group = bool(_GROUP_BY_RE.search(sanitized))
        has_from = bool(re.search(r"\bFROM\b", sanitized, re.IGNORECASE))
        has_forbidden = bool(
            window_re.search(sanitized) or leak_agg_re.search(sanitized) or subq_cte_re.search(sanitized)
        )
        has_raw_proj_without_group = False
        if not has_group and not has_star and not has_forbidden:
            span_m = (
                re.search(r"\bSELECT\s+(?:DISTINCT\s+)?(.*?)\bFROM\b", sanitized, re.IGNORECASE | re.DOTALL)
                if has_from
                else re.search(r"\bSELECT\s+(?:DISTINCT\s+)?(.*)$", sanitized, re.IGNORECASE | re.DOTALL)
            )
            if span_m:
                expr_str = span_m.group(1)
                parts: List[str] = []
                depth = 0
                start = 0
                for idx, ch in enumerate(expr_str):
                    if ch == "(":
                        depth += 1
                    elif ch == ")" and depth > 0:
                        depth -= 1
                    elif ch == "," and depth == 0:
                        parts.append(expr_str[start:idx].strip())
                        start = idx + 1
                if expr_str[start:].strip():
                    parts.append(expr_str[start:].strip())
                num_lit_re = re.compile(r"^\s*[+-]?\d+(?:\.\d+)?(?:\s+AS\s+[a-zA-Z_][a-zA-Z0-9_]*)?\s*$", re.IGNORECASE)
                for proj in parts:
                    if proj and not _AGGREGATE_FUNC_RE.search(proj) and not num_lit_re.match(proj):
                        has_raw_proj_without_group = True
                        break
        is_constant_scalar_ping = (not has_from) and (not has_star) and (not has_forbidden) and (not has_raw_proj_without_group)
        if has_star or has_forbidden or has_raw_proj_without_group or (not has_agg and not has_group and not is_constant_scalar_ping):
            return {
                "allowed": False,
                "policy": "zero_microdata",
                "reason": (
                    "Dataset access restricted under 'zero_microdata' policy. "
                    "Raw individual row access, window functions (OVER), microdata string/array aggregations, "
                    "and subqueries are prohibited. Query must contain scalar statistical aggregations "
                    "(COUNT, SUM, AVG, MIN, MAX, GROUP BY) or provide authorized digital signature/credentials."
                ),
                "granted_permissions": [],
                "requires_signature": True,
            }

    min_k = int(profile.get("min_group_size") or 0)
    has_where = bool(re.search(r"\bWHERE\b", sanitized, re.IGNORECASE))
    has_from_clause = bool(re.search(r"\bFROM\b", sanitized, re.IGNORECASE))
    if min_k > 1 and (_GROUP_BY_RE.search(sanitized) or (has_from_clause and has_where)):
        having_match = _HAVING_RE.search(sanitized)
        if not having_match:
            return {
                "allowed": False,
                "policy": "zero_microdata",
                "reason": (
                    f"Query rejected under k-anonymity protection (min_group_size={min_k}): "
                    f"grouped queries must enforce 'HAVING COUNT(*) >= {min_k}'."
                ),
                "granted_permissions": [],
                "requires_signature": True,
            }
        having_tail = sanitized[having_match.end() :]
        for branch in _OR_SPLIT_RE.split(having_tail):
            count_match = _HAVING_COUNT_RE.search(branch)
            if not count_match:
                return {
                    "allowed": False,
                    "policy": "zero_microdata",
                    "reason": (
                        f"Query rejected under k-anonymity protection (min_group_size={min_k}): "
                        f"every HAVING branch must enforce 'COUNT(*) >= {min_k}'."
                    ),
                    "granted_permissions": [],
                    "requires_signature": True,
                }
            declared_k = int(count_match.group(1))
            if declared_k < min_k:
                return {
                    "allowed": False,
                    "policy": "zero_microdata",
                    "reason": (
                        f"Query rejected under k-anonymity protection: HAVING COUNT(*) >= {declared_k} "
                        f"is below required min_group_size={min_k}."
                    ),
                    "granted_permissions": [],
                    "requires_signature": True,
                }

    return {
        "allowed": True,
        "policy": "zero_microdata" if profile.get("aggregate_only") else "allow_all",
        "granted_permissions": ["read_aggregate"] if profile.get("aggregate_only") else ["read_raw", "read_aggregate", "export"],
    }


def evaluate_query_policy(
    policy: Any,
    sql_query: str,
    identity: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Evaluate SQL access policy for a policy spec/shorthand and caller identity."""
    if isinstance(policy, str) and policy.strip().lower() not in ("", "allow_all", "zero_microdata", "deny"):
        raw = policy.strip()
        if not (raw.startswith("{") or "permission:" in raw or "prohibition:" in raw):
            return {"allowed": False, "policy": raw.lower(), "reason": f"Unknown or unsupported policy: {raw}"}

    profile = compute_effective_policy(policy, identity)
    return evaluate_query_with_profile(profile, sql_query)
