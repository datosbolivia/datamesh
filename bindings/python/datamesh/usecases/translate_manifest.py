from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
from typing import Optional, Union

from datamesh.adapters.go_bridge import GoCoreBridge
from datamesh.domain.translator import (
    export_manifest,
    import_manifest,
    translate_manifest_pure,
)


def _read_manifest_input(content_or_path: Union[str, Path]) -> tuple[str, str]:
    """Resolve input as file/bundle path or raw manifest content, returning (text, fallback_id)."""
    if isinstance(content_or_path, Path):
        target = content_or_path
        if target.is_dir():
            idx = target / "index.md"
            if idx.is_file():
                return idx.read_text(encoding="utf-8"), target.name
        return target.read_text(encoding="utf-8"), target.stem

    text = str(content_or_path)
    if "\n" not in text and len(text) < 512:
        try:
            p = Path(text)
            if p.is_file():
                return p.read_text(encoding="utf-8"), p.stem
            if p.is_dir() and (p / "index.md").is_file():
                return (p / "index.md").read_text(encoding="utf-8"), p.name
        except OSError:
            pass
    return text, "dataset"


class TranslateManifestUseCase:
    """Bijectively translate manifests across OKF W3C + _extras and external standards.

    Prefers the compiled Go Core (``DataMeshTranslateManifest``) when available and
    ``via`` is omitted, falling back cleanly to the pure-Python lossless translator.
    External CLI translator plugins (``--via``) exchange canonical W3C JSON-LD + _extras
    over ``stdin``/``stdout`` using discrete argv execution (``shell=False``).

    References:
        OKF/ODKF v0.3 §16.2.6, §16.4 (FormatTranslatorPort).
    """

    def __init__(self, bridge: Optional[GoCoreBridge] = None) -> None:
        """Initialize translation use case with an optional GoCoreBridge."""
        self._bridge = bridge

    def execute(
        self,
        content_or_path: Union[str, Path],
        to: str = "dcat",
        from_format: str = "auto",
        via: Optional[str] = None,
    ) -> str:
        """Translate a manifest string or file to ``to`` standard format.

        Args:
            content_or_path: File path, bundle directory, or raw manifest text.
            to: Target format (``okf``, ``dcat``, ``ckan``, ``datapackage``, ``stac``, ``schema-org``).
            from_format: Source format or ``auto``.
            via: Optional external CLI translator binary name or path (``shell=False``).

        Returns:
            Serialized manifest string in ``to`` format.

        Raises:
            FileNotFoundError: Input file or ``--via`` executable not found.
            ValueError: Unsupported source or target format.
            RuntimeError: External ``--via`` translator failed.
        """
        raw_text, fallback_id = _read_manifest_input(content_or_path)

        if via and via.strip():
            return self._translate_via_plugin(
                raw_text=raw_text,
                from_format=from_format,
                to=to,
                via=via.strip(),
                fallback_id=fallback_id,
            )

        if self._bridge is not None and self._bridge.available:
            go_res = self._bridge.translate_manifest(raw_text, source_format=from_format, target_format=to)
            if isinstance(go_res, dict) and isinstance(go_res.get("output"), str):
                return go_res["output"]

        return translate_manifest_pure(
            raw_text,
            source_format=from_format,
            target_format=to,
            fallback_id=fallback_id,
        )

    def _translate_via_plugin(
        self,
        raw_text: str,
        from_format: str,
        to: str,
        via: str,
        fallback_id: str,
    ) -> str:
        resolved_bin: Optional[str] = None
        if os.path.sep in via or (os.path.altsep and os.path.altsep in via):
            if os.path.isfile(via) and os.access(via, os.X_OK):
                resolved_bin = via
        else:
            resolved_bin = shutil.which(via)

        if not resolved_bin:
            raise FileNotFoundError(f"External translator plugin '{via}' not found on host PATH")

        # Normalize native inputs to canonical W3C DCAT JSON-LD + _extras before piping to plugin
        payload = raw_text
        try:
            dp = import_manifest(raw_text, source_format=from_format, fallback_id=fallback_id)
            payload = export_manifest(dp, target_format="dcat")
        except Exception:
            pass

        argv = [resolved_bin]
        if from_format:
            argv.extend(["--from", from_format])
        if to:
            argv.extend(["--to", to])

        proc = subprocess.run(
            argv,
            input=payload.encode("utf-8"),
            capture_output=True,
            shell=False,
            check=False,
        )
        if proc.returncode != 0:
            stderr_msg = proc.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"External translator '{via}' failed (exit {proc.returncode}): {stderr_msg}")

        plugin_out = proc.stdout.decode("utf-8", errors="replace")
        tgt_norm = (to or "").strip().lower()
        if tgt_norm in ("okf", "okf-markdown", "md", "markdown", "ckan", "datapackage", "frictionless", "stac", "schema-org", "schema.org", "schema"):
            try:
                dp_out = import_manifest(plugin_out, source_format="dcat", fallback_id=fallback_id)
                return export_manifest(dp_out, target_format=to)
            except Exception:
                pass
        return plugin_out
