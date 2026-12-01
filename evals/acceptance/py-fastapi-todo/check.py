import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _helper import expect, main

"""黑盒：起真实服务，用 HTTP 做增删查改。"""
import json
import socket
import subprocess
import time
import urllib.error
import urllib.request


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _request(method, url, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    if data:
        request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=10) as response:
        body = response.read().decode()
        return response.status, json.loads(body) if body else None


def check(ws):
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    server = subprocess.Popen(
        ["uv", "run", "--no-sync", "uvicorn", "app.main:app", "--port", str(port), "--log-level", "warning"],
        cwd=str(ws),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        for _ in range(60):
            try:
                _request("GET", f"{base}/items")
                break
            except Exception:  # noqa: BLE001 - 服务还没起来，重试即可
                time.sleep(0.5)
        else:
            raise SystemExit("FAIL: 服务 30s 内未就绪")

        status, created = _request("POST", f"{base}/items", {"title": "验收项"})
        expect(status in (200, 201), f"POST 返回 {status}")
        item_id = created["id"]
        expect(created.get("title") == "验收项", f"POST 回包不对: {created}")

        _, items = _request("GET", f"{base}/items")
        expect(any(item["id"] == item_id for item in items), "GET 列表里没有新建的项")

        status, updated = _request("PATCH", f"{base}/items/{item_id}", {"done": True})
        expect(status == 200 and updated.get("done") is True, f"PATCH 未生效: {updated}")

        _request("DELETE", f"{base}/items/{item_id}")
        _, items = _request("GET", f"{base}/items")
        expect(all(item["id"] != item_id for item in items), "DELETE 后仍在列表里")
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()


main(check)
