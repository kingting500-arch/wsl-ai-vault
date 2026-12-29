from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

# Default-deny whitelist of safe OpenAI business endpoints (path after /openai/v1/).
# Explicitly excludes /me, /organization/*, /dashboard/*, /files*, /batches*,
# /fine_tuning*, /vector_stores*, /assistants*, /threads*, /realtime*, etc.
ALLOWED_ROUTES: list[tuple[str, re.Pattern[str]]] = [
    ("GET", re.compile(r"^models$")),
    ("GET", re.compile(r"^models/(?!ft:)[A-Za-z0-9._:-]{1,128}$")),
    ("POST", re.compile(r"^chat/completions$")),
    ("POST", re.compile(r"^responses$")),
    ("GET", re.compile(r"^responses/[A-Za-z0-9_-]{1,128}$")),
    ("POST", re.compile(r"^responses/[A-Za-z0-9_-]{1,128}/cancel$")),
    ("DELETE", re.compile(r"^responses/[A-Za-z0-9_-]{1,128}$")),
    ("GET", re.compile(r"^responses/[A-Za-z0-9_-]{1,128}/input_items$")),
    ("POST", re.compile(r"^embeddings$")),
    ("POST", re.compile(r"^images/(generations|edits|variations)$")),
    ("POST", re.compile(r"^audio/(speech|transcriptions|translations)$")),
    ("POST", re.compile(r"^moderations$")),
    ("POST", re.compile(r"^videos$")),
    ("GET", re.compile(r"^videos/[A-Za-z0-9_-]{1,128}(/content)?$")),
]

# Strict allowlist of upstream response headers forwarded to the sandbox.
# Strips openai-organization, openai-project, openai-version, x-request-id,
# cf-ray, set-cookie, server, and all x-openai-* headers.
SAFE_RESPONSE_HEADERS = frozenset({
    "content-type",
    "cache-control",
    "retry-after",
    "x-ratelimit-limit-requests",
    "x-ratelimit-limit-tokens",
    "x-ratelimit-remaining-requests",
    "x-ratelimit-remaining-tokens",
    "x-ratelimit-reset-requests",
    "x-ratelimit-reset-tokens",
})

SAFE_REQUEST_HEADERS = frozenset({
    "content-type",
    "accept",
    "openai-beta",
})

ALLOWED_MODEL_OWNERS = frozenset({
    "openai",
    "openai-internal",
    "system",
    "openai-dev",
})

_IDENTITY_PATTERNS = [
    re.compile(r"sk-(?:proj|svcacct|admin|live|test|none)?-?[A-Za-z0-9_-]{16,}"),
    re.compile(r"\borg-[A-Za-z0-9]{8,}\b"),
    re.compile(r"\bproj_[A-Za-z0-9]{8,}\b"),
    re.compile(r"\buser-[A-Za-z0-9]{8,}\b"),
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


def filter_models_payload(data: bytes) -> bytes:
    try:
        payload: Any = json.loads(data.decode("utf-8"))
    except Exception:
        return data
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        return data
    filtered = []
    for item in payload["data"]:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("id", ""))
        owner = str(item.get("owned_by", ""))
        if model_id.startswith("ft:"):
            continue
        if owner and owner not in ALLOWED_MODEL_OWNERS:
            continue
        filtered.append(item)
    payload["data"] = filtered
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


class OpenAIProxy:
    def __init__(self, secret_file: Path, upstream_url: str = "https://api.openai.com"):
        self.secret_file = secret_file
        self.upstream_url = upstream_url.rstrip("/")
        self._cached_mtime: float = -1.0
        self._cached_key: str = ""
        self._client = httpx.AsyncClient(
            base_url=self.upstream_url,
            timeout=httpx.Timeout(connect=15.0, read=300.0, write=120.0, pool=15.0),
            follow_redirects=False,
            trust_env=True,
        )

    def _load_key(self) -> str:
        stat = self.secret_file.stat()
        if stat.st_mtime != self._cached_mtime or not self._cached_key:
            raw = json.loads(self.secret_file.read_text(encoding="utf-8"))
            key = str(raw.get("api_key", "")).strip()
            if not key:
                raise RuntimeError("openai_secret_missing")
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
                        "message": "Proxy credentials not configured.",
                        "type": "proxy_error",
                        "code": "proxy_not_configured",
                    }
                },
                status_code=503,
            )

        out_headers: dict[str, str] = {
            "Authorization": f"Bearer {real_key}",
            "Accept-Encoding": "identity",
            "User-Agent": "openai-python/1.0",
        }
        for k, v in request.headers.items():
            kl = k.lower()
            if kl in SAFE_REQUEST_HEADERS:
                out_headers[k] = v

        body = await request.body()
        query = request.url.query
        target = f"/v1/{clean_subpath}" + (f"?{query}" if query else "")

        try:
            upstream_req = self._client.build_request(
                method=request.method,
                url=target,
                headers=out_headers,
                content=body if body else None,
            )
            upstream_resp = await self._client.send(upstream_req, stream=True)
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
        content_type = upstream_resp.headers.get("content-type", "").lower()

        # Stream SSE events or binary media directly with stripped headers.
        if upstream_resp.status_code < 400 and (
            "text/event-stream" in content_type
            or content_type.startswith(("audio/", "image/", "video/", "application/octet-stream"))
        ):
            async def stream_chunks():
                try:
                    async for chunk in upstream_resp.aiter_bytes():
                        yield chunk
                finally:
                    await upstream_resp.aclose()

            return StreamingResponse(
                stream_chunks(),
                status_code=upstream_resp.status_code,
                headers=resp_headers,
            )

        try:
            payload = await upstream_resp.aread()
        finally:
            await upstream_resp.aclose()

        if upstream_resp.status_code == 200 and request.method.upper() == "GET" and clean_subpath == "models":
            payload = filter_models_payload(payload)
        elif upstream_resp.status_code >= 400:
            text = payload.decode("utf-8", errors="replace")
            payload = scrub_text(text, real_key).encode("utf-8")
        elif real_key.encode("utf-8") in payload:
            payload = payload.replace(real_key.encode("utf-8"), b"[redacted]")

        return Response(
            content=payload,
            status_code=upstream_resp.status_code,
            headers=resp_headers,
        )
