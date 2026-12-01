# Web UI：对话式开发台

一条命令启动，在浏览器里描述需求、看 agent 实时干活、回答它的问题、翻它的产物。

```bash
uv run devagent serve --port 8000
# → http://127.0.0.1:8000
```

> 默认只监听 `127.0.0.1`。这个界面能把任意需求送进 agent，bind 到 `0.0.0.0`
> 等于把执行权交给网络上的任何人——要暴露时请自己加反向代理与鉴权。

## 它解决什么问题

命令行跑一次 agent，你看到的是滚动日志：几十行 tool_call、几百行事件，
想知道"现在到哪一步了、测试为什么红、审查说了什么"得自己翻文件。

Web UI 把这些变成一眼能看懂的东西：

| 区域 | 内容 |
|---|---|
| 中间对话 | 你的需求、agent 的阶段推进、工具调用（可展开看参数与输出）、决策、错误 |
| 右侧阶段 | 八阶段进度条，当前阶段高亮，已完成的打勾 |
| 右侧计划 | 任务拆解与每项状态 |
| 右侧 DoD | install / build / test / run / readme 五项的真实结果 |
| 右侧产物 | spec / design / plan / verify / review / report / dod，点开即看 |
| 右侧工作区 | 生成的文件树，点开看内容 |

顶部四个数字是**预算**：当前阶段、步数、token、成本。成本来自 `config/pricing.yaml`
的官方价目（含峰谷），不是估的。

## 对话：它真的会问你

需求含糊时，澄清阶段会提问。问题会作为一张卡片出现在对话里，你回答后 agent 继续。
这不是"展示一个问题"，而是真的阻塞在那里等你的输入：

- 后端把问题挂成 `asyncio.Future`，`asker` 协程 `await` 它；
- 你在界面里提交，`POST /api/runs/{id}/answer` resolve 这个 Future；
- 等待期间事件循环是活的，所以页面还能继续收事件、还能点「停止」。

**超时兜底**：`question_timeout_s` 默认 300 秒。关掉浏览器不回答时，agent 不会永久挂住，
超时后按"默认方案处理"继续，并在事件流里留痕。

## 架构

```
浏览器 ──GET / ─────────────► 静态页面（原生 JS，无构建）
       ──POST /api/runs ───► RunManager.start() ──► 状态机（8 阶段）
       ◄──SSE /stream ─────  tail runs/<id>/events.jsonl
       ──POST /answer ─────► resolve Future ──► clarify 继续
```

三条设计原则：

1. **观察走文件，不走内存**。UI 读的是 `runs/<id>/events.jsonl` 与 `state.json`，
   所以命令行启动的 run 也能在界面里看（历史运行下拉框里会出现）。
   不为了"查看器"再造一条数据通道。
2. **事件是唯一事实**。前端只做两件事：把事件渲染成对话、按 `seq` 增量拉取。
   `?after=<seq>` 保证刷新/断线重连不会重复或丢事件。
3. **不做前端构建**。单页 + 原生 JS + SSE，`uv run devagent serve` 就能开，
   不需要 node、不需要打包产物。

## 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | 页面 |
| GET | `/api/runs` | 运行列表（含 `live` 标记） |
| POST | `/api/runs` | 启动一次运行 |
| GET | `/api/runs/{id}` | 快照（阶段/预算/计划/DoD/产物） |
| GET | `/api/runs/{id}/events?after=N` | 增量事件 |
| GET | `/api/runs/{id}/stream?after=N` | SSE 事件流 |
| POST | `/api/runs/{id}/answer` | 回答澄清问题（没有待答问题返回 409） |
| POST | `/api/runs/{id}/cancel` | 停止（落盘成 `blocked`，不会停在中间态） |
| GET | `/api/runs/{id}/artifacts/{name}` | 读产物 |
| GET | `/api/runs/{id}/file?path=` | 读工作区文件（路径收敛在工作区内） |

## 界面

| 文件 | 说明 |
|---|---|
| `docs/evidence/M8/ui-empty.png` | 空闲态 |
| `docs/evidence/M8/ui-run.png` | 打开一次已完成的历史运行 |
| `docs/evidence/M8/ui-question.png` | agent 提问，等待回答 |
| `docs/evidence/M8/ui-live-done.png` | 真模型跑完一次（DoD 五项、计划、产物） |
| `docs/evidence/M8/ui-dark.png` | 深色主题 |
| `docs/evidence/M8/ui-drawer.png` | 点开产物看内容 |

支持深/浅色（跟随系统，可手动切换，选择记在 localStorage）。

## 已知限制

- **没有鉴权**：只适合本机。多人用需要自己加一层。
- **单进程**：`RunManager` 的会话状态在内存里，所以"回答提问"只对**本进程启动**的
  运行有效；看别的进程启动的运行没问题（走文件），但点不了回答。
- **事件流是轮询文件**（300ms 一次），不是推送。延迟最多 300ms，对本场景足够，
  也避免了"内存事件总线与文件不一致"这类问题。
- **截图/浏览器验证不在 UI 里**：那是 agent 的工具（`browser`），产物在
  `runs/<id>/artifacts/screenshots/`。
