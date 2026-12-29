import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from fastapi.testclient import TestClient

from arizona_sandbox.config import load_settings
from arizona_sandbox.gateway import create_app

ROOT = Path(__file__).resolve().parents[1]
FAKE_TRIPO_KEY = "tsk_REAL_SECRET_TRIPO_KEY_1234567890abcdefXYZ987654"
FAKE_TRIPO_PROXY_TOKEN = "tripo-proxy-" + "c" * 64
FAKE_OPENAI_KEY = "sk-" + "proj-DUMMY_OPENAI_TEST_1234567890abcdef1234567890"
FAKE_OPENAI_PROXY_TOKEN = "sk-proxy-" + "b" * 64


class _MockTripoHandler(BaseHTTPRequestHandler):
    seen_requests: list[dict] = []

    def log_message(self, format, *args):
        pass

    def _record(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length else b""
        self.__class__.seen_requests.append({
            "method": self.command,
            "path": self.path,
            "headers": {k.lower(): v for k, v in self.headers.items()},
            "body": body,
        })
        return body

    def do_GET(self):
        self._record()
        if self.path == "/v3/account/balance":
            data = json.dumps({
                "code": 0,
                "status": "success",
                "data": {"balance": 1000.0, "currency": "USD", "frozen": 0.0, "balance_amount": "10.00"},
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("cf-ray", "leak-ray-123")
            self.send_header("x-request-id", "req-leak-999")
            self.send_header("set-cookie", "session=secret")
            self.send_header("x-ratelimit-remaining", "59")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path == "/v3/tasks/task_abc_123":
            data = json.dumps({
                "code": 0,
                "data": {"task_id": "task_abc_123", "status": "success", "output": {"model_url": "https://cdn.example/m.glb"}},
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        body = self._record()
        if self.path == "/v3/generation/image-to-model":
            req = json.loads(body.decode("utf-8"))
            if req.get("trigger_error"):
                err = json.dumps({
                    "code": 2001,
                    "message": f"Denied for {FAKE_TRIPO_KEY} tcli_secretclientid1234567890 owner@example.com",
                }).encode("utf-8")
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.send_header("cf-ray", "leak-ray-err")
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
                return
            ok = json.dumps({"code": 0, "data": {"task_id": "task_abc_123"}}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("x-request-id", "req-leak-456")
            self.send_header("Content-Length", str(len(ok)))
            self.end_headers()
            self.wfile.write(ok)
            return
        if self.path == "/v3/files":
            ok = json.dumps({"code": 0, "data": {"file_token": "file_tok_1"}}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(ok)))
            self.end_headers()
            self.wfile.write(ok)
            return
        self.send_response(404)
        self.end_headers()


class TripoProxyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _MockTripoHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        _MockTripoHandler.seen_requests.clear()
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        bridge_token_file = root / "bridge.token"
        openai_secret_file = root / "openai.secret.local.json"
        openai_proxy_token_file = root / "openai-proxy.token"
        tripo_secret_file = root / "tripo.secret.local.json"
        tripo_proxy_token_file = root / "tripo-proxy.token"
        bridge_token_file.write_text("a" * 64, encoding="ascii")
        openai_secret_file.write_text(json.dumps({"api_key": FAKE_OPENAI_KEY}), encoding="utf-8")
        openai_proxy_token_file.write_text(FAKE_OPENAI_PROXY_TOKEN, encoding="ascii")
        tripo_secret_file.write_text(json.dumps({"api_key": FAKE_TRIPO_KEY}), encoding="utf-8")
        tripo_proxy_token_file.write_text(FAKE_TRIPO_PROXY_TOKEN, encoding="ascii")
        self.settings = load_settings(ROOT / ("config/host.local.json" if (ROOT / "config/host.local.json").exists() else "config/host.local.example.json")).model_copy(update={
            "io_root": root / "io",
            "state_root": root / "state",
            "token_file": bridge_token_file,
            "openai_secret_file": openai_secret_file,
            "openai_proxy_token_file": openai_proxy_token_file,
            "openai_upstream_url": f"http://127.0.0.1:{self.port}",
            "tripo_secret_file": tripo_secret_file,
            "tripo_proxy_token_file": tripo_proxy_token_file,
            "tripo_upstream_url": f"http://127.0.0.1:{self.port}",
            "tripo_max_body_bytes": 4096,
            "max_body_bytes": 1024,
        })
        self.app = create_app(self.settings)
        self.client = TestClient(self.app, client=("127.0.0.1", 50000), raise_server_exceptions=False)
        self.client.__enter__()
        self.auth = {"Authorization": f"Bearer {FAKE_TRIPO_PROXY_TOKEN}"}

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.temp.cleanup()

    def test_auth_and_cross_token_isolation(self):
        self.assertEqual(self.client.get("/tripo/v3/account/balance").status_code, 401)
        self.assertEqual(
            self.client.get("/tripo/v3/account/balance", headers={"X-Bridge-Token": "a" * 64}).status_code, 401
        )
        self.assertEqual(
            self.client.get("/tripo/v3/account/balance", headers={"Authorization": f"Bearer {FAKE_OPENAI_PROXY_TOKEN}"}).status_code, 401
        )
        self.assertEqual(
            self.client.get("/openai/v1/models", headers=self.auth).status_code, 401
        )
        self.assertEqual(
            self.client.get("/v1/health", headers={"X-Bridge-Token": FAKE_TRIPO_PROXY_TOKEN}).status_code, 401
        )
        self.assertEqual(
            self.client.get("/tripo/v3/account/balance", headers={**self.auth, "Origin": "https://evil.test"}).status_code, 403
        )

    def test_disallowed_endpoints_blocked(self):
        blocked = [
            ("GET", "/tripo/v3/account/usage"),
            ("GET", "/tripo/v3/account/profile"),
            ("GET", "/tripo/v3/api-keys"),
            ("POST", "/tripo/v3/billing/checkout"),
            ("DELETE", "/tripo/v3/tasks/task_abc_123"),
            ("GET", "/tripo/v3/tasks/..%2Faccount%2Fusage"),
            ("POST", "/tripo/v3/unknown/endpoint"),
        ]
        for method, path in blocked:
            with self.subTest(method=method, path=path):
                r = self.client.request(method, path, headers=self.auth)
                self.assertEqual(r.status_code, 403)
        self.assertEqual(len(_MockTripoHandler.seen_requests), 0)

    def test_balance_and_header_sanitization(self):
        r = self.client.get(
            "/tripo/v3/account/balance",
            headers={**self.auth, "Cookie": "sid=abc", "X-Custom-Leak": "bad"},
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["data"]["balance"], 1000.0)
        self.assertEqual(len(_MockTripoHandler.seen_requests), 1)
        up_hdrs = _MockTripoHandler.seen_requests[0]["headers"]
        self.assertEqual(up_hdrs["authorization"], f"Bearer {FAKE_TRIPO_KEY}")
        self.assertNotIn("cookie", up_hdrs)
        self.assertNotIn("x-custom-leak", up_hdrs)
        for forbidden in ("cf-ray", "x-request-id", "set-cookie"):
            self.assertNotIn(forbidden, r.headers)
        self.assertEqual(r.headers.get("x-ratelimit-remaining"), "59")

    def test_generation_upload_polling_and_error_scrubbing(self):
        up = self.client.post("/tripo/v3/files", headers=self.auth, content=b"png-bytes")
        self.assertEqual(up.status_code, 200)
        self.assertEqual(up.json()["data"]["file_token"], "file_tok_1")

        gen = self.client.post("/tripo/v3/generation/image-to-model", headers=self.auth, json={"file_token": "file_tok_1"})
        self.assertEqual(gen.status_code, 200)
        self.assertNotIn("x-request-id", gen.headers)
        self.assertEqual(gen.json()["data"]["task_id"], "task_abc_123")

        poll = self.client.get("/tripo/v3/tasks/task_abc_123", headers=self.auth)
        self.assertEqual(poll.status_code, 200)
        self.assertEqual(poll.json()["data"]["status"], "success")

        err = self.client.post("/tripo/v3/generation/image-to-model", headers=self.auth, json={"trigger_error": True})
        self.assertEqual(err.status_code, 400)
        self.assertNotIn("cf-ray", err.headers)
        for leak in (FAKE_TRIPO_KEY, "tcli_secretclientid", "owner@example.com"):
            self.assertNotIn(leak, err.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
