from __future__ import annotations

import json
import re
from pathlib import Path

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse, Response

# Default-deny whitelist of safe Tripo OpenAPI v3 endpoints (path after /tripo/v3/).
# Explicitly excludes /account/usage, /account/profile, /billing/*, /api-keys*, etc.
ALLOWED_ROUTES: list[tuple[str, re.Pattern[str]]] = [
    ("GET", re.compile(r"^account/balance$")),
    ("POST", re.compile(r"^files$")),
    ("POST", re.compile(r"^files/presign$")),
    (
        "POST",
        re.compile(
            r"^generation/(text-to-model|image-to-model|multiview-to-model|image-to-multiview|image-to-splat|text-to-image|image-to-image)$"
        ),
    ),
    ("POST", re.compile(r"^models/(refine|texture|stylize|convert|import)$")),
    ("POST", re.compile(r"^animations/(rig-check|rig|retarget)$")),
    ("POST", re.compile(r"^mesh/(segment|complete|decimate)$")),
    ("GET", re.compile(r"^tasks/[A-Za-z0-9_-]{1,128}$")),
    ("POST", re.compile(r"^tasks/list$")),
]

# Strict allowlist of upstream response headers forwarded to the sandbox.
# Strips cf-ray, x-request-id, x-trace-id, set-cookie, server, etc.
SAFE_RESPONSE_HEADERS = frozenset({
    "content-type",
    "cache-control",
    "retry-after",
    "x-ratelimit-limit",
    "x-ratelimit-remaining",
    "x-ratelimit-reset",
})

SAFE_REQUEST_HEADERS = frozenset({
    "content-type",
    "accept",
})

_IDENTITY_PATTERNS = [
    re.compile(r"\btsk_[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\btcli_[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
]


def is_allowed_route(method: str, subpath: str) -> bool:
    if not subpath or "\\" in subpath or "//" in subpath or ".." in subpath:
        return False
    lower = subpath.lower()
    if "%2e" in lower or "%2f" in lower or "%5c" in lower:
        return False
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in subpath):
        return False
    clean = subpath.lstrip("/")
    m = method.upper()
    return any(route_method == m and pattern.fullmatch(clean) for route_method, pattern in ALLOWED_ROUTES)


def scrub_text(text: str, real_key: str) -> str:
    cleaned = text.replace(real_key, "[redacted]") if real_key else text
    for pattern in _IDENTITY_PATTERNS:
        cleaned = pattern.sub("[redacted]", cleaned)
    return cleaned


class TripoProxy:
    def __init__(self, secret_file: Path, upstream_url: str = "https://openapi.tripo3d.ai"):
        self.secret_file = secret_file
        self.upstream_url = upstream_url.rstrip("/")
        self._cached_mtime: float = -1.0
        self._cached_key: str = ""
        self._client = httpx.AsyncClient(
            base_url=self.upstream_url,
            timeout=httpx.Timeout(connect=15.0, read=180.0, write=120.0, pool=15.0),
            follow_redirects=False,
            trust_env=True,
        )

    def _load_key(self) -> str:
        stat = self.secret_file.stat()
        if stat.st_mtime != self._cached_mtime or not self._cached_key:
            raw = json.loads(self.secret_file.read_text(encoding="utf-8"))
            key = str(raw.get("api_key", "")).strip()
            if not key:
                raise RuntimeError("tripo_secret_missing")
            self._cached_key = key
            self._cached_mtime = stat.st_mtime
        return self._cached_key

    async def close(self) -> None:
        await self._client.aclose()

    def _safe_response_headers(self, upstream_headers: httpx.Headers) -> dict[str, str]:
        return {
            k.lower(): v
            for k, v in upstream_headers.items()
            if k.lower() in SAFE_RESPONSE_HEADERS
        }

    async def forward(self, request: Request, subpath: str) -> Response:
        clean_subpath = subpath.lstrip("/")
        if not is_allowed_route(request.method, clean_subpath):
            return JSONResponse(
                {
                    "error": {
                        "message": "Endpoint disabled by proxy policy.",
                        "type": "proxy_policy_error",
                        "code": "endpoint_not_allowed",
                    }
                },
                status_code=403,
            )

        try:
            real_key = self._load_key()
        except Exception:
            return JSONResponse(
                {
                    "error": {
                        "message": "Tripo proxy credentials not configured.",
                        "type": "proxy_error",
                        "code": "proxy_not_configured",
                    }
                },
                status_code=503,
            )

        out_headers: dict[str, str] = {
            "Authorization": f"Bearer {real_key}",
            "Accept-Encoding": "identity",
            "User-Agent": "tripo-client/3.0",
        }
        for k, v in request.headers.items():
            kl = k.lower()
            if kl in SAFE_REQUEST_HEADERS:
                out_headers[k] = v

        body = await request.body()
        query = request.url.query
        target = f"/v3/{clean_subpath}" + (f"?{query}" if query else "")

        try:
            upstream_req = self._client.build_request(
                method=request.method,
                url=target,
                headers=out_headers,
                content=body if body else None,
            )
            upstream_resp = await self._client.send(upstream_req)
        except httpx.TimeoutException:
            return JSONResponse(
                {
                    "error": {
                        "message": "Upstream request timed out.",
                        "type": "proxy_error",
                        "code": "upstream_timeout",
                    }
                },
                status_code=504,
            )
        except Exception:
            return JSONResponse(
                {
                    "error": {
                        "message": "Upstream service unavailable.",
                        "type": "proxy_error",
                        "code": "upstream_unavailable",
                    }
                },
                status_code=502,
            )

        resp_headers = self._safe_response_headers(upstream_resp.headers)
        payload = upstream_resp.content

        if upstream_resp.status_code >= 400:
            text = payload.decode("utf-8", errors="replace")
            payload = scrub_text(text, real_key).encode("utf-8")
        elif real_key.encode("utf-8") in payload:
            payload = payload.replace(real_key.encode("utf-8"), b"[redacted]")

        return Response(
            content=payload,
            status_code=upstream_resp.status_code,
            headers=resp_headers,
        )
