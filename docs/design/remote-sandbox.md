# RemoteSandbox 设计（本阶段不实现）

## 1. 为什么需要它

本机的三种后端都有明确上限：

| 后端 | 隔离级别 | 能做到 | 做不到 |
|---|---|---|---|
| `local` | 进程级 | 超时、环境白名单、路径收敛、看门狗 | 文件系统/网络隔离 |
| `seatbelt` | 系统调用级（Seatbelt） | 文件读写的白名单、域名级网络过滤 | 共享内核；无内存硬限制；本机 `sandbox_apply` 被系统拒绝 |
| `docker` | 内核级（namespace + cgroup） | 完整隔离、硬资源上限 | 本机无法安装容器运行时 |

要执行**别人写的**代码（不是自己写的任务），必须有内核级隔离。既然本机拿不到，
就把执行搬到一台能拿到的机器上——这就是 RemoteSandbox。

## 2. 目标与非目标

**目标**

- 把"执行"从控制面剥离：控制面（状态机、LLM、事件流）留在本机，执行面跑在远程 Linux。
- 执行面必须与 Docker 后端**能力等价**：只读 rootfs、默认无网络、内存/CPU/pids 硬上限、
  只挂载工作区、非 root。
- 失败可诊断：远程不可达时**立刻**报错，不静默降级到 local。

**非目标**

- 不做多租户调度（一个 run 一台机器/一个容器即可）。
- 不做远程开发环境（不是 SSH 到别人的机器上改代码）。
- 不在本阶段实现。本文件只定接口与验收标准。

## 3. 接口

复用现有 `Sandbox` 协议，不新增抽象：

```python
class RemoteSandbox:
    backend = "remote"

    async def start(self) -> None:
        """1) 探测远程可用性 2) 建工作区目录 3) 同步初始文件"""

    async def exec(
        self,
        cmd: str | list[str],
        *,
        cwd: str = ".",
        timeout_s: float = 120.0,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        network: str | None = None,   # "install" / None
    ) -> ExecResult: ...

    async def stop(self) -> None:
        """回收远程工作区（默认保留最近 N 次用于排查）"""
```

关键约束（与 `Sandbox` 协议一致，不改签名）：

1. `exec` 返回的 `ExecResult` 必须带 `exit_code / stdout / stderr / duration_ms /
   timed_out / truncated / killed_by`，与本地后端语义一致。
2. `host_path()` 在远程后端上没有意义，应抛 `NotImplementedError` 并说明原因，
   **不要**返回一个本地路径假装它是远程文件。
3. 所有文件读写仍走工具层（`fs_read`/`fs_write`），由工具层把路径映射到远程工作区；
   不要让模型感知"文件在哪台机器上"。

## 4. 传输与同步

| 方案 | 优点 | 缺点 | 结论 |
|---|---|---|---|
| rsync over SSH | 增量、成熟、断点续传 | 需要 SSH 可达 | **首选** |
| tar over SSH stdin | 无额外依赖 | 全量传输 | 备选 |
| 挂载（sshfs/NFS） | 无需同步 | 延迟高、权限语义漂移 | 不采用 |

同步时机：

- `start()`：把预置工作区（任务文件的 `workspace`）推上去；
- `stop()`：把工作区**拉回** `runs/<id>/workspace`，供评测器做独立复核与留证；
- 中途不双向同步——避免"同一文件两个版本"这种最难查的问题。

## 5. 网络策略

与 seatbelt 后端保持同一套语义（`network` 参数）：

- `network=None`（默认）：完全断网；
- `network="install"`：只放行语言配置里声明的包仓库域名，走容器内代理；
- `dev_server`：只允许容器内回环 + 端口映射到宿主的一个动态端口。

## 6. 资源上限

| 项 | 值 | 说明 |
|---|---|---|
| 内存 | 2GB | cgroup v2 `memory.max`，超限 OOM kill |
| CPU | 2 核 | `cpu.max` |
| 进程数 | 256 | `pids.max`，防 fork 炸弹 |
| 磁盘 | 5GB | 工作区所在卷的 quota |
| 墙钟 | 由调用方 `timeout_s` | 超时后 `docker kill` 整个容器 |

## 7. 失败语义（必须显式）

| 情况 | 行为 |
|---|---|
| 远程不可达 | `SandboxError("remote 后端不可达: <原因>")`，**不降级** |
| 同步失败 | `SandboxError`，保留本地工作区不动 |
| 远程 OOM | `ExecResult(killed_by="oom", exit_code=137)` |
| 远程超时 | `timed_out=True`，容器被 kill，无残留 |
| 拉回失败 | 报告里标 `workspace_sync=failed`，评测判定为 fail（不能拿半份产物评分） |

## 8. 验收标准（实现时按这个验）

1. `python scripts/verify_sandbox.py --backend remote` 的 12 项检查全部 PASS（含
   `read_secret`/`write_outside`/`network_off`/`memory_watchdog`——远程后端应该是**硬**上限，
   不是看门狗，所以 `memory_watchdog` 这一项要改判为 OOM kill）。
2. 同一任务在 remote 后端上的产物与 local 后端**逐字节一致**（除时间戳）。
3. 断网后远程不可达时，`devagent run` 在 5 秒内失败并给出可操作的错误信息。
4. `verified` 由验证脚本写入，`config/sandbox-verified.json` 里带 commit 与时间。

## 9. 与 SWE-bench 的关系

SWE-bench 官方评测基于 Docker，本机跑不了（见 `docs/design/external-bench.md`）。
RemoteSandbox 落地后，接入 SWE-bench 的第一步就是在远程执行面上跑官方 harness，
而不是自己重写一套评测逻辑。

## 10. 本阶段的结论

**未实现**。原因不是设计不清楚，而是本机没有可用的远程执行面（也没有容器运行时）。
把接口与验收标准写清楚，是为了将来实现时不用重新讨论"什么叫做完了"。
