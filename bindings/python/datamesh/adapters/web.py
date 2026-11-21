from __future__ import annotations

import urllib.parse
import urllib.request
from typing import Any

USER_AGENT = "datamesh-sdk/0.3.1 (Python)"


def safe_urlopen(req: Any, timeout: int = 2) -> Any:
    """``urlopen`` that tolerates the legacy no-timeout signature (TypeError) and enforces OE6 redirects."""
    target = req.full_url if isinstance(req, urllib.request.Request) else str(req)
    parsed = urllib.parse.urlparse(target)
    if parsed.scheme and parsed.scheme not in ("http", "https"):
        raise ValueError(f"OE6-INVALID-SCHEME: unsupported URL scheme '{parsed.scheme}'")
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except TypeError:
        return urllib.request.urlopen(req)


def fetch_text(url: str, timeout: int = 2, user_agent: str = USER_AGENT) -> str:
    """Reads text from a ``file://`` path, an http(s) URL, or a local path."""
    if url.startswith("file://"):
        with open(url[7:], "r", encoding="utf-8") as f:
            return f.read()
    if url.startswith(("http://", "https://")):
        req = urllib.request.Request(url, headers={"User-Agent": user_agent})
        with safe_urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme and len(parsed.scheme) > 1:
        raise ValueError(f"OE6-INVALID-SCHEME: unsupported URL scheme '{parsed.scheme}'")
    with open(url, "r", encoding="utf-8") as f:
        return f.read()
