from __future__ import annotations

import ctypes
import json
import os
from typing import Any, Dict, Optional


class GoCoreBridge:
    """Single ctypes bridge to the compiled Go core (``libdatamesh.so``).

    Owns everything related to the C-ABI: library loading, symbol wiring, the
    safe call/free/decode protocol and the ``{"success": bool, "data": ...}``
    envelope. No other module touches ``ctypes`` or the ABI contract directly.
    """

    # C-ABI returns are declared as ``c_void_p`` (not ``c_char_p``) so the raw
    # Go-allocated pointer is preserved: ``c_char_p`` would copy the buffer into a
    # Python ``bytes`` and hand ``DataMeshFreeString`` a foreign address, corrupting
    # the heap (``munmap_chunk(): invalid pointer``). We decode with ``string_at``
    # and free the original pointer.
    _SIGNATURES: Dict[str, tuple] = {
        "DataMeshInit": ([ctypes.c_char_p], ctypes.c_void_p),
        "DataMeshDiscoverCatalog": ([ctypes.c_char_p], ctypes.c_void_p),
        "DataMeshSearchCatalog": ([ctypes.c_char_p, ctypes.c_char_p], ctypes.c_void_p),
        "DataMeshResolveDataProduct": ([ctypes.c_char_p], ctypes.c_void_p),
        "DataMeshQueryResource": ([ctypes.c_char_p, ctypes.c_char_p], ctypes.c_void_p),
        "DataMeshExecuteSQL": ([ctypes.c_char_p, ctypes.c_char_p], ctypes.c_void_p),
        "DataMeshValidate": ([ctypes.c_char_p], ctypes.c_void_p),
        "DataMeshGetLineage": ([ctypes.c_char_p, ctypes.c_char_p], ctypes.c_void_p),
        "DataMeshLineageGraph": ([ctypes.c_char_p], ctypes.c_void_p),
        "DataMeshEvaluatePolicy": ([ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p], ctypes.c_void_p),
        "DataMeshVerifySignature": ([ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p], ctypes.c_void_p),
        "DataMeshComputeEffectivePolicy": ([ctypes.c_char_p, ctypes.c_char_p], ctypes.c_void_p),
        "DataMeshParseOpenSSHKey": ([ctypes.c_char_p], ctypes.c_void_p),
        "DataMeshVerifyGitHubIdentity": ([ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p], ctypes.c_void_p),
        "DataMeshResolveConceptCorrespondences": ([ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p], ctypes.c_void_p),
        "DataMeshGenerateCrossDatasetJoinSQL": ([ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p], ctypes.c_void_p),
        "DataMeshTranslateManifest": ([ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p], ctypes.c_void_p),
        "DataMeshDiffBundles": ([ctypes.c_char_p, ctypes.c_char_p], ctypes.c_void_p),
        "DataMeshAttestComputation": ([ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p], ctypes.c_void_p),
    }

    def __init__(self, lib_path: Optional[str] = None, lib_handle: Optional[Any] = None):
        self._lib = lib_handle
        if self._lib is None:
            if lib_path:
                candidates = [lib_path]
            elif "DATAMESH_LIB_PATH" in os.environ:
                candidates = [os.environ["DATAMESH_LIB_PATH"]]
            else:
                candidates = []
                pkg_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                repo_root = os.path.dirname(os.path.dirname(os.path.dirname(pkg_root)))
                sibling_okf_bin = os.path.join(os.path.dirname(repo_root), "open-knowledge-format", "bin")
                sibling_okf_src_bin = os.path.join(os.path.dirname(repo_root), "open-knowledge-format", "src", "bin")
                for name in ("libdatamesh.so", "libdatamesh.dylib", "datamesh.dll"):
                    candidates.append(os.path.join(sibling_okf_bin, name))
                    candidates.append(os.path.join(pkg_root, name))
                    candidates.append(os.path.join(os.path.dirname(pkg_root), name))
                    candidates.append(os.path.join(sibling_okf_src_bin, name))

                candidates.extend([
                    "libdatamesh.so",
                    "/usr/local/lib/libdatamesh.so",
                ])

            for target in candidates:
                if target and os.path.exists(target):
                    try:
                        self._lib = ctypes.CDLL(target)
                        if self._lib:
                            break
                    except OSError:
                        self._lib = None
        if self._lib is not None:
            self._wire_symbols()

    def _wire_symbols(self) -> None:
        try:
            for name, (argtypes, restype) in self._SIGNATURES.items():
                fn = getattr(self._lib, name, None)
                if fn is not None:
                    fn.argtypes = argtypes
                    fn.restype = restype
            free = getattr(self._lib, "DataMeshFreeString", None)
            if free is not None:
                free.argtypes = [ctypes.c_void_p]
                free.restype = None
            init = getattr(self._lib, "DataMeshInit", None)
            if init is not None:
                init_ptr = init(None)
                if init_ptr and free is not None:
                    free(init_ptr)
        except Exception:
            self._lib = None

    @property
    def available(self) -> bool:
        return self._lib is not None

    @property
    def handle(self) -> Optional[Any]:
        return self._lib

    def supports(self, symbol: str) -> bool:
        return self._lib is not None and hasattr(self._lib, symbol)

    def call(self, symbol: str, *args: Any) -> Optional[Any]:
        """Invokes a Go symbol, frees the C string and unwraps ``data`` on success.

        Returns ``None`` when the bridge is unavailable, the symbol is missing, the
        Go call failed, or the response envelope is not a successful payload.
        """
        if not self.supports(symbol):
            return None
        try:
            fn = getattr(self._lib, symbol)
            c_args = [a.encode("utf-8") if isinstance(a, str) else a for a in args]
            raw = fn(*c_args)
            if not raw:
                return None
            try:
                resp = json.loads(ctypes.string_at(raw).decode("utf-8"))
            finally:
                free = getattr(self._lib, "DataMeshFreeString", None)
                if free is not None:
                    free(raw)
            if isinstance(resp, dict) and resp.get("success") and resp.get("data"):
                return resp["data"]
        except Exception:
            pass
        return None

    def call_with_options(self, symbol: str, options: Optional[Dict[str, Any]], *prefix: Any) -> Optional[Any]:
        """Calls a symbol whose last argument is a JSON-encoded options object."""
        return self.call(symbol, *prefix, json.dumps(options or {}))

    def call_raw(self, symbol: str, *args: Any) -> Optional[Dict[str, Any]]:
        """Returns the full decoded envelope without unwrapping, or ``None``."""
        if not self.supports(symbol):
            return None
        try:
            fn = getattr(self._lib, symbol)
            c_args = [a.encode("utf-8") if isinstance(a, str) else a for a in args]
            raw = fn(*c_args)
            if not raw:
                return None
            try:
                return json.loads(ctypes.string_at(raw).decode("utf-8"))
            finally:
                free = getattr(self._lib, "DataMeshFreeString", None)
                if free is not None:
                    free(raw)
        except Exception:
            return None

    def evaluate_policy(self, policy: str, sql_query: str, identity: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        """Evaluates access policy on a SQL query using authoritative Go Core domain."""
        return self.call("DataMeshEvaluatePolicy", policy, sql_query, json.dumps(identity or {}))

    def verify_signature(self, public_key: str, message: str, signature: str) -> Optional[Dict[str, Any]]:
        """Verifies Ed25519 digital signature using authoritative Go Core domain."""
        return self.call("DataMeshVerifySignature", public_key, message, signature)

    def compute_effective_policy(
        self,
        policy: str | dict,
        identity: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Computes the effective policy profile for an identity using authoritative Go Core domain."""
        policy_str = json.dumps(policy) if isinstance(policy, dict) else (policy or "")
        return self.call("DataMeshComputeEffectivePolicy", policy_str, json.dumps(identity or {}))

    def parse_openssh_key(self, ssh_key_line: str) -> Optional[Dict[str, Any]]:
        """Parses an OpenSSH formatted public key string using authoritative Go Core domain."""
        return self.call("DataMeshParseOpenSSHKey", ssh_key_line)

    def verify_github_identity(
        self,
        did: str,
        claimed_pub_key: str,
        github_keys_raw: str,
    ) -> Optional[Dict[str, Any]]:
        """Verifies a did:github:<user> claim against GitHub public keys using authoritative Go Core domain."""
        return self.call("DataMeshVerifyGitHubIdentity", did, claimed_pub_key, github_keys_raw)

    def resolve_concept_correspondences(
        self,
        source_mapping: Dict[str, Any],
        target_mapping: Dict[str, Any],
        concept_catalog: Optional[Dict[str, Any]] = None,
    ) -> Optional[Any]:
        """Resolves ValueLabel -> Concept -> SKOS correspondences using authoritative Go Core domain."""
        return self.call(
            "DataMeshResolveConceptCorrespondences",
            json.dumps(source_mapping),
            json.dumps(target_mapping),
            json.dumps(concept_catalog or {}),
        )

    def generate_cross_dataset_join_sql(
        self,
        source_mapping: Dict[str, Any],
        source_alias: str,
        target_mapping: Dict[str, Any],
        target_alias: str,
        concept_catalog: Optional[Dict[str, Any]] = None,
    ) -> Optional[str]:
        """Generates deterministic cross-dataset SQL JOIN condition via Go Core domain."""
        res = self.call(
            "DataMeshGenerateCrossDatasetJoinSQL",
            json.dumps(source_mapping),
            source_alias or "",
            json.dumps(target_mapping),
            target_alias or "",
            json.dumps(concept_catalog or {}),
        )
        if isinstance(res, dict):
            return res.get("join_sql")
        return None

    def diff_bundles(self, old_path: str, new_path: str) -> Optional[Dict[str, Any]]:
        """Computes SemVer 2.0.0 structural/semantic bundle diff using Go Core domain."""
        return self.call("DataMeshDiffBundles", old_path, new_path)

    def attest_computation(
        self,
        concept_path: str,
        actual_sql: str = "",
        actual_result: Optional[Dict[str, str]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Verifies an Attested Computation receipt and returns AttestationVerdict via Go Core domain."""
        return self.call(
            "DataMeshAttestComputation",
            concept_path,
            actual_sql or "",
            json.dumps(actual_result or {}),
        )

    def translate_manifest(
        self,
        content: str,
        source_format: str = "auto",
        target_format: str = "dcat",
    ) -> Optional[Dict[str, Any]]:
        """Translates a manifest bijectively via Go Core W3C + _extras C-ABI (DataMeshTranslateManifest)."""
        return self.call(
            "DataMeshTranslateManifest",
            content,
            source_format or "auto",
            target_format or "dcat",
        )


