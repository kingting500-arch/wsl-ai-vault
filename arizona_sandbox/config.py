from __future__ import annotations

import ipaddress
import json
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bind_host: str = "127.0.0.1"
    port: int = Field(default=18100, ge=1024, le=65535)
    allowed_clients: list[str] = ["127.0.0.1/32", "::1/128"]
    exchange_mode: str = "local-test"
    io_root: Path
    state_root: Path
    token_file: Path
    registry_file: Path
    comfy_url: str = "http://127.0.0.1:8188"
    comfy_input: Path
    comfy_output: Path
    comfy_root: Path | None = None
    comfy_python: Path | None = None
    comfy_start_timeout: int = Field(default=90, ge=10, le=300)
    comfy_reserve_vram_gb: float = Field(default=3.5, ge=0.0, le=12.0)
    comfy_vram_headroom_gb: float = Field(default=1.5, ge=0.0, le=8.0)
    comfy_idle_stop_seconds: int = Field(default=300, ge=0, le=3600)
    comfy_recover_on_timeout: bool = True
    blender_executable: Path
    max_body_bytes: int = Field(default=512_000, ge=1024, le=8_000_000)
    max_jobs: int = Field(default=4, ge=1, le=32)
    max_file_bytes: int = Field(default=2_147_483_648, ge=1)
    job_timeout: int = Field(default=900, ge=30, le=7200)
    openai_secret_file: Path | None = None
    openai_proxy_token_file: Path | None = None
    openai_max_body_bytes: int = Field(default=33_554_432, ge=1024, le=100_000_000)
    openai_upstream_url: str = "https://api.openai.com"
    tripo_secret_file: Path | None = None
    tripo_proxy_token_file: Path | None = None
    tripo_max_body_bytes: int = Field(default=33_554_432, ge=1024, le=100_000_000)
    tripo_upstream_url: str = "https://openapi.tripo3d.ai"
    gemini_secret_file: Path | None = None
    gemini_proxy_token_file: Path | None = None
    gemini_max_body_bytes: int = Field(default=67_108_864, ge=1024, le=104_857_600)
    gemini_upstream_url: str = "https://generativelanguage.googleapis.com"

    @field_validator("openai_upstream_url")
    @classmethod
    def allowed_openai_upstream(cls, value: str) -> str:
        url = urlsplit(value)
        if url.username or url.password or url.query or url.fragment or url.path not in ("", "/"):
            raise ValueError("Invalid OpenAI upstream URL")
        if url.scheme == "https" and url.hostname == "api.openai.com" and url.port in (None, 443):
            return value.rstrip("/")
        if url.scheme == "http" and url.hostname == "127.0.0.1":
            return value.rstrip("/")
        raise ValueError("OpenAI upstream must be https://api.openai.com or loopback test server")

    @field_validator("tripo_upstream_url")
    @classmethod
    def allowed_tripo_upstream(cls, value: str) -> str:
        url = urlsplit(value)
        if url.username or url.password or url.query or url.fragment or url.path not in ("", "/"):
            raise ValueError("Invalid Tripo upstream URL")
        if url.scheme == "https" and url.hostname == "openapi.tripo3d.ai" and url.port in (None, 443):
            return value.rstrip("/")
        if url.scheme == "http" and url.hostname == "127.0.0.1":
            return value.rstrip("/")
        raise ValueError("Tripo upstream must be https://openapi.tripo3d.ai or loopback test server")

    @field_validator("gemini_upstream_url")
    @classmethod
    def allowed_gemini_upstream(cls, value: str) -> str:
        url = urlsplit(value)
        if url.username or url.password or url.query or url.fragment or url.path not in ("", "/"):
            raise ValueError("Invalid Gemini upstream URL")
        if url.scheme == "https" and url.hostname == "generativelanguage.googleapis.com" and url.port in (None, 443):
            return value.rstrip("/")
        if url.scheme == "http" and url.hostname == "127.0.0.1":
            return value.rstrip("/")
        raise ValueError("Gemini upstream must be https://generativelanguage.googleapis.com or loopback test server")

    @field_validator("comfy_url")
    @classmethod
    def local_upstream(cls, value: str) -> str:
        url = urlsplit(value)
        if (url.scheme != "http" or url.hostname != "127.0.0.1" or url.username
                or url.password or url.query or url.fragment or url.path not in ("", "/")):
            raise ValueError("The upstream must be a literal host loopback HTTP address")
        return value.rstrip("/")

    @field_validator("bind_host")
    @classmethod
    def explicit_binding(cls, value: str) -> str:
        ip = ipaddress.ip_address(value)
        if ip.is_unspecified or not (ip.is_loopback or ip.is_private):
            raise ValueError("Bind only to a specific local or WSL adapter address")
        return value

    @field_validator("allowed_clients")
    @classmethod
    def narrow_clients(cls, value: list[str]) -> list[str]:
        for item in value:
            network = ipaddress.ip_network(item)
            if network.prefixlen < (24 if network.version == 4 else 128):
                raise ValueError("Client allowlist must use /24 or narrower networks")
        if not value:
            raise ValueError("A client allowlist is required")
        return value

    @field_validator("exchange_mode")
    @classmethod
    def mode(cls, value: str) -> str:
        if value not in {"local-test", "wsl"}:
            raise ValueError("Invalid exchange mode")
        return value

    def prepare(self) -> None:
        if self.exchange_mode == "wsl" and str(self.io_root).lower().rstrip("\\/") != (
            "\\\\wsl.localhost\\claude-az\\home\\dev\\workspace\\io"
        ):
            raise ValueError("WSL mode requires the dedicated distro exchange directory")
        for folder in (self.state_root, self.state_root / "jobs",
                       self.io_root, self.io_root / "inbox", self.io_root / "outbox"):
            folder.mkdir(parents=True, exist_ok=True)
        if len(self.token_file.read_text(encoding="ascii").strip()) < 48:
            raise ValueError("Bridge token must contain at least 48 random characters")


def load_settings(path: str | Path) -> Settings:
    return Settings.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))
