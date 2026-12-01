import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _helper import expect, main, run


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


import subprocess


def check(ws):
    built = run(ws, ["npm", "run", "build"], timeout_s=600)
    expect(built.returncode == 0, f"npm run build 失败: {built.stderr[-600:]}")
    dist = ws / "dist"
    expect(dist.is_dir(), "没有 dist 目录")

    port = _free_port()
    server = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(port), "--directory", str(dist)],
        cwd=str(dist), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        base = f"http://127.0.0.1:{port}"
        _wait_http(base)

        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(base, wait_until="domcontentloaded")

            page.fill("input[type=text], input:not([type])", "")
            page.click("button")
            page.wait_for_timeout(300)
            empty_count = page.evaluate("() => document.querySelectorAll('#list li').length")
            expect(empty_count == 0, f"空输入不应追加，实际 {empty_count} 项")

            page.fill("input[type=text], input:not([type])", "写周报")
            page.click("button")
            page.wait_for_timeout(500)
            items = page.evaluate(
                "() => Array.from(document.querySelectorAll('#list li')).map(e => e.textContent)"
            )
            expect(any("写周报" in (item or "") for item in items), f"列表未更新: {items}")
            expect(
                page.input_value("input[type=text], input:not([type])") == "",
                "添加后输入框没有清空",
            )

            box = page.query_selector("#list li input[type=checkbox]")
            expect(box is not None, "列表项里没有复选框")
            box.check()
            page.wait_for_timeout(300)
            expect(
                page.evaluate("() => document.querySelectorAll('#list li.done').length") >= 1,
                "勾选后没有给 li 加 done class",
            )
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
