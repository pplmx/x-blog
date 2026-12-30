# X-Blog 部署指南

部署相关配置、环境变量与运维命令。架构见 [architecture.md](./architecture.md)，文档总览见 [docs/README.md](./README.md)。

## 环境要求

| 依赖              | 版本  | 说明                             |
| ----------------- | ----- | -------------------------------- |
| Node.js           | ≥26   | 前端运行                         |
| pnpm              | ≥12   | 前端包管理                       |
| Python            | ≥3.15 | 后端运行                         |
| uv                | -     | Python 包管理                    |
| PostgreSQL (可选) | -     | 生产数据库；默认 SQLite          |

以上为最低版本；精确版本以 `backend/nova/pyproject.toml`、`frontend/aura/package.json`、`frontend/aura/pnpm-workspace.yaml` 和 Docker 镜像标签为准。

## 本地快速开始

```bash
just install    # 安装后端依赖与 git hooks
just init-db    # 示例数据（默认管理员 admin / admin123）
just dev        # 后端 :18888 + 前端 :34567
```

| 服务     | 地址                        |
| -------- | --------------------------- |
| 前端     | http://localhost:34567      |
| 后端 API | http://localhost:18888      |
| API 文档 | http://localhost:18888/docs |

数据库默认使用 SQLite。使用 PostgreSQL 时设置 `DATABASE_URL`，运行 `just migrate`（或启动时由 Alembic 自动升级）。PostgreSQL 测试：

```bash
TEST_DATABASE_URL="postgresql://user:password@host:port/dbname" just test-backend-postgres
```

## Docker 部署

### 环境配置

```bash
cp .env.example .env
# 必须设置至少 32 字节的随机 JWT_SECRET_KEY（python -c "import secrets; print(secrets.token_hex(32))"），否则 Compose 拒绝启动
# 公开域名必须设置 SITE_URL 与 NUXT_PUBLIC_SITE_URL，且为同一 origin
# 必须设置 POSTGRES_PASSWORD（Compose 不再提供默认值；请用 `openssl rand -hex 24` 等 URL 安全字符，含 @ : / ? # % 会破坏 DATABASE_URL）；可选：SMTP_*、VAPID_*
```

`docker compose` 从项目根目录的 `.env` 读取插值变量；本地直接运行后端
（`uv run`）时使用 `backend/nova/.env.example`。

`SITE_URL` 用于 RSS/Atom、sitemap 和邮件里的绝对链接；`NUXT_PUBLIC_SITE_URL` 用于页面 OG/JSON-LD。两者不一致会导致链接和元数据指向不同域名。非 development 环境未设置 `SITE_URL` 时启动日志会告警。

后台会话过期时间：`JWT_EXPIRE_DAYS`（默认 1 天）、`JWT_EXPIRE_MINUTES`（设置后优先，适合短会话）、`READER_TOKEN_EXPIRE_DAYS`（读者端默认 30 天）。

实验/功能开关默认关闭，通过 `NUXT_PUBLIC_<FLAG>` 与后端 `Settings` 环境变量在运行时
开启；约定、验证路径与实验记录见 [experiments.md](./experiments.md)。

管理员 Passkey（WebAuthn）默认从 `SITE_URL` 推导 RP ID 与 origin；浏览器访问
的 origin 与 `SITE_URL` 不同时设置 `WEBAUTHN_ORIGIN`（多个 origin 逗号分隔），
需要时设置 `WEBAUTHN_RP_ID` / `WEBAUTHN_RP_NAME`。本地开发默认也接受
`http://localhost:34567` 与 `http://localhost:3000`，详见
[passkeys.md](./passkeys.md)。公开的 `/llms.txt`、`/posts/{slug}.md`、`/pages/{slug}.md`
与 `/mcp` 只读内容面由同一站点提供，契约见 [agent-surface.md](./agent-surface.md)。

### 启动与数据卷

```bash
docker compose up -d --build
docker compose logs -f
docker compose down
```

`docker compose down` 保留所有命名卷（PostgreSQL、uploads、avatars）。`docker compose down -v`
会同时删除这三个数据卷（包括全部文章与上传文件），只应在确认已有可恢复备份后的临时环境使用。

首次启动自动建库并执行 `alembic upgrade head`；迁移 `793cadba80c9` 安装 `pg_trgm` 扩展，数据库角色需要 trusted extension 权限。

PostgreSQL 18+ 镜像把 `PGDATA` 改为版本目录（19 为 `/var/lib/postgresql/19/docker`），compose 挂载父目录 `/var/lib/postgresql`。旧卷升级需不能只改镜像 tag：

```bash
docker compose exec -T postgres pg_dump -U xblog xblog > xblog-17.sql  # 旧容器仍在时导出
# 先备份 uploads/avatars（infra/backup.sh 会一并打包），再只移除 PostgreSQL 数据卷。
docker compose down
docker volume rm "$(basename "$PWD")_pgdata"   # 仅删除数据库卷，保留 uploads/avatars
docker compose up -d postgres                  # 新镜像首次 initdb（迁移随后端启动执行）
docker compose exec -T postgres psql -U xblog -d xblog < xblog-17.sql  # 导入业务数据
docker compose up -d --wait                    # 启动 backend/worker/frontend 并等待健康检查
```

若 `COMPOSE_PROJECT_NAME` 或部署目录名不同，先 `docker volume ls` 确认 PostgreSQL 卷名；
不要用 `docker compose down -v`（它会同时删除上传文件与头像卷）。

### 手动部署（GitHub Actions）

CD 已暂停：推送 `main` 或 tag 不会部署。`Deploy` 工作流仅通过 `workflow_dispatch` 手动运行，配置全部必需的 Actions secrets（`SERVER_HOST`、`SERVER_USER`、`SSH_KEY`、`SERVER_KNOWN_HOSTS`）后，构建并推送 arm64 镜像，再按 digest 部署到 `/opt/x-blog`。`Test` 的 `docker-build` job 同样构建并启动 compose 栈验证镜像。

服务器需要 Git、Docker、Compose v2，`/opt/x-blog` 仓库 clone，以及限制为 `main` 的 `production` environment。部署脚本使用临时 SSH/Docker 凭据并在结束后清理。Oracle Cloud Always Free（ARM64）完整步骤见 [deployment-oracle.md](./deployment-oracle.md)。

### Redis / Valkey 与邮件（可选）

- **Valkey**：compose 默认启动 `valkey` 服务，提供跨 worker 限流桶、L2 缓存与缓存失效广播。设置 `VALKEY_URL` 启用；不可用时回退到进程内状态（多 worker 下各自持有副本）。`VALKEY_RECONNECT_SECONDS` 控制重连间隔。
- **Web Push**：生成 VAPID 密钥对（P-256 ES256）填入 `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` / `VAPID_SUBJECT`。未配置时 `/api/push/*` 返回 503，前端隐藏订阅按钮。生成命令见 `backend/nova/.env.example` 相关说明。
- **Webmention（可选，默认关闭）**：接收设 `WEBMENTION_ENABLED=true` 并配对前端 `NUXT_PUBLIC_WEBMENTION_ENABLED=true`；出站发送另设 `WEBMENTION_OUTBOX_ENABLED=true` 与 `NUXT_PUBLIC_WEBMENTION_OUTBOX_ENABLED=true`；边界见 [webmentions.md](./webmentions.md)。
- **文章更新摘要（可选，默认关闭）**：后端 `POST_UPDATES_ENABLED=true` 暴露 `GET /api/posts/{slug}/updates`，前端配对 `NUXT_PUBLIC_POST_UPDATES_ENABLED=true` 在文章页展示公开版本间的非敏感变化摘要（字段名与正文行数差，不返回历史正文）；见 [experiments.md](./experiments.md)。
- **AI 翻译草稿（可选，默认关闭）**：使用远程模型 API（不自托管模型），设置
  `AI_TRANSLATION_ENABLED=true`、`AI_TRANSLATION_API_URL=https://.../v1`（或完整端点）、
  `AI_TRANSLATION_API_FORMAT=chat-completions|responses|anthropic-messages`（默认
  `chat-completions`）、`AI_TRANSLATION_API_KEY`、`AI_TRANSLATION_MODEL`，并配对前端
  `NUXT_PUBLIC_AI_TRANSLATION_ENABLED=true`；可信局域网 HTTP 端点需显式设置
  `AI_TRANSLATION_ALLOW_INSECURE_HTTP=true`；仅管理员显式确认后发送标题/摘要/正文并创建
  未发布草稿供人工审核。AI 摘要建议复用同一套 provider 配置，单独由
  `AI_SUMMARY_ENABLED=true` 与前端 `NUXT_PUBLIC_AI_SUMMARY_ENABLED=true` 开启，建议只返回
  编辑器，需人工点击应用并保存；AI 审阅建议另由 `AI_REVIEW_ENABLED=true` 与前端
  `NUXT_PUBLIC_AI_REVIEW_ENABLED=true` 开启，只显示建议不自动改稿。详见
  [translations.md](./translations.md)。
- **邮件**：设置 `SMTP_HOST`、`SMTP_PORT`、`SMTP_USER`、`SMTP_PASSWORD`、`SMTP_FROM`。未配置时邮件 fail-closed。`worker` 服务运行 Procrastinate（PostgreSQL only），每分钟 sweep 定时文章，并在周一 08:00（`WEEKLY_DIGEST_TIMEZONE`，默认 `Asia/Shanghai`）发送每周精选，以及每月 1 日 09:00（同一时区）向开启 `email_monthly_recap` 的读者发送上月阅读回顾；可用 `SCHEDULED_POSTS_CRON` / `WEEKLY_DIGEST_CRON` / `MONTHLY_READING_RECAP_CRON` 覆盖。升级已有数据库时，迁移 `f1c59affd4eb` 与 worker 启动会自动把已到期历史文章标记为已通知，避免补发。
- **手动触发/预览**：`just worker`；`uv run python -m app.digest_cli send-weekly [--dry-run]` / `send-monthly-recap [--dry-run]`；或管理员 `POST /api/admin/digests/send-weekly?dry_run=true`。没有 worker 时公开读路径仍有 fire-on-read 定时文章 sweep（每次最多 `SCHEDULED_POST_READ_FANOUT_LIMIT` 篇）。
- **本地 Valkey 集成测试**：`just valkey` + `just test-valkey`。
- **WebSub 实时推送（可选，默认关闭）**：设置 `WEBSUB_HUB_URL` 后（需要显式关闭时设 `WEBSUB_ENABLED=false`），worker 每分钟向 hub 发布新可见文章（`WEBSUB_TOPIC_URL` 默认 `<SITE_URL>/rss/feed.xml`，`WEBSUB_PUBLISH_CRON` 可覆盖周期），主 `/rss/feed.xml` 响应附带 `Link: <topic>; rel="self", <hub>; rel="hub"` 发现头；hub 失败保留待重试，未配置时不产生任何外发请求。

## 本地分离部署

后端与前端在不同机器时，后端以 `uv run uvicorn app.main:app --host 0.0.0.0 --port 18888` 启动（或 `uv run fastapi dev/run`）。应用层 `max_body_size` 为 6 MB，图片/头像上传上限 5 MB（音频上传已移除）。Nuxt API 代理与 Caddy 通用路由同样按 6 MB 请求体上限拒绝超限请求；备份媒体归档恢复端点单独放宽到 130 MiB（后端上限 128 MiB + 分帧），Caddy 与 Nuxt 代理均按该路由放行。普通 API 请求默认 30 秒超时；`/api/admin/backup*` 与 `/api/export/*` 长任务使用 300 秒超时，与 Caddy 5 分钟请求/响应预算一致。

前端通过 Nuxt 同源代理转发 `/api/**`，默认 `http://localhost:18888`；异机时设置服务端变量：

```bash
echo "NUXT_PROXY_TARGET=http://<后端IP>:18888" > frontend/aura/.env
```

**不要用 `NUXT_API_URL` 指向远程后端**：它会被注入浏览器端，导致跨源 CORS 预检失败（`ALLOWED_ORIGINS` 默认只允许本地开发源）。详见 [frontend/aura/README.md](../frontend/aura/README.md)。

## 限流、信任代理与观测

- **限流**：按端点独立限流，环境变量为 `RATE_LIMIT_READ_PER_MINUTE`、`RATE_LIMIT_WRITE_PER_MINUTE`、`RATE_LIMIT_AUTH_PER_MINUTE`、`RATE_LIMIT_REGISTER_PER_MINUTE`、`RATE_LIMIT_NEWSLETTER_PER_MINUTE`、`RATE_LIMIT_SEARCH_PER_MINUTE`、`RATE_LIMIT_COMMENT_PER_MINUTE`、`RATE_LIMIT_EXPORT_PER_MINUTE`、`RATE_LIMIT_PREVIEW_MINT_PER_MINUTE`、`RATE_LIMIT_PREVIEW_OPEN_PER_MINUTE`、`RATE_LIMIT_WEBMENTION_PER_MINUTE`、`RATE_LIMIT_AI_PER_MINUTE`。默认值见 `docker-compose.yml`。
- **信任代理**：`TRUSTED_PROXIES` / `FRONTEND_TRUSTED_PROXIES` 接受逗号分隔的 IP/CIDR 或 `*`。compose 默认端口只绑定 `127.0.0.1`，因此默认 `*`；若放宽绑定到局域网/公网，必须同时改成实际代理 IP/CIDR，否则客户端可伪造 `X-Forwarded-For` 绕过限流。未设置时忽略 XFF，所有客户端按 TCP 对端共享一个桶。
- **指标**：设置 `METRICS_TOKEN` 后暴露 `GET /metrics`（Bearer 鉴权，未设置返回 404）。多 worker 使用 `PROMETHEUS_MULTIPROC_DIR`（compose 已配置）；应用、队列、worker 心跳和 Web Vitals 指标定义见 `backend/nova/app/infra/metrics.py` 与 `backend/nova/app/infra/observability.py`，告警与仪表盘在 `infra/prometheus/`、`infra/grafana/`。
- **负载测试**：`just load-test BASE=http://localhost:34567 DURATION=30 CONCURRENCY=20`。先测基线，再改缓存/索引；测试会触发限流，必要时在测试环境放宽 `RATE_LIMIT_*`。

## 初始化数据

### 本地开发（SQLite）

```bash
just init-db
# 示例数据，默认管理员：admin / admin123
```

### Docker Compose 部署

首次启动自动执行数据库迁移；创建初始管理员使用容器内的初始化模块。生产环境必须显式提供 `ADMIN_PASSWORD`：

```bash
read -rsp 'Admin password: ' ADMIN_PASSWORD; echo
docker compose exec -e ADMIN_PASSWORD="$ADMIN_PASSWORD" backend \
  python -m app.init_admin
unset ADMIN_PASSWORD
```

该命令只在 `admin` 不存在时创建超级管理员，不导入示例文章；`ADMIN_PASSWORD` 仅用于这条命令，无需写入 `.env`。

部署状态与发布流程见 [RELEASING.md](./RELEASING.md)；文档总览见 [docs/README.md](./README.md)。
