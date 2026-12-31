"""Endpoint tests for the Task API sample service.

Runs the real HTTP server on an ephemeral port and talks to it over a
socket, the same way a Kubernetes probe or a client would.
"""

import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import server as app_server  # noqa: E402


def request(base, method, path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode())


class ServiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = app_server.make_server(host="127.0.0.1", port=0)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever,
                                      daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        app_server.STORE = app_server.TaskStore()

    def test_health_and_ready(self):
        status, body = request(self.base, "GET", app_server.HEALTH_PATH)
        self.assertEqual((status, body["status"]), (200, "ok"))
        status, body = request(self.base, "GET", app_server.READY_PATH)
        self.assertEqual((status, body["status"]), (200, "ready"))

    def test_root_lists_routes(self):
        status, body = request(self.base, "GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("/api/tasks", str(body["routes"]))

    def test_info_reports_config_without_secret_value(self):
        status, body = request(self.base, "GET", "/api/info")
        self.assertEqual(status, 200)
        self.assertEqual(body["app_name"], "task-api")
        self.assertIn("api_key_configured", body)
        self.assertNotIn("api_key", [k for k in body
                                     if k != "api_key_configured"])

    def test_task_crud_round_trip(self):
        status, task = request(self.base, "POST", "/api/tasks",
                               {"title": "ship the deployment"})
        self.assertEqual(status, 201)
        self.assertEqual(task["title"], "ship the deployment")
        self.assertFalse(task["done"])

        status, body = request(self.base, "GET", "/api/tasks")
        self.assertEqual(status, 200)
        self.assertEqual(len(body["tasks"]), 1)

        status, fetched = request(self.base, "GET", f"/api/tasks/{task['id']}")
        self.assertEqual((status, fetched["id"]), (200, task["id"]))

        status, updated = request(self.base, "PATCH",
                                  f"/api/tasks/{task['id']}", {"done": True})
        self.assertEqual((status, updated["done"]), (200, True))

        status, body = request(self.base, "DELETE", f"/api/tasks/{task['id']}")
        self.assertEqual((status, body["deleted"]), (200, True))

        status, _ = request(self.base, "GET", f"/api/tasks/{task['id']}")
        self.assertEqual(status, 404)

    def test_create_requires_title(self):
        status, body = request(self.base, "POST", "/api/tasks", {"title": " "})
        self.assertEqual(status, 400)
        self.assertIn("title", body["error"])

    def test_unknown_route_is_404(self):
        status, _ = request(self.base, "GET", "/nope")
        self.assertEqual(status, 404)

    def test_missing_task_is_404(self):
        status, _ = request(self.base, "GET", "/api/tasks/9999")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
