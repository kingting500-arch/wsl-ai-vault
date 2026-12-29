from __future__ import annotations

import hashlib
import json
import re
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

# Default-deny whitelist of safe Gemini API endpoints (path after /gemini/).
# Explicitly excludes account-wide listings (GET files, GET batches, GET operations),
# tunedModels, cachedContents, corpora, permissions, billing, and IAM endpoints.
ALLOWED_ROUTES: list[tuple[str, re.Pattern[str]]] = [
    ("GET", re.compile(r"^(v1|v1beta)/models$")),
    ("GET", re.compile(r"^(v1|v1beta)/models/[A-Za-z0-9._-]{1,128}$")),
    (
        "POST",
        re.compile(
            r"^(v1|v1beta)/models/[A-Za-z0-9._-]{1,128}:"
            r"(generateContent|streamGenerateContent|batchGenerateContent|"
            r"asyncBatchEmbedContent|embedContent|batchEmbedContents|"
            r"countTokens|predict|predictLongRunning)$"
        ),
    ),
    ("POST", re.compile(r"^(v1|v1beta)/interactions$")),
    ("GET", re.compile(r"^(v1|v1beta)/interactions/[A-Za-z0-9._-]{1,128}$")),
    ("POST", re.compile(r"^(v1|v1beta)/interactions/[A-Za-z0-9._-]{1,128}/cancel$")),
    ("DELETE", re.compile(r"^(v1|v1beta)/interactions/[A-Za-z0-9._-]{1,128}$")),
    ("POST", re.compile(r"^v1beta/decisions$")),
    ("POST", re.compile(r"^upload/(v1|v1beta)/files$")),
    ("PUT", re.compile(r"^upload/(v1|v1beta)/files$")),
    ("GET", re.compile(r"^(v1|v1beta)/files/[A-Za-z0-9._-]{1,128}$")),
    ("DELETE", re.compile(r"^(v1|v1beta)/files/[A-Za-z0-9._-]{1,128}$")),
    ("GET", re.compile(r"^download/(v1|v1beta)/files/[A-Za-z0-9._-]{1,128}:download$")),
    ("GET", re.compile(r"^(v1|v1beta)/batches/[A-Za-z0-9._-]{1,128}$")),
    ("POST", re.compile(r"^(v1|v1beta)/batches/[A-Za-z0-9._-]{1,128}:cancel$")),
    ("DELETE", re.compile(r"^(v1|v1beta)/batches/[A-Za-z0-9._-]{1,128}$")),
    ("GET", re.compile(r"^(v1|v1beta)/operations/[A-Za-z0-9._-]{1,128}$")),
    ("GET", re.compile(r"^(v1|v1beta)/models/[A-Za-z0-9._-]{1,128}/operations/[A-Za-z0-9._-]{1,128}$")),
]

# Strict allowlist of upstream response headers forwarded to the sandbox.
# Strips server, alt-svc, set-cookie, trace/debug headers, and internal uploader IDs.
SAFE_RESPONSE_HEADERS = frozenset({
    "content-type",
    "cache-control",
    "retry-after",
    "content-disposition",
    "x-goog-upload-status",
    "x-goog-upload-chunk-granularity",
    "x-goog-upload-size-received",
})

SAFE_REQUEST_HEADERS = frozenset({
    "content-type",
    "accept",
    "api-revision",
    "x-goog-upload-protocol",
    "x-goog-upload-command",
    "x-goog-upload-header-content-length",
    "x-goog-upload-header-content-type",
    "x-goog-upload-offset",
})

_IDENTITY_PATTERNS = [
    re.compile(r"\bAIza[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bAQ\.[A-Za-z0-9._-]{20,}\b"),
    re.compile(r"\bprojects/\d+\b"),
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
]

_RESOURCE_PATH_RE = re.compile(
    r"^(?:download/)?(?:v1|v1beta)/(?:models/[A-Za-z0-9._-]+/)?"
    r"(files|batches|interactions|operations)/([A-Za-z0-9._-]{1,128})(?::download|/cancel)?$"
)
_BODY_RESOURCE_RE = re.compile(r"\b(files|batches|operations)/([A-Za-z0-9._-]{1,128})\b")
_QUOTA_ERROR_RE = re.compile(
    r"resource_exhausted|quota|rate[_\s-]?limit|too many requests|billing|"
    r"credits|exceeded|api[_\s-]?key[_\s-]?(?:invalid|expired|not valid|disabled)",
    re.IGNORECASE,
)

DEFAULT_COOLDOWN_SECONDS = 120.0
MAX_AFFINITY_ENTRIES = 4096


def _key_fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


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


def scrub_text(text: str, real_keys: str | list[str]) -> str:
    keys = [real_keys] if isinstance(real_keys, str) else list(real_keys)
    cleaned = text
    for key in keys:
        if key:
            cleaned = cleaned.replace(key, "[redacted]")
    for pattern in _IDENTITY_PATTERNS:
        cleaned = pattern.sub("[redacted]", cleaned)
    return cleaned


def strip_key_query(query: str) -> str:
    if not query:
        return ""
    pairs = [(k, v) for k, v in parse_qsl(query, keep_blank_values=True) if k.lower() != "key"]
    return urlencode(pairs)


def filter_models_payload(data: bytes) -> bytes:
    try:
        payload: Any = json.loads(data.decode("utf-8"))
    except Exception:
        return data
    if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
        return data
    payload["models"] = [
        item for item in payload["models"]
        if isinstance(item, dict) and str(item.get("name", "")).startswith("models/")
    ]
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _is_quota_or_key_error(status_code: int, body_text: str) -> bool:
    if status_code in (429, 402):
        return True
    if status_code in (400, 401, 403) and _QUOTA_ERROR_RE.search(body_text):
        return True
    return False


def _parse_cooldown_seconds(headers: httpx.Headers, default_seconds: float) -> float:
    raw = headers.get("retry-after", "").strip()
    if raw:
        try:
            val = float(raw)
            if val > 0:
                return max(30.0, min(val, 600.0))
        except ValueError:
            pass
    return default_seconds


def _extract_request_resources(method: str, clean_subpath: str, clean_query: str, body: bytes) -> tuple[list[str], bool]:
    """Return (resource_keys, is_lookup_route) for key-affinity routing."""
    resources: list[str] = []
    is_lookup = False

    if clean_query:
        for k, v in parse_qsl(clean_query, keep_blank_values=True):
            if k == "upload_id" and v:
                resources.append(f"upload:{v}")

    m = _RESOURCE_PATH_RE.fullmatch(clean_subpath)
    if m:
        kind, res_id = m.group(1), m.group(2)
        resources.append(f"{kind}/{res_id}")
        if method.upper() in ("GET", "DELETE") or clean_subpath.endswith("/cancel"):
            is_lookup = True

    if body and len(body) <= 2_000_000:
        try:
            text = body.decode("utf-8", errors="ignore")
        except Exception:
            text = ""
        if text:
            if "previous_interaction_id" in text:
                try:
                    parsed = json.loads(text)
                    prev_id = parsed.get("previous_interaction_id") if isinstance(parsed, dict) else None
                    if isinstance(prev_id, str) and prev_id.strip():
                        bare = prev_id.strip().removeprefix("interactions/")
                        resources.append(f"interactions/{bare}")
                except Exception:
                    pass
            for kind, res_id in _BODY_RESOURCE_RE.findall(text):
                ref = f"{kind}/{res_id}"
                if ref not in resources:
                    resources.append(ref)

    return resources, is_lookup


def _extract_response_resources(clean_subpath: str, headers: httpx.Headers, payload: bytes) -> list[str]:
    found: list[str] = []

    upload_url = headers.get("x-goog-upload-url")
    if upload_url:
        qs = urlsplit(upload_url).query
        for k, v in parse_qsl(qs, keep_blank_values=True):
            if k == "upload_id" and v:
                found.append(f"upload:{v}")

    if payload and len(payload) <= 8_000_000:
        content_type = headers.get("content-type", "").lower()
        if "json" in content_type or payload[:1] in (b"{", b"["):
            try:
                data = json.loads(payload.decode("utf-8"))
            except Exception:
                data = None
            if isinstance(data, dict):
                if clean_subpath.endswith("/interactions") or clean_subpath.startswith(("v1/interactions/", "v1beta/interactions/")):
                    inter_id = data.get("id")
                    if isinstance(inter_id, str) and inter_id.strip():
                        bare = inter_id.strip().removeprefix("interactions/")
                        found.append(f"interactions/{bare}")
                # Scan structured JSON strings for files/*, batches/*, operations/*
                def _walk(obj: Any) -> None:
                    if isinstance(obj, dict):
                        for k, v in obj.items():
                            if k == "data" and isinstance(v, str) and len(v) > 256:
                                continue
                            _walk(v)
                    elif isinstance(obj, list):
                        for item in obj:
                            _walk(item)
                    elif isinstance(obj, str) and len(obj) <= 512:
                        for kind, res_id in _BODY_RESOURCE_RE.findall(obj):
                            ref = f"{kind}/{res_id}"
                            if ref not in found:
                                found.append(ref)

                _walk(data)

    return found


class GeminiProxy:
    def __init__(
        self,
        secret_file: Path,
        upstream_url: str = "https://generativelanguage.googleapis.com",
        proxy_token: str = "",
        cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
    ):
        self.secret_file = secret_file
        self.upstream_url = upstream_url.rstrip("/")
        self.proxy_token = proxy_token
        self.cooldown_seconds = cooldown_seconds
        self._cached_mtime: float = -1.0
        self._cached_keys: list[str] = []
        self._cooldown_until: dict[str, float] = {}
        self._resource_affinity: OrderedDict[str, str] = OrderedDict()
        self._client = httpx.AsyncClient(
            base_url=self.upstream_url,
            timeout=httpx.Timeout(connect=15.0, read=300.0, write=180.0, pool=15.0),
            follow_redirects=False,
            trust_env=True,
        )

    def _load_keys(self) -> list[str]:
        stat = self.secret_file.stat()
        if stat.st_mtime != self._cached_mtime or not self._cached_keys:
            raw = json.loads(self.secret_file.read_text(encoding="utf-8"))
            keys: list[str] = []
            raw_list = raw.get("api_keys")
            if isinstance(raw_list, list):
                for item in raw_list:
                    cand = str(item).strip()
                    if cand and cand not in keys:
                        keys.append(cand)
            single = str(raw.get("api_key", "")).strip()
            if single and single not in keys:
                keys.insert(0, single)
            if not keys:
                raise RuntimeError("gemini_secret_missing")
            self._cached_keys = keys
            self._cached_mtime = stat.st_mtime
            valid_fps = {_key_fingerprint(k) for k in keys}
            self._cooldown_until = {
                fp: ts for fp, ts in self._cooldown_until.items() if fp in valid_fps
            }
        return list(self._cached_keys)

    def _record_affinity(self, resource_keys: list[str], key_fp: str) -> None:
        for rk in resource_keys:
            self._resource_affinity[rk] = key_fp
            self._resource_affinity.move_to_end(rk)
        while len(self._resource_affinity) > MAX_AFFINITY_ENTRIES:
            self._resource_affinity.popitem(last=False)

    def _select_key_plan(
        self,
        keys: list[str],
        request_resources: list[str],
        is_lookup: bool,
    ) -> tuple[list[tuple[str, str]], bool]:
        """Return (ordered list of (key, fp), pinned_to_affinity)."""
        now = time.monotonic()
        fp_to_key = {_key_fingerprint(k): k for k in keys}

        pinned_fp: str | None = None
        for rk in request_resources:
            cand_fp = self._resource_affinity.get(rk)
            if cand_fp and cand_fp in fp_to_key:
                self._resource_affinity.move_to_end(rk)
                pinned_fp = cand_fp
                break

        if pinned_fp is not None:
            # Resource belongs to a specific API key/project.
            # Keep pinned key first; for read-only lookups allow fallback just in case.
            pinned_pair = (fp_to_key[pinned_fp], pinned_fp)
            if is_lookup:
                rest = [(k, _key_fingerprint(k)) for k in keys if _key_fingerprint(k) != pinned_fp]
                return [pinned_pair, *rest], True
            return [pinned_pair], True

        ready: list[tuple[str, str]] = []
        cooling: list[tuple[float, str, str]] = []
        for k in keys:
            fp = _key_fingerprint(k)
            until = self._cooldown_until.get(fp, 0.0)
            if until <= now:
                ready.append((k, fp))
            else:
                cooling.append((until, k, fp))
        cooling.sort(key=lambda item: item[0])
        ordered = ready + [(k, fp) for _, k, fp in cooling]
        return ordered, False

    async def close(self) -> None:
        await self._client.aclose()

    def _rewrite_upload_url(self, raw_url: str, request: Request) -> str | None:
        parsed = urlsplit(raw_url)
        upstream = urlsplit(self.upstream_url)
        if parsed.scheme != upstream.scheme or parsed.netloc != upstream.netloc:
            return None
        path = parsed.path.lstrip("/")
        if not is_allowed_route("POST", path):
            return None
        pairs = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k.lower() != "key"]
        if self.proxy_token:
            pairs.append(("key", self.proxy_token))
        base = str(request.base_url).rstrip("/")
        qs = urlencode(pairs)
        return f"{base}/gemini/{path}" + (f"?{qs}" if qs else "")

    def _safe_response_headers(self, upstream_headers: httpx.Headers, request: Request) -> dict[str, str]:
        headers = {
            k.lower(): v
            for k, v in upstream_headers.items()
            if k.lower() in SAFE_RESPONSE_HEADERS
        }
        upload_url = upstream_headers.get("x-goog-upload-url")
        if upload_url:
            rewritten = self._rewrite_upload_url(upload_url, request)
            if rewritten:
                headers["x-goog-upload-url"] = rewritten
        return headers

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
            real_keys = self._load_keys()
        except Exception:
            return JSONResponse(
                {
                    "error": {
                        "message": "Gemini proxy credentials not configured.",
                        "type": "proxy_error",
                        "code": "proxy_not_configured",
                    }
                },
                status_code=503,
            )

        base_headers: dict[str, str] = {
            "Accept-Encoding": "identity",
            "User-Agent": "google-genai/1.0",
        }
        for k, v in request.headers.items():
            kl = k.lower()
            if kl in SAFE_REQUEST_HEADERS:
                base_headers[k] = v

        body = await request.body()
        clean_query = strip_key_query(request.url.query)
        target = f"/{clean_subpath}" + (f"?{clean_query}" if clean_query else "")
        req_resources, is_lookup = _extract_request_resources(
            request.method, clean_subpath, clean_query, body
        )
        key_plan, pinned = self._select_key_plan(real_keys, req_resources, is_lookup)

        last_status = 502
        last_payload = b""
        last_headers: dict[str, str] = {}

        for idx, (real_key, key_fp) in enumerate(key_plan):
            has_next = idx + 1 < len(key_plan)
            out_headers = dict(base_headers)
            out_headers["x-goog-api-key"] = real_key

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

            resp_headers = self._safe_response_headers(upstream_resp.headers, request)
            content_type = upstream_resp.headers.get("content-type", "").lower()

            if upstream_resp.status_code < 400 and (
                "text/event-stream" in content_type
                or content_type.startswith(("audio/", "image/", "video/", "application/octet-stream"))
            ):
                if req_resources:
                    self._record_affinity(req_resources, key_fp)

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

            if upstream_resp.status_code < 400:
                resp_resources = _extract_response_resources(clean_subpath, upstream_resp.headers, payload)
                all_resources = req_resources + [r for r in resp_resources if r not in req_resources]
                if all_resources:
                    self._record_affinity(all_resources, key_fp)

                if (
                    upstream_resp.status_code == 200
                    and request.method.upper() == "GET"
                    and clean_subpath in ("v1/models", "v1beta/models")
                ):
                    payload = filter_models_payload(payload)
                else:
                    for rk in real_keys:
                        rk_bytes = rk.encode("utf-8")
                        if rk_bytes in payload:
                            payload = payload.replace(rk_bytes, b"[redacted]")

                return Response(
                    content=payload,
                    status_code=upstream_resp.status_code,
                    headers=resp_headers,
                )

            err_text = payload.decode("utf-8", errors="replace")
            is_quota_err = _is_quota_or_key_error(upstream_resp.status_code, err_text)
            if is_quota_err:
                cd = _parse_cooldown_seconds(upstream_resp.headers, self.cooldown_seconds)
                self._cooldown_until[key_fp] = time.monotonic() + cd

            should_failover = False
            if has_next:
                if is_quota_err and not pinned:
                    should_failover = True
                elif is_lookup and upstream_resp.status_code in (403, 404):
                    should_failover = True

            if should_failover:
                continue

            last_status = upstream_resp.status_code
            last_payload = scrub_text(err_text, real_keys).encode("utf-8")
            last_headers = resp_headers
            break

        return Response(
            content=last_payload,
            status_code=last_status,
            headers=last_headers,
        )
