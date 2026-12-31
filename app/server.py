"""Task API: a small sample service for the Kubernetes Deployment Set.

Python standard library only, zero dependencies. In-memory store, so state
resets on restart by design: the point of this repo is the deployment
surface (probes, config, scaling, network policy), not persistence.

Configuration comes from environment variables, which is exactly how the
ConfigMap and Secret in k8s/base inject values into the container:

    PORT       listen port                (default 8080)
    APP_NAME   name reported by /api/info (default task-api)
    APP_ENV    environment label          (default local)
    LOG_LEVEL  accepted for parity with the ConfigMap (default info)
    API_KEY    optional; only its presence is reported, never its value
"""

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

HEALTH_PATH = "/healthz"
READY_PATH = "/readyz"

STARTED_AT = time.time()


class TaskStore:
    """Thread-safe in-memory task store."""

    def __init__(self):
        self._lock = threading.Lock()
        self._tasks = {}
        self._next_id = 1

    def list(self):
        with self._lock:
            return [dict(t) for t in self._tasks.values()]

    def create(self, title, done=False):
        with self._lock:
            task = {"id": self._next_id, "title": title, "done": bool(done)}
            self._tasks[self._next_id] = task
            self._next_id += 1
            return dict(task)

    def get(self, task_id):
        with self._lock:
            task = self._tasks.get(task_id)
            return dict(task) if task else None

    def update(self, task_id, fields):
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            if "title" in fields:
                task["title"] = fields["title"]
            if "done" in fields:
                task["done"] = bool(fields["done"])
            return dict(task)

    def delete(self, task_id):
        with self._lock:
            return self._tasks.pop(task_id, None) is not None


STORE = TaskStore()


def config():
    return {
        "app_name": os.environ.get("APP_NAME", "task-api"),
        "app_env": os.environ.get("APP_ENV", "local"),
        "log_level": os.environ.get("LOG_LEVEL", "info"),
        "api_key_configured": bool(os.environ.get("API_KEY")),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "TaskAPI/1.0"

    def log_message(self, fmt, *args):  # keep test and container logs clean
        if os.environ.get("LOG_LEVEL", "info").lower() == "debug":
            super().log_message(fmt, *args)

    # -- helpers ---------------------------------------------------------
    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    @staticmethod
    def _task_id(path):
        tail = path.rstrip("/").rsplit("/", 1)[-1]
        return int(tail) if tail.isdigit() else None

    # -- routes ----------------------------------------------------------
    def do_GET(self):
        path = urlparse(self.path).path
        if path == HEALTH_PATH:
            self._send_json(200, {"status": "ok"})
        elif path == READY_PATH:
            self._send_json(200, {"status": "ready"})
        elif path == "/":
            self._send_json(200, {
                "service": config()["app_name"],
                "routes": [HEALTH_PATH, READY_PATH, "/api/info",
                           "GET /api/tasks", "POST /api/tasks",
                           "GET /api/tasks/<id>", "PATCH /api/tasks/<id>",
                           "DELETE /api/tasks/<id>"],
            })
        elif path == "/api/info":
            info = config()
            info["uptime_seconds"] = round(time.time() - STARTED_AT, 3)
            info["task_count"] = len(STORE.list())
            self._send_json(200, info)
        elif path == "/api/tasks":
            self._send_json(200, {"tasks": STORE.list()})
        elif path.startswith("/api/tasks/"):
            task = STORE.get(self._task_id(path))
            if task is None:
                self._send_json(404, {"error": "task not found"})
            else:
                self._send_json(200, task)
        else:
            self._send_json(404, {"error": "not found", "path": path})

    def do_POST(self):
        path = urlparse(self.path).path
        if path != "/api/tasks":
            self._send_json(404, {"error": "not found", "path": path})
            return
        try:
            data = self._read_json()
        except (ValueError, UnicodeDecodeError):
            self._send_json(400, {"error": "invalid JSON body"})
            return
        title = str(data.get("title", "")).strip()
        if not title:
            self._send_json(400, {"error": "title is required"})
            return
        self._send_json(201, STORE.create(title, data.get("done", False)))

    def do_PATCH(self):
        path = urlparse(self.path).path
        if not path.startswith("/api/tasks/"):
            self._send_json(404, {"error": "not found", "path": path})
            return
        try:
            data = self._read_json()
        except (ValueError, UnicodeDecodeError):
            self._send_json(400, {"error": "invalid JSON body"})
            return
        if "title" in data and not str(data["title"]).strip():
            self._send_json(400, {"error": "title must not be empty"})
            return
        task = STORE.update(self._task_id(path), data)
        if task is None:
            self._send_json(404, {"error": "task not found"})
        else:
            self._send_json(200, task)

    def do_DELETE(self):
        path = urlparse(self.path).path
        if not path.startswith("/api/tasks/"):
            self._send_json(404, {"error": "not found", "path": path})
            return
        if STORE.delete(self._task_id(path)):
            self._send_json(200, {"deleted": True})
        else:
            self._send_json(404, {"error": "task not found"})


def make_server(host="0.0.0.0", port=None):
    if port is None:
        port = int(os.environ.get("PORT", "8080"))
    return ThreadingHTTPServer((host, port), Handler)


def main():
    server = make_server()
    host, port = server.server_address[:2]
    print(f"{config()['app_name']} listening on {host}:{port} "
          f"(env={config()['app_env']})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
