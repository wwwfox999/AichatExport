from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from aichatexport.config import DataLayout
from aichatexport.server import make_server
from tests.test_e2e import _seed


@mock.patch.dict(os.environ, {"AI_MEMORY_LLM_DISABLE": "1"})  # 单测不访问外部模型
class ConsoleServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.layout = DataLayout(Path(self.tmp.name) / "data").ensure()
        _seed(self.layout)
        self.server, self.runner = make_server(self.layout.root, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    # ------------------------------------------------------------- helpers
    def _get(self, path: str) -> tuple[int, bytes]:
        with urlopen(self.base + path, timeout=15) as resp:
            return resp.status, resp.read()

    def _post(self, payload: dict) -> tuple[int, dict]:
        request = Request(
            self.base + "/api/run",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=15) as resp:
                return resp.status, json.loads(resp.read())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def _request(self, method: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = Request(
            self.base + path,
            data=data,
            headers={"Content-Type": "application/json"},
            method=method,
        )
        try:
            with urlopen(request, timeout=20) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def _wait(self, timeout: float = 90.0) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            _, body = self._get("/api/status")
            job = json.loads(body).get("job")
            if job and job["status"] != "running":
                return job
            time.sleep(0.15)
        self.fail("任务未在超时内结束")

    # --------------------------------------------------------------- tests
    def test_index_page(self):
        status, body = self._get("/")
        text = body.decode("utf-8")
        self.assertEqual(status, 200)
        self.assertIn("AIchatExport 控制台", text)
        self.assertNotIn("__DATA_ROOT__", text)
        self.assertIn("confirmModal", text)  # 页面内确认框，不依赖 window.confirm

    def test_normalize_job(self):
        status, body = self._post({"action": "normalize"})
        self.assertEqual(status, 200)
        job = self._wait()
        self.assertEqual(job["status"], "done", job.get("error"))
        self.assertEqual(job["result"]["messages"], 12)

        _, status_body = self._get("/api/status")
        data = json.loads(status_body)
        self.assertEqual(data["counts"]["conversations"], 3)
        names = {item["name"] for item in data["artifacts"]}
        self.assertIn("messages.jsonl", names)

    def test_export_job(self):
        self._post({"action": "normalize"})
        self._wait()
        status, _ = self._post({"action": "export"})
        self.assertEqual(status, 200)
        job = self._wait()
        self.assertEqual(job["status"], "done", job.get("error"))
        self.assertEqual(job["result"]["conversations"], 3)
        self.assertTrue(Path(job["result"]["index"]).is_file())

        _, status_body = self._get("/api/status")
        names = {item["name"] for item in json.loads(status_body)["artifacts"]}
        self.assertIn("index.md", names)

    def test_unknown_action_rejected(self):
        status, body = self._post({"action": "drop-tables"})
        self.assertEqual(status, 400)
        self.assertIn("error", body)

    def test_path_traversal_blocked(self):
        with self.assertRaises(HTTPError) as ctx:
            self._get("/files/..%2F..%2Fconfig%2Fyuanbao.yaml")
        self.assertIn(ctx.exception.code, (403, 404))

    def test_llm_config_api(self):
        clean_env = {
            "AI_MEMORY_LLM_BASE_URL": "",
            "AI_MEMORY_LLM_API_KEY": "",
            "AI_MEMORY_LLM_MODEL": "",
            "AI_MEMORY_LLM_DISABLE": "",
        }
        with mock.patch.dict(os.environ, clean_env):
            status, body = self._request("GET", "/api/llm")
            self.assertEqual(status, 200)
            self.assertFalse(body["configured"])
            self.assertEqual(body["source"], "none")

            status, body = self._request(
                "PUT", "/api/llm", {"base_url": "https://x/v1", "model": "m"}
            )
            self.assertEqual(status, 400)
            self.assertIn("API Key", body["error"])

            status, body = self._request(
                "PUT",
                "/api/llm",
                {"base_url": "https://x/v1/", "api_key": "sk-abcdefgh", "model": "m1", "timeout": 60},
            )
            self.assertEqual(status, 200)
            self.assertTrue(body["configured"])
            self.assertEqual(body["base_url"], "https://x/v1")
            self.assertNotIn("sk-abcdefgh", json.dumps(body))  # 不回传明文密钥

            _, status_body = self._get("/api/status")
            self.assertTrue(json.loads(status_body)["llm"]["configured"])

            status, body = self._request("DELETE", "/api/llm")
            self.assertEqual(status, 200)
            self.assertFalse(body["configured"])

    def test_llm_test_endpoint_reports_failure(self):
        status, body = self._request(
            "POST",
            "/api/llm/test",
            {"base_url": "http://127.0.0.1:1/v1", "api_key": "sk-x", "model": "m", "timeout": 5},
        )
        self.assertEqual(status, 200)
        self.assertFalse(body["ok"])
        self.assertTrue(body["message"])


if __name__ == "__main__":
    unittest.main()
