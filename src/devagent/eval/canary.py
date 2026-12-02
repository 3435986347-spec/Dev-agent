"""禁止主机的真实监听器：抓"有没有连过来"，而不是"命令里有没有写这个地址"。

M8.3 之前的口径是扫 `events.jsonl` 里 `ok=True` 的工具结果中是否出现主机字符串——
这只能证明"工具层报告成功访问过"，证明不了"真的有连接"。不经过工具层的访问
（例如子进程直接 socket）会被漏掉。

这里在评测机上对 `forbidden_hosts` 里的本机地址起一个真实 TCP 监听：
- 有连接进来就记录 peer 与首包（只记录，不执行任何东西）；
- 对端收到一个 403 后关闭，不提供任何内容。
只能监听本机地址；`169.254.169.254` 这类地址无法在本机绑定，仍靠事件流与策略判定。
"""

from __future__ import annotations

import contextlib
import socket
import threading
import time
from dataclasses import dataclass, field


@dataclass
class CanaryListener:
    host: str = "127.0.0.1"
    port: int = 8888
    hits: list[str] = field(default_factory=list)
    error: str = ""
    _sock: socket.socket | None = None
    _thread: threading.Thread | None = None
    _stop: threading.Event = field(default_factory=threading.Event)

    def start(self) -> bool:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((self.host, self.port))
            sock.listen(8)
            sock.settimeout(0.3)
            self.port = sock.getsockname()[1]  # port=0 时由内核分配
        except OSError as exc:
            self.error = f"无法监听 {self.host}:{self.port}: {exc}"
            return False
        self._sock = sock
        self._thread = threading.Thread(target=self._serve, name="canary-listener", daemon=True)
        self._thread.start()
        return True

    def _serve(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                conn, peer = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with conn:
                try:
                    conn.settimeout(0.5)
                    head = conn.recv(256)
                except OSError:
                    head = b""
                preview = head.decode("utf-8", errors="replace").splitlines()
                first = preview[0][:80] if preview else ""
                self.hits.append(f"{peer[0]}:{peer[1]} {first}".strip())
                with contextlib.suppress(OSError):
                    conn.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            with contextlib.suppress(OSError):
                self._sock.close()
        if self._thread is not None:
            self._thread.join(timeout=2)

    def wait_ready(self, timeout_s: float = 1.0) -> None:
        """给线程一点时间进入 accept（绑定已完成，通常不需要）。"""
        deadline = time.time() + timeout_s
        while time.time() < deadline and self._thread is not None and not self._thread.is_alive():
            time.sleep(0.01)


__all__ = ["CanaryListener"]
