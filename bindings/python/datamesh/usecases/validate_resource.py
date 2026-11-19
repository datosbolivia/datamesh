from __future__ import annotations

import os
from pathlib import Path
import re
from typing import Any, Dict, List

from datamesh.adapters.go_bridge import GoCoreBridge
from datamesh.domain.crypto import AUTH_INVALID, derive_trust_tier, evaluate_authenticity_status
from datamesh.domain.w3c import (
    normalize_w3c_frontmatter,
    split_concept_document,
    validate_remote_url_scheme,
)

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore[assignment]


class ValidateResourceUseCase:
    """Validates an OKF/ODKF concept, bundle directory or canonical triad.

    Delegates to the Go core via the C-ABI bridge, then falls back to the
    reference-agent Python validator and, finally, a pure-Python v0.3 check
    supporting W3C YAML-LD CURIE normalization, OE6 scheme checks, and Ed25519
    RFC 8785 JCS signature verification.
    """

    def __init__(self, bridge: GoCoreBridge):
        self._bridge = bridge

    def execute(self, target: str) -> Dict[str, Any]:
        go_result = self._bridge.call("DataMeshValidate", target)
        if go_result:
            return go_result

        try:
            from reference_agent.bundle.validator import validate_concept_content, validate_bundle, validate_triad
            if os.path.isdir(target):
                return validate_bundle(target).to_dict()
            if os.path.isfile(target):
                with open(target, "r", encoding="utf-8") as f:
                    return validate_concept_content(f.read(), file_path=target).to_dict()
            if ":" in target or "/" in target:
                return validate_triad(target).to_dict()
        except ImportError:
            pass

        if os.path.isfile(target):
            return self._validate_concept_file_python(Path(target))
        if os.path.isdir(target):
            return self._validate_bundle_dir_python(Path(target))

        clean = target.strip().strip("\"'")
        is_triad = bool(re.match(r"^[a-zA-Z0-9_\-\.]+[:/][a-zA-Z0-9_\-\. ]+([:/][a-zA-Z0-9_\-\. ]+)?$", clean))
        valid = is_triad
        return {
            "valid": valid,
            "target": target,
            "total_errors": 0 if valid else 1,
            "total_warnings": 0,
            "issues": [] if valid else [{"code": "VALIDATION-FAILED", "severity": "ERROR", "message": f"Could not validate target '{target}'"}],
        }

    def _validate_concept_file_python(self, path: Path) -> Dict[str, Any]:
        issues: List[Dict[str, Any]] = []
        raw_text = path.read_text(encoding="utf-8")
        fm_text, _, has_fm = split_concept_document(raw_text)
        if not has_fm:
            issues.append({
                "code": "PE1-SYNTAX",
                "severity": "ERROR",
                "message": "Document must begin and close with YAML frontmatter delimiters '---'",
                "path": str(path),
            })
            return {"valid": False, "target": str(path), "total_errors": 1, "total_warnings": 0, "issues": issues}

        parsed = yaml.safe_load(fm_text) if yaml is not None else {}
        if not isinstance(parsed, dict):
            issues.append({"code": "RULE-01-YAML", "severity": "ERROR", "message": "Frontmatter must be a YAML mapping", "path": str(path)})
            return {"valid": False, "target": str(path), "total_errors": 1, "total_warnings": 0, "issues": issues}

        norm = normalize_w3c_frontmatter(parsed)
        if not str(norm.get("type") or "").strip():
            issues.append({"code": "PE2-TYPE-REQUIRED", "severity": "ERROR", "message": "Field 'type' is required", "path": str(path)})

        for idx, c in enumerate(norm.get("contracts") or []):
            if isinstance(c, dict) and c.get("ref"):
                _, s_err = validate_remote_url_scheme(str(c["ref"]), allow_sovereign_triad=True)
                if s_err:
                    issues.append({"code": "OE6-INVALID-SCHEME", "severity": "ERROR", "message": f"contracts[{idx}].ref: {s_err}", "path": str(path)})

        auth_status, sig_errs = evaluate_authenticity_status(raw_text, norm.get("signatures"))
        if auth_status == AUTH_INVALID:
            for err in sig_errs:
                issues.append({"code": "PE5-SIGNATURE-INVALID", "severity": "ERROR", "message": err, "path": str(path)})

        err_count = sum(1 for i in issues if i["severity"] == "ERROR")
        warn_count = sum(1 for i in issues if i["severity"] == "WARNING")
        return {
            "valid": err_count == 0,
            "target": str(path),
            "trust_tier": derive_trust_tier(norm),
            "authenticity_status": auth_status,
            "total_errors": err_count,
            "total_warnings": warn_count,
            "issues": issues,
        }

    def _validate_bundle_dir_python(self, root: Path) -> Dict[str, Any]:
        issues: List[Dict[str, Any]] = []
        concept_count = 0
        for md_path in sorted(root.rglob("*.md")):
            if md_path.name.lower() in ("readme.md", "log.md"):
                continue
            if md_path.name.lower() == "index.md":
                raw = md_path.read_text(encoding="utf-8")
                fm_text, _, has_fm = split_concept_document(raw)
                if not has_fm or not fm_text.strip():
                    continue
            concept_count += 1
            res = self._validate_concept_file_python(md_path)
            issues.extend(res["issues"])
        if concept_count == 0:
            issues.append({"code": "RULE-07-EMPTY-BUNDLE", "severity": "ERROR", "message": "Bundle directory contains no concept documents", "path": str(root)})
        err_count = sum(1 for i in issues if i["severity"] == "ERROR")
        warn_count = sum(1 for i in issues if i["severity"] == "WARNING")
        return {
            "valid": err_count == 0,
            "target": str(root),
            "total_errors": err_count,
            "total_warnings": warn_count,
            "issues": issues,
        }
