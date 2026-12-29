from __future__ import annotations

import hashlib
import os
import re
import stat
from pathlib import Path


class BridgeError(Exception):
    """Only fixed, public error codes cross the bridge."""

    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status


def safe_relative(name: str) -> str:
    # No drives, UNC, ADS, alternate separators, URL encodings or reserved devices.
    if not isinstance(name, str) or len(name) > 240 or not name:
        raise BridgeError("invalid_relative_path")
    parts = name.split("/")
    for part in parts:
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,100}", part):
            raise BridgeError("invalid_relative_path")
        if part.endswith((".", " ")) or part.split(".")[0].upper() in {
            "CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(10)),
            *(f"LPT{i}" for i in range(10)),
        }:
            raise BridgeError("invalid_relative_path")
    return "/".join(parts)


def confined(root: Path, name: str, *, exists: bool = False) -> Path:
    name = safe_relative(name)
    base = root.resolve(strict=True)
    current = base
    for part in name.split("/"):
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            raise BridgeError("unreadable_exchange_path") from None
        if stat.S_ISLNK(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise BridgeError("linked_path_forbidden")
    try:
        resolved = current.resolve(strict=exists)
    except OSError:
        raise BridgeError("input_not_accessible") from None
    if not resolved.is_relative_to(base):
        raise BridgeError("path_outside_exchange")
    if exists and not resolved.is_file():
        raise BridgeError("input_not_regular_file")
    return resolved


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def publish_file(source: Path, outbox: Path, job_id: str, index: int) -> dict:
    # Only server-assigned names are written back; never overwrite an existing artifact.
    suffix = source.suffix.lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,8}", suffix):
        raise BridgeError("unsupported_output_extension", 502)
    name = safe_relative(f"{job_id}/{index:03d}{suffix}")
    target = confined(outbox, name)
    target.parent.mkdir(exist_ok=True)
    target = confined(outbox, name)
    digest = hashlib.sha256()
    size = 0
    created = False
    try:
        with source.open("rb") as incoming, target.open("xb") as outgoing:
            created = True
            for block in iter(lambda: incoming.read(1024 * 1024), b""):
                outgoing.write(block)
                digest.update(block)
                size += len(block)
            outgoing.flush()
            os.fsync(outgoing.fileno())
    except Exception:
        if created and target.exists():
            target.unlink()
        raise
    return {"relative_path": f"outbox/{name}", "bytes": size, "sha256": digest.hexdigest()}
