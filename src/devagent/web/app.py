"""Web UI 的 HTTP 层：静态页面 + JSON API + SSE 事件流。

为什么不做成前后端分离的 SPA：这个 UI 的职责是"看一次运行、回答一个问题"，
引入打包器只会让"跑起来"多一步。单页 + 原生 JS + SSE 已经够用，而且
`uv run devagent serve` 一条命令就能开。

安全：这是本机工具，默认只监听 127.0.0.1。不要 bind 0.0.0.0——
它能把任意需求送进 agent，等于把执行权交给网络上的任何人。
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from devagent.web.manager import RunBusyError, RunManager

STATIC_DIR = Path(__file__).parent / "static"
TERMINAL_PHASES = {"done", "failed", "blocked"}


class StartRequest(BaseModel):
    requirement: str = Field(min_length=1, description="自然语言需求")
    provider: str = "deepseek"
    dry_run: bool = False
    max_steps: int = 120
    budget_cost: float = 3.0
    interactive: bool = True
    task_file: str | None = None
    allow_local: bool = False


class AnswerRequest(BaseModel):
    answer: str = Field(min_length=1)


def create_app(manager: RunManager | None = None) -> FastAPI:
    manager = manager or RunManager()
    app = FastAPI(title="DevAgent UI", version="1.0")
    app.state.manager = manager

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, "runs_dir": str(manager.runs_dir)}

    @app.get("/api/runs")
    async def list_runs(limit: int = 50) -> list[dict[str, Any]]:
        return manager.list_runs(limit=limit)

    @app.post("/api/runs")
    async def start_run(payload: StartRequest) -> dict[str, Any]:
        # 客户端说"允许 local"不算数：必须同时有 DEVAGENT_ALLOW_LOCAL=1。
        # 否则这个字段就等于把 local 闸门交给了 HTTP 请求体（M8.0 修正）。
        from devagent.sandbox.backends import allow_local as local_gate

        try:
            run_id = await manager.start(
                requirement=payload.requirement,
                provider=payload.provider,
                dry_run=payload.dry_run,
                max_steps=payload.max_steps,
                budget_cost=payload.budget_cost,
                interactive=payload.interactive,
                task_file=payload.task_file,
                allow_local=payload.allow_local and local_gate(),
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"{type(exc).__name__}: {exc}") from exc
        return {"run_id": run_id}

    @app.get("/api/runs/{run_id}")
    async def get_run(run_id: str) -> dict[str, Any]:
        try:
            return manager.snapshot(run_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=f"找不到运行: {run_id}") from exc

    @app.get("/api/runs/{run_id}/events")
    async def get_events(run_id: str, after: int = 0, limit: int = 500) -> list[dict[str, Any]]:
        return manager.read_events(run_id, after=after, limit=limit)

    @app.get("/api/runs/{run_id}/stream")
    async def stream(run_id: str, after: int = 0) -> StreamingResponse:
        async def generator() -> AsyncIterator[bytes]:
            cursor = after
            idle = 0
            while True:
                events = manager.read_events(run_id, after=cursor, limit=200)
                for event in events:
                    cursor = max(cursor, int(event.get("seq", 0)))
                    payload = json.dumps(event, ensure_ascii=False)
                    yield f"data: {payload}\n\n".encode()
                    idle = 0
                try:
                    snapshot = manager.snapshot(run_id)
                    phase = snapshot.get("phase")
                    live = snapshot.get("live")
                except FileNotFoundError:
                    yield b"event: error\ndata: {\"detail\":\"run not found\"}\n\n"
                    return
                # 终态且没有新事件：告诉前端"可以停了"，然后关闭
                if phase in TERMINAL_PHASES and not live and not events:
                    yield b"event: done\ndata: {}\n\n"
                    return
                if not events:
                    idle += 1
                    if idle % 50 == 0:  # 约 15s 一次心跳，防中间层断连
                        yield b": ping\n\n"
                await asyncio.sleep(0.3)

        return StreamingResponse(
            generator(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/runs/{run_id}/answer")
    async def answer(run_id: str, payload: AnswerRequest) -> dict[str, Any]:
        try:
            await manager.answer(run_id, payload.answer)
        except RunBusyError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"ok": True}

    @app.post("/api/runs/{run_id}/cancel")
    async def cancel(run_id: str) -> dict[str, Any]:
        return {"cancelled": await manager.cancel(run_id)}

    @app.get("/api/runs/{run_id}/artifacts")
    async def artifacts(run_id: str) -> list[str]:
        try:
            return manager.snapshot(run_id)["artifacts"]
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="找不到运行") from exc

    @app.get("/api/runs/{run_id}/artifacts/{name}")
    async def artifact(run_id: str, name: str) -> dict[str, Any]:
        try:
            return {"name": name, "text": manager.artifact_text(run_id, name)}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=f"找不到产物: {name}") from exc

    @app.get("/api/runs/{run_id}/files")
    async def files(run_id: str) -> list[str]:
        return manager.workspace_tree(run_id)

    @app.get("/api/runs/{run_id}/file")
    async def file_content(run_id: str, path: str) -> dict[str, Any]:
        try:
            return {"path": path, "text": manager.workspace_file(run_id, path)}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=f"找不到文件: {path}") from exc

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/static/{name}")
    async def static(name: str) -> FileResponse:
        target = (STATIC_DIR / name).resolve()
        if not target.is_relative_to(STATIC_DIR.resolve()) or not target.is_file():
            raise HTTPException(status_code=404, detail="not found")
        return FileResponse(target)

    return app


def serve(host: str = "127.0.0.1", port: int = 8000, runs_dir: Path = Path("runs")) -> None:
    """启动开发服务器。默认只监听回环地址。"""
    import uvicorn

    app = create_app(RunManager(runs_dir=runs_dir))
    uvicorn.run(app, host=host, port=port, log_level="warning")


def now_ms() -> int:
    return int(time.time() * 1000)


app = create_app()


__all__ = ["app", "create_app", "serve"]
