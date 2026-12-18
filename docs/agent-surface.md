# Agent 公开内容接口（llms.txt / Markdown / 只读 MCP）

面向 LLM/agent 的公开、只读内容面。所有入口都遵守与 HTML 站点相同的公开可见性
规则：只有已发布且到期（非草稿、非未来定时）的文章可见，不暴露预览 token、管理
接口或写操作。实现位置：`backend/nova/app/routers/agent.py`、`frontend/aura/server/routes/llms.txt.ts`、`frontend/aura/server/routes/mcp.ts`、`frontend/aura/server/middleware/posts-markdown.ts`。

## 接口

| 入口                             | 说明                                                                                                                                                               |
| -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `GET /llms.txt`                  | [llmstxt.org](https://llmstxt.org) 风格的站点索引：站点信息、全部公开文章、系列和资源链接；带 ETag / `Cache-Control: public, max-age=60`，支持 `If-None-Match` 304 |
| `GET /posts/{slug}.md`           | 文章的 Markdown 正文（UTF-8）；Nuxt 中间件代理到后端并按条件缓存转发 ETag / `Link` canonical / `X-Robots-Tag: noindex`                                             |
| `GET /api/posts/{slug}/markdown` | 上述路由对应的后端端点；同样支持条件请求与 304                                                                                                                     |
| `POST /mcp`                      | 只读 MCP server（Streamable HTTP，stateless JSON-RPC 2.0，`application/json` 响应）                                                                                |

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
      搜索与超时保护，返回 JSON 文本 `{query,total,items}`。
    - `get_post`：`slug`；返回文章元数据 + 原始 Markdown 正文，未知/未发布返回
      `isError: true`。
    - `list_series`：返回公开系列标题、slug、描述、URL 与可见文章数。
- 未知工具和非法参数返回 JSON-RPC `-32602`；未知方法 `-32601`；解析失败
  `-32700`（HTTP 400）。请求体受应用 6 MB 上限保护，`/mcp` 使用
  `RATE_LIMIT_READ` 限速，响应按全局限流器默认值 `Cache-Control: no-store`。

## 缓存与失效

`llms.txt` 缓存在 `feeds` 命名空间（由文章/页面/设置写入触发 `feeds` 版本递增），
因此发布、编辑或删除文章后无需等待 TTL 即可在下一次请求重建；响应本身仍带
60 秒浏览器缓存与强 ETag。

## 验证

- 后端：`tests/test_agent.py` 覆盖 llms.txt 可见性/缓存/ETag、Markdown 可见性与
  条件请求、MCP 初始化、工具列表、搜索/读取/系列工具、错误处理、batch 与 405。
- 前端：`tests/server/agent-surface.spec.ts` 覆盖 `llms.txt`、`/mcp`、
  `/posts/{slug}.md` 代理的 URL、请求头转发、错误状态与 304。
