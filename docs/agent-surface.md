# Agent 公开内容接口（llms.txt / Markdown / 只读 MCP）

面向 LLM/agent 的公开、只读内容面。所有入口都遵守与 HTML 站点相同的公开可见性
规则：只有已发布且到期（非草稿、非未来定时）的文章和已发布的静态页面可见，不暴露
预览 token、管理接口或写操作。实现位置：`backend/nova/app/routers/agent.py`、`frontend/aura/server/routes/llms.txt.ts`、`frontend/aura/server/routes/mcp.ts`、`frontend/aura/server/middleware/content-markdown.ts`。

## 接口

| 入口                             | 说明                                                                                                                                                                                                                                                |
| -------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GET /llms.txt`                  | [llmstxt.org](https://llmstxt.org) 风格的站点索引：站点信息、全部公开文章、已发布静态页面、系列和资源链接（含 RSS/Atom/JSON Feed、Podcast RSS/JSON Feed 与讨论 JSON Feed）；带 ETag / `Cache-Control: public, max-age=60`，支持 `If-None-Match` 304 |
| `GET /posts/{slug}.md`           | 文章的 Markdown 正文（UTF-8）；Nuxt 中间件代理到后端并按条件缓存转发 ETag / `Link` canonical / `X-Robots-Tag: noindex`                                                                                                                              |
| `GET /api/posts/{slug}/markdown` | 上述路由对应的后端端点；同样支持条件请求与 304                                                                                                                                                                                                      |
| `GET /pages/{slug}.md`           | 已发布静态页面的 Markdown 正文（UTF-8）；与文章 Markdown 相同的 Nuxt 代理、条件请求、canonical `Link` 与 `X-Robots-Tag: noindex`                                                                                                                    |
| `GET /api/pages/{slug}/markdown` | 上述路由对应的后端端点；未知/草稿页面返回 404，重命名后的旧 slug 以 `X-Redirect-To` 指向仍公开的新 slug                                                                                                                                             |
| `POST /mcp`                      | 只读 MCP server（Streamable HTTP，stateless JSON-RPC 2.0，`application/json` 响应）                                                                                                                                                                 |

`/mcp` 在 Caddy 层直接反代到后端 `127.0.0.1:18888`，本地 Nuxt dev 通过
`server/routes/mcp.ts` 代理；`/llms.txt` 同理。`GET /mcp` / `DELETE /mcp` 返回
405（不提供 SSE 流或 session）。

## MCP 能力

- 协议版本：优先接受客户端 `initialize.params.protocolVersion` 中受支持的版本
  （`2025-06-18` / `2025-03-26` / `2024-11-05`），否则回退 `2025-06-18`；
  响应头带 `MCP-Protocol-Version`。
- 支持 `initialize`、`notifications/initialized`（202 空响应）、`ping`、
  `tools/list`、`tools/call`，以及 JSON-RPC batch；不提供 resources/prompts。
- 工具：
    - `search_posts`：`query`（1–200 字符，CJK 单字与超过 10 个词会被拒绝）、
      `language`（`zh`/`en`）、`limit`（1–20，默认 10）；复用现有 CJK/pg_trgm
      搜索（覆盖标题/摘要/正文/音频文字稿）与超时保护，返回 JSON 文本 `{query,total,items}`。
    - `get_post`：`slug`；返回文章元数据 + 原始 Markdown 正文，未知/未发布返回
      `isError: true`。
    - `get_post_manifest`：`slug`、可选 `version`（≥1，默认最新）；返回已发布文章的签名
      `publication manifest` 信封 JSON。功能开关关闭、文章未发布/未知或版本不存在时返回
      `isError: true`。
    - `list_posts`：`language`（`zh`/`en`）、`category`（精确分类名）、`tag`（精确标签名）、`series`（系列 slug）、`author_id`（来自 `list_authors`）、`limit`（1–20，默认 10）、`offset`（0–1000，默认 0）；按发布时间倒序返回公开文章元数据（不含正文，含公开作者对象），并用 `get_post` 读取正文。过滤器可组合；未知分类/标签/系列名或不存在的公开作者返回空列表。
    - `list_series`：返回公开系列标题、slug、描述、URL 与可见文章数。
    - `list_categories`：`language`（可选，`zh`/`en`）；返回公开分类名与可见文章数（按名称排序，语言参数只影响计数范围）。
    - `list_tags`：`language`（可选，`zh`/`en`）；返回公开标签名与可见文章数（按名称排序，语言参数只影响计数范围）。
    - `list_authors`：返回公开作者（设置了公开笔名的管理员）的 id、笔名、可见文章数、简介、头像 URL 与 `/authors/{id}` 归档地址；无笔名管理员不出现。
    - `list_archive`：`language`（可选，`zh`/`en`）；按有效发布时间（`publish_at` 或 `created_at`）聚合返回公开文章的 `{year, month, count}` 桶，最新在前；草稿与未来定时文章不计入。
    - `list_pages`：`language`（可选，`zh`/`en`）；返回全部（或指定语言）已发布静态页面的标题、slug、语言、URL 与更新时间。
    - `get_page`：`slug`；返回页面元数据 + 原始 Markdown 正文，未知/未发布返回 `isError: true`。
    - `get_site_info`：无参数；返回站点标题/描述/URL、支持语言、公开文章/页面/系列计数、RSS/Atom/JSON Feed/Podcast RSS/JSON Feed/讨论流/Sitemap 地址，以及 llms.txt、MCP 与文章/页面 Markdown 端点模板。
- 未知工具和非法参数返回 JSON-RPC `-32602`；未知方法 `-32601`；解析失败
  `-32700`（HTTP 400）。请求体受应用 6 MB 上限保护，`/mcp` 使用
  `RATE_LIMIT_READ` 限速，响应按全局限流器默认值 `Cache-Control: no-store`。

## 缓存与失效

`llms.txt` 缓存在 `feeds` 命名空间（由文章/页面/设置写入触发 `feeds` 版本递增），
因此发布、编辑或删除文章或页面后无需等待 TTL 即可在下一次请求重建；响应本身仍带
60 秒浏览器缓存与强 ETag。

## 观测指标

`app/observability.py` 为公开 agent 接口暴露以下 Prometheus 序列（无用户标识、搜索词或
slug 标签）：

| 指标                                   | 类型      | 标签                 | 说明                                                                                                                                                                                                                                                                                                    |
| -------------------------------------- | --------- | -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `xblog_agent_requests_total`           | Counter   | `surface`, `outcome` | `surface`: `llms_txt` / `post_markdown` / `page_markdown` / `mcp`；`outcome`: `ok` / `not_modified` / `not_found` / `rpc_error` / `parse_error` / `invalid_request` / `error`                                                                                                                           |
| `xblog_agent_request_duration_seconds` | Histogram | `surface`            | 四类接口的处理耗时（秒），Grafana 面板展示 p95                                                                                                                                                                                                                                                          |
| `xblog_agent_mcp_tool_calls_total`     | Counter   | `tool`, `outcome`    | `tool`: `search_posts` / `get_post` / `get_post_manifest` / `list_posts` / `list_series` / `list_categories` / `list_tags` / `list_authors` / `list_archive` / `list_pages` / `get_page` / `get_site_info` / `unknown`；`outcome`: `ok` / `tool_error` / `invalid_arguments` / `unknown_tool` / `error` |

Grafana 面板 `infra/grafana/xblog-dashboard.json` 新增 Agent surface request rate、p95
latency 与 MCP tool calls 三块；PromQL 示例：

```promql
sum(rate(xblog_agent_requests_total[5m])) by (surface, outcome)
histogram_quantile(0.95, sum(rate(xblog_agent_request_duration_seconds_bucket[5m])) by (le, surface))
sum(rate(xblog_agent_mcp_tool_calls_total[5m])) by (tool, outcome)
```

## 真实客户端验证（2026-12-18）

在本地 SQLite 种子数据后端上，用两个官方 MCP 客户端库走通初始化、工具发现、搜索、
取文与系列列表，均无需服务端兼容改动：

| 客户端库                                                                      | 版本   | 结果                                                                                     |
| ----------------------------------------------------------------------------- | ------ | ---------------------------------------------------------------------------------------- |
| Node `@modelcontextprotocol/sdk` (`Client` + `StreamableHTTPClientTransport`) | 1.32.2 | `initialize` → `x-blog 0.5.1`，`tools/list` 返回当时的三类工具，三类 `tools/call` 均成功 |
| Python `mcp` (`streamable_http_client` + `ClientSession`)                     | 2.3.0  | `initialize` → `x-blog` / `2025-06-18`，`tools/list` 与三类 `tools/call` 均成功          |

## 验证

- 后端：`tests/public/test_agent.py` 覆盖 llms.txt 可见性/缓存/ETag、文章与页面 Markdown 可见性/
  条件请求/重定向头、MCP 初始化、工具列表、搜索/读取/分页列表/系列/页面/站点信息工具、签名 manifest 工具与版本读取、错误处理、batch 与 405。
- 前端：`tests/server/agent-surface.spec.ts` 覆盖 `llms.txt`、`/mcp`、
  `/posts/{slug}.md` 与 `/pages/{slug}.md` 代理的 URL、请求头转发、错误状态与 304。
