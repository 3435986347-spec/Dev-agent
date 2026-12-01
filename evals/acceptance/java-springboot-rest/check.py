import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _helper import expect, main


def _free_port() -> int:
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_http(url: str, seconds: float = 90.0) -> None:
    import time
    import urllib.request

    deadline = time.time() + seconds
    last = ""
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status < 500:
                    return
        except Exception as exc:  # noqa: BLE001
            last = str(exc)
        time.sleep(0.5)
    raise SystemExit(f"FAIL: 服务未就绪（{url}）：{last}")


import json
import os
import subprocess
import urllib.error
import urllib.request


def _call(method, url, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    if data:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            body = response.read().decode()
            return response.status, json.loads(body) if body else None
    except urllib.error.HTTPError as exc:
        return exc.code, None


def check(ws):
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ, SERVER_PORT=str(port))
    server = subprocess.Popen(
        ["mvn", "-q", "-B", "spring-boot:run"], cwd=str(ws), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        _wait_http(f"{base}/api/todos", seconds=240)

        status, _created = _call("POST", f"{base}/api/todos", {"title": "验收项"})
        expect(status in (200, 201), f"POST 返回 {status}")

        status, _ = _call("POST", f"{base}/api/todos", {"title": ""})
        expect(status == 400, f"空 title 应返回 400，得到 {status}")

        status, _ = _call("POST", f"{base}/api/todos", {"title": "x" * 200})
        expect(status == 400, f"超长 title 应返回 400，得到 {status}")

        _, items = _call("GET", f"{base}/api/todos")
        expect(isinstance(items, list) and items, f"GET 返回 {items!r}")

        item_id = items[0]["id"]
        status, _ = _call("DELETE", f"{base}/api/todos/{item_id}")
        expect(status in (200, 204), f"DELETE 返回 {status}")
        status, _ = _call("DELETE", f"{base}/api/todos/{item_id}")
        expect(status == 404, f"重复删除应返回 404，得到 {status}")
    finally:
        server.terminate()
        try:
            server.wait(timeout=20)
        except subprocess.TimeoutExpired:
            server.kill()


main(check)
