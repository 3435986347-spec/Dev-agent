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
import subprocess
import urllib.request


def _call(method, url, payload=None):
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
        ["uv", "run", "--no-sync", "uvicorn", "app.main:app", "--port", str(port),
         "--log-level", "warning"],
        cwd=str(ws), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        _wait_http(f"{base}/items")

        status, created = _call("POST", f"{base}/items", {"title": "验收-接口"})
        expect(status in (200, 201), f"POST 返回 {status}")
        item_id = created["id"]
        _, items = _call("GET", f"{base}/items")
        expect(any(item["id"] == item_id for item in items), "GET 里没有新建项")

        # 浏览器：填输入框 → 点添加 → 列表出现 → 勾选 → done
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(base, wait_until="domcontentloaded")
            page.fill("input[type=text], input:not([type])", "验收-前端")
            page.click("button")
            page.wait_for_timeout(1200)
            text = page.inner_text("body")
            expect("验收-前端" in text, f"页面列表里没有新项：{text[:200]}")
            box = page.query_selector("input[type=checkbox]")
            expect(box is not None, "没有找到复选框")
            box.check()
            page.wait_for_timeout(800)
            done_count = page.evaluate(
                "() => document.querySelectorAll('.done').length"
            )
            expect(done_count >= 1, "勾选后没有 done class")
            shots = ws.parent / "artifacts" / "screenshots"
            shots.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(shots / "acceptance.png"), full_page=True)
            print("SHOT", shots / "acceptance.png")
            browser.close()
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()


main(check)
