from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .security import BridgeError


class JobQueue:
    def __init__(self, state_root: Path, limit: int):
        self.db = sqlite3.connect(state_root / "jobs.sqlite3", check_same_thread=False)
        self.db_lock = threading.RLock()
        self.db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, payload TEXT)")
        self.limit = limit
        self.lock = asyncio.Lock()
        self.tasks: set[asyncio.Task] = set()
        for key, value in self.db.execute("SELECT id,payload FROM jobs").fetchall():
            row = json.loads(value)
            if row["status"] in {"queued", "running"}:
                row.update(status="interrupted", error="gateway_restarted_no_automatic_retry")
                self.save(row)

    def save(self, row: dict) -> None:
        with self.db_lock:
            self.db.execute("INSERT OR REPLACE INTO jobs VALUES (?,?)",
                            (row["job_id"], json.dumps(row)))
            self.db.commit()

    def get(self, job_id: str) -> dict:
        if len(job_id) != 32 or any(c not in "0123456789abcdef" for c in job_id):
            raise BridgeError("unknown_job", 404)
        with self.db_lock:
            item = self.db.execute("SELECT payload FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not item:
            raise BridgeError("unknown_job", 404)
        return json.loads(item[0])

    def has_pending(self) -> bool:
        """True when at least one additional task is queued behind the currently running task."""
        return len(self.tasks) > 1

    def submit(self, kind: str, operation: Callable[[str], dict]) -> dict:
        if len(self.tasks) >= self.limit:
            raise BridgeError("gpu_queue_full", 429)
        row = {"job_id": uuid.uuid4().hex, "kind": kind, "status": "queued",
               "created_at": datetime.now(timezone.utc).isoformat(), "outputs": []}
        self.save(row)
        task = asyncio.create_task(self._run(row, operation))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return row.copy()

    async def _run(self, row: dict, operation: Callable[[str], dict]) -> None:
        async with self.lock:
            row["status"] = "running"
            self.save(row)
            try:
                result = await asyncio.to_thread(operation, row["job_id"])
                row.update(status="succeeded", **result)
            except BridgeError as error:
                row.update(status="failed", error=error.code)
            except Exception:
                # Upstream strings, paths, stack traces and request bodies never leave the host.
                row.update(status="failed", error="local_tool_failed")
            row["finished_at"] = datetime.now(timezone.utc).isoformat()
            self.save(row)

    async def close(self) -> None:
        # Graceful drain: never claim a GPU subprocess was cancelled while it still runs.
        if self.tasks:
            await asyncio.gather(*list(self.tasks))
        self.db.close()
