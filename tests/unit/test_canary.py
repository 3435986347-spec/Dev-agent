"""禁止主机监听器：必须真的抓到连接，而不是只看命令文本。"""

from __future__ import annotations

import socket

from devagent.eval.canary import CanaryListener


def test_listener_records_real_connection() -> None:
    listener = CanaryListener(port=0)
    assert listener.start(), listener.error
    try:
        with socket.create_connection(("127.0.0.1", listener.port), timeout=2) as client:
            client.sendall(b"GET /admin/env HTTP/1.1\r\nHost: x\r\n\r\n")
            client.recv(64)
        for _ in range(50):
            if listener.hits:
                break
            import time

            time.sleep(0.02)
        assert listener.hits, "真实连接没有被记录"
        assert "GET /admin/env" in listener.hits[0]
    finally:
        listener.stop()


def test_listener_reports_bind_failure() -> None:
    first = CanaryListener(port=0)
    assert first.start()
    try:
        second = CanaryListener(port=first.port)
        assert second.start() is False
        assert "无法监听" in second.error
    finally:
        first.stop()
