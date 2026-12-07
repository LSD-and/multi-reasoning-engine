# Multi 论证引擎

一个可部署到 Docker 的多 AI 论证系统：多个角色共享同一块结构化黑板，通过
**求解 → 质询 → 修订 → 深挖 → 收敛** 的循环，把「一个模型的答案」变成
**可证伪、可审计、带证据分级的结论**。

> 设计立场：辩论不会凭空创造信息。没有外部证据时，它只能做一致性与压力测试；
> 它的价值在于暴露假设、标出未决问题、留下完整攻击链，而不是承诺「更正确」。

---

## 近期更新

| 能力 | 说明 |
| --- | --- |
| 登录鉴权 | 访问首页跳转登录页，`/api/auth/login` 签发 HttpOnly 会话 Cookie；除登录相关接口与 `/healthz` 外，其余 `/api` 接口均需登录 |
| 附件上传 | 支持 txt / md / csv / json / 代码、PDF、DOCX 与图片；文本注入三角色提示词，图片附在 Word 报告末尾 |
| 报告导出 | 运行完成后可下载 Markdown 或 Word；Word 支持按上传模板原位填充，保留模板中的段落、表格、图片与样式 |
| 报告完整性 | 逐章审查章节覆盖与缺失项，输出完整度百分比与待补充清单 |
| 运行取消 | `POST /api/runs/{id}/cancel` 可中止进行中的运行 |
| 部署文档 | 新增 [部署指南](docs/DEPLOY.md)：服务器部署、HTTPS、备份与排障 |
| 测试 | 新增报告导出与 Word 模板填充校验测试 |

> 登录默认账号 `admin`、密码 `multi`，部署前请通过 `DEBATE_AUTH_USERNAME` / `DEBATE_AUTH_PASSWORD` 修改。

---

## 1. 它解决什么问题

单个模型给出长答案时，常见问题是：

- 结论听起来合理，但无法判断哪句话有证据、哪句话只是措辞；
- 没有人追问「什么情况下这个结论会不成立」；
- 多模型投票只能得到多数意见，无法解释谁攻击了谁、哪些主张活了下来。

Multi 论证引擎的做法：

1. **每个角色只做一件事**：A 提方案，B 找翻转条件，C 攻击 B 的盲区；
2. **每条质询必须带 `falsify_if`**：若该条件成立，相关主张立即失效；
3. **共享黑板而不是全文回灌**：主张、质询、修订、分歧都是结构化记录；
4. **用论证图判定稳定答案**：未回答 / 未解决的质询视为攻击边，用 Dung grounded
   semantics 计算「攻击存活集」，而不是数投票；
5. **证据分级**：确认（≥2 条证据）/ 疑似（1 条）/ 推测（0 条），并保留残余分歧与
   被否方案。

---

### 报告模板补全与完整性审查

1. 在首页选择「报告补全」，上传 Markdown、文本、Word（DOCX）或可抽取文本的 PDF 模板。
2. 在「报告要求 / 已知信息」填写用途、时间范围和事实数据，并上传参考资料。
3. 点击「补全并审查报告」：系统根据模板起草正文，多个角色质询章节覆盖、证据和缺失项，再生成定稿。
4. 完成后查看逐章审查、完整度与待补充清单，下载 Markdown 或 Word；历史运行可重新打开下载。

注意：模板按抽取后的文本章节结构处理，不保留原 Word 的复杂排版、页眉或图片。缺失事实必须标为待补充，完整度为模型审查意见而非事实保证。Mock 引擎仅演示流程；正式填报需配置真实模型并人工核验。

## 2. 架构

```
┌──────────────────────────────────────────────────────────────────┐
│  Browser  index.html + styles.css + app.js                       │
│  POST /api/runs  ·  EventSource /api/runs/{id}/events            │
└───────────────┬──────────────────────────────────────────────────┘
                │ REST + SSE
┌───────────────▼──────────────────────────────────────────────────┐
│ FastAPI                                                          │
│  api/routes.py ── 创建运行 / 查询详情 / 事件历史 / SSE 流         │
│  main.py       ── lifespan、建表、残留任务清理、静态页、/healthz  │
└───────────────┬──────────────────────────────────────────────────┘
                │ asyncio.create_task
┌───────────────▼──────────────────────────────────────────────────┐
│ RunExecutor（orchestrator.py）                                   │
│  1. 读取 Run → 构建 Provider                                     │
│  2. run_debate_session：两轮循环 + 事件发布                      │
│  3. 结束：持久化 Claim / Question / Revision / Round / 稳定答案   │
│  4. 失败：标记 failed + 写 run_failed 事件                       │
└───────┬───────────────────────┬──────────────────────────────────┘
        │                       │
┌───────▼─────────┐   ┌─────────▼──────────────────────────────────┐
│ Blackboard      │   │ Providers                                  │
│ 主张 / 质询 /   │   │  mock：确定性剧本，离线可跑                │
│ 修订 / 分歧 /   │   │  openai：兼容 /chat/completions            │
│ 否决 / 假设     │   │    （OpenAI / DeepSeek / vLLM / Ollama…）  │
└───────┬─────────┘   └────────────────────────────────────────────┘
        │
┌───────▼──────────────────────────────────────────────────────────┐
│ convergence.py                                                   │
│  文本相似度 + 攻击图 + grounded extension + 证据分级 + 置信度      │
└───────┬──────────────────────────────────────────────────────────┘
        │
┌───────▼──────────────────────────────────────────────────────────┐
│ SQLAlchemy 2.0 async                                             │
│  SQLite（默认，零依赖） / PostgreSQL（compose 内置）              │
└──────────────────────────────────────────────────────────────────┘
```

### 角色循环

| 阶段 | 角色 | 动作 |
| --- | --- | --- |
| 1 | A 求解者 | 给出结论、前提假设、2~4 条可质询主张 |
| 2 | B 质询者 | 针对 A 的主张提出带 `falsify_if` 的质询（最多 2 条） |
| 3 | A 应答者 | 逐条回答：`defend` / `concede` / `unresolved`，必要时修订主张 |
| 4 | C 深挖者 | 攻击 B 质询的盲区（组织、执行主体、二阶后果） |
| 5 | B 应答者 | 回答 C 的质询，必要时修订并登记分歧 |
| 6 | 系统 | 计算相似度、攻击图、存活集，判断是否收敛 |

### 论证场景

| `mode` | 用途 | 角色关注点 |
| --- | --- | --- |
| `debate`（默认） | 决策论证：方案是否成立、如何落地 | 成本、可观测判据、失败路径、执行主体 |
| `paper` | 论文论证：中心论点与分论点是否站得住 | 论据充分性、样本代表性、因果与相关、竞争性解释、文献缺口、外部效度 |

论文论证模式不会直接生成论文正文，而是把 A/B/C 的对抗结果整理成论证骨架：
中心论点、质询存活的分论点、反例与未决质询、前提假设与适用范围。
网页端会在结果区额外渲染「论文论证结构」，API 详情可通过 `mode` 字段区分。

收敛条件（满足其一）：

- 本轮没有新质询、没有未决质询，且结论相似度 ≥ 0.90 →「质询枯竭 + 差分收敛」；
- 结论相似度 ≥ 阈值（默认 0.95）、无未决质询、存活集 Jaccard ≥ 0.90
  →「论证图稳定 + 差分收敛」；
- 达到最大轮数 →「达到最大轮数上限」。

---

## 3. 目录结构

```
debate-engine/
├── Dockerfile
├── docker-compose.yml          api + postgres:16
├── .dockerignore / .env.example / .gitignore
├── requirements.txt / requirements-dev.txt / pytest.ini
├── mindmap.html                彩色思维导图（架构 / 流程 / 使用指南）
├── docs/DEPLOY.md              服务器部署、HTTPS、备份与排障
├── app/
│   ├── main.py                 FastAPI 入口、登录守卫、生命周期
│   ├── core/
│   │   ├── config.py           DEBATE_* 环境变量
│   │   ├── db.py               异步引擎、会话、SQLite WAL
│   │   ├── auth.py             会话 Cookie 签发与校验
│   │   ├── files.py            附件文本抽取（PDF / DOCX / 图片压缩）
│   │   └── report.py           Markdown → Word 导出与模板原位填充
│   ├── db/models.py            Run/Round/Claim/Question/Revision/Divergence/Event
│   ├── schemas/debate.py       请求与响应契约
│   ├── providers/
│   │   ├── base.py             协议、工厂、可用性目录
│   │   ├── mock.py             确定性剧本
│   │   └── openai_compatible.py
│   ├── debate/
│   │   ├── types.py            领域数据类
│   │   ├── blackboard.py       共享黑板
│   │   ├── roles.py            三角色提示词与 JSON 解析
│   │   ├── convergence.py      相似度 / 攻击图 / 稳定答案 / 置信度
│   │   └── orchestrator.py     会话编排 + 事件 + 落库
│   ├── api/
│   │   ├── auth.py             登录 / 登出 / 当前身份
│   │   └── routes.py           REST + SSE + 报告下载
│   └── web/                    index / login / styles / app.js / favicon
└── tests/
    ├── test_convergence.py
    ├── test_session.py
    └── test_report.py
```

---

## 4. 快速开始

> 需要从零部署到服务器（配置项、HTTPS、备份、排障）请看
> [部署指南](docs/DEPLOY.md)，本节只给最短路径。

### 4.1 本地运行（SQLite，零外部依赖）

```bash
cd debate-engine
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload --port 8000
```

打开 <http://127.0.0.1:8000>，会跳转到登录页。
默认账号 `admin`、密码 `multi`，请通过 `DEBATE_AUTH_USERNAME` / `DEBATE_AUTH_PASSWORD` 修改。

命令行验证（先登录拿 Cookie）：

```bash
curl -s -c /tmp/multi.cookies -X POST http://127.0.0.1:8000/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"multi"}'

RUN_ID=$(curl -s -b /tmp/multi.cookies -X POST http://127.0.0.1:8000/api/runs \
  -H 'Content-Type: application/json' \
  -d '{"question":"把一个日活 10 万的单体服务拆成微服务，给出可落地的迁移方案。","max_rounds":2,"provider":"mock"}' \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')

curl -s -b /tmp/multi.cookies "http://127.0.0.1:8000/api/runs/$RUN_ID" | python3 -m json.tool
curl -sN -b /tmp/multi.cookies "http://127.0.0.1:8000/api/runs/$RUN_ID/events"
```

### 4.2 Docker Compose（API + PostgreSQL）

```bash
cd debate-engine
cp .env.example .env        # 可选，仅用于覆盖默认值
docker compose up --build -d
docker compose ps
curl -s http://127.0.0.1:8000/healthz
```

默认使用 mock 引擎，无需任何 API Key。接入真实模型时在 `.env` 或 shell 中设置：

```bash
export DEBATE_LLM_BASE_URL=https://api.deepseek.com/v1
export DEBATE_LLM_API_KEY=sk-xxxx
export DEBATE_LLM_MODEL=deepseek-chat
export DEBATE_DEFAULT_PROVIDER=openai
docker compose up --build -d
```

> 兼容任何提供 `/chat/completions` 的服务。`base_url` 不要带尾部 `/chat/completions`。

---

## 5. 配置项

所有配置使用 `DEBATE_` 前缀，支持 `.env` 或环境变量。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DEBATE_DATABASE_URL` | `sqlite+aiosqlite:///./data/debate.db` | SQLAlchemy 异步连接串 |
| `DEBATE_ENV` | `dev` | 环境标识，显示在页面顶部 |
| `DEBATE_DEFAULT_PROVIDER` | `mock` | `mock` / `openai` |
| `DEBATE_MAX_ROUNDS_DEFAULT` | `2` | 页面默认轮数 |
| `DEBATE_MAX_ROUNDS_LIMIT` | `5` | 单次运行允许的最大轮数 |
| `DEBATE_CONVERGENCE_THRESHOLD` | `0.95` | 差分收敛阈值 |
| `DEBATE_LLM_BASE_URL` | 空 | 兼容接口地址 |
| `DEBATE_LLM_API_KEY` | 空 | 可为空（本地 Ollama / vLLM） |
| `DEBATE_LLM_MODEL` | 空 | 模型名 |
| `DEBATE_LLM_TIMEOUT` | `60` | 单次调用超时（秒） |
| `DEBATE_CORS_ORIGINS` | `*` | 逗号分隔，`*` 表示全部 |
| `DEBATE_SSE_POLL_INTERVAL` | `0.35` | SSE 从数据库轮询新事件的间隔 |
| `DEBATE_STALE_RUN_SECONDS` | `300` | 无心跳超过该秒数才判定为残留任务 |
| `DEBATE_UPLOAD_MAX_BYTES` | `2097152` | 单文件大小上限（2MB） |
| `DEBATE_UPLOAD_MAX_CHARS` | `20000` | 单文件抽取字符上限 |
| `DEBATE_REFERENCE_CHAR_LIMIT` | `12000` | 注入提示词的资料总字符上限 |
| `DEBATE_MAX_ATTACHMENTS` | `5` | 单次运行最多附带的资料数量 |
| `DEBATE_AUTH_USERNAME` | `admin` | 登录账号 |
| `DEBATE_AUTH_PASSWORD` | `multi` | 登录密码，部署前请修改 |
| `DEBATE_AUTH_SECRET` | 空 | Cookie 签名密钥；空则从密码派生 |
| `DEBATE_AUTH_SESSION_DAYS` | `7` | 登录会话有效期（天） |
| `DEBATE_AUTH_COOKIE_SECURE` | `false` | HTTPS 部署时设为 `true` |

---

## 6. API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/healthz` | 健康检查（含数据库连通性） |
| `POST` | `/api/auth/login` | 登录，成功后写入 HttpOnly 会话 Cookie |
| `GET` | `/api/auth/me` | 当前登录身份 |
| `POST` | `/api/auth/logout` | 退出并清除会话 |
| `GET` | `/api/meta` | 引擎能力、轮数限制、示例问题、上传限制 |
| `POST` | `/api/uploads` | 上传参考资料（`?name=文件名`，请求体为原始字节），返回抽取后的文本 |
| `POST` | `/api/runs` | 创建运行，立即返回 `202`，后台执行 |
| `GET` | `/api/runs` | 历史运行（`?limit=20`） |
| `GET` | `/api/runs/{id}` | 完整详情：结论、稳定答案、主张、质询、修订、轮次 |
| `POST` | `/api/runs/{id}/cancel` | 取消进行中的运行 |
| `GET` | `/api/runs/{id}/report` | 下载 Markdown 报告 |
| `GET` | `/api/runs/{id}/report.docx` | 下载 Word 报告（含完整度、待补充清单与图片） |
| `GET` | `/api/runs/{id}/events` | SSE 实时事件流（`?after=seq`） |
| `GET` | `/api/runs/{id}/events/history` | 事件历史（JSON，便于排查） |
| `GET` | `/docs` | OpenAPI 文档 |

### 上传参考资料

`POST /api/uploads?name=架构说明.md`，请求体直接发送文件字节（单文件默认 ≤ 2MB）。
服务端只抽取文本、不落盘，支持 txt / md / csv / json / log / yaml / html / 代码等文本格式，
以及 PDF / DOCX（依赖 `pypdf`、`python-docx`）。响应中的 `text` 随创建运行一起提交。

### 创建运行

```json
{
  "question": "是否应该重构核心结算系统？",
  "max_rounds": 2,
  "provider": "mock",
  "mode": "debate",
  "attachments": [
    {"name": "结算系统现状.md", "text": "抽取后的文本，总计默认不超过 12000 字……"}
  ]
}
```

`attachments` 会作为参考资料注入三个角色的提示词，求解者与质询者引用时需注明文件名；
超过总字符上限的部分会被截断。运行详情与历史列表会返回 `attachments`（文件名与字数）。

`mode` 取 `debate`（默认）或 `paper`；设为 `paper` 时三个角色切换为
「论文论证构建者 / 同行评审 / 审稿人」视角，输出中心论点、分论点与反例，
详情与列表都会返回该字段。

### 事件类型

`run_started` · `round_started` · `solve` · `critique` · `answer` · `revise` ·
`divergence` · `reject` · `round_evaluated` · `run_completed` · `run_failed` ·
`stream_end`

SSE 事件名即 `event:` 字段，`data:` 为 JSON：

```text
event: critique
data: {"seq":6,"round_no":1,"actor":"B","kind":"critique","content":"Q1 …","payload":{"question_id":"Q1","falsify_if":"…","claim_ref":"C1"}}
```

SSE 使用数据库轮询实现，因此多个副本共享同一数据库时，任意副本都能推送完整事件，
不依赖进程内队列或 Redis。

---

## 7. 稳定答案怎么读

`GET /api/runs/{id}` 的 `stable` 字段：

```json
{
  "root_status": "supported",
  "supported": [
    {"key": "C1", "text": "…", "evidence": ["…"], "grade": "确认"}
  ],
  "defeated": [],
  "undecided": [],
  "open_questions": [],
  "divergences": [{"point": "试点范围", "a_view": "…", "b_view": "…"}],
  "rejected_options": [{"option": "一次性全量替换", "reason": "…"}],
  "evidence_summary": {"confirmed": 2, "suspected": 0, "speculative": 0, "defeated": 0, "open_questions": 0}
}
```

判读顺序：

1. `root_status`：结论本身是否在攻击存活集中；
2. `supported`：存活主张及其证据等级；
3. `defeated` / `undecided`：被证伪或无法判定的主张；
4. `open_questions`：仍未回答的质询，它们会持续拉低置信度；
5. `divergences` / `rejected_options`：保留的分歧与否决理由，供人工裁决。

**证据分级不等于事实保证。** 没有外部检索时，证据仍来自模型自身；要提升结论质量，
应把外部数据接入 `evidence` 字段，或让质询者引用可核验来源。

---

## 8. 测试

```bash
source .venv/bin/activate
pip install -r requirements-dev.txt
pytest -q
```

覆盖：

- 文本相似度、Dung grounded extension（链式攻击、循环攻击）；
- 攻击图构建与未决质询的攻击语义；
- 收敛判定（质询枯竭、最大轮数）；
- 稳定答案的证据分级；
- Mock Provider 的完整两轮会话与事件序列；
- 角色 JSON 解析（含代码围栏）；
- 报告导出：Markdown → Word 转换、模板段落定位与填充校验。

---

## 9. 已知边界

- **信息守恒**：没有外部证据时，辩论只能提高一致性、暴露假设，不能提高事实正确率；
- **错误相关性**：若三个角色由同一模型扮演，错误高度相关，攻击容易同质化；
  接入不同模型或外部工具才能显著提升区分度；
- **Mock 剧本**：mock 使用固定策略（第 2 轮质询枯竭），只用于演示调度，不代表真实智能；
- **后台任务与心跳**：运行通过 `asyncio.create_task` 在创建它的副本内执行；每次事件都会
  更新 `heartbeat_at`，后台清理任务只回收心跳超时（默认 300 秒）的运行。副本重启不会
  误杀其他副本正在执行的任务，但执行任务的副本若直接崩溃，该运行会在超时后标记为 failed。
  需要更强保证时，建议把调度迁移到 Celery / Arq / 队列服务；
- **SSE 轮询**：以数据库为中心，简单可靠，但事件延迟受 `DEBATE_SSE_POLL_INTERVAL` 影响；
- **鉴权已内置，但无配额**：页面与 API 需登录（HttpOnly Cookie 会话），默认单账号；
  未做限流、多用户权限与审计分级，公网部署仍建议加反向代理、HTTPS 与访问控制。

---

## 10. 生产化建议

1. **模型异构**：A/B/C 使用不同厂商或不同温度，降低错误相关性；
2. **外部证据**：为求解者接入检索 / 代码执行 / 监控数据，把证据写进 `evidence`；
3. **人工裁决**：把 `open_questions` 与 `divergences` 接到工单系统，形成闭环；
4. **审计留存**：事件表 `debate_events` 已按 `(run_id, seq)` 唯一，可直接作为审计日志；
5. **水平扩展**：API 与 SSE 均无状态、以数据库为中心，可多副本；后台任务运行在创建它的
   副本内，副本崩溃后由心跳超时兜底。高吞吐场景建议拆分独立的任务执行进程。
