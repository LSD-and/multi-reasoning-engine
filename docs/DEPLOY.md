# Multi 论证引擎 · 部署指南

本文面向第一次部署的人：从零开始，按顺序执行即可把服务跑起来，并说明日常运维、
接入真实模型、HTTPS 和故障排查。

- 默认部署形态：Docker Compose（API + PostgreSQL）
- 默认登录：`admin` / `multi`（**部署前必须修改**）
- 默认模型：`mock`（离线可跑，不需要 API Key）

---

## 0. 一分钟跑起来

如果只想先看效果，在项目根目录执行：

```bash
cp .env.example .env
# 打开 .env，把 DEBATE_AUTH_PASSWORD 改掉（可选：填模型 Key）
docker compose up --build -d
docker compose ps
```

然后打开 <http://127.0.0.1:8000>，会跳到登录页。

确认健康：

```bash
curl -s http://127.0.0.1:8000/healthz
# {"status":"ok","database":"ok","version":"...","time":"..."}
```

> `database` 为 `ok` 才说明数据库连通。只有 `status` 字段不代表一切正常。

---

## 1. 部署架构

```
浏览器
  │  HTTP :8000
  ▼
┌─────────────────────────────┐
│ api 容器（FastAPI + 静态页）│  ← 唯一对外暴露的端口
│  /            工作台        │
│  /login       登录页        │
│  /api/*       REST + SSE    │
│  /healthz     健康检查      │
└──────────┬──────────────────┘
           │ 内网 5432
┌──────────▼──────────────────┐
│ db 容器（postgres:16-alpine）│
│  数据卷 agon-debate_pgdata  │
└─────────────────────────────┘
```

要点：

- `db` 不映射宿主机端口，只在 Compose 内网可达；
- 数据落在命名卷 `agon-debate_pgdata`，`docker compose down` 不会删除，`down -v` 会；
- 后台论证任务在 api 进程内执行，事件写入数据库，SSE 从数据库轮询，因此多副本也能
  推送完整事件（但任务本身固定在创建它的副本上跑）；
- api 以非 root 用户运行，自带 HEALTHCHECK。

---

## 2. 前置条件

| 项目 | 要求 |
| --- | --- |
| Docker | Docker Engine 24+ / Docker Desktop，含 Compose v2 |
| 内存 | 2 GB 以上可用（构建镜像时需要更多） |
| 磁盘 | 2 GB 以上，数据库随运行记录增长 |
| 端口 | 默认 `8000` 可被占用；冲突时改 `API_PORT` |
| 网络 | 首次构建需拉取 `python:3.11-slim`、`postgres:16-alpine` |

检查环境：

```bash
docker --version
docker compose version
```

> macOS 上注意：`docker compose` 是 v2 子命令（中间有空格）。老教程里的
> `docker-compose`（v1）已不推荐。

---

## 3. 把代码放到服务器

方式一：Git

```bash
git clone <你的仓库地址> multi
cd multi
```

方式二：从本地同步（排除依赖和本地数据）

```bash
rsync -av --exclude .git --exclude .venv --exclude data --exclude __pycache__ \
  ./ user@server:/opt/multi/
```

服务器上进入目录：

```bash
cd /opt/multi
```

后续所有命令都在这个目录执行。Compose 的项目名固定为 `agon-debate`，与服务所在
目录名无关。

---

## 4. 配置 `.env`

```bash
cp .env.example .env
```

`.env` 会被 Docker Compose 读取，用于替换 `docker-compose.yml` 里的 `${变量}`。

### 4.1 必改项

| 变量 | 作用 | 建议 |
| --- | --- | --- |
| `DEBATE_AUTH_PASSWORD` | 登录密码 | **必改**，12 位以上，别用 `multi` |
| `DEBATE_AUTH_SECRET` | Cookie 签名密钥 | `openssl rand -hex 32` 生成后填入 |
| `DEBATE_AUTH_COOKIE_SECURE` | 仅通过 HTTPS 发送 Cookie | 上 HTTPS 后设为 `true`；纯 HTTP 保持 `false`，否则无法登录 |
| `API_PORT` | 宿主机映射端口 | 8000 被占用时改，如 `8080` |
| `POSTGRES_PASSWORD` | 数据库密码 | 对公网或多租户环境建议修改 |
| `DEBATE_DEFAULT_PROVIDER` | 默认引擎 | 演示用 `mock`，接真实模型改 `openai` |

生成密钥：

```bash
openssl rand -hex 32
```

修改后的 `.env` 片段示例：

```dotenv
DEBATE_AUTH_USERNAME=admin
DEBATE_AUTH_PASSWORD=换成你自己的强密码
DEBATE_AUTH_SECRET=第4步生成的64位十六进制串
DEBATE_AUTH_SESSION_DAYS=7
DEBATE_AUTH_COOKIE_SECURE=false

API_PORT=8000
POSTGRES_PASSWORD=换一个数据库密码
```

说明：

- 修改密码或 `DEBATE_AUTH_SECRET` 会让**所有已登录会话失效**，这是预期行为；
- `DEBATE_AUTH_SECRET` 留空时会从密码派生，因此改密码等价于换密钥；
- 默认密码启动时会打印 warning，看到它说明还没改密码。

### 4.2 接入真实模型

任何兼容 `POST /chat/completions` 的服务都可以（OpenAI、DeepSeek、通义、vLLM、
Ollama 等）：

```dotenv
DEBATE_DEFAULT_PROVIDER=openai
DEBATE_LLM_BASE_URL=https://api.deepseek.com/v1
DEBATE_LLM_API_KEY=sk-xxxxxxxx
DEBATE_LLM_MODEL=deepseek-chat
DEBATE_LLM_TIMEOUT=60
DEBATE_LLM_MAX_TOKENS=16384
```

注意：

- `DEBATE_LLM_BASE_URL` **不要**带尾部 `/chat/completions`；
- 本地 Ollama 示例：`http://host.docker.internal:11434/v1`（macOS/Windows），
  Linux 用 `http://172.17.0.1:11434/v1`，Key 可留空；
- `DEBATE_LLM_MAX_TOKENS` 太小会导致返回 JSON 被截断，建议保持 16384；
- `DEBATE_DEFAULT_PROVIDER` 只是页面默认值，创建运行时仍可逐次切换。

### 4.3 哪些变量会进容器？

Compose 只会把 `docker-compose.yml` 的 `api.environment` 里列出的变量注入容器。
目前包含：数据库、引擎、轮数、LLM、SSE、鉴权等。

以下变量**只在本地直跑时**从 `.env` 生效，Docker 部署时若想调整，需要同时加到
`docker-compose.yml` 的 `api.environment`：

`DEBATE_UPLOAD_MAX_BYTES`、`DEBATE_UPLOAD_MAX_CHARS`、`DEBATE_REFERENCE_CHAR_LIMIT`、
`DEBATE_MAX_ATTACHMENTS`、`DEBATE_CORS_ORIGINS`、`DEBATE_SQL_ECHO`。

另外，`DEBATE_DATABASE_URL` 在 Compose 里被固定为 PostgreSQL，`.env` 中的 SQLite
连接串只对本地直跑有效；`DEBATE_ENV` 也被固定为 `prod`。

---

## 5. 启动

```bash
docker compose up --build -d
docker compose ps
```

预期 `api` 状态为 `Up ... (healthy)`，`db` 也是 `healthy`。

首次启动顺序：构建镜像 → 启动 db → 等 `pg_isready` 通过 → 启动 api → 建表/补列 →
健康检查通过。

看启动日志：

```bash
docker compose logs -f api
```

出现 `Application startup complete.` 即启动完成。`Ctrl+C` 只退出日志，不影响容器。

> 数据库表结构变更（如新增 `mode`、`attachments_json` 列）会在启动时自动补齐，
> 已有数据不会被清空。

---

## 6. 验证部署

### 6.1 页面

1. 打开 `http://服务器地址:8000/`，应 307 跳到 `/login`；
2. 用 `.env` 里的账号密码登录；
3. 登录后显示工作台，右上角出现用户名和「退出」；
4. 打开 `/docs` 可查看 OpenAPI 接口文档。

### 6.2 命令行

```bash
# 健康检查
curl -s http://127.0.0.1:8000/healthz

# 未登录访问 API 应返回 401
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/api/meta

# 登录并保存 Cookie（把密码换成你的）
curl -s -c /tmp/multi.cookies -X POST http://127.0.0.1:8000/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"你的密码"}'

# 带 Cookie 访问应返回 200
curl -s -b /tmp/multi.cookies http://127.0.0.1:8000/api/meta

# 创建一次 mock 运行并查看结果
RUN_ID=$(curl -s -b /tmp/multi.cookies -X POST http://127.0.0.1:8000/api/runs \
  -H 'Content-Type: application/json' \
  -d '{"question":"是否应该重构核心结算系统？","max_rounds":2,"provider":"mock","mode":"debate"}' \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')
curl -s -b /tmp/multi.cookies "http://127.0.0.1:8000/api/runs/$RUN_ID" | python3 -m json.tool
```

全部符合预期，部署完成。

---

## 7. 日常运维

### 7.1 状态与日志

```bash
docker compose ps                 # 容器状态与健康
docker compose logs -f api        # API 日志
docker compose logs --tail=100 db # 数据库日志
docker stats                      # 资源占用
```

### 7.2 重启

```bash
docker compose restart api        # 只重启 API
docker compose up -d              # 应用 .env 变更并重建容器
```

**修改 `.env` 后必须执行 `docker compose up -d`**（不是 `restart`），否则容器不会拿到
新的环境变量。

### 7.3 升级

```bash
git pull                          # 或重新 rsync 代码
docker compose up --build -d
docker compose ps
```

- 命名卷保留，历史运行记录不丢；
- 启动时自动补列；
- 升级后建议重新走一遍第 6 节验证。

### 7.4 备份

数据库逻辑备份：

```bash
mkdir -p backups
docker compose exec -T db pg_dump -U debate -d debate -Fc \
  > "backups/debate-$(date +%F-%H%M).dump"
```

只备份配置和数据卷目录也可以：

```bash
docker run --rm -v agon-debate_pgdata:/data -v "$PWD/backups":/backup \
  alpine tar czf /backup/pgdata-$(date +%F).tar.gz -C /data .
```

### 7.5 恢复

```bash
# 先停 API，避免写入
docker compose stop api

# 方式一：自定义格式 dump
docker compose exec -T db pg_restore -U debate -d debate --clean --if-exists \
  < backups/debate-2026-12-07-1200.dump

# 方式二：数据卷压缩包（会覆盖现有数据卷内容）
docker compose down
docker run --rm -v agon-debate_pgdata:/data -v "$PWD/backups":/backup \
  alpine sh -c 'rm -rf /data/* && tar xzf /backup/pgdata-2026-12-07.tar.gz -C /data'

docker compose up -d
```

### 7.6 停止与清理

```bash
docker compose down        # 停止并删除容器，保留数据卷
docker compose down -v     # 连数据卷一起删（不可恢复，慎用）
docker compose down --rmi local  # 顺便删除本地构建的镜像
```

---

## 8. 域名 + HTTPS（公网部署必做）

不要把 `8000` 端口直接暴露到公网。推荐在前面加一层反向代理，只开放 80/443。

### 8.1 Caddy（最简单，自动申请证书）

`/etc/caddy/Caddyfile`：

```caddyfile
multi.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

```bash
sudo systemctl reload caddy
```

Caddy 默认会正确处理 `X-Forwarded-*` 且不缓冲 SSE。

### 8.2 Nginx

```nginx
server {
    listen 80;
    server_name multi.example.com;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl;
    http2 on;                     # nginx < 1.25 可改为 listen 443 ssl http2;
    server_name multi.example.com;

    ssl_certificate     /etc/letsencrypt/live/multi.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/multi.example.com/privkey.pem;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;

        # SSE：关闭缓冲、加长读超时，否则事件流会被攒住或断开
        proxy_buffering off;
        proxy_cache off;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }
}
```

```bash
sudo nginx -t && sudo systemctl reload nginx
```

### 8.3 开启 Secure Cookie

HTTPS 就绪后，把 `.env` 改为：

```dotenv
DEBATE_AUTH_COOKIE_SECURE=true
```

然后：

```bash
docker compose up -d
```

> 只改这项不用 `--build`。如果 HTTPS 还没好就设了 `true`，浏览器不会保存 Cookie，
> 表现为「密码正确但一直回到登录页」。

### 8.4 防火墙

```bash
# 以 ufw 为例：只开 SSH 和 Web
sudo ufw allow 22/tcp
sudo ufw allow 80,443/tcp
sudo ufw enable
```

端口 `8000` 不要对公网开放；若必须直接暴露，至少配合安全组白名单。

---

## 9. 非 Docker 本地直跑

适合开发调试，使用 SQLite，零外部依赖：

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env   # 默认 sqlite+aiosqlite:///./data/debate.db
uvicorn app.main:app --reload --port 8000
```

打开 <http://127.0.0.1:8000>。数据库文件在 `data/debate.db`。

跑测试：

```bash
pip install -r requirements-dev.txt
pytest -q
```

---

## 10. 故障排查

| 现象 | 常见原因 | 处理 |
| --- | --- | --- |
| `docker compose up` 报端口占用 | 8000 被其他程序占用 | `.env` 里改 `API_PORT=8080`，再 `docker compose up -d` |
| `db` 一直 `unhealthy` | 旧数据卷里是另一个 `POSTGRES_PASSWORD` | 改回原密码；或 `docker compose down -v` 重建（会丢数据） |
| api 反复重启 | 数据库未就绪 / 连接串错误 / 依赖缺失 | 看 `docker compose logs api`，确认 `DEBATE_DATABASE_URL` 未被改坏 |
| 登录提示密码错误 | `.env` 未生效 | 改完 `.env` 要 `docker compose up -d`，再 `logs api` 看是否还有默认密码 warning |
| 登录成功但马上回登录页 | HTTPS 未就绪却设了 `COOKIE_SECURE=true` | 改回 `false` 或先配好 HTTPS |
| 改密码后所有人被踢下线 | 会话密钥由密码派生 | 正常现象；如需独立控制，固定 `DEBATE_AUTH_SECRET` |
| 所有 `/api/*` 返回 401 | 未登录、Cookie 过期、跨站 | 重新登录；检查反向代理是否透传 Cookie 和 `X-Forwarded-Proto` |
| 事件流卡住 / 断开 | 反向代理缓冲或读超时太短 | Nginx 关闭 `proxy_buffering`，加大 `proxy_read_timeout` |
| 上传大文件报错 | 单文件超过 2MB 或变量未进容器 | 调整 `DEBATE_UPLOAD_MAX_BYTES` 并同步到 `docker-compose.yml` |
| 真实模型调用失败 | `base_url` 带 `/chat/completions`、Key 错、超时 | 检查三项配置；临时切回 `mock` 验证服务本身正常 |
| 页面样式没更新 | 浏览器缓存 | 强制刷新（macOS `Cmd+Shift+R`）；服务端文件已随镜像更新 |
| 运行一直 `running` 不结束 | 模型响应慢或心跳超时 | 等 `DEBATE_STALE_RUN_SECONDS`（默认 300s）后自动判残留，或看日志 |

查看容器内实际环境变量（排查配置是否生效）：

```bash
docker compose exec api env | grep DEBATE_
```

---

## 11. 上线检查清单

- [ ] `DEBATE_AUTH_PASSWORD` 已改为强密码
- [ ] `DEBATE_AUTH_SECRET` 已固定为随机值
- [ ] `POSTGRES_PASSWORD` 已修改
- [ ] 模型 Key 通过 `.env` 注入，没有写进代码或提交到仓库
- [ ] 已配置域名 + HTTPS，`DEBATE_AUTH_COOKIE_SECURE=true`
- [ ] 防火墙只开放 80/443（和 SSH），未暴露 8000 与 5432
- [ ] `curl /healthz` 返回 `status=ok` 且 `database=ok`
- [ ] 已完成一次登录 → 创建运行 → 查详情 → 退出的完整验证
- [ ] 已配置数据库定期备份，并演练过一次恢复
- [ ] 反向代理已针对 SSE 关闭缓冲、加长超时

---

## 12. 水平扩展提示

API 与 SSE 无状态、以数据库为中心，可以起多副本；但要注意：

- 后台论证任务在**创建它的副本**内执行，副本崩溃后靠心跳超时标记失败；
- 多副本共享同一个 PostgreSQL 时，SSE 仍能拿到完整事件；
- 高吞吐场景建议把任务执行拆成独立 worker（Celery / Arq / 队列），而不是简单加副本。

单机小规模使用时，保持 1 个 api 副本即可。
