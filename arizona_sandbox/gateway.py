from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import secrets
from contextlib import asynccontextmanager

from urllib.parse import parse_qs

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .adapters import Adapters
from .config import Settings, load_settings
from .gemini_proxy import GeminiProxy
from .jobs import JobQueue
from .openai_proxy import OpenAIProxy
from .security import BridgeError
from .tripo_proxy import TripoProxy


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    template: str = Field(min_length=1, max_length=80, pattern=r"^[a-z0-9_-]+$")
    parameters: dict = Field(default_factory=dict)
    input_files: dict[str, str] = Field(default_factory=dict)


class WorkflowRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workflow: dict


class BoundaryMiddleware:
    def __init__(
        self,
        app,
        settings: Settings,
        token: str,
        openai_token: str | None = None,
        tripo_token: str | None = None,
        gemini_token: str | None = None,
    ):
        self.app, self.settings, self.token = app, settings, token
        self.openai_token = openai_token.encode("ascii") if openai_token else None
        self.tripo_token = tripo_token.encode("ascii") if tripo_token else None
        self.gemini_token = gemini_token.encode("ascii") if gemini_token else None
        self.clients = [ipaddress.ip_network(item) for item in settings.allowed_clients]

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def reject(code, status):
            await JSONResponse({"error": code}, status_code=status)(scope, receive, send)

        try:
            peer = ipaddress.ip_address(scope["client"][0])
        except (ValueError, TypeError):
            return await reject("client_not_allowed", 403)
        if not any(peer in item for item in self.clients):
            return await reject("client_not_allowed", 403)
        if any(k.lower() == b"origin" for k, _ in scope["headers"]):
            return await reject("browser_origin_not_allowed", 403)

        path = scope.get("path", "")
        raw_path = scope.get("raw_path") or path.encode("ascii", errors="ignore")
        is_openai = path.startswith("/openai/")
        is_tripo = path.startswith("/tripo/")
        is_gemini = path.startswith("/gemini/")
        if is_openai or is_tripo or is_gemini:
            lower_raw = raw_path.lower()
            if any(bad in lower_raw for bad in (b"..", b"%2e", b"%2f", b"%5c", b"\\", b"//")):
                await JSONResponse(
                    {"error": {"message": "Endpoint disabled by proxy policy.",
                               "type": "proxy_policy_error", "code": "endpoint_not_allowed"}},
                    status_code=403,
                )(scope, receive, send)
                return
            if is_gemini:
                proxy_token = self.gemini_token
                proxy_name = "Gemini"
            elif is_openai:
                proxy_token = self.openai_token
                proxy_name = "OpenAI"
            else:
                proxy_token = self.tripo_token
                proxy_name = "Tripo"
            if not proxy_token:
                await JSONResponse(
                    {"error": {"message": f"{proxy_name} proxy not configured.",
                               "type": "proxy_error", "code": "proxy_not_configured"}},
                    status_code=503,
                )(scope, receive, send)
                return
            if is_gemini:
                goog_vals = [v for k, v in scope["headers"] if k.lower() == b"x-goog-api-key"]
                auth_vals = [v for k, v in scope["headers"] if k.lower() == b"authorization"]
                qs = (scope.get("query_string") or b"").decode("ascii", errors="ignore")
                q_vals = [v.encode("ascii", errors="ignore") for v in parse_qs(qs, keep_blank_values=True).get("key", [])]
                candidates: list[bytes] = []
                invalid = len(goog_vals) > 1 or len(auth_vals) > 1 or len(q_vals) > 1
                if not invalid:
                    if goog_vals:
                        candidates.append(goog_vals[0])
                    if auth_vals:
                        if auth_vals[0].startswith(b"Bearer "):
                            candidates.append(auth_vals[0][7:])
                        else:
                            invalid = True
                    if q_vals:
                        candidates.append(q_vals[0])
                if invalid or not candidates or not all(secrets.compare_digest(c, proxy_token) for c in candidates):
                    await JSONResponse(
                        {"error": {"message": "Invalid proxy API key.",
                                   "type": "authentication_error", "code": "invalid_api_key"}},
                        status_code=401,
                    )(scope, receive, send)
                    return
                max_bytes = self.settings.gemini_max_body_bytes
            else:
                auth_vals = [v for k, v in scope["headers"] if k.lower() == b"authorization"]
                expected = b"Bearer " + proxy_token
                if len(auth_vals) != 1 or not secrets.compare_digest(auth_vals[0], expected):
                    await JSONResponse(
                        {"error": {"message": "Invalid proxy API key.",
                                   "type": "authentication_error", "code": "invalid_api_key"}},
                        status_code=401,
                    )(scope, receive, send)
                    return
                max_bytes = self.settings.openai_max_body_bytes if is_openai else self.settings.tripo_max_body_bytes
        else:
            # Raw header checks prevent ambiguous duplicated credentials.
            values = [v for k, v in scope["headers"] if k.lower() == b"x-bridge-token"]
            if len(values) != 1 or not secrets.compare_digest(values[0], self.token.encode("ascii")):
                return await reject("authentication_required", 401)
            max_bytes = self.settings.max_body_bytes

        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > max_bytes:
                return await reject("request_too_large", 413)
            if not message.get("more_body", False):
                break
        sent = False

        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        return await self.app(scope, replay, send)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings(os.environ["SANDBOX_CONFIG"])
    settings.prepare()
    adapters = Adapters(settings)

    openai_token: str | None = None
    openai_proxy: OpenAIProxy | None = None
    if (
        settings.openai_secret_file
        and settings.openai_proxy_token_file
        and settings.openai_secret_file.exists()
        and settings.openai_proxy_token_file.exists()
    ):
        cand = settings.openai_proxy_token_file.read_text(encoding="ascii").strip()
        if len(cand) >= 48:
            openai_token = cand
            openai_proxy = OpenAIProxy(settings.openai_secret_file, settings.openai_upstream_url)

    tripo_token: str | None = None
    tripo_proxy: TripoProxy | None = None
    if (
        settings.tripo_secret_file
        and settings.tripo_proxy_token_file
        and settings.tripo_secret_file.exists()
        and settings.tripo_proxy_token_file.exists()
    ):
        cand = settings.tripo_proxy_token_file.read_text(encoding="ascii").strip()
        if len(cand) >= 48:
            tripo_token = cand
            tripo_proxy = TripoProxy(settings.tripo_secret_file, settings.tripo_upstream_url)

    gemini_token: str | None = None
    gemini_proxy: GeminiProxy | None = None
    if (
        settings.gemini_secret_file
        and settings.gemini_proxy_token_file
        and settings.gemini_secret_file.exists()
        and settings.gemini_proxy_token_file.exists()
    ):
        cand = settings.gemini_proxy_token_file.read_text(encoding="ascii").strip()
        if len(cand) >= 48:
            gemini_token = cand
            gemini_proxy = GeminiProxy(
                settings.gemini_secret_file,
                settings.gemini_upstream_url,
                proxy_token=gemini_token,
            )

    @asynccontextmanager
    async def lifespan(app):
        app.state.jobs = JobQueue(settings.state_root, settings.max_jobs)
        adapters.has_queued_jobs = app.state.jobs.has_pending
        adapters.comfy_service.has_active_jobs = lambda: bool(app.state.jobs.tasks)
        yield
        adapters.comfy_service.cancel_idle_stop()
        await app.state.jobs.close()
        if openai_proxy is not None:
            await openai_proxy.close()
        if tripo_proxy is not None:
            await tripo_proxy.close()
        if gemini_proxy is not None:
            await gemini_proxy.close()

    app = FastAPI(title="Local GPU Bridge", version="0.1.0", docs_url=None, redoc_url=None,
                  openapi_url=None, lifespan=lifespan)
    app.add_middleware(BoundaryMiddleware, settings=settings,
                       token=settings.token_file.read_text(encoding="ascii").strip(),
                       openai_token=openai_token,
                       tripo_token=tripo_token,
                       gemini_token=gemini_token)
    app.state.adapters = adapters
    app.state.openai_proxy = openai_proxy
    app.state.tripo_proxy = tripo_proxy
    app.state.gemini_proxy = gemini_proxy

    @app.exception_handler(BridgeError)
    async def bridge_error(request, error):
        return JSONResponse({"error": error.code}, status_code=error.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        # Pydantic's default validation payload echoes input; return a fixed code instead.
        return JSONResponse({"error": "invalid_request"}, status_code=422)

    @app.exception_handler(Exception)
    async def unknown_error(request, error):
        return JSONResponse({"error": "internal_bridge_error"}, status_code=500)

    @app.get("/v1/health")
    def health():
        return adapters.health()

    @app.get("/v1/catalog")
    def catalog():
        # Keep host-only target node fields and paths out of the public catalog.
        catalog = adapters.catalog()
        for entries in catalog.values():
            for entry in entries:
                entry["parameters"] = {
                    name: {k: v for k, v in spec.items() if k != "target"}
                    for name, spec in entry["parameters"].items()
                }
        return catalog

    @app.post("/v1/comfyui/release")
    async def release(request: Request):
        jobs = request.app.state.jobs
        if jobs.tasks:
            raise BridgeError("gpu_jobs_active", 409)
        async with jobs.lock:
            result = await asyncio.to_thread(adapters.comfy_service.release_idle, True, True)
        if result["status"] == "busy":
            raise BridgeError("comfyui_busy_with_existing_job", 409)
        return result

    @app.get("/v1/comfyui/workflow-catalog")
    def workflow_catalog():
        return adapters.dynamic.catalog()

    @app.post("/v1/comfyui/workflow", status_code=202)
    async def dynamic_workflow(body: WorkflowRequest, request: Request):
        adapters.dynamic.validate(body.workflow)
        return request.app.state.jobs.submit("comfyui_dynamic", lambda key: adapters.dynamic_comfy(key, body.workflow))

    @app.get("/v1/jobs/{job_id}")
    def job(job_id: str, request: Request):
        return request.app.state.jobs.get(job_id)

    def enqueue(kind: str, body: RunRequest, request: Request):
        adapters.check_request(kind, body.template, body.parameters, body.input_files)
        operation = getattr(adapters, kind)
        return request.app.state.jobs.submit(
            kind, lambda key: operation(key, body.template, body.parameters, body.input_files))

    @app.post("/v1/comfyui/run", status_code=202)
    async def comfy(body: RunRequest, request: Request):
        return enqueue("comfyui", body, request)

    @app.post("/v1/minimax/infer", status_code=202)
    async def minimax(body: RunRequest, request: Request):
        if not body.template.startswith("minimax_h3_"):
            raise BridgeError("minimax_video_template_required")
        return enqueue("comfyui", body, request)

    @app.post("/v1/blender/exec", status_code=202)
    async def blender(body: RunRequest, request: Request):
        return enqueue("blender", body, request)

    @app.api_route("/openai/v1/{subpath:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def openai_forward(subpath: str, request: Request):
        proxy = request.app.state.openai_proxy
        if proxy is None:
            return JSONResponse(
                {"error": {"message": "OpenAI proxy not configured.",
                           "type": "proxy_error", "code": "proxy_not_configured"}},
                status_code=503,
            )
        return await proxy.forward(request, subpath)

    @app.api_route("/tripo/v3/{subpath:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def tripo_forward(subpath: str, request: Request):
        proxy = request.app.state.tripo_proxy
        if proxy is None:
            return JSONResponse(
                {"error": {"message": "Tripo proxy not configured.",
                           "type": "proxy_error", "code": "proxy_not_configured"}},
                status_code=503,
            )
        return await proxy.forward(request, subpath)

    @app.api_route("/gemini/{subpath:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def gemini_forward(subpath: str, request: Request):
        proxy = request.app.state.gemini_proxy
        if proxy is None:
            return JSONResponse(
                {"error": {"message": "Gemini proxy not configured.",
                           "type": "proxy_error", "code": "proxy_not_configured"}},
                status_code=503,
            )
        return await proxy.forward(request, subpath)

    return app
