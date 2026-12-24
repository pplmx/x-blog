# X-Blog

<div align="center">

![Nuxt](https://img.shields.io/badge/Nuxt-4-0F172A?style=for-the-badge&logo=nuxt)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-009989?style=for-the-badge&logo=fastapi)
![TypeScript](https://img.shields.io/badge/TypeScript-7-3178C6?style=for-the-badge&logo=typescript)
![Python](https://img.shields.io/badge/Python-3.15%2B-3776AB?style=for-the-badge&logo=python)

现代化的全栈博客引擎：**FastAPI + SQLAlchemy 2** 后端 + **Nuxt 4 + Vue** 前端，全程由 `just` 驱动。亮点：双语发布与翻译配对、内容运营（预览链接、Markdown 导入 / 导出、批量编辑）、可安装的 PWA（支持离线阅读已收藏文章）、云端同步的读者数据、完整的通知体系，以及一套本地可离线运行的 CI 质量门槛（远程依赖审计由 CI 执行）。

[English](./README.md) · [中文](./README.zh-CN.md)

</div>

## ✨ 特性

**发布与内容**

- Markdown 写作，支持代码高亮、Mermaid 图表与 KaTeX 数学公式
- 标签、分类、**文章系列**（有序多篇）、置顶文章，以及静态页面 CMS
- **双语发布**——每篇文章的内容语言（`zh`/`en`）、翻译配对与已发布语言切换器、列表 / 搜索 / 评论 / RSS / Atom 的语言筛选，以及 `hreflang` / Open Graph locale / sitemap 语言元数据
- **可选 AI 翻译草稿、摘要建议与审阅建议**——默认关闭，支持远程 Chat Completions、Responses 或 Anthropic Messages 模型 API，显式确认后只生成未发布草稿和只读的编辑器建议
- **内容运营**——可分享的草稿预览链接、带 frontmatter v2 的 Markdown 导入 / 导出，以及文章批量发布 / 草稿与分类标签编辑
- 编辑日历 + 定时发布（恰好一次广播）；一键复制文章草稿；单篇文章评论开关
- 别名变更 **301 跳转**，重设 slug 也不会让旧链接失联

**读者体验**

- 云端同步的**收藏**（含「待读 / 已读」队列）与**点赞**，以及喜欢列表
- 阅读历史：连续记录、52 周热力图、续读位置、阅读洞察与每日趋势
- 关注分类、标签、系列、作者与读者——均带持久收件箱 + 推送 + 邮件

**互动与通知**

- 楼中楼、需审核的评论，支持实时预览、图片灯箱与 @ 提及自动补全
- 邮件回复 / 讨论 / 订阅 + 每周精选，按类型可单独设置偏好，访客可选
- 可选的 Web Push（需 VAPID keys）与管理员审核提醒

**身份与隐私**

- 读者账号支持 **两步验证（TOTP）**、密码重置、更换登录邮箱与 GDPR 式数据导出
- **Passkey（WebAuthn）**：管理员与读者免密登录，读者也可作为第二因素，保留密码 + TOTP 回退
- 读者公开主页、头像、个人简介，以及默认关闭的公开喜欢 / 收藏列表与读者屏蔽

**管理、搜索与 SEO**

- 管理后台、媒体库、JSON 备份 / 恢复、CSV 导出
- 全文 + 评论搜索（中文感知）、按语言筛选的 RSS / Atom / JSON Feed 订阅源、站点地图、Open Graph / JSON-LD
- **Agent 可读内容接口**：`/llms.txt`、逐篇/页面 Markdown（`/posts/{slug}.md`、`/pages/{slug}.md`）与 `/mcp` 只读 MCP server
- **可安装的 PWA**，支持离线阅读已收藏文章、离线全文搜索，以及编辑器本地离线草稿恢复

## 📚 文档

[文档总览](./docs/README.md) 列出每份指南的权威归属与状态（当前文档或历史快照）。
长期有效的事实只有一个维护者：

- [架构](./docs/architecture.md)——系统形态、架构图、项目结构与技术栈
- [部署](./docs/deployment.md) 与 [Oracle Cloud 运行手册](./docs/deployment-oracle.md)——部署选项、手动部署与服务器运维
- [发布流程](./docs/RELEASING.md)——版本策略与发布清单；CD 已暂停，生产部署仅手动触发
- [CI 与本地门槛](./docs/ci.md)——工作流、hooks 与 Docker 设计依据
- [安全](./docs/security.md)——安全响应头 / CSP、认证边界与 HTTP 缓存
- [Passkeys](./docs/passkeys.md) 与 [Agent 接口](./docs/agent-surface.md)——WebAuthn Passkeys、llms.txt / Markdown / MCP 契约
- [备份 / 恢复](./docs/backup.md) 与 [Markdown frontmatter](./docs/markdown-frontmatter.md)——可移植数据契约

## 🚀 快速开始

### 环境要求

| 工具    | 版本  | 安装方式                              |
| ------- | ----- | ------------------------------------- |
| Python  | 3.15+ | [uv](https://github.com/astral-sh/uv) |
| Node.js | 26+   | [Node.js](https://nodejs.org/)        |
| pnpm    | 12+   | `npm install -g pnpm`                 |
| just    | 1.0+  | [just](https://github.com/casey/just) |

以上为最低环境要求；精确锁定版本见 `backend/nova/pyproject.toml`、
`frontend/aura/package.json` 与 `frontend/aura/pnpm-workspace.yaml`。

```bash
# 安装 uv（Python 包管理器）
curl -LsSf https://astral.sh/uv/install.sh | sh
```

### 安装与初始化

```bash
just install   # cd backend/nova && uv sync；同时安装 git hooks（just hooks）
just init-db   # 用示例数据初始化开发库（admin/admin123）
```

### 运行

```bash
just backend   # FastAPI（uvicorn）监听 :18888
just nuxt      # Nuxt 开发服务器监听 :34567   （别名：just frontend）
just dev       # 两者一起 — Windows 请在两个终端分别运行
just e2e       # 针对生产 Nuxt 预览运行 Playwright e2e（自动启动后端 + 预览）
```

## 🛠️ 命令

根目录 `justfile` 是唯一权威，运行 `just --list` 查看全部命令。常用入口：
`just dev`、`just worker`、`just valkey`、`just test-backend`、
`just test-backend-postgres`、`just test-nuxt`、`just lint`、`just fmt-check`、
`just typecheck`、`just e2e`、`just audit`、`just ci`、`just ci-full`，以及
`just openapi` / `just migration` 契约命令族。

## 🔒 开发与质量门槛

- **`just ci`** 是本地可离线运行的 CI 门槛：
  `lock-check fmt-check typecheck frontend-typecheck api-check migrate-check caddy-check test frontend-build`
  （`fmt-check` 已包含仓库级 `rumdl check .`）。依赖漏洞审计需要访问外部服务，
  Playwright e2e 需要浏览器，均由 CI 分别强制执行；需要本地一并检查时运行
  `just ci-full`。工作流与 Docker 设计依据见 [docs/ci.md](./docs/ci.md)。
- 后端测试套件强制 **80% 应用覆盖率**（`just test-backend`），请勿削弱；
  通过 `just test-backend-postgres [workers]` + `TEST_DATABASE_URL` 验证
  PostgreSQL 兼容性。
- Git hooks（`just hooks`）：**pre-commit** 运行 ruff / ty / rumdl / uv-lock /
  frontend-lint；**pre-push** 运行本地可离线的 `just ci`。
- `ty`、`ruff` 与 `rumdl` 都是**全局 `uv tool` 安装**，并非项目依赖。
- **`just e2e`** 包含 axe 无障碍检查、主题视觉快照与路由 JS 预算；像素基线
  仅在 Linux/CI 上执行。

## 📡 API 参考

HTTP 契约由 `backend/nova/app/routers/` 中的 FastAPI 路由与生成的 OpenAPI
产物共同维护（`frontend/aura/api/openapi.json` 与
`frontend/aura/api/generated/schema.d.ts`；用 `just openapi` / `just gen-api`
刷新）。运行时由后端在回环绑定（`http://127.0.0.1:18888`）提供 `/docs` 与
`/openapi.json` 实时契约；公网 Caddy 边缘对 `/docs`、`/redoc` 与
`/openapi.json` 故意返回 404。路由分组覆盖公开
文章 / 评论 / 订阅源 / 站点地图、读者账号 / 收藏 / 历史 / 通知，以及管理员
认证 / 文章 / 媒体 / 搜索 / 备份 / Markdown 导入导出 / CSV 导出。

Web Push 默认关闭，直到设置 `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY`（见
`backend/nova/.env.example`）；未设置时 push 端点一律 503 fail-closed。

## 🏗️ 系统架构

系统架构总览、架构图（[PNG](./docs/x-blog-architecture.png)、
[交互式 HTML](./docs/x-blog-architecture.html)）、项目结构与技术栈统一由
[docs/architecture.md](./docs/architecture.md) 维护。

## 🗄️ Docker 部署

```bash
git clone https://github.com/pplmx/x-blog.git && cd x-blog
cp .env.example .env
docker compose up -d
```

Compose 读取项目根目录的 `.env`；本地 `uv run` 开发使用
`backend/nova/.env.example`。

完整的部署选项见 [docs/deployment.md](./docs/deployment.md)。

**生产部署为手动触发。** 持续部署已暂停：向 `main` 推送提交或发布 tag 不会
自动部署。`Deploy` 工作流只能通过显式 `workflow_dispatch` 运行，需要配置
服务器 secrets（`SERVER_HOST`、`SERVER_USER`、`SSH_KEY`、
`SERVER_KNOWN_HOSTS`）；缺少任意一项时会在构建前快速失败。详见
[docs/RELEASING.md](./docs/RELEASING.md) 与
[docs/deployment-oracle.md](./docs/deployment-oracle.md)。

## 🤝 参与贡献

1. Fork 本仓库并创建功能分支（`git checkout -b feature/...`）
2. 确保全部通过：`just ci`
3. 使用 [Conventional Commits](https://www.conventionalcommits.org/) 提交
   （`type(scope): subject` + 要点式正文）
4. 推送并创建 Pull Request

克隆后运行 `just hooks`，让 pre-commit / pre-push 门槛生效。

## 📄 许可证

MIT License — 详见 [LICENSE](LICENSE)。

---

<div align="center">

用心构建，基于 FastAPI + Nuxt

</div>
