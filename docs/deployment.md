# X-Blog 部署指南

一个优雅、简洁的博客系统部署方案。

---

## 环境要求

| 依赖              | 版本  | 说明                             |
| ----------------- | ----- | -------------------------------- |
| Node.js           | ≥26   | 前端运行                         |
| pnpm              | ≥12   | 前端包管理                       |
| Python            | ≥3.14 | 后端运行                         |
| uv                | -     | Python 包管理 (推荐)             |
| PostgreSQL (可选) | -     | 生产环境数据库 (默认使用 SQLite) |

---

## 数据库配置

### 默认 (SQLite)

开箱即用，无需额外配置。

### 生产环境 (PostgreSQL)

```bash
# 生产数据库驱动已在 pyproject.toml（psycopg 3），无需额外安装
# 配置环境变量
echo "DATABASE_URL=postgresql://user:password@localhost:5432/xblog" > backend/nova/.env

# 初始化数据库
cd backend/nova && uv run python scripts/init_db.py

# 启动后端
uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 18888
```

### 测试 (PostgreSQL)

后端测试默认使用 SQLite，但支持通过 TEST_DATABASE_URL 环境变量切换到 PostgreSQL：

```bash
# 运行后端测试 (PostgreSQL)
TEST_DATABASE_URL="postgresql://user:password@host:port/dbname" just test-backend-postgres

# 运行完整测试套件 (PostgreSQL)；worker 默认 8，避免 -n auto 打爆 max_connections
TEST_DATABASE_URL="postgresql://user:password@host:port/dbname" uv run pytest -n 8
```

---

## 快速开始

### 方式一：一键启动（推荐）

```bash
# 1. 克隆项目
git clone https://github.com/pplmx/x-blog.git
cd x-blog

# 2. 安装依赖
just install

# 3. 启动开发服务器
just dev
```

访问 http://localhost:34567

### 方式二：分别启动

```bash
# 终端 1 - 后端
cd backend/nova
uv sync
uv run uvicorn app.main:app --reload --port 8000

# 终端 2 - 前端
cd frontend/aura
pnpm install
pnpm dev
```

---

## Docker 部署（生产环境）

### 1. 环境配置

```bash
# 后端配置
cp backend/nova/.env.example backend/nova/.env
# 编辑 backend/nova/.env，设置 JWT_SECRET_KEY

# Docker Compose 默认使用 PostgreSQL + 自动建表
# 如需自定义 PostgreSQL 密码:
export POSTGRES_PASSWORD=your-strong-password

# 前端配置 (可选) - Nuxt 使用 Docker 环境变量
```

**站点公开 URL（必配）**：后端用它生成 RSS/Atom item 的 `<link>`、sitemap 的
`<loc>` 以及邮件里的链接（`routers/rss.py`、`emailer.py`）。不设置时默认
`http://localhost:3000`，feed/sitemap/邮件里的所有绝对链接都会指向一个谁也访问
不到的本地回环地址；后端在非 development 环境启动时也会打印一条醒目告警提示。
compose 的默认值跟随前端的 `NUXT_PUBLIC_SITE_URL`，两个服务的 origin 保持一致：

```bash
# backend/nova/.env（或 compose 环境变量）
SITE_URL=https://your.blog.example

# 前端（构建产物里生效，运行时覆盖 runtimeConfig.public.siteUrl）——两个值必须指向同一 origin
# NUXT_PUBLIC_SITE_URL=https://your.blog.example
```

### 登录会话有效期（session expiry）

后台 JWT 自带到期时间（`exp` claim），到期后前端自动登出并把受保护页面（如 `/admin` 仪表盘）重定向到登录页：

- `JWT_EXPIRE_DAYS`：后台登录有效期（整天数，默认 `1` 天）。
- `JWT_EXPIRE_MINUTES`：更短的会话（如 `30` 表示 30 分钟）；设置后优先于 `JWT_EXPIRE_DAYS`。需要“30 分钟就过期”的管理会话用这个。
- `READER_TOKEN_EXPIRE_DAYS`：读者端登录有效期（默认 `30` 天，读者 JWT 更短于后台避免长期滞留）。

修改后重启后端生效；会话到期不依赖重启（`exp` 由服务端校验）。

### 2. 一键启动

```bash
# 启动全部服务 (PostgreSQL + Backend + Frontend)
docker compose up -d --build

# 查看日志
docker compose logs -f

# 停止服务
docker compose down

# 停止并删除数据卷 (清空数据库)
docker compose down -v
```

**注意**: 首次启动时，PostgreSQL 自动创建数据库和用户。FastAPI 在启动时通过 Alembic 将 schema 升级到最新版本 (base `alembic upgrade head`)，无需手动初始化。迁移 `793cadba80c9` 会安装 `pg_trgm` 扩展并创建三个 GIN 索引；数据库角色需要安装 trusted extension 的权限，否则启动迁移会失败。

### PostgreSQL 19 数据卷路径

官方 `postgres:18+` 镜像把 `PGDATA` 改成了版本目录，19 的实际数据目录是
`/var/lib/postgresql/19/docker`，镜像声明的卷是它的父目录
`/var/lib/postgresql`。因此 compose 必须挂载：

```yaml
volumes:
  - pgdata:/var/lib/postgresql
```

挂到 `/var/lib/postgresql/data` 不会覆盖真正的 `PGDATA`，数据库会写进容器可写层，
容器重建即丢失；旧 17 卷还会让 19 entrypoint 报数据目录版本不兼容。

从 17 升级到 19 不能只改镜像 tag。推荐用旧镜像导出、换新卷、再用新镜像导入：

```bash
# 1) 旧 17 容器仍在时导出
docker compose exec -T postgres pg_dump -U xblog xblog > xblog-17.sql

# 2) 停服务并移除旧卷（确认备份成功后再执行）
docker compose down -v

# 3) 用 19 启动（首次会 initdb + alembic 建 schema），再导入业务数据
docker compose up -d postgres
docker compose exec -T postgres psql -U xblog -d xblog < xblog-17.sql
```

若保留旧卷名 `pgdata`，19 会明确报错而不是静默初始化空库——这是有意的安全行为。

### GitHub Actions 手动部署

持续部署（CD）已暂停：向 `main` 推送提交或发布 release tag 都不会触发部署，发布本身也不部署。`Deploy` 工作流只保留显式手动触发（`workflow_dispatch`），需要配置全部四个服务器 secrets；缺少任意一项时 `preflight` job 会在构建前快速失败，不会把镜像推进 GHCR。

`Deploy` 会为手动选择的 commit 构建并推送后端、前端镜像，再按镜像 digest 部署。两个镜像同时由 `Test` 的 `docker-build` job 构建（`push: false`），所以 Dockerfile 出问题会在测试阶段就失败，而不是等到部署。

> **Oracle Cloud Always Free（ARM64）**：从创建实例到备份的完整步骤见
> [deployment-oracle.md](./deployment-oracle.md)。CI 在 GitHub 的 arm64
> runner 上原生构建 `linux/arm64` 镜像，A1 实例直接拉取。

服务器需要：

- 在 `/opt/x-blog` 放置此仓库的 Git clone，并允许部署用户执行 `git fetch`。
- 安装 Git、Docker 和支持 `docker compose up --wait` 的 Docker Compose。
- 在仓库 Actions secrets 中配置全部四项：`SERVER_HOST`、`SERVER_USER`、`SSH_KEY` 和 `SERVER_KNOWN_HOSTS`。
  缺任意一项时，`Deploy` 的 `preflight` job 会直接失败，`build-and-push` 与 `deploy` 不会运行——不会先花十分钟把镜像推进 GHCR 再在 ssh 处失败。
- 创建受保护的 `production` environment，并限制为 `main` 分支；建议配置 required reviewers。
- 为 `main` 启用分支保护，要求 `Test` 状态检查通过。

`SERVER_KNOWN_HOSTS` 应保存目标主机完整的 OpenSSH `known_hosts` 记录（主机名、key 类型和公钥），并通过可信渠道核对服务器 SSH host key，不能只信任首次网络扫描结果。部署使用临时 SSH 和 Docker 凭据目录，拉取完成或失败后都会清理私钥与 GHCR token。

### 2.5 (可选) Web Push 推送通知

读者可在浏览器订阅新文章推送。启用需生成一次 ES256 (P-256) VAPID 密钥对并写入后端 `.env`：

```bash
cd backend/nova
cp .env.example .env
uv run python -c "import base64; from cryptography.hazmat.primitives.asymmetric import ec; k=ec.generate_private_key(ec.SECP256R1()); p=k.public_key().public_numbers(); print('VAPID_PUBLIC_KEY='+base64.urlsafe_b64encode(b'\x04'+p.x.to_bytes(32,'big')+p.y.to_bytes(32,'big')).rstrip(b'=').decode()); print('VAPID_PRIVATE_KEY='+base64.urlsafe_b64encode(k.private_numbers().private_value.to_bytes(32,'big')).rstrip(b'=').decode())"
```

把输出的两个值填入 `.env` 的 `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY`，并设置 `VAPID_SUBJECT=mailto:you@example.com`，然后重启后端。未配置时所有 `/api/push/*` 端点 fail-closed 返回 503，前端订阅按钮自动隐藏。

### 2.6 (可选) 邮件通知与每周精选

读者可在 `/notifications` 打开「邮件」类开关：按事件（新文章 / 回复 / 讨论新评论）逐封发送到注册邮箱，或开启「每周精选」每周汇总一封本站新文章邮件。启用需配置 SMTP：

```bash
# backend/nova/.env
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_USER=you@example.com
SMTP_PASSWORD=***
SMTP_FROM="X-Blog <noreply@example.com>"
SITE_URL=https://your.blog.example
```

未配置 `SMTP_HOST` 时邮件 fail-closed（不发送）。定时任务由 `docker-compose.yml` 的 `worker` 服务执行：它运行 Procrastinate（Postgres-only），每 1 分钟扫描一次跨过 `publish_at` 的定时文章并触发 fan-out，每周一 08:00（`WEEKLY_DIGEST_TIMEZONE`，默认 `Asia/Shanghai`）发送每周精选。`SCHEDULED_POSTS_CRON` / `WEEKLY_DIGEST_CRON` 可覆盖 cron 表达式。

**升级已有数据库时先确定通知截止点。** 新增 `new_post_notified_at` 之前的已发布定时文章该字段为 `NULL`；如果直接启动 worker，周期性 sweep 会把它们全部当作待通知并补发。数据迁移 `f1c59affd4eb` 会在升级时把当时已经到期的历史文章 stamp 为已通知，worker 也会在启动前先跑同一套迁移；正常部署不需要手工命令。

需要自定义 cutoff（例如先预览迁移会覆盖多少篇）时，仍可用：

```bash
cd backend/nova
DATABASE_URL='postgresql://...' uv run python scripts/stamp_scheduled_notifications.py \
  --before 2026-12-09T00:00:00Z          # dry-run
DATABASE_URL='postgresql://...' uv run python scripts/stamp_scheduled_notifications.py \
  --before 2026-12-09T00:00:00Z --apply  # write the stamps
```

手动/迁移期仍可运行同一套任务：

```bash
# 本地前台跑 worker（需要 PostgreSQL DATABASE_URL；首次启动会建 Procrastinate 表）
just worker

# 立即发送或预览本周精选（不依赖 worker 常驻）
cd backend/nova
uv run python -m app.digest_cli send-weekly
uv run python -m app.digest_cli send-weekly --dry-run
```

管理员也可用 `POST /api/admin/digests/send-weekly`（加 `?dry_run=true` 预览）手动触发。每个读者的 `digest_sent_at` 记录上次发送时间保证幂等；Postgres 下用 advisory lock 防止周期性 job 与手动触发重叠时重复发送。没有 worker 服务时，定时文章的 fan-out 仍由公开读路径的 fire-on-read sweep 兜底，但通知会延迟到下一次访问。读路径每次最多 claim `SCHEDULED_POST_READ_FANOUT_LIMIT`（默认 5）个到期文章，避免一次公开请求 fan-out 上千篇文章；Procrastinate worker 仍以 `limit=None` 每分钟处理完整积压。

本地验证共享 Valkey 路径（无需 Docker）：

```bash
just valkey          # 终端 1：本地 :6380
just test-valkey     # 终端 2：真实 EVAL + pub/sub 集成测试
```

### 3. 访问服务

| 服务     | 地址                        |
| -------- | --------------------------- |
| 前端     | http://localhost:34567      |
| 后端 API | http://localhost:18888      |
| API 文档 | http://localhost:18888/docs |

---

## 本地分离部署

后端和前端在不同机器时：

### 后端（服务器/VM）

```bash
cd backend/nova
uv sync
uv run uvicorn app.main:app --host 0.0.0.0 --port 18888
```

FastAPI 0.166 的 CLI 也可用：entrypoint 已在 `backend/nova/pyproject.toml` 配置为
`app.main:app`，因此在 backend 目录执行 `uv run fastapi dev` 或 `uv run fastapi run`
即可；现有 `just backend` 的 uvicorn 路径保持不变。应用层还设置了 6MB 的
`max_body_size`，与 Caddy/Nuxt proxy 的上限一致，作为直连后端时的兜底；上传接口仍有
自己的 5MB 文件限制。

### 前端（本地 Windows）

```bash
cd frontend/aura
pnpm install
pnpm dev
```

前端自带同源 API 代理（`server/routes/api/[...path].ts`）：浏览器只请求 Nuxt 自身的
`/api/**`，由 Nuxt 服务端转发到后端。因此**本地开发默认无需新建 `.env` 文件** —— 代理
默认目标即本机 `http://localhost:18888`，无论用 `http://localhost:34567` 还是
`http://10.112.9.49:34567`（局域网 IP）访问都走同源代理，不产生跨域。

后端在**别的机器**上时，用服务端专属变量指定代理目标（不会注入浏览器端）：

```bash
# 前端与后端异机：指定 Nuxt 代理转发到的后端地址
echo "NUXT_PROXY_TARGET=http://<后端IP>:18888" > frontend/aura/.env
```

> **不要使用 `NUXT_API_URL` 指向远程后端**。`NUXT_API_URL` 会被注入浏览器端
> `runtimeConfig.public.apiUrl`，使浏览器绕过 Nuxt 代理**直连**后端 —— 跨源请求会触发
> CORS 预检，而后端 `ALLOWED_ORIGINS` 默认只允许 `localhost:3000/34567`；一旦用局域网 IP
> 访问站点，预检即被拒绝，表现为所有接口 `Failed to fetch`（后端日志无对应请求）。
> 若确认走的是受控的直连拓扑，需同时把访问源 URL 加入后端 `ALLOWED_ORIGINS`。

---

## 限流与可信代理

所有生产 API 端点都带速率限制（默认按端点区分：读 120/min、写 30/min、登录 10/min、**注册 5/min**、搜索 60/min、评论 20/min、导出 10/min、预览链接签发 10/min/管理员、预览链接打开 60/min/有效 token）。每个值都可通过同名环境变量覆盖，例如 `RATE_LIMIT_WRITE_PER_MINUTE=60`。读者注册（`RATE_LIMIT_REGISTER_PER_MINUTE`）比登录更严，因为开放注册是典型的垃圾账号/滥用入口。

预览链接限流分别使用 `RATE_LIMIT_PREVIEW_MINT_PER_MINUTE`（按管理员账号计数）和 `RATE_LIMIT_PREVIEW_OPEN_PER_MINUTE`（按通过签名校验的预览 token 计数；篡改/无效 token 共用客户端 IP 桶，避免轮换垃圾 token 绕过限流），一个管理员或一个链接的突发请求不会影响其他管理员或链接。

> **注意**：`RATE_LIMIT_PER_MINUTE` 是历史遗留的无效变量，代码不读取它，请使用上面按端点的变量名。

### Valkey（多 worker 共享状态）

`docker-compose.yml` 自带一个不持久化的 `valkey:9-alpine` 服务，后端默认通过
`VALKEY_URL=redis://valkey:6379/0` 连接。它承担三件事：

- **限流桶共享**：per-route 限流由异步依赖（`app/rate_limit.py`）通过 Valkey
  原子计数执行，多个 uvicorn worker 不再各自放大同一 IP 的配额；slowapi 的
  进程内 `MemoryStorage` 只做每 worker 的兜底，不再走同步 Redis。Valkey
  连接/命令失败时，异步限流器在 30 秒内自动降级为每个 worker 自己的内存桶，
  服务不中断，但限流会暂时按 worker 放大。连接 supervisor 会按
  `VALKEY_RECONNECT_SECONDS`（默认 5 秒）重试，启动时 Valkey 不可用也能恢复。
- **二级缓存（L2）**：文章列表、RSS/Atom/sitemap、系列详情和最终搜索响应在
  进程内 L1 之外，再以序列化 JSON 存一份到 Valkey。搜索缓存 key 包含查询、
  分页、筛选和排序，TTL 300 秒，文章/评论计数、分类或标签写入时按版本失效；
  宽泛搜索（例如 50k 语料上的 `评论`）首请求约 4.1 秒，L1 命中约 26 毫秒。
  L1 未命中时从 L2 回填，多个 worker/重启后不必立刻回数据库。相同 cache key
  的冷填充由进程内 single-flight + Valkey 短租约串行化；条目 60 秒内视为
  fresh，60–300 秒返回旧结果并由一个后台任务刷新（stale-while-revalidate），
  300 秒后过期。
  `SEARCH_TIMEOUT_SECONDS`（默认 8）限制单次搜索构建，超时返回 503 而不是无限占用
  worker。手动部署 workflow 在栈健康后会运行 `docker compose run --rm --no-deps
  backend python scripts/warm_search_cache.py`，按 `search_logs` 的热门查询预热
  共享缓存；也可手工运行 `just search-cache-warm`。这只覆盖已知热词，不会让首次
  出现的宽泛查询变快。
- **缓存失效广播**：文章/系列/分类/标签等写入后，清缓存的 worker 向
  `xblog:cache:invalidate` 发布带版本号的消息。每个 L2 键包含其 namespace 的
  版本号；清缓存只提升版本，不逐键删除，其他 worker 收到消息后立即切换版本并
  丢弃 L1，旧键等 TTL 自然过期。

`VALKEY_URL` 留空（或不启动 valkey 服务）时，应用仍可单 worker 运行：所有缓存
和限流退回进程内实现，语义正确，但多 worker 下会各自持有副本。Valkey 只存运行时
状态，不持久化；重启后限流窗口和缓存自然重建。worker 只删除成功的 Procrastinate
job，失败 job 保留用于排查。

### 应用、缓存与 worker 指标

设置 `METRICS_TOKEN` 后，后端暴露 `GET /metrics`（Prometheus 文本格式），抓取时
必须带 `Authorization: Bearer <METRICS_TOKEN>`；未设置时该路径返回 404，避免
意外公开运行状态。

后端默认以两个 uvicorn worker 运行，因此应用计数器使用
`prometheus_client` 的 multiprocess 模式。compose 已为 backend 设置
`PROMETHEUS_MULTIPROC_DIR=/tmp/xblog-prometheus` 并挂载一次性 tmpfs；任何 worker
被 Prometheus 抓取时，都能聚合所有 worker 的指标。单进程本地运行可以不设置该
变量，指标会自动退回进程内模式。

应用指标：

- `xblog_http_requests_total{method,path,status}`：按匹配到的路由模板（而不是原始
  URL）统计请求数；避免路径参数造成高基数。
- `xblog_http_request_duration_seconds{method,path}`：请求耗时直方图，可计算
  p50/p95/p99。
- `xblog_cache_l2_requests_total{namespace,result}`：L2 缓存查询结果
  （`hit`/`miss`/`disabled`/`error`）。
- `xblog_search_route_total{route,reason}`：CJK 搜索路由决策数；label 是固定
  词汇（`candidate`/`empty`/`fallback` 及 planner reason），不含查询文本。
- `xblog_search_route_plan_seconds` / `xblog_search_route_candidates`：路由
  决策耗时和候选数直方图，用于阈值调优；多个 worker 通过同一 multiprocess
  目录聚合。
- `xblog_web_vital_lcp_milliseconds` / `xblog_web_vital_inp_milliseconds` /
  `xblog_web_vital_cls_score` / `xblog_web_vital_ttfb_milliseconds`：浏览器
  `POST /api/vitals` beacon 上报的 Core Web Vitals，按 `rating` 和固定
  `route` bucket（`home`/`post`/`search`/`admin`/`reader`/`content`/`other`）
  分桶；请求不携带完整 URL、查询串或读者身份。

队列指标（仅 PostgreSQL）：

- `xblog_queue_jobs{queue,status}`：按队列和状态（`todo`/`doing`/`succeeded`/
  `failed`/`cancelled`）统计 job 数。`todo` 持续增长表示 worker 落后，
  `failed` 非零表示需要排查。
- `xblog_workers`：注册过心跳的 worker 数。
- `xblog_worker_heartbeat_age_seconds`：最新心跳距今秒数；持续变大说明 worker
  已停止。
- `xblog_scheduled_posts_due`：已到发布时间但 `new_post_notified_at` 仍为空的文章数
  （gauge，SQLite 和 PostgreSQL 都暴露）。持续大于 50 说明定时文章 fan-out 积压，
  `infra/prometheus/xblog-alerts.yml` 对应告警。

SQLite 开发/测试环境仍会返回应用与 L2 指标，只是不包含 Procrastinate 队列表的
章节。

```yaml
# prometheus.yml
scrape_configs:
  - job_name: xblog
    authorization:
      credentials: <METRICS_TOKEN>
    static_configs:
      - targets: ["backend:18888"]
```

Prometheus 与后端同处 compose 网络时可直接抓 `backend:18888`。若从宿主机经
Caddy 抓取，`infra/caddy/Caddyfile` 的 `/metrics` 默认只允许回环地址；把
Prometheus 的来源 IP 加入 `@internal remote_ip` 才能经边缘访问。告警规则模板在
`infra/prometheus/xblog-alerts.yml`，用 Prometheus 的 `rule_files` 加载；覆盖
5xx 比例、p95 延迟、队列积压、失败 job、无 worker、心跳过期、搜索路由
决策变慢/未回填（`no_sidecar`），以及定时文章 fan-out 积压
（`xblog_scheduled_posts_due`），以及 Web Vitals 的 LCP/INP/CLS/TTFB p75
阈值。Grafana 可直接导入
`infra/grafana/xblog-dashboard.json`（选好 Prometheus 数据源）；Grafana 本身
不在 compose 栈内。

常用查询：

```promql
# 5xx 比例
sum(rate(xblog_http_requests_total{status=~"5.."}[5m]))
/
sum(rate(xblog_http_requests_total[5m]))

# p95 请求延迟
histogram_quantile(
  0.95,
  sum(rate(xblog_http_request_duration_seconds_bucket[5m])) by (le)
)

# L2 命中率（排除 disabled）
sum(rate(xblog_cache_l2_requests_total{result="hit"}[5m]))
/
sum(rate(xblog_cache_l2_requests_total{result=~"hit|miss"}[5m]))
```

### 负载测试

`just load-test` 是一个不引入新框架的轻量并发脚本，默认请求首页、文章列表和
CJK 搜索：

```bash
just load-test BASE=http://localhost:34567 DURATION=30 CONCURRENCY=20
```

输出请求数、RPS、错误率和 p50/p95/p99。先在 compose（2 个 uvicorn worker +
Valkey）或本地 e2e 栈上跑一次基线，再变更缓存/索引/搜索路由后复测。负载测试会
触发限流；如需要纯吞吐基线，请使用测试环境放宽 `RATE_LIMIT_*` 或设置
`TRUSTED_PROXIES`。

### 为什么需要 TRUSTED_PROXIES

后端通过 `request.client.host`（TCP 对端）识别客户端。当请求经由代理转发（本仓库的 docker-compose 前端 Nuxt 代理，或 nginx），后端看到的对端是**代理容器/节点的 IP**，而不是真实访客 IP —— 所有访客会共享同一个限流桶，按 IP 的限流保护失效。

`TRUSTED_PROXIES` 让后端信任来自这些代理的 `X-Forwarded-For` 头取回真实客户端 IP。
值支持逗号分隔的精确 IP 或 CIDR：

```bash
TRUSTED_PROXIES=172.20.0.2,10.0.0.0/8,2001:db8::/32
TRUSTED_PROXIES=*
```

- **默认 compose 拓扑**：`backend` 和 `frontend` 的宿主机端口都只绑定
  `127.0.0.1`，宿主机 Caddy/本地操作员是唯一外部客户端。因此 compose 默认
  `TRUSTED_PROXIES=*` 和 `FRONTEND_TRUSTED_PROXIES=*`，按真实客户端分桶；外部
  主机无法直连 18888/34567 伪造 `X-Forwarded-For`。
- 需要从局域网直接访问时，用 `BACKEND_BIND`/`FRONTEND_BIND` 放宽绑定，同时
  把两个 `*_TRUSTED_PROXIES` 改成实际代理的 IP 或 CIDR；公开绑定 + `*` 会让
  直接客户端自行伪造新桶。
- 不设置 `TRUSTED_PROXIES` 时保持安全兜底：忽略上游 `X-Forwarded-For`，所有
  客户端按 TCP 对端共享一个桶。部署在自建反向代理后时，把代理的 IP/CIDR 填入
  以恢复按客户端限流；仓库自带的 Caddy 已透传 `X-Forwarded-For`。
- **读者认证端点**：如果既没有可信代理配置，客户端又都经 Nuxt 代理到达后端，
  读者注册/登录会共享**同一个**代理级桶（注册 5/min、登录 10/min 全站共享）——
  一个攻击者即可耗尽桶导致全站读者注册/登录被限流。默认 compose 的 loopback
  绑定加 `*` 已避免这一点；自定义绑定时必须同步配置代理 CIDR。

---

## 初始化数据

首次部署后，运行初始化脚本创建示例数据：

```bash
# 创建管理员账号、分类、标签、示例文章
just init-db
```

默认管理员账号：`admin` / `admin123`

---

## 项目结构

```text
x-blog/
├── backend/               # 后端实现
│   └── nova/              # FastAPI (Python)
│       ├── app/
│       │   ├── routers/  # API 路由
│       │   ├── models.py # 数据模型
│       │   └── main.py   # 入口
│       └── pyproject.toml
├── frontend/              # 前端实现
│   └── aura/              # Nuxt 4 (Vue 3)
│       ├── app/
│       └── pages/
├── docker-compose.yml     # Docker 编排 (PostgreSQL + Backend + Frontend)
├── justfile               # 任务脚本
└── README.md
```

---

## 可用命令

```bash
just install          # 安装所有依赖
just dev              # 启动开发服务器
just backend          # 仅启动后端
just frontend         # 仅启动前端
just test             # 运行所有测试
just lint             # 代码检查
just format           # 代码格式化
just init-db          # 初始化数据库
just clean            # 清理缓存
```

---

## 功能特性

- ✅ Markdown 文章支持
- ✅ 分类与标签管理
- ✅ 评论系统
- ✅ 阅读量统计
- ✅ RSS 订阅
- ✅ Sitemap
- ✅ SEO 优化
- ✅ 响应式设计
- ✅ 管理后台

---

## 许可证

MIT License
